"""Tests proving the naive baseline is a fair, isolated comparison."""

from datetime import datetime, timedelta, timezone

import pytest

from src.embeddings import event_id
from src.naive_baseline import rank_incident_naive
from src.schema import IncidentEvent

T0 = datetime(2026, 7, 4, 12, 0, 0, tzinfo=timezone.utc)


def _alert(service: str, offset_s: float, message: str) -> IncidentEvent:
    return IncidentEvent(
        timestamp=T0 + timedelta(seconds=offset_s),
        service=service,
        signal_type="log",
        severity="critical",
        message=message,
        incident_id="inc-1",
        ground_truth_root_cause="adservice",
    )


def test_naive_baseline_uses_same_centroids_as_causal_ranker():
    """The baseline consumes the identical (filtered) centroid dict the
    causal ranker uses — same keys, same vectors — so the comparison
    isolates the timestamp+graph signals only."""
    import networkx as nx

    from src.ranker import rank_incident

    a1 = _alert("svcA", 0, "match cat_x exactly")
    a2 = _alert("svcB", 10, "match cat_y exactly")
    alerts = [a1, a2]
    embeddings = {event_id(a1): [1.0, 0.0], event_id(a2): [0.0, 1.0]}
    centroids = {"cat_x": [1.0, 0.0], "cat_y": [0.0, 1.0]}

    naive = rank_incident_naive(alerts, embeddings, centroids)
    causal = rank_incident(alerts, embeddings, centroids, nx.DiGraph())

    naive_emb = {r["service"]: r["embedding_score"] for r in naive}
    causal_emb = {r["service"]: r["embedding_score"] for r in causal}
    # Identical embedding scores per alert — proof both consumed the same
    # centroids; only the extra signals differ between the two rankers.
    assert naive_emb == causal_emb
    naive_match = {r["service"]: r["embedding_matched_category"] for r in naive}
    causal_match = {r["service"]: r["embedding_matched_category"] for r in causal}
    assert naive_match == causal_match


def test_naive_baseline_ignores_timestamp_and_graph_inputs():
    """Reordering timestamps must not change the naive ranking; the
    timestamp/graph fields must be None."""
    a_early = _alert("svcA", 0, "weak match")
    a_late = _alert("svcB", 500, "perfect match")
    embeddings = {
        event_id(a_early): [0.3, 0.7],
        event_id(a_late): [1.0, 0.0],
    }
    centroids = {"cat": [1.0, 0.0]}

    ranked = rank_incident_naive([a_early, a_late], embeddings, centroids)
    # svcB fired 500s later but has the stronger embedding -> ranks first:
    # timestamps are ignored entirely.
    assert ranked[0]["service"] == "svcB"
    for r in ranked:
        assert r["timestamp_score"] is None
        assert r["graph_score"] is None
        assert r["component_contributions"]["timestamp"] == 0.0
        assert r["component_contributions"]["graph"] == 0.0


def test_naive_baseline_output_shape_matches_causal():
    a1 = _alert("svcA", 0, "m1")
    embeddings = {event_id(a1): [1.0, 0.0]}
    ranked = rank_incident_naive([a1], embeddings, {"cat": [1.0, 0.0]})
    required = {
        "alert_id",
        "service",
        "final_score",
        "rank",
        "embedding_score",
        "embedding_reliable",
        "timestamp_score",
        "graph_score",
        "component_weights_used",
        "dominant_signal_is_unreliable_embedding",
    }
    assert required <= set(ranked[0])


def test_naive_baseline_missing_embedding_raises():
    a1 = _alert("svcA", 0, "m1")
    with pytest.raises(KeyError, match="refusing to silently"):
        rank_incident_naive([a1], {}, {"cat": [1.0, 0.0]})
