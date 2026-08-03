"""The three independent, inspectable ranking signals.

Each function returns its score plus the evidence behind it — no signal
is ever collapsed into an unexplained number. The combiner (ranker.py)
never re-derives these; it only weights them.
"""

import logging
import math

import networkx as nx
import numpy as np

from src.config import (
    ISOLATED_GRAPH_SCORE,
    OVERLAP_CATEGORIES,
    TIMESTAMP_BUCKET_SECONDS,
    TIMESTAMP_WINDOW_SECONDS,
)
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)


def score_embedding_similarity(
    alert: IncidentEvent,
    alert_embedding: list[float],
    category_centroids: dict[str, list[float]],
) -> dict:
    """Max cosine similarity to any (filtered) category centroid.

    reliable=False whenever the matched category participates in one of
    Phase 1's measured overlap pairs — with 98%+ overlap, a match to such
    a category is not trustworthy evidence regardless of magnitude, so
    the flag is conservative (set on membership, not only on high score).
    """
    if not category_centroids:
        raise ValueError("category_centroids is empty")
    vector = np.asarray(alert_embedding, dtype=np.float64)
    v_norm = np.linalg.norm(vector)
    if v_norm == 0:
        raise ValueError(f"zero-norm embedding for alert {alert.incident_id}")

    best_category = None
    best_cos = -1.0
    for category, centroid in sorted(category_centroids.items()):
        c = np.asarray(centroid, dtype=np.float64)
        cos = float(vector @ c / (v_norm * np.linalg.norm(c)))
        if cos > best_cos:
            best_cos = cos
            best_category = category

    return {
        "score": max(0.0, min(1.0, best_cos)),  # clamp cosine into [0, 1]
        "matched_category": best_category,
        "reliable": best_category not in OVERLAP_CATEGORIES,
    }


def score_timestamp_order(
    alert: IncidentEvent,
    other_alerts: list[IncidentEvent],
    window_seconds: int = TIMESTAMP_WINDOW_SECONDS,
) -> dict:
    """Earlier alerts score higher (causes precede effects).

    Timestamps are bucketed to TIMESTAMP_BUCKET_SECONDS before ranking so
    near-simultaneous alerts (millisecond noise) share a bucket and a
    rank. score = 1 for the earliest bucket, decreasing linearly to 0
    for the latest; a single-bucket batch scores 1.0 for all alerts.
    """

    def bucket(e: IncidentEvent) -> int:
        return math.floor(e.timestamp.timestamp() / TIMESTAMP_BUCKET_SECONDS)

    all_alerts = [alert] + [a for a in other_alerts if a is not alert]
    buckets = sorted({bucket(a) for a in all_alerts})
    alert_bucket = bucket(alert)
    position = buckets.index(alert_bucket)  # 0 = earliest bucket

    score = 1.0 if len(buckets) == 1 else 1.0 - position / (len(buckets) - 1)
    earliest_ts = min(a.timestamp for a in all_alerts)
    within = (alert.timestamp - earliest_ts).total_seconds() <= window_seconds

    return {
        "score": score,
        "rank_position": position + 1,  # 1 = fired first
        "within_window": within,
    }


def score_graph_position(
    alert: IncidentEvent,
    other_alerts: list[IncidentEvent],
    service_graph: nx.DiGraph,
) -> dict:
    """Dependency-upstreamness among currently-alerting services.

    Failures propagate callee -> caller: when a shared dependency breaks,
    the services that call it (directly or transitively) alert. So the
    score is the fraction of OTHER alerting services that DEPEND on this
    alert's service — i.e. that can reach it along call-graph edges
    (nx.ancestors). "Upstream" here means "upstream dependency"
    (Datadog/SRE usage), a user-approved deviation from the caller-side
    reading — the caller-side rule would structurally guarantee frontend
    as a false positive for every callee-rooted fault (see
    docs/ranking_design.md).

    upstream_of_count = number of other alerting services this service is
    an upstream dependency of. A service absent from the graph, or with
    no other alerting services to compare against, gets
    ISOLATED_GRAPH_SCORE with an explicit reason — low and honest, never
    a crash or a neutral default.
    """
    service = alert.service
    other_services = {a.service for a in other_alerts if a.service != service}

    base = {
        "score": ISOLATED_GRAPH_SCORE,
        "upstream_of_count": 0,
        "in_degree": 0,
        "out_degree": 0,
    }
    if service not in service_graph:
        return {**base, "reason": f"service {service!r} not present in dependency graph"}

    in_degree = service_graph.in_degree(service)
    out_degree = service_graph.out_degree(service)
    base.update(in_degree=in_degree, out_degree=out_degree)

    if not other_services:
        return {**base, "reason": "no other alerting services to compare against"}

    dependents = nx.ancestors(service_graph, service)  # services that can reach me
    upstream_of = dependents & other_services
    comparable = other_services & set(service_graph.nodes)
    if not comparable:
        return {
            **base,
            "reason": "no other alerting service is present in the dependency graph",
        }

    return {
        "score": len(upstream_of) / len(comparable),
        "upstream_of_count": len(upstream_of),
        "in_degree": in_degree,
        "out_degree": out_degree,
    }
