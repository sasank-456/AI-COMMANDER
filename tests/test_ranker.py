"""Tests for the combiner and the abstention gate — including the tests
that prove Phase 1's finding was operationalized, not just documented."""

from datetime import datetime, timedelta, timezone

import networkx as nx
import pytest

from src.config import PHASE1_OVERLAP_PAIRS, PHASE2_STARTING_WEIGHTS

# Scenario tests pin the Phase 2 weights explicitly so config tuning
# (Phase 3 adopted new live weights) cannot silently change what these
# scenarios assert.
P2_WEIGHTS = dict(zip(("embedding", "timestamp", "graph"), PHASE2_STARTING_WEIGHTS))
from src.embeddings import event_id
from src.ranker import compute_confidence, rank_incident
from src.schema import IncidentEvent

T0 = datetime(2026, 7, 4, 12, 0, 0, tzinfo=timezone.utc)
OVERLAP_CAT = PHASE1_OVERLAP_PAIRS[0][0]  # real overlap category (cartservice)


def _alert(service: str, offset_s: float, message: str) -> IncidentEvent:
    return IncidentEvent(
        timestamp=T0 + timedelta(seconds=offset_s),
        service=service,
        signal_type="log",
        severity="critical",
        message=message,
        incident_id="inc-1",
        ground_truth_root_cause=OVERLAP_CAT,
    )


@pytest.fixture()
def graph() -> nx.DiGraph:
    g = nx.DiGraph()
    g.add_edge("frontend", "checkout", weight=10.0)
    g.add_edge("checkout", "payment", weight=5.0)
    return g


@pytest.fixture()
def scenario(graph):
    """Three alerts with known-distinct signal profiles."""
    a1 = _alert("frontend", 0, "upstream error A")
    a2 = _alert("checkout", 30, "mid error B")
    a3 = _alert("payment", 60, "downstream error C")
    alerts = [a1, a2, a3]
    embeddings = {
        event_id(a1): [1.0, 0.0],
        event_id(a2): [0.7, 0.7],
        event_id(a3): [0.0, 1.0],
    }
    centroids = {
        OVERLAP_CAT: [1.0, 0.0],       # real Phase 1 overlap category
        "safe_category": [0.0, 1.0],   # not in any overlap pair
    }
    return alerts, embeddings, centroids


def test_rank_incident_produces_full_score_breakdown_per_alert(scenario, graph):
    alerts, embeddings, centroids = scenario
    ranked = rank_incident(alerts, embeddings, centroids, graph, weights=P2_WEIGHTS)
    assert len(ranked) == 3
    required_keys = {
        "alert_id",
        "final_score",
        "rank",
        "embedding_score",
        "embedding_reliable",
        "timestamp_score",
        "graph_score",
        "component_weights_used",
        "component_contributions",
        "dominant_signal_is_unreliable_embedding",
    }
    for r in ranked:
        assert required_keys <= set(r)
        assert r["component_weights_used"] == P2_WEIGHTS
        # final score must equal the sum of its published contributions
        assert r["final_score"] == pytest.approx(sum(r["component_contributions"].values()))
    assert [r["rank"] for r in ranked] == [1, 2, 3]
    # frontend: earliest (ts=1.0) + strongest embedding match -> ranks
    # first in this constructed scenario (its graph score is 0 under
    # dependency-upstream semantics; timestamp + embedding carry it).
    assert ranked[0]["service"] == "frontend"


def test_rank_incident_flags_dominant_unreliable_embedding_signal(graph):
    # Construct an alert whose embedding contribution dominates: perfect
    # match to a REAL overlap category, late timestamp, isolated service.
    late_isolated = _alert("mystery-svc", 300, "looks exactly like overlap cat")
    early_upstream = _alert("frontend", 0, "unrelated")
    alerts = [early_upstream, late_isolated]
    embeddings = {
        event_id(late_isolated): [1.0, 0.0],   # cos=1.0 to OVERLAP_CAT
        event_id(early_upstream): [0.0, 1.0],  # matches safe category
    }
    centroids = {OVERLAP_CAT: [1.0, 0.0], "safe_category": [0.0, 1.0]}
    ranked = rank_incident(alerts, embeddings, centroids, graph, weights=P2_WEIGHTS)

    flagged = next(r for r in ranked if r["service"] == "mystery-svc")
    # Under Phase 2 weights: embedding contribution 0.25*1.0 = 0.25 >
    # timestamp 0.4*0 = 0 and graph 0.35*0.1 = 0.035 -> dominant AND unreliable.
    assert flagged["embedding_reliable"] is False
    assert flagged["dominant_signal_is_unreliable_embedding"] is True

    safe = next(r for r in ranked if r["service"] == "frontend")
    assert safe["dominant_signal_is_unreliable_embedding"] is False


def test_compute_confidence_abstains_on_close_top_two(scenario, graph):
    alerts, embeddings, centroids = scenario
    ranked = rank_incident(alerts, embeddings, centroids, graph)
    # Force a near-tie by copying rank-1's score into rank-2.
    ranked[1]["final_score"] = ranked[0]["final_score"] - 0.01
    verdict = compute_confidence(ranked)
    assert verdict["low_confidence"] is True
    assert "within" in verdict["reason"]


def test_compute_confidence_abstains_when_top_candidate_relies_on_unreliable_embedding(
    graph,
):
    # THE Phase 1 enforcement test: top candidate ranked there by an
    # unreliable embedding match must not clear the gate, even with a
    # huge margin. Weights emphasize embedding to construct the
    # embedding-dominant top candidate; the gate must abstain regardless
    # of the weights in play (the flag logic under default weights is
    # covered by test_rank_incident_flags_dominant_unreliable_embedding_signal).
    lone = _alert("mystery-svc", 0, "embedding sockpuppet")
    other = _alert("another-mystery", 300, "weak everything")
    alerts = [lone, other]
    embeddings = {
        event_id(lone): [1.0, 0.0],    # perfect match to real overlap category
        event_id(other): [0.0, 1.0],   # orthogonal -> embedding score 0
    }
    centroids = {OVERLAP_CAT: [1.0, 0.0]}
    weights = {"embedding": 0.6, "timestamp": 0.25, "graph": 0.15}
    ranked = rank_incident(alerts, embeddings, centroids, graph, weights=weights)

    top = ranked[0]
    assert top["service"] == "mystery-svc"
    assert top["dominant_signal_is_unreliable_embedding"] is True

    verdict = compute_confidence(ranked)
    assert verdict["low_confidence"] is True
    assert "overlap-prone" in verdict["reason"]
    # Margin alone would NOT have triggered abstention — prove the
    # override is doing the work, not the margin rule.
    assert verdict["confidence"] >= 0.05


def test_compute_confidence_high_confidence_path(scenario, graph):
    alerts, embeddings, centroids = scenario
    ranked = rank_incident(alerts, embeddings, centroids, graph)
    if ranked[0]["final_score"] - ranked[1]["final_score"] >= 0.05:
        verdict = compute_confidence(ranked)
        assert verdict["low_confidence"] is False


def test_rank_incident_deterministic_given_same_inputs(scenario, graph):
    alerts, embeddings, centroids = scenario
    r1 = rank_incident(alerts, embeddings, centroids, graph)
    r2 = rank_incident(list(alerts), dict(embeddings), dict(centroids), graph)
    assert r1 == r2


def test_rank_incident_missing_embedding_raises(scenario, graph):
    alerts, embeddings, centroids = scenario
    del embeddings[event_id(alerts[0])]
    with pytest.raises(KeyError, match="refusing to silently"):
        rank_incident(alerts, embeddings, centroids, graph)
