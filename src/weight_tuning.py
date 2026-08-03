"""Empirical weight search over the frozen test set.

Grid over the 3-simplex (embedding, timestamp, graph), always including
the Phase 2 starting weights so before/after is apples-to-apples on the
identical frozen set. The adoption rule (MEANINGFUL_HIT_RATE_GAIN) lives
in config.py — with 30 incidents, one flipped incident is 3.33pp, so the
threshold demands at least a two-incident improvement.
"""

import logging

from src.config import PHASE2_STARTING_WEIGHTS, WEIGHT_GRID_STEP
from src.eval_metrics import compute_top3_hit_rate
from src.ranker import rank_incident

logger = logging.getLogger(__name__)

# The pre-tuning baseline is the frozen Phase 2 constant, NOT the live
# RANKING_WEIGHTS — after adoption the live weights change, and the
# before/after comparison must keep meaning "Phase 2 vs tuned".
STARTING_WEIGHTS = PHASE2_STARTING_WEIGHTS


def build_weight_grid(step: float = WEIGHT_GRID_STEP) -> list[tuple[float, float, float]]:
    """All (e, t, g) on the simplex e+t+g=1 at the given step, plus the
    Phase 2 starting weights."""
    n = round(1 / step)
    grid: list[tuple[float, float, float]] = []
    for i in range(n + 1):
        for j in range(n + 1 - i):
            k = n - i - j
            grid.append((round(i * step, 4), round(j * step, 4), round(k * step, 4)))
    if STARTING_WEIGHTS not in grid:
        grid.append(STARTING_WEIGHTS)
    return grid


def grid_search_weights(
    test_incidents: list[dict],
    weight_candidates: list[tuple[float, float, float]],
    events_by_incident: dict,
    alert_embeddings: dict,
    category_centroids: dict,
    service_graph,
    alerts_by_incident: dict | None = None,
) -> dict:
    """Hit rate per weight combo across the full frozen test set,
    everything else held constant.

    alerts_by_incident (incident_id -> list[IncidentEvent]) may be
    supplied precomputed; otherwise it is derived from events_by_incident
    via the same select_alerts rule the main eval uses.
    """
    if STARTING_WEIGHTS not in [tuple(w) for w in weight_candidates]:
        raise ValueError(
            f"weight_candidates must include the starting weights {STARTING_WEIGHTS}"
        )

    if alerts_by_incident is None:
        from src.config import EVAL_MAX_ALERTS_PER_INCIDENT
        from src.ranker import select_alerts

        alerts_by_incident = {
            c["incident_id"]: select_alerts(
                events_by_incident[c["incident_id"]], EVAL_MAX_ALERTS_PER_INCIDENT
            )
            for c in test_incidents
        }

    results = []
    starting_hit_rate = None
    for weights_tuple in weight_candidates:
        weights = {
            "embedding": weights_tuple[0],
            "timestamp": weights_tuple[1],
            "graph": weights_tuple[2],
        }
        ranked_results = []
        truths = []
        for case in test_incidents:
            iid = case["incident_id"]
            ranking = rank_incident(
                alerts_by_incident[iid],
                alert_embeddings,
                category_centroids,
                service_graph,
                weights=weights,
            )
            ranked_results.append(
                {"incident_id": iid, "difficulty": case["difficulty"], "ranking": ranking}
            )
            truths.append(case["true_root_cause"])
        hit_rate = compute_top3_hit_rate(ranked_results, truths)["hit_rate"]
        results.append({"weights": weights_tuple, "hit_rate": hit_rate})
        if tuple(weights_tuple) == STARTING_WEIGHTS:
            starting_hit_rate = hit_rate

    best = max(results, key=lambda r: (r["hit_rate"], r["weights"] == STARTING_WEIGHTS))
    return {
        "results": results,
        "best_weights": best["weights"],
        "best_hit_rate": best["hit_rate"],
        "starting_weights": STARTING_WEIGHTS,
        "starting_hit_rate": starting_hit_rate,
    }
