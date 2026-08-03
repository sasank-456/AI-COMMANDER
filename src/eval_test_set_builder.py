"""Frozen eval test set construction — the anti-cherry-picking lock.

The test set is selected with a pre-ranker difficulty heuristic, frozen
to JSON, and SHA-256 hashed BEFORE any ranker performance is viewed.
load_frozen_test_set() verifies the hash on every eval run: if the file
ever stops matching the hash recorded in docs/eval_test_set.md, the set
was tampered with after the fact and the eval must refuse to run.
"""

import hashlib
import json
import logging
import random
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from src.config import (
    DEFAULT_SEED,
    DIFFICULTY_CLEAR_CUT_MAX_SERVICES,
    DIFFICULTY_MODERATE_MAX_SERVICES,
    DIFFICULTY_SIMILAR_COUNT_RATIO,
    N_TEST_INCIDENTS,
    SEVERITY_ORDER,
)
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)


def _difficulty(
    n_alerting_services: int,
    anomalous_counts: list[int],
) -> str:
    """Pre-ranker difficulty bucket. anomalous_counts = per-service
    anomalous event counts, descending."""
    if (
        len(anomalous_counts) >= 2
        and anomalous_counts[0] > 0
        and anomalous_counts[1] / anomalous_counts[0] >= DIFFICULTY_SIMILAR_COUNT_RATIO
    ):
        # Two services with near-identical anomaly volume: ambiguous.
        return "hard"
    if n_alerting_services <= DIFFICULTY_CLEAR_CUT_MAX_SERVICES:
        return "clear-cut"
    if n_alerting_services <= DIFFICULTY_MODERATE_MAX_SERVICES:
        return "moderate"
    return "hard"


def select_test_incidents(
    events: list[IncidentEvent],
    n_incidents: int = N_TEST_INCIDENTS,
    seed: int = DEFAULT_SEED,
    inject_times: dict[str, datetime] | None = None,
) -> list[dict]:
    """Deterministic, stratified test-incident selection.

    Difficulty uses only pre-ranker signals: the number of services with
    anomalous (severity >= warning) events after fault injection, plus a
    raw event-count-similarity check (never embeddings, never ranker
    output). inject_times maps incident_id -> injection datetime; when an
    incident is missing from it, the full window is used (logged).
    Selection targets an even spread across buckets but never forces a
    balance the data cannot support — actual counts are documented.
    """
    min_rank = SEVERITY_ORDER["warning"]
    by_incident: dict[str, list[IncidentEvent]] = defaultdict(list)
    for e in events:
        by_incident[e.incident_id].append(e)

    candidates: list[dict] = []
    for incident_id in sorted(by_incident):
        inc_events = by_incident[incident_id]
        truth = inc_events[0].ground_truth_root_cause
        if not truth:
            logger.warning("Incident %s has no ground truth — excluded.", incident_id)
            continue
        after = (inject_times or {}).get(incident_id)
        if inject_times is not None and after is None:
            logger.warning(
                "Incident %s missing inject time — using full window.", incident_id
            )
        anomalous = [
            e
            for e in inc_events
            if SEVERITY_ORDER[e.severity] >= min_rank
            and (after is None or e.timestamp >= after)
        ]
        counts: dict[str, int] = defaultdict(int)
        for e in anomalous:
            counts[e.service] += 1
        ordered_counts = sorted(counts.values(), reverse=True)
        n_services = len(counts)
        candidates.append(
            {
                "incident_id": incident_id,
                "difficulty": _difficulty(n_services, ordered_counts),
                "true_root_cause": truth,
                "n_alerting_services": n_services,
                "n_events": len(inc_events),
            }
        )

    # Stratified draw: round-robin across difficulty buckets, each bucket
    # seeded-shuffled, until n_incidents reached or candidates exhausted.
    rng = random.Random(seed)
    buckets: dict[str, list[dict]] = defaultdict(list)
    for c in candidates:
        buckets[c["difficulty"]].append(c)
    for bucket in buckets.values():
        rng.shuffle(bucket)

    selected: list[dict] = []
    order = ["clear-cut", "moderate", "hard"]
    while len(selected) < n_incidents and any(buckets[d] for d in order):
        for d in order:
            if buckets[d] and len(selected) < n_incidents:
                selected.append(buckets[d].pop())

    selected.sort(key=lambda c: c["incident_id"])
    achieved = defaultdict(int)
    for c in selected:
        achieved[c["difficulty"]] += 1
    logger.info(
        "Selected %d test incidents (requested %d): %s",
        len(selected),
        n_incidents,
        dict(achieved),
    )
    return selected


def _serialize(test_incidents: list[dict]) -> str:
    return json.dumps(test_incidents, indent=2, sort_keys=True)


def freeze_test_set(test_incidents: list[dict], output_path: str) -> str:
    """Write the test set and return the SHA-256 of the exact bytes
    written. This hash is the lock: record it in docs/eval_test_set.md;
    any later modification to the file changes the hash."""
    serialized = _serialize(test_incidents)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(serialized, encoding="utf-8")
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    logger.info("Froze test set: %d incidents -> %s (sha256 %s)", len(test_incidents), path, digest)
    return digest


def load_frozen_test_set(path: str, expected_hash: str) -> list[dict]:
    """Load and hash-verify the frozen test set. Raises if tampered."""
    content = Path(path).read_text(encoding="utf-8")
    actual = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if actual != expected_hash:
        raise ValueError(
            f"test set hash mismatch: file {path} hashes to {actual}, expected "
            f"{expected_hash} — the frozen test set was modified after freezing. "
            "Refusing to run the eval."
        )
    return json.loads(content)


def _main() -> None:
    """CLI: build + freeze the test set and write docs/eval_test_set.md.
    Run ONCE, before any eval code executes."""
    from src.config import EVAL_TEST_SET_JSON, EVAL_TEST_SET_MD, EVENTS_PARQUET, RAW_DIR
    from src.data_loader import discover_cases, load_events_parquet

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    if EVAL_TEST_SET_JSON.is_file():
        raise SystemExit(
            f"{EVAL_TEST_SET_JSON} already exists — the test set is frozen. "
            "Refusing to overwrite it (anti-cherry-picking lock). Delete it "
            "manually ONLY if you intend to invalidate all previous eval results."
        )

    events = load_events_parquet(str(EVENTS_PARQUET))
    inject_times = {
        c["incident_id"]: datetime.fromtimestamp(c["inject_time"], tz=timezone.utc)
        for c in discover_cases(str(RAW_DIR))
    }
    selected = select_test_incidents(events, inject_times=inject_times)
    digest = freeze_test_set(selected, str(EVAL_TEST_SET_JSON))

    achieved = defaultdict(int)
    for c in selected:
        achieved[c["difficulty"]] += 1
    rows = "\n".join(
        f"| {c['incident_id']} | {c['difficulty']} | {c['true_root_cause']} | "
        f"{c['n_alerting_services']} | {c['n_events']} |"
        for c in selected
    )
    content = f"""# Frozen Eval Test Set

*Generated ONCE by `python -m src.eval_test_set_builder` on {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}, BEFORE any ranker performance was viewed. Locked thereafter.*

- **SHA-256: `{digest}`**
- Size: **{len(selected)}** incidents (requested {N_TEST_INCIDENTS}; the dataset contains {len(selected)} labeled incidents — all of them are used)
- Difficulty distribution: {dict(sorted(achieved.items()))}
- Difficulty heuristic (pre-ranker, no embeddings, no ranker output):
  services with ≥ warning events **after fault injection** — ≤{DIFFICULTY_CLEAR_CUT_MAX_SERVICES} clear-cut,
  {DIFFICULTY_CLEAR_CUT_MAX_SERVICES + 1}–{DIFFICULTY_MODERATE_MAX_SERVICES} moderate, ≥{DIFFICULTY_MODERATE_MAX_SERVICES + 1} hard; plus any incident whose
  2nd-most-anomalous service has ≥ {DIFFICULTY_SIMILAR_COUNT_RATIO:.0%} of the top service's raw anomalous
  event count is escalated to hard (ambiguous anomaly pattern).

Any eval run verifies this file against the hash above via
`load_frozen_test_set()` and refuses to run on mismatch.

| incident_id | difficulty | true_root_cause | alerting services | events |
|---|---|---|---|---|
{rows}
"""
    EVAL_TEST_SET_MD.write_text(content, encoding="utf-8")

    print("=" * 70)
    print("frozen eval test set")
    print("=" * 70)
    print(f"  incidents : {len(selected)}")
    print(f"  by bucket : {dict(sorted(achieved.items()))}")
    print(f"  SHA-256   : {digest}")
    print(f"  json      : {EVAL_TEST_SET_JSON}")
    print(f"  doc       : {EVAL_TEST_SET_MD}")


if __name__ == "__main__":
    _main()
