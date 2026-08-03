"""Eval metrics: top-3 hit rate, time-to-correct-diagnosis via simulated
incremental arrival, and abstention gate validation."""

import logging
import math
from collections import defaultdict

from src.config import ARRIVAL_INTERVAL_SECONDS, EVAL_MAX_ALERTS_PER_INCIDENT
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)


def top3_services(ranked: list[dict]) -> list[str]:
    """First three distinct services in rank order."""
    services: list[str] = []
    for r in ranked:
        if r["service"] not in services:
            services.append(r["service"])
        if len(services) == 3:
            break
    return services


def compute_top3_hit_rate(
    ranked_results: list[dict],
    true_root_causes: list[str],
) -> dict:
    """ranked_results: one dict per incident:
    {"incident_id": str, "difficulty": str, "ranking": list[dict]}."""
    if len(ranked_results) != len(true_root_causes):
        raise ValueError("ranked_results and true_root_causes length mismatch")

    hits = 0
    misses: list[str] = []
    by_difficulty_hits: dict[str, int] = defaultdict(int)
    by_difficulty_total: dict[str, int] = defaultdict(int)

    for result, truth in zip(ranked_results, true_root_causes):
        difficulty = result["difficulty"]
        by_difficulty_total[difficulty] += 1
        if truth in top3_services(result["ranking"]):
            hits += 1
            by_difficulty_hits[difficulty] += 1
        else:
            misses.append(result["incident_id"])

    return {
        "hit_rate": hits / len(ranked_results) if ranked_results else 0.0,
        "n_incidents": len(ranked_results),
        "hits_by_difficulty": {
            d: by_difficulty_hits[d] / by_difficulty_total[d]
            for d in sorted(by_difficulty_total)
        },
        "misses": misses,
    }


def simulate_incremental_arrival(
    incident_events: list[IncidentEvent],
    arrival_interval_seconds: float = ARRIVAL_INTERVAL_SECONDS,
) -> list[tuple[float, list[IncidentEvent]]]:
    """Snapshots of (elapsed_simulated_seconds, events_seen_so_far),
    ordered by real timestamps; events denser than the interval are
    batched into one snapshot. Elapsed is measured from the first event."""
    ordered = sorted(incident_events, key=lambda e: (e.timestamp, e.service, e.message))
    if not ordered:
        return []
    t0 = ordered[0].timestamp
    snapshots: list[tuple[float, list[IncidentEvent]]] = []
    seen: list[IncidentEvent] = []
    current_bucket = None
    for event in ordered:
        elapsed = (event.timestamp - t0).total_seconds()
        bucket = math.floor(elapsed / arrival_interval_seconds)
        seen.append(event)
        if bucket != current_bucket:
            snapshots.append((elapsed, list(seen)))
            current_bucket = bucket
        else:
            # extend the open snapshot (denser than the interval)
            snapshots[-1] = (elapsed, list(seen))
    return snapshots


def compute_time_to_correct_diagnosis(
    incident_events: list[IncidentEvent],
    true_root_cause: str,
    ranker_fn,
    alert_embeddings: dict,
    category_centroids: dict,
    service_graph,
    inject_time=None,
) -> dict:
    """Feed events incrementally; record the first snapshot where the true
    root cause enters the top-3 services.

    ranker_fn is either Phase 2's rank_incident (receives service_graph)
    or the naive baseline (which ignores it) — dispatched by name to keep
    the two call signatures uniform here. Re-ranking only happens when
    the derived alert set changes (rankings are pure functions of the
    alert set, so unchanged input implies unchanged output — measured
    times are identical to re-ranking every snapshot).
    """
    from src.embeddings import event_id
    from src.ranker import select_alerts

    snapshots = simulate_incremental_arrival(incident_events)
    total = len(incident_events)
    previous_ids: tuple = ()
    top3: list[str] = []

    for elapsed, seen in snapshots:
        alerts = select_alerts(seen, EVAL_MAX_ALERTS_PER_INCIDENT, after=inject_time)
        if not alerts:
            continue
        ids = tuple(event_id(a) for a in alerts)
        if ids != previous_ids:
            if ranker_fn.__name__ == "rank_incident_naive":
                ranking = ranker_fn(alerts, alert_embeddings, category_centroids)
            else:
                ranking = ranker_fn(
                    alerts, alert_embeddings, category_centroids, service_graph
                )
            top3 = top3_services(ranking)
            previous_ids = ids
        if true_root_cause in top3:
            return {
                "time_to_diagnosis_seconds": elapsed,
                "events_needed": len(seen),
                "total_events_in_incident": total,
                "reached_top3": True,
            }

    return {
        "time_to_diagnosis_seconds": None,
        "events_needed": None,
        "total_events_in_incident": total,
        "reached_top3": False,
    }


def compute_abstention_metrics(
    ranked_results_with_confidence: list[dict],
    true_root_causes: list[str],
    difficulty_labels: list[str],
) -> dict:
    """Validate the abstention gate against ground truth.

    Each entry in ranked_results_with_confidence:
    {"ranking": list[dict], "confidence": compute_confidence() output}.
    """
    n = len(ranked_results_with_confidence)
    if n != len(true_root_causes) or n != len(difficulty_labels):
        raise ValueError("input length mismatch")

    abstained_hard = abstained_clear = 0
    hard_total = clear_total = 0
    false_conf = correct_conf = confident_total = 0
    appropriate_abstain = abstained_total = 0

    for result, truth, difficulty in zip(
        ranked_results_with_confidence, true_root_causes, difficulty_labels
    ):
        abstained = result["confidence"]["low_confidence"]
        would_be_right = truth in top3_services(result["ranking"])

        if difficulty == "hard":
            hard_total += 1
            if abstained:
                abstained_hard += 1
        elif difficulty == "clear-cut":
            clear_total += 1
            if abstained:
                abstained_clear += 1

        if abstained:
            abstained_total += 1
            if not would_be_right:
                appropriate_abstain += 1
        else:
            confident_total += 1
            if would_be_right:
                correct_conf += 1
            else:
                false_conf += 1

    def _rate(num: int, den: int) -> float:
        return num / den if den else 0.0

    return {
        "abstained_on_hard_pct": _rate(abstained_hard, hard_total),
        "abstained_on_clear_cut_pct": _rate(abstained_clear, clear_total),
        "false_confidence_rate": _rate(false_conf, confident_total),
        "correct_confidence_rate": _rate(correct_conf, confident_total),
        "appropriate_abstention_rate": _rate(appropriate_abstain, abstained_total),
        "n_abstained": abstained_total,
        "n_confident": confident_total,
    }
