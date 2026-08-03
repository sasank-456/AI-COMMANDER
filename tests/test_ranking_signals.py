"""Tests for the three independent ranking signals."""

from datetime import datetime, timedelta, timezone

import networkx as nx
import pytest

from src.config import ISOLATED_GRAPH_SCORE, PHASE1_OVERLAP_PAIRS
from src.ranking_signals import (
    score_embedding_similarity,
    score_graph_position,
    score_timestamp_order,
)
from src.schema import IncidentEvent

T0 = datetime(2026, 7, 4, 12, 0, 0, tzinfo=timezone.utc)


def _alert(service: str, offset_s: float = 0.0, message: str = "error") -> IncidentEvent:
    return IncidentEvent(
        timestamp=T0 + timedelta(seconds=offset_s),
        service=service,
        signal_type="log",
        severity="critical",
        message=message,
        incident_id="inc-1",
        ground_truth_root_cause="adservice",
    )


# ---------------------------------------------------------------------------
# Embedding signal
# ---------------------------------------------------------------------------
def test_score_embedding_similarity_flags_unreliable_on_known_overlap_pair():
    # REAL Phase 1 overlap pair, not synthetic: take the worst-measured one.
    cat_a, cat_b, measured_overlap = PHASE1_OVERLAP_PAIRS[0]
    assert measured_overlap >= 0.98  # sanity: these are the real numbers

    centroids = {cat_a: [1.0, 0.0], cat_b: [0.8, 0.2], "unrelated_cat": [0.0, 1.0]}
    alert = _alert("frontend")
    result = score_embedding_similarity(alert, [1.0, 0.0], centroids)
    assert result["matched_category"] == cat_a
    assert result["score"] == pytest.approx(1.0)
    assert result["reliable"] is False  # overlap-pair member -> untrustworthy

    # A category outside the overlap set is reliable.
    result2 = score_embedding_similarity(alert, [0.0, 1.0], centroids)
    assert result2["matched_category"] == "unrelated_cat"
    assert result2["reliable"] is True


def test_score_embedding_similarity_score_clamped_to_unit_interval():
    centroids = {"cat": [-1.0, 0.0]}
    result = score_embedding_similarity(_alert("svc"), [1.0, 0.0], centroids)
    assert result["score"] == 0.0  # cosine -1 clamps to 0


# ---------------------------------------------------------------------------
# Timestamp signal
# ---------------------------------------------------------------------------
def test_score_timestamp_order_ranks_earlier_alert_higher():
    first = _alert("adservice", 0)
    middle = _alert("frontend", 30)
    last = _alert("checkoutservice", 90)
    batch = [first, middle, last]

    s_first = score_timestamp_order(first, batch)
    s_middle = score_timestamp_order(middle, batch)
    s_last = score_timestamp_order(last, batch)

    assert s_first["score"] > s_middle["score"] > s_last["score"]
    assert s_first["rank_position"] == 1
    assert s_first["score"] == 1.0
    assert s_last["score"] == 0.0
    assert s_first["within_window"] and s_middle["within_window"]
    assert not s_last["within_window"]  # 90s > 60s window


def test_score_timestamp_order_buckets_near_simultaneous_alerts_fairly():
    # 200 ms apart -> same 1-second bucket -> identical scores and rank.
    a = _alert("svc-a", 0.100)
    b = _alert("svc-b", 0.300)
    later = _alert("svc-c", 10)
    batch = [a, b, later]
    s_a = score_timestamp_order(a, batch)
    s_b = score_timestamp_order(b, batch)
    assert s_a["score"] == s_b["score"]
    assert s_a["rank_position"] == s_b["rank_position"] == 1


def test_score_timestamp_order_single_alert_batch():
    alone = _alert("svc", 0)
    s = score_timestamp_order(alone, [alone])
    assert s["score"] == 1.0
    assert s["rank_position"] == 1
    assert s["within_window"] is True


# ---------------------------------------------------------------------------
# Graph signal
# ---------------------------------------------------------------------------
@pytest.fixture()
def small_graph() -> nx.DiGraph:
    g = nx.DiGraph()
    g.add_edge("frontend", "checkout", weight=10.0)
    g.add_edge("checkout", "payment", weight=5.0)
    g.add_edge("checkout", "email", weight=2.0)
    return g


def test_score_graph_position_ranks_upstream_service_higher(small_graph):
    # Dependency-upstream semantics (user-approved): a broken shared
    # dependency makes its callers alert, so the leaf that other alerting
    # services depend on must outscore its callers.
    alerts = [_alert("frontend"), _alert("checkout"), _alert("payment"), _alert("email")]
    by_service = {a.service: a for a in alerts}

    s_frontend = score_graph_position(by_service["frontend"], alerts, small_graph)
    s_checkout = score_graph_position(by_service["checkout"], alerts, small_graph)
    s_payment = score_graph_position(by_service["payment"], alerts, small_graph)

    # payment: frontend+checkout depend on it (2 of 3 others alerting);
    # checkout: only frontend depends on it; frontend: nobody depends on it.
    assert s_payment["score"] == pytest.approx(2 / 3)
    assert s_payment["upstream_of_count"] == 2
    assert s_checkout["score"] == pytest.approx(1 / 3)
    assert s_frontend["score"] == 0.0
    assert s_payment["score"] > s_checkout["score"] > s_frontend["score"]


def test_score_graph_position_handles_isolated_node_gracefully(small_graph):
    alerts = [_alert("frontend"), _alert("mystery-service")]
    s = score_graph_position(alerts[1], alerts, small_graph)
    assert s["score"] == ISOLATED_GRAPH_SCORE  # low + explicit, not 0.5, no crash
    assert "not present" in s["reason"]
    assert s["upstream_of_count"] == 0


def test_score_graph_position_no_other_alerting_services(small_graph):
    only = _alert("frontend")
    s = score_graph_position(only, [only], small_graph)
    assert s["score"] == ISOLATED_GRAPH_SCORE
    assert "no other alerting services" in s["reason"]
    assert s["out_degree"] == 1  # degree info still real
