"""Transparent combiner + abstention gate.

Weighted sum of the three independent signals — never a single opaque
model call. Every ranked candidate carries its full component breakdown,
and the abstention gate enforces Phase 1's finding explicitly: a
candidate whose ranking is dominated by an unreliable embedding match
can never be reported as high confidence, no matter its final score.
"""

import logging
from datetime import datetime

import networkx as nx

from src.config import (
    CONFIDENCE_MARGIN_THRESHOLD,
    RANKING_WEIGHTS,
)
from src.ranking_signals import (
    score_embedding_similarity,
    score_graph_position,
    score_timestamp_order,
)
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)


def rank_incident(
    alerts: list[IncidentEvent],
    alert_embeddings: dict[str, list[float]],
    category_centroids: dict[str, list[float]],
    service_graph: nx.DiGraph,
    weights: dict | None = None,
) -> list[dict]:
    """Score every alert on all three signals, combine, and rank.

    alert_embeddings is keyed by src.embeddings.event_id(alert). A
    missing embedding raises (explicitly — never silently scored as 0).

    dominant_signal_is_unreliable_embedding is True when the embedding
    match is unreliable (Phase 1 overlap category) AND the weighted
    embedding contribution is the single largest contributor to that
    candidate's final score — the runtime operationalization of the
    Phase 1 finding.
    """
    from src.embeddings import event_id

    if weights is None:
        weights = RANKING_WEIGHTS
    missing_keys = {"embedding", "timestamp", "graph"} - set(weights)
    if missing_keys:
        raise ValueError(f"weights missing components: {sorted(missing_keys)}")

    results = []
    for alert in alerts:
        aid = event_id(alert)
        if aid not in alert_embeddings:
            raise KeyError(
                f"no embedding provided for alert {aid} — refusing to silently "
                "score it as zero"
            )
        others = [a for a in alerts if a is not alert]

        emb = score_embedding_similarity(alert, alert_embeddings[aid], category_centroids)
        ts = score_timestamp_order(alert, others)
        graph = score_graph_position(alert, others, service_graph)

        contributions = {
            "embedding": weights["embedding"] * emb["score"],
            "timestamp": weights["timestamp"] * ts["score"],
            "graph": weights["graph"] * graph["score"],
        }
        final_score = sum(contributions.values())
        dominant = max(contributions, key=lambda k: contributions[k])

        results.append(
            {
                "alert_id": aid,
                "service": alert.service,
                "final_score": final_score,
                "embedding_score": emb["score"],
                "embedding_matched_category": emb["matched_category"],
                "embedding_reliable": emb["reliable"],
                "timestamp_score": ts["score"],
                "timestamp_rank_position": ts["rank_position"],
                "graph_score": graph["score"],
                "graph_upstream_of_count": graph["upstream_of_count"],
                "component_weights_used": dict(weights),
                "component_contributions": contributions,
                "dominant_signal_is_unreliable_embedding": (
                    dominant == "embedding" and not emb["reliable"]
                ),
            }
        )

    # Deterministic order: score desc, then alert_id as tiebreak.
    results.sort(key=lambda r: (-r["final_score"], r["alert_id"]))
    for i, r in enumerate(results):
        r["rank"] = i + 1
    return results


def compute_confidence(ranked_list: list[dict]) -> dict:
    """Margin-based abstention gate with the embedding-reliability override.

    low_confidence is True when (a) the rank-1/rank-2 margin is below
    CONFIDENCE_MARGIN_THRESHOLD, or (b) the top candidate's ranking is
    dominated by an unreliable embedding match (Phase 1 override — this
    check is explicit, not emergent from the weights).
    """
    if not ranked_list:
        raise ValueError("ranked_list is empty")

    top = ranked_list[0]
    margin = (
        top["final_score"] - ranked_list[1]["final_score"]
        if len(ranked_list) > 1
        else top["final_score"]
    )

    if top["dominant_signal_is_unreliable_embedding"]:
        return {
            "top_candidate_id": top["alert_id"],
            "confidence": margin,
            "low_confidence": True,
            "reason": (
                "top candidate's ranking relies primarily on embedding similarity "
                f"to {top['embedding_matched_category']!r}, an overlap-prone category "
                "per Phase 1 (98%+ cluster overlap) — embedding similarity alone "
                "cannot clear the abstention gate"
            ),
        }
    if margin < CONFIDENCE_MARGIN_THRESHOLD:
        return {
            "top_candidate_id": top["alert_id"],
            "confidence": margin,
            "low_confidence": True,
            "reason": (
                f"top two candidates within {margin:.4f} of each other "
                f"(threshold {CONFIDENCE_MARGIN_THRESHOLD}) — ranking is ambiguous"
            ),
        }
    return {
        "top_candidate_id": top["alert_id"],
        "confidence": margin,
        "low_confidence": False,
        "reason": (
            f"margin {margin:.4f} >= {CONFIDENCE_MARGIN_THRESHOLD} and top candidate's "
            "score is not dominated by an unreliable embedding match"
        ),
    }


def select_alerts(
    events: list[IncidentEvent],
    max_alerts: int,
    after: "datetime | None" = None,
) -> list[IncidentEvent]:
    """Deterministic worked-example alert set: the EARLIEST critical event
    per alerting service (real alerting systems dedupe per service — raw
    event volume is blast-radius noise, exactly what drowned the 4
    adservice signals under 116 frontend errors in the first cut),
    restricted to events at/after `after` (the fault-injection instant):
    Phase 0 deliberately keeps 300 s of pre-fault context for baseline
    statistics, but pre-fault background errors are not incident alerts —
    a production alert stream is inherently post-fault."""
    critical = sorted(
        (
            e
            for e in events
            if e.severity == "critical" and (after is None or e.timestamp >= after)
        ),
        key=lambda e: (e.timestamp, e.service, e.message),
    )
    earliest_per_service: dict[str, IncidentEvent] = {}
    for e in critical:
        earliest_per_service.setdefault(e.service, e)
    selected = sorted(
        earliest_per_service.values(), key=lambda e: (e.timestamp, e.service)
    )
    return selected[:max_alerts]


def _main() -> None:
    """CLI: run the ranker on a real incident with a known root cause and
    generate docs/ranking_design.md with the worked example."""
    import json
    from datetime import datetime, timezone

    from src.config import (
        CATEGORY_CENTROIDS_JSON,
        CHROMA_COLLECTION_NAME,
        CHROMA_PATH,
        CONFIDENCE_MARGIN_THRESHOLD as MARGIN,
        EVENTS_PARQUET,
        RANKING_DESIGN_MD,
        SERVICE_GRAPH_GPICKLE,
        TIMESTAMP_BUCKET_SECONDS,
        TIMESTAMP_WINDOW_SECONDS,
        WORKED_EXAMPLE_INCIDENT,
        WORKED_EXAMPLE_MAX_ALERTS,
    )
    from src.data_loader import load_events_parquet
    from src.embeddings import event_id, get_or_create_collection, query_by_filter
    from src.graph_builder import load_graph

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if not CATEGORY_CENTROIDS_JSON.is_file():
        raise FileNotFoundError(
            f"{CATEGORY_CENTROIDS_JSON} missing — run `python -m src.centroids` first"
        )
    with open(CATEGORY_CENTROIDS_JSON, encoding="utf-8") as f:
        centroids = json.load(f)

    from src.config import RAW_DIR
    from src.data_loader import discover_cases

    events = load_events_parquet(str(EVENTS_PARQUET))
    incident_events = [e for e in events if e.incident_id == WORKED_EXAMPLE_INCIDENT]
    ground_truth = incident_events[0].ground_truth_root_cause
    inject_epoch = next(
        c["inject_time"]
        for c in discover_cases(str(RAW_DIR))
        if c["incident_id"] == WORKED_EXAMPLE_INCIDENT
    )
    inject_dt = datetime.fromtimestamp(inject_epoch, tz=timezone.utc)
    alerts = select_alerts(
        incident_events, WORKED_EXAMPLE_MAX_ALERTS, after=inject_dt
    )
    logger.info(
        "Worked example: %s — %d events, %d selected alerts (post-injection %s), "
        "ground truth = %s",
        WORKED_EXAMPLE_INCIDENT,
        len(incident_events),
        len(alerts),
        inject_dt.isoformat(),
        ground_truth,
    )

    collection = get_or_create_collection(str(CHROMA_PATH), CHROMA_COLLECTION_NAME)
    stored = query_by_filter(
        collection, incident_id=WORKED_EXAMPLE_INCIDENT, n_results=100_000
    )
    embeddings_by_id = {r["id"]: r["embedding"] for r in stored}

    graph = load_graph(str(SERVICE_GRAPH_GPICKLE))
    ranked = rank_incident(
        alerts,
        {event_id(a): embeddings_by_id[event_id(a)] for a in alerts},
        centroids,
        graph,
    )
    confidence = compute_confidence(ranked)

    top5 = ranked[:5]
    rows = "\n".join(
        f"| {r['rank']} | {r['service']} | {r['final_score']:.4f} | "
        f"{r['embedding_score']:.4f} ({r['embedding_matched_category']}"
        f"{', unreliable' if not r['embedding_reliable'] else ''}) | "
        f"{r['timestamp_score']:.4f} (#{r['timestamp_rank_position']}) | "
        f"{r['graph_score']:.4f} (upstream of {r['graph_upstream_of_count']}) | "
        f"{'YES' if r['dominant_signal_is_unreliable_embedding'] else 'no'} |"
        for r in top5
    )
    top_service = ranked[0]["service"]
    hit = ground_truth in {r["service"] for r in ranked[:3]}

    content = f"""# Causal Ranking Design

*Worked example generated by `python -m src.ranker` on {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")} against real Phase 0/1 data.*

## Component Weights and Justification

| Signal | Weight | Why |
|---|---|---|
| Embedding similarity | **0.25** | Phase 1 measured 98%+ cluster-distribution overlap between every root-cause category pair (docs/embedding_validation.md, silhouette 0.3403). Message embeddings cluster by log template first, root cause second — the weakest of the three signals, so it gets the lowest weight. |
| Timestamp order | **0.40** | Causes precede effects; firing order does not depend on the event-labeling noise that undermines embeddings. Highest weight. |
| Graph position | **0.35** | Upstream services propagate failures downstream; topology is measured from 5.3M real trace spans (Phase 0). Slightly below timestamp because 7 of 16 edges are documented reference edges with unmeasured traffic. |

Weights live in `src/config.py` (`RANKING_WEIGHTS`) and are **starting values** — Phase 3 re-tunes them empirically against the labeled eval set.

## Timestamp Window and Bucketing Justification

- **Bucket resolution: {TIMESTAMP_BUCKET_SECONDS}s** — alerts within the same second share a bucket and a rank, so millisecond jitter (log-pipeline noise, not causality) cannot reorder candidates. Metrics are scraped at coarser intervals anyway, so sub-second order between a metric sample and a log line is not meaningful evidence.
- **Window: {TIMESTAMP_WINDOW_SECONDS}s** — an alert firing within {TIMESTAMP_WINDOW_SECONDS}s of the batch's earliest alert is flagged `within_window` (plausibly part of the same causal front). RE3-OB faults propagate through the mesh in well under a minute; 60s covers the propagation front without swallowing the whole 15-minute incident window.
- Score: earliest bucket = 1.0, latest = 0.0, linear in bucket position.

## Graph Scoring Method

`score = |descendants(service) ∩ other alerting services| / |other alerting services in graph|` — directed reachability over the Phase 0 dependency graph. A service that can reach most of the other alerting services is structurally positioned to have caused them. Services absent from the graph score `ISOLATED_GRAPH_SCORE = 0.1` with an explicit reason field (low and honest — never a crash, never a neutral 0.5).

## Abstention Gate Logic

`compute_confidence` declares **low confidence** when either:

1. **Margin rule:** rank-1 vs rank-2 final-score gap < **{MARGIN}**, or
2. **Embedding-reliability override (Phase 1 enforcement):** the top candidate's largest weighted contribution is an embedding match to one of Phase 1's overlap categories (`dominant_signal_is_unreliable_embedding`). This is checked explicitly in code — embedding similarity alone can never clear the gate, regardless of score magnitude.

## Worked Example (real incident)

Incident **`{WORKED_EXAMPLE_INCIDENT}`** — ground-truth root cause **`{ground_truth}`**; {len(incident_events):,} events, {len(alerts)} alerts ranked = the earliest **post-injection** critical event per alerting service (per-service dedupe mirrors real alerting systems; pre-injection criticals are baseline noise Phase 0 kept deliberately, and an initial cut that included them let routine pre-fault checkout/redis errors hijack the timestamp signal — documented here rather than hidden).

| Rank | Service | Final | Embedding (match) | Timestamp (pos) | Graph (upstream#) | Unreliable-dominant? |
|---|---|---|---|---|---|---|
{rows}

- Top-ranked service: **`{top_service}`** — ground truth in top-3 services: **{"yes" if hit else "no"}**
- Abstention gate: **{"LOW CONFIDENCE" if confidence["low_confidence"] else "confident"}** (margin {confidence["confidence"]:.4f}) — {confidence["reason"]}

Every row above carries its full component breakdown at runtime (`component_contributions`, `component_weights_used`) — no ranked output is ever a bare number.
"""
    RANKING_DESIGN_MD.write_text(content, encoding="utf-8")

    print("=" * 70)
    print("ranker worked example summary")
    print("=" * 70)
    print(f"  incident        : {WORKED_EXAMPLE_INCIDENT} (ground truth: {ground_truth})")
    print(f"  alerts ranked   : {len(alerts)}")
    print(f"  top service     : {top_service}")
    print(f"  truth in top-3  : {hit}")
    print(f"  low_confidence  : {confidence['low_confidence']}")
    print(f"  reason          : {confidence['reason']}")
    print(f"  doc             : {RANKING_DESIGN_MD}")


if __name__ == "__main__":
    _main()
