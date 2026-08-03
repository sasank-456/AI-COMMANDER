"""Naive baseline: embedding-only ranking.

Uses the SAME filtered category centroids as the causal ranker, so the
eval comparison isolates exactly one variable — the presence of the
timestamp and graph signals — not a difference in centroid construction.
"""

import logging

from src.ranking_signals import score_embedding_similarity
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)


def rank_incident_naive(
    alerts: list[IncidentEvent],
    alert_embeddings: dict[str, list[float]],
    category_centroids: dict[str, list[float]],
) -> list[dict]:
    """Rank alerts by embedding similarity alone.

    Output shape mirrors Phase 2's rank_incident() — timestamp_score and
    graph_score are present but None so downstream metric code handles
    both rankers uniformly. Timestamps and graph structure are never
    consulted.
    """
    from src.embeddings import event_id

    results = []
    for alert in alerts:
        aid = event_id(alert)
        if aid not in alert_embeddings:
            raise KeyError(
                f"no embedding provided for alert {aid} — refusing to silently "
                "score it as zero"
            )
        emb = score_embedding_similarity(alert, alert_embeddings[aid], category_centroids)
        results.append(
            {
                "alert_id": aid,
                "service": alert.service,
                "final_score": emb["score"],
                "embedding_score": emb["score"],
                "embedding_matched_category": emb["matched_category"],
                "embedding_reliable": emb["reliable"],
                "timestamp_score": None,
                "timestamp_rank_position": None,
                "graph_score": None,
                "graph_upstream_of_count": None,
                "component_weights_used": {"embedding": 1.0, "timestamp": 0.0, "graph": 0.0},
                "component_contributions": {
                    "embedding": emb["score"],
                    "timestamp": 0.0,
                    "graph": 0.0,
                },
                "dominant_signal_is_unreliable_embedding": not emb["reliable"],
            }
        )

    results.sort(key=lambda r: (-r["final_score"], r["alert_id"]))
    for i, r in enumerate(results):
        r["rank"] = i + 1
    return results
