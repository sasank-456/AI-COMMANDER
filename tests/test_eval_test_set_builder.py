"""Tests for the frozen test set builder and its tamper lock."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from src.eval_test_set_builder import (
    _difficulty,
    freeze_test_set,
    load_frozen_test_set,
    select_test_incidents,
)
from src.schema import IncidentEvent

T0 = datetime(2026, 7, 4, 12, 0, 0, tzinfo=timezone.utc)


def _event(incident: str, service: str, severity: str, minute: int = 0) -> IncidentEvent:
    return IncidentEvent(
        timestamp=T0 + timedelta(minutes=minute),
        service=service,
        signal_type="log",
        severity=severity,
        message=f"{severity} event in {service}",
        incident_id=incident,
        ground_truth_root_cause=service.split("-")[0],
    )


def _synthetic_events() -> list[IncidentEvent]:
    events = []
    # inc-clear: 2 alerting services with clearly distinct anomaly volume
    # (3 vs 1 — a 1:1 tie would rightly trip the similarity->hard rule).
    events += [_event("inc-clear", "svcA", "critical")] * 3
    events += [_event("inc-clear", "svcB", "critical")]
    events += [_event("inc-clear", "svcC", "info")]
    # inc-moderate: 4 alerting services, distinct counts.
    for i, s in enumerate(("svcA", "svcB", "svcC", "svcD")):
        events += [_event("inc-moderate", s, "warning")] * (i + 1)
    # inc-hard: 8 alerting services.
    events += [_event("inc-hard", f"svc{i}", "critical") for i in range(8)]
    return events


def test_select_test_incidents_deterministic_given_same_seed():
    events = _synthetic_events()
    s1 = select_test_incidents(events, n_incidents=3, seed=42)
    s2 = select_test_incidents(events, n_incidents=3, seed=42)
    assert s1 == s2


def test_difficulty_stratification_uses_only_pre_ranker_signals():
    events = _synthetic_events()
    selected = select_test_incidents(events, n_incidents=3, seed=42)
    by_id = {c["incident_id"]: c for c in selected}
    assert by_id["inc-clear"]["difficulty"] == "clear-cut"
    assert by_id["inc-clear"]["n_alerting_services"] == 2
    assert by_id["inc-moderate"]["difficulty"] == "moderate"
    assert by_id["inc-hard"]["difficulty"] == "hard"
    # Returned fields are exactly the documented pre-ranker ones — no
    # scores, no embeddings, no ranker output.
    assert set(by_id["inc-hard"].keys()) == {
        "incident_id",
        "difficulty",
        "true_root_cause",
        "n_alerting_services",
        "n_events",
    }


def test_difficulty_similar_counts_escalate_to_hard():
    # 2 services (would be clear-cut) but near-identical anomaly volume.
    assert _difficulty(2, [100, 95]) == "hard"
    assert _difficulty(2, [100, 50]) == "clear-cut"
    assert _difficulty(4, [100, 50, 10, 5]) == "moderate"


def test_post_injection_filter_affects_alerting_service_count():
    events = [
        _event("inc-1", "svcA", "critical", minute=0),   # pre-injection
        _event("inc-1", "svcB", "critical", minute=10),  # post-injection
    ]
    inject = {"inc-1": T0 + timedelta(minutes=5)}
    selected = select_test_incidents(events, n_incidents=1, seed=42, inject_times=inject)
    assert selected[0]["n_alerting_services"] == 1  # only svcB counts


def test_freeze_test_set_hash_changes_if_content_changes(tmp_path):
    incidents = select_test_incidents(_synthetic_events(), n_incidents=3, seed=42)
    p1 = tmp_path / "set1.json"
    p2 = tmp_path / "set2.json"
    h1 = freeze_test_set(incidents, str(p1))
    h1_again = freeze_test_set(incidents, str(p2))
    assert h1 == h1_again  # deterministic serialization

    tampered = [dict(c) for c in incidents]
    tampered[0]["true_root_cause"] = "swapped-for-an-easier-one"
    h2 = freeze_test_set(tampered, str(tmp_path / "set3.json"))
    assert h2 != h1


def test_load_frozen_test_set_raises_on_hash_mismatch(tmp_path):
    incidents = select_test_incidents(_synthetic_events(), n_incidents=3, seed=42)
    path = tmp_path / "frozen.json"
    digest = freeze_test_set(incidents, str(path))

    loaded = load_frozen_test_set(str(path), digest)
    assert loaded == json.loads(path.read_text())

    # Tamper post-freeze -> must refuse.
    data = json.loads(path.read_text())
    data[0]["true_root_cause"] = "tampered-after-freeze"
    path.write_text(json.dumps(data, indent=2, sort_keys=True))
    with pytest.raises(ValueError, match="hash mismatch"):
        load_frozen_test_set(str(path), digest)
