"""Filtered root-cause centroid construction — the Phase 1 mitigation.

Phase 1 measured 98%+ embedding-cluster overlap between all root-cause
categories and diagnosed the cause: ground_truth_root_cause is stamped
on every event in an incident, so naive centroids average mostly
background traffic. This module builds centroids from a filtered,
high-signal subset instead (severity >= warning, cross-incident
templated messages excluded) and measures whether that actually
improves centroid separation (compare_centroid_separation) — the
result is reported honestly either way in docs/centroid_construction.md.
"""

import logging
from collections import defaultdict

import numpy as np

from src.config import (
    CENTROID_MIN_SEVERITY,
    SEVERITY_ORDER,
    TEMPLATE_MIN_INCIDENTS,
)
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)


def _templated_messages(events: list[IncidentEvent]) -> set[str]:
    """Message texts recurring across >= TEMPLATE_MIN_INCIDENTS distinct
    incidents — background noise that cannot be specific to any single
    root cause (e.g. "request started" appears in every incident)."""
    incidents_by_message: dict[str, set[str]] = defaultdict(set)
    for event in events:
        incidents_by_message[event.message].add(event.incident_id)
    return {
        message
        for message, incidents in incidents_by_message.items()
        if len(incidents) >= TEMPLATE_MIN_INCIDENTS
    }


def filter_high_signal_events(
    events: list[IncidentEvent],
    min_severity: str = CENTROID_MIN_SEVERITY,
) -> list[IncidentEvent]:
    """High-signal subset for centroid construction.

    Excludes (1) events below min_severity — routine/background traffic —
    and (2) events whose exact message text recurs across
    TEMPLATE_MIN_INCIDENTS+ distinct incidents (cross-incident duplication
    as a proxy for "templated background noise"). Logs before/after counts;
    those numbers are evidence in centroid_construction.md.
    """
    if min_severity not in SEVERITY_ORDER:
        raise ValueError(f"unknown severity {min_severity!r}")
    min_rank = SEVERITY_ORDER[min_severity]
    templated = _templated_messages(events)

    kept = [
        e
        for e in events
        if SEVERITY_ORDER[e.severity] >= min_rank and e.message not in templated
    ]
    pct = 100.0 * len(kept) / len(events) if events else 0.0
    logger.info(
        "filter_high_signal_events: %d in -> %d retained (%.2f%%); "
        "%d templated message texts excluded (>= %d incidents), min_severity=%s",
        len(events),
        len(kept),
        pct,
        len(templated),
        TEMPLATE_MIN_INCIDENTS,
        min_severity,
    )
    return kept


def build_category_centroids(
    filtered_events: list[IncidentEvent],
    embeddings_by_event_id: dict[str, list[float]],
) -> dict[str, list[float]]:
    """Mean embedding per ground_truth_root_cause over ONLY the supplied
    (already filtered) events. Events without a label or without a stored
    embedding are counted and logged, never silently skipped."""
    from src.embeddings import event_id

    vectors_by_category: dict[str, list[np.ndarray]] = defaultdict(list)
    missing_embedding = 0
    unlabeled = 0
    for event in filtered_events:
        if not event.ground_truth_root_cause:
            unlabeled += 1
            continue
        eid = event_id(event)
        vector = embeddings_by_event_id.get(eid)
        if vector is None:
            missing_embedding += 1
            continue
        vectors_by_category[event.ground_truth_root_cause].append(
            np.asarray(vector, dtype=np.float32)
        )
    if unlabeled or missing_embedding:
        logger.warning(
            "build_category_centroids: skipped %d unlabeled events and "
            "%d events with no stored embedding (of %d filtered events)",
            unlabeled,
            missing_embedding,
            len(filtered_events),
        )

    centroids = {
        category: np.mean(np.stack(vectors), axis=0).tolist()
        for category, vectors in sorted(vectors_by_category.items())
    }
    logger.info(
        "Built %d category centroids from %d events: %s",
        len(centroids),
        sum(len(v) for v in vectors_by_category.values()),
        {c: len(v) for c, v in sorted(vectors_by_category.items())},
    )
    return centroids


def _avg_pairwise_cosine_distance(centroids: dict[str, list[float]]) -> float:
    """Mean cosine distance (1 - cos) over all centroid pairs. Higher =
    centroids further apart = better category separation."""
    names = sorted(centroids)
    if len(names) < 2:
        raise ValueError("need at least two centroids to measure separation")
    matrix = np.stack([np.asarray(centroids[n], dtype=np.float64) for n in names])
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    unit = matrix / norms
    cos = unit @ unit.T
    distances = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            distances.append(1.0 - cos[i, j])
    return float(np.mean(distances))


def compare_centroid_separation(
    naive_centroids: dict[str, list[float]],
    filtered_centroids: dict[str, list[float]],
) -> dict:
    """Average pairwise centroid distance: naive (all events, the Phase 1
    approach) vs filtered (this module). improvement > 0 means filtering
    pushed centroids further apart. Reported honestly either way."""
    naive = _avg_pairwise_cosine_distance(naive_centroids)
    filtered = _avg_pairwise_cosine_distance(filtered_centroids)
    return {
        "naive_avg_centroid_distance": naive,
        "filtered_avg_centroid_distance": filtered,
        "improvement": filtered - naive,
    }


def load_centroids() -> dict[str, list[float]]:
    """Load the filtered centroids persisted by this module's CLI run."""
    import json

    from src.config import CATEGORY_CENTROIDS_JSON

    with open(CATEGORY_CENTROIDS_JSON, encoding="utf-8") as f:
        return json.load(f)


def _main() -> None:
    """CLI: build naive + filtered centroids from real data, measure the
    separation difference, persist filtered centroids, generate
    docs/centroid_construction.md with the real numbers."""
    import json
    from datetime import datetime, timezone

    from src.config import (
        CATEGORY_CENTROIDS_JSON,
        CENTROID_CONSTRUCTION_MD,
        CHROMA_COLLECTION_NAME,
        CHROMA_PATH,
        EVENTS_PARQUET,
    )
    from src.data_loader import load_events_parquet
    from src.embeddings import fetch_all, get_or_create_collection

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    events = load_events_parquet(str(EVENTS_PARQUET))
    collection = get_or_create_collection(str(CHROMA_PATH), CHROMA_COLLECTION_NAME)
    fetched = fetch_all(collection)
    embeddings_by_id = dict(zip(fetched["ids"], fetched["embeddings"]))
    logger.info("Loaded %d events, %d stored embeddings", len(events), len(embeddings_by_id))

    naive_centroids = build_category_centroids(events, embeddings_by_id)

    filtered = filter_high_signal_events(events)
    templated = _templated_messages(events)
    filtered_centroids = build_category_centroids(filtered, embeddings_by_id)

    comparison = compare_centroid_separation(naive_centroids, filtered_centroids)

    CATEGORY_CENTROIDS_JSON.parent.mkdir(parents=True, exist_ok=True)
    with open(CATEGORY_CENTROIDS_JSON, "w", encoding="utf-8") as f:
        json.dump(filtered_centroids, f)

    pct = 100.0 * len(filtered) / len(events)
    per_category = defaultdict(int)
    for e in filtered:
        per_category[e.ground_truth_root_cause or "unknown"] += 1

    improvement = comparison["improvement"]
    rel = (
        improvement / comparison["naive_avg_centroid_distance"] * 100
        if comparison["naive_avg_centroid_distance"]
        else float("nan")
    )
    if improvement > 0:
        verdict = (
            f"Filtering **improved** centroid separation by {improvement:.6f} "
            f"absolute ({rel:+.1f}% relative). The mitigation does meaningful work, "
            "though embedding similarity remains the weakest of the three signals "
            "(see Phase 1) and stays at weight 0.25 pending Phase 3 tuning."
        )
    else:
        verdict = (
            f"Filtering **did not improve** centroid separation ({improvement:.6f} "
            f"absolute, {rel:+.1f}% relative). Honest implication: the embedding "
            "weight (0.25) should be pushed even lower during Phase 3 tuning — "
            "this is a legitimate finding, recorded as input to Phase 3, not hidden."
        )

    content = f"""# Centroid Construction Report

*Generated by `python -m src.centroids` on {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}. All numbers are this run's actual output.*

## Filter Criteria Used

Direct mitigation for Phase 1's finding (98%+ category overlap caused by
labeling every event in an incident with the incident's root cause):

1. **Severity floor:** events with severity `info` are excluded; only
   `warning` and `critical` events contribute to centroids
   (`CENTROID_MIN_SEVERITY = "{CENTROID_MIN_SEVERITY}"` in src/config.py).
2. **Cross-incident template exclusion:** any exact message text
   occurring in **≥ {TEMPLATE_MIN_INCIDENTS} distinct incidents** is treated as templated
   background noise and excluded regardless of severity — a message that
   recurs across that many incidents cannot be specific to any single
   root cause. This run identified **{len(templated):,} such templated message texts**.

## Before/After Filtering

- Total events: **{len(events):,}**
- Retained after filtering: **{len(filtered):,} ({pct:.2f}%)**
- Retained per category: {dict(sorted(per_category.items()))}

## Separation Improvement

Output of `compare_centroid_separation` (average pairwise cosine
distance between category centroids; higher = further apart = better):

- Naive centroids (all labeled events — the Phase 1 approach): **{comparison["naive_avg_centroid_distance"]:.6f}**
- Filtered centroids (this module): **{comparison["filtered_avg_centroid_distance"]:.6f}**
- Improvement: **{improvement:+.6f}**

{verdict}

## Artifacts

- Filtered centroids persisted to `data/processed/category_centroids.json`
  ({len(filtered_centroids)} categories) — consumed by the ranker.
"""
    CENTROID_CONSTRUCTION_MD.write_text(content, encoding="utf-8")

    print("=" * 70)
    print("centroid construction summary")
    print("=" * 70)
    print(f"  events in            : {len(events):,}")
    print(f"  retained after filter: {len(filtered):,} ({pct:.2f}%)")
    print(f"  templated texts      : {len(templated):,}")
    print(f"  naive avg distance   : {comparison['naive_avg_centroid_distance']:.6f}")
    print(f"  filtered avg distance: {comparison['filtered_avg_centroid_distance']:.6f}")
    print(f"  improvement          : {improvement:+.6f} ({rel:+.1f}% relative)")
    print(f"  doc                  : {CENTROID_CONSTRUCTION_MD}")
    print(f"  centroids json       : {CATEGORY_CENTROIDS_JSON}")


if __name__ == "__main__":
    _main()
