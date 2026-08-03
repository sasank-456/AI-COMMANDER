"""Tests for eval metrics on known synthetic cases."""

from datetime import datetime, timedelta, timezone

import networkx as nx
import pytest

from src.embeddings import event_id
from src.eval_metrics import (
    compute_abstention_metrics,
    compute_time_to_correct_diagnosis,
    compute_top3_hit_rate,
    simulate_incremental_arrival,
)
from src.naive_baseline import rank_incident_naive
from src.schema import IncidentEvent

T0 = datetime(2026, 7, 4, 12, 0, 0, tzinfo=timezone.utc)


def _event(service: str, offset_s: float, severity: str = "critical") -> IncidentEvent:
    return IncidentEvent(
        timestamp=T0 + timedelta(seconds=offset_s),
        service=service,
        signal_type="log",
        severity=severity,
        message=f"{severity} in {service} at +{offset_s}",
        incident_id="inc-1",
        ground_truth_root_cause="svcB",
    )


def _ranking(services: list[str]) -> list[dict]:
    return [
        {"service": s, "rank": i + 1, "alert_id": f"a{i}", "final_score": 1.0 - i * 0.1}
        for i, s in enumerate(services)
    ]


def test_compute_top3_hit_rate_correct_on_known_synthetic_case():
    ranked_results = [
        {"incident_id": "i1", "difficulty": "hard", "ranking": _ranking(["a", "b", "c", "d"])},
        {"incident_id": "i2", "difficulty": "hard", "ranking": _ranking(["x", "y", "z"])},
        {"incident_id": "i3", "difficulty": "clear-cut", "ranking": _ranking(["p", "q", "r"])},
    ]
    truths = ["b", "notpresent", "r"]
    result = compute_top3_hit_rate(ranked_results, truths)
    assert result["hit_rate"] == pytest.approx(2 / 3)
    assert result["n_incidents"] == 3
    assert result["misses"] == ["i2"]
    assert result["hits_by_difficulty"]["hard"] == pytest.approx(1 / 2)
    assert result["hits_by_difficulty"]["clear-cut"] == 1.0


def test_simulate_incremental_arrival_preserves_event_order():
    events = [_event("c", 10), _event("a", 0), _event("b", 5)]
    snapshots = simulate_incremental_arrival(events, arrival_interval_seconds=2.0)
    assert len(snapshots) == 3
    elapsed = [s[0] for s in snapshots]
    assert elapsed == sorted(elapsed)
    # Events accumulate in timestamp order.
    assert [e.service for e in snapshots[-1][1]] == ["a", "b", "c"]
    # Counts strictly grow.
    counts = [len(s[1]) for s in snapshots]
    assert counts == [1, 2, 3]


def test_simulate_incremental_arrival_batches_dense_events():
    events = [_event("a", 0.0), _event("b", 0.5), _event("c", 1.0), _event("d", 10.0)]
    snapshots = simulate_incremental_arrival(events, arrival_interval_seconds=2.0)
    # a, b, c share the first 2s bucket -> one snapshot; d gets its own.
    assert len(snapshots) == 2
    assert len(snapshots[0][1]) == 3
    assert len(snapshots[1][1]) == 4


def test_compute_time_to_correct_diagnosis_returns_none_if_never_reached():
    # Root cause svcB never alerts -> can never enter top-3.
    events = [_event("svcA", 0), _event("svcC", 5), _event("svcD", 10)]
    embeddings = {event_id(e): [1.0, 0.0] for e in events}
    centroids = {"some_cat": [1.0, 0.0]}
    result = compute_time_to_correct_diagnosis(
        events, "svcB", rank_incident_naive, embeddings, centroids, nx.DiGraph()
    )
    assert result["reached_top3"] is False
    assert result["time_to_diagnosis_seconds"] is None
    assert result["events_needed"] is None
    assert result["total_events_in_incident"] == 3


def test_compute_time_to_correct_diagnosis_finds_first_hit():
    # svcB's first critical arrives at +20s; before that only 3 other
    # services alert, so top-3 cannot contain svcB until then.
    events = [
        _event("svcA", 0),
        _event("svcC", 5),
        _event("svcD", 10),
        _event("svcB", 20),
    ]
    # svcB gets the strongest centroid match so it enters the top-3 the
    # moment it arrives (the other three tie below it).
    embeddings = {
        event_id(e): ([1.0, 0.0] if e.service == "svcB" else [0.5, 0.5]) for e in events
    }
    centroids = {"some_cat": [1.0, 0.0]}
    result = compute_time_to_correct_diagnosis(
        events, "svcB", rank_incident_naive, embeddings, centroids, nx.DiGraph()
    )
    assert result["reached_top3"] is True
    assert result["events_needed"] == 4
    assert result["time_to_diagnosis_seconds"] == pytest.approx(20.0)


def test_compute_abstention_metrics_correctly_classifies_false_confidence():
    results = [
        # confident + right
        {"ranking": _ranking(["truth1", "x", "y"]), "confidence": {"low_confidence": False}},
        # confident + WRONG -> false confidence
        {"ranking": _ranking(["x", "y", "z"]), "confidence": {"low_confidence": False}},
        # abstained + would have been wrong -> appropriate
        {"ranking": _ranking(["x", "y", "z"]), "confidence": {"low_confidence": True}},
        # abstained + would have been right -> overly cautious
        {"ranking": _ranking(["truth4", "y", "z"]), "confidence": {"low_confidence": True}},
    ]
    truths = ["truth1", "truth2", "truth3", "truth4"]
    difficulties = ["hard", "hard", "hard", "clear-cut"]
    m = compute_abstention_metrics(results, truths, difficulties)
    assert m["false_confidence_rate"] == pytest.approx(0.5)
    assert m["correct_confidence_rate"] == pytest.approx(0.5)
    assert m["appropriate_abstention_rate"] == pytest.approx(0.5)
    assert m["abstained_on_hard_pct"] == pytest.approx(1 / 3)
    assert m["abstained_on_clear_cut_pct"] == pytest.approx(1.0)
