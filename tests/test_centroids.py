"""Tests for filtered centroid construction."""

from datetime import datetime, timezone

import numpy as np
import pytest

from src.centroids import (
    build_category_centroids,
    compare_centroid_separation,
    filter_high_signal_events,
)
from src.config import TEMPLATE_MIN_INCIDENTS
from src.embeddings import event_id
from src.schema import IncidentEvent


def _event(
    minute: int,
    severity: str,
    message: str,
    incident: str = "inc-1",
    root_cause: str = "adservice",
    service: str = "adservice",
) -> IncidentEvent:
    return IncidentEvent(
        timestamp=datetime(2026, 7, 4, 12, minute, 0, tzinfo=timezone.utc),
        service=service,
        signal_type="log",
        severity=severity,
        message=message,
        incident_id=incident,
        ground_truth_root_cause=root_cause,
    )


def test_filter_excludes_info_severity_events():
    events = [
        _event(0, "info", "request started"),
        _event(1, "warning", "retrying rpc to adservice"),
        _event(2, "critical", "OutOfMemoryError: Java heap space"),
    ]
    kept = filter_high_signal_events(events)
    assert all(e.severity != "info" for e in kept)
    assert len(kept) == 2


def test_filter_excludes_cross_incident_templated_messages():
    # Same critical message across TEMPLATE_MIN_INCIDENTS distinct
    # incidents -> templated background noise, excluded despite severity.
    events = [
        _event(0, "critical", "health check failed", incident=f"inc-{i}")
        for i in range(TEMPLATE_MIN_INCIDENTS)
    ]
    events.append(_event(1, "critical", "OOM in adservice pod", incident="inc-0"))
    kept = filter_high_signal_events(events)
    assert [e.message for e in kept] == ["OOM in adservice pod"]


def test_filter_reduces_event_count_meaningfully():
    # Mixed batch mirroring the real distribution (mostly info):
    events = (
        [_event(i % 60, "info", f"routine sample {i}") for i in range(90)]
        + [_event(i % 60, "warning", f"slow response {i}") for i in range(5)]
        + [_event(i % 60, "critical", f"error {i}") for i in range(5)]
    )
    kept = filter_high_signal_events(events)
    retained_pct = 100 * len(kept) / len(events)
    assert retained_pct < 100.0
    assert retained_pct == 10.0  # 10 of 100 in this constructed batch


def test_build_category_centroids_uses_only_filtered_events():
    ad = _event(0, "critical", "adservice OOM", root_cause="adservice")
    email = _event(1, "critical", "email smtp refused", root_cause="emailservice")
    embeddings = {
        event_id(ad): [1.0, 0.0],
        event_id(email): [0.0, 1.0],
    }
    centroids = build_category_centroids([ad, email], embeddings)
    assert set(centroids) == {"adservice", "emailservice"}
    assert centroids["adservice"] == [1.0, 0.0]
    assert centroids["emailservice"] == [0.0, 1.0]

    # An event NOT in the filtered list contributes nothing, even if its
    # embedding exists.
    extra = _event(2, "info", "background noise", root_cause="adservice")
    embeddings[event_id(extra)] = [0.0, 100.0]
    centroids2 = build_category_centroids([ad, email], embeddings)
    assert centroids2["adservice"] == [1.0, 0.0]  # unchanged


def test_compare_centroid_separation_returns_real_numbers():
    naive = {"a": [1.0, 0.0], "b": [0.9, 0.1]}  # nearly parallel
    filtered = {"a": [1.0, 0.0], "b": [0.0, 1.0]}  # orthogonal
    result = compare_centroid_separation(naive, filtered)
    assert set(result) == {
        "naive_avg_centroid_distance",
        "filtered_avg_centroid_distance",
        "improvement",
    }
    assert result["filtered_avg_centroid_distance"] == pytest.approx(1.0)
    assert result["improvement"] > 0.9  # orthogonal >> nearly-parallel

    # Symmetric honesty: worse filtered centroids -> negative improvement.
    worse = compare_centroid_separation(filtered, naive)
    assert worse["improvement"] < 0


def test_compare_centroid_separation_requires_two_categories():
    with pytest.raises(ValueError, match="at least two"):
        compare_centroid_separation({"a": [1.0, 0.0]}, {"a": [1.0, 0.0]})


def test_centroid_mean_is_correct():
    e1 = _event(0, "critical", "msg one", root_cause="adservice")
    e2 = _event(1, "critical", "msg two", root_cause="adservice")
    embeddings = {event_id(e1): [1.0, 0.0], event_id(e2): [0.0, 1.0]}
    centroids = build_category_centroids([e1, e2], embeddings)
    assert np.allclose(centroids["adservice"], [0.5, 0.5])
