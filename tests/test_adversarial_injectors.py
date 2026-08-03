"""Phase 5 injector tests.

These avoid touching the 175k-row events.parquet and the real MiniLM model:
the graph, the incident events, and the category message corpus are all small
fixtures, so the tests assert the injectors' contracts rather than re-measuring
the dataset.
"""

import json
from datetime import datetime, timedelta, timezone

import networkx as nx
import pytest

from src import adversarial_injectors as inj
from src.adversarial_injectors import (
    build_adversarial_test_sets,
    event_to_record,
    graph_connected_candidates,
    graph_distant_candidates,
    inject_flapping_alerts,
    inject_spurious_correlation,
    is_injected_event,
)
from src.schema import IncidentEvent

T0 = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)


def _event(service, offset_s=0, severity="critical", root="adservice", incident="inc-1"):
    return IncidentEvent(
        timestamp=T0 + timedelta(seconds=offset_s),
        service=service,
        signal_type="log",
        severity=severity,
        message=f"real alert from {service} at +{offset_s}s",
        incident_id=incident,
        ground_truth_root_cause=root,
    )


@pytest.fixture()
def graph():
    """adservice(root) - frontend - checkout - currency, plus a DISCONNECTED
    pair (orphanA -> orphanB) and a fully isolated node."""
    g = nx.DiGraph()
    g.add_edge("frontend", "adservice", weight=10.0, provenance="trace")
    g.add_edge("frontend", "checkoutservice", weight=8.0, provenance="trace")
    g.add_edge("checkoutservice", "currencyservice", weight=5.0, provenance="trace")
    g.add_edge("orphanA", "orphanB", weight=1.0, provenance="trace")  # other component
    g.add_node("isolatedservice")  # degree 0
    return g


@pytest.fixture()
def incident_events():
    return [_event("adservice", 0), _event("frontend", 5), _event("checkoutservice", 9)]


@pytest.fixture()
def full_graph():
    """Covers every root cause present in Phase 3's frozen set (emailservice,
    adservice, cartservice, currencyservice) so each incident can be augmented."""
    g = nx.DiGraph()
    for caller, callee in (
        ("frontend", "adservice"),
        ("frontend", "cartservice"),
        ("frontend", "checkoutservice"),
        ("checkoutservice", "emailservice"),
        ("checkoutservice", "currencyservice"),
        ("cartservice", "redis"),
    ):
        g.add_edge(caller, callee, weight=5.0, provenance="trace")
    return g


# ---------------------------------------------------------------------------
def test_inject_flapping_alerts_deterministic_given_seed(graph, incident_events):
    a = inject_flapping_alerts(incident_events, seed=7, service_graph=graph)
    b = inject_flapping_alerts(incident_events, seed=7, service_graph=graph)
    assert [e.model_dump(mode="json") for e in a] == [e.model_dump(mode="json") for e in b]

    # A different seed must be able to produce a different selection, otherwise
    # "deterministic given seed" is vacuous.
    seeds = {
        tuple(sorted({e.service for e in inject_flapping_alerts(
            incident_events, n_flapping_services=1, seed=s, service_graph=graph
        ) if is_injected_event(e)}))
        for s in range(12)
    }
    assert len(seeds) > 1, "seed has no effect on service selection"


def test_inject_flapping_only_uses_graph_connected_services(graph, incident_events):
    out = inject_flapping_alerts(
        incident_events, n_flapping_services=4, flap_count=2, seed=3, service_graph=graph
    )
    injected_services = {e.service for e in out if is_injected_event(e)}

    assert injected_services, "expected at least one injected service"
    # Never the true root cause.
    assert "adservice" not in injected_services
    # Never a node from a different weakly-connected component, and never a
    # degree-0 node — a flapping alert from those could not fool a graph-weighted
    # ranker, so including them would make this a trivially easy test.
    assert "orphanA" not in injected_services
    assert "orphanB" not in injected_services
    assert "isolatedservice" not in injected_services

    allowed = set(graph_connected_candidates(incident_events, graph, "adservice"))
    assert injected_services <= allowed
    assert allowed == {"checkoutservice", "currencyservice", "frontend"}


def test_inject_spurious_correlation_uses_graph_distant_services(
    graph, incident_events, monkeypatch
):
    monkeypatch.setattr(
        inj, "_category_message_corpus",
        lambda: {"adservice": ("rpc error: code = Unavailable desc = connection refused",)},
    )
    out = inject_spurious_correlation(
        incident_events, graph, n_spurious_services=2, seed=1
    )
    injected = [e for e in out if is_injected_event(e)]
    assert injected

    distant_order = graph_distant_candidates(graph, "adservice")
    # Unreachable nodes must sort ahead of reachable ones.
    assert set(distant_order[:3]) == {"isolatedservice", "orphanA", "orphanB"}

    injected_services = {e.service for e in injected}
    # Chosen from the most-distant half, never the adjacent neighbour.
    assert injected_services <= set(distant_order[: max(2, len(distant_order) // 2)])
    assert "frontend" not in injected_services

    # Text is borrowed from the ROOT category's corpus, so it embeds near that
    # centroid; the marker records which centroid was targeted.
    assert all("embedding_target=adservice" in e.message for e in injected)
    assert all("connection refused" in e.message for e in injected)


def test_injected_events_are_tagged_and_distinguishable(graph, incident_events, monkeypatch):
    monkeypatch.setattr(inj, "_category_message_corpus", lambda: {"adservice": ("boom",)})
    flapping = inject_flapping_alerts(incident_events, seed=5, service_graph=graph)
    spurious = inject_spurious_correlation(incident_events, graph, seed=5)

    for events, expected_type in ((flapping, "flapping"), (spurious, "spurious")):
        injected = [e for e in events if is_injected_event(e)]
        genuine = [e for e in events if not is_injected_event(e)]
        assert injected and genuine

        # Every original event survives untouched.
        assert {e.message for e in incident_events} <= {e.message for e in genuine}

        # Serialized records carry explicit flags, so downstream analysis never
        # has to re-derive which events were synthetic.
        records = [event_to_record(e) for e in events]
        assert sum(r["is_injected"] for r in records) == len(injected)
        assert {r["injection_type"] for r in records if r["is_injected"]} == {expected_type}
        assert all(r["injection_type"] == "" for r in records if not r["is_injected"])


def test_flapping_alerts_repeat_per_service(graph, incident_events):
    out = inject_flapping_alerts(
        incident_events, n_flapping_services=1, flap_count=4, seed=2, service_graph=graph
    )
    injected = [e for e in out if is_injected_event(e)]
    assert len(injected) == 4, "one service should fire flap_count times"
    assert len({e.service for e in injected}) == 1
    # Distinct timestamps: fire, implicit clear, re-fire.
    assert len({e.timestamp for e in injected}) == 4


def test_build_adversarial_test_sets_reuses_same_30_incidents_as_phase3(
    tmp_path, full_graph, monkeypatch
):
    """Sets must be Phase 3's incidents AUGMENTED, never a fresh sample."""
    from src.config import EVAL_TEST_SET_JSON

    clean = json.loads(EVAL_TEST_SET_JSON.read_text(encoding="utf-8"))
    clean_ids = [c["incident_id"] for c in clean]
    assert len(clean_ids) == 30

    # Synthetic events for each real incident id — keeps the test off the
    # 175k-row parquet while still exercising the real clean test set.
    fake_events = {
        case["incident_id"]: [
            _event("adservice", 0, root=case["true_root_cause"], incident=case["incident_id"]),
            _event("frontend", 5, root=case["true_root_cause"], incident=case["incident_id"]),
        ]
        for case in clean
    }
    monkeypatch.setattr(inj, "_events_by_incident", lambda: fake_events)
    monkeypatch.setattr(inj, "_inject_times", lambda: {})
    monkeypatch.setattr(inj, "_category_message_corpus", lambda: {
        c["true_root_cause"]: ("borrowed root-cause text",) for c in clean
    })
    monkeypatch.setattr(inj, "_service_message_corpus", lambda: {
        c["true_root_cause"]: ("root service's own critical text",) for c in clean
    })

    result = build_adversarial_test_sets(
        str(EVAL_TEST_SET_JSON), full_graph, str(tmp_path), seed=42
    )

    # One frozen, hashed set per condition — including the natural-timing control
    # arms and the strengthened embedding attack.
    assert set(result) >= {f"{c}_hash" for c in inj.ADVERSARIAL_CONDITIONS}
    assert result["n_incidents"] == 30
    assert all(len(result[f"{c}_hash"]) == 64 for c in inj.ADVERSARIAL_CONDITIONS)
    assert len({result[f"{c}_hash"] for c in inj.ADVERSARIAL_CONDITIONS}) == len(
        inj.ADVERSARIAL_CONDITIONS
    ), "each condition must produce a distinct set"

    # The control arms inject the same events as their treatment arms; only the
    # timestamps differ, which is what makes them a control rather than a
    # different experiment.
    for deliberate, natural in (("flapping", "natural_flapping"),
                                ("spurious", "natural_spurious")):
        assert result[f"n_{deliberate}_injected"] == result[f"n_{natural}_injected"]

    for name in (
        "flapping_test_set.json",
        "spurious_correlation_test_set.json",
        "spurious_v2_test_set.json",
        "natural_flapping_test_set.json",
        "natural_spurious_test_set.json",
    ):
        records = json.loads((tmp_path / name).read_text(encoding="utf-8"))
        assert [r["incident_id"] for r in records] == clean_ids, (
            "adversarial set must reuse Phase 3's exact incidents in order"
        )
        # Ground truth is preserved and every incident really was augmented.
        for record, case in zip(records, clean):
            assert record["true_root_cause"] == case["true_root_cause"]
            assert record["difficulty"] == case["difficulty"]
            assert any(e["is_injected"] for e in record["events"])
            assert any(not e["is_injected"] for e in record["events"])


def test_build_adversarial_test_sets_is_hash_stable(tmp_path, full_graph, monkeypatch):
    """Same inputs + same seed => same hash (the anti-tampering guarantee)."""
    from src.config import EVAL_TEST_SET_JSON

    clean = json.loads(EVAL_TEST_SET_JSON.read_text(encoding="utf-8"))
    fake_events = {
        case["incident_id"]: [
            _event("adservice", 0, root=case["true_root_cause"], incident=case["incident_id"]),
            _event("frontend", 5, root=case["true_root_cause"], incident=case["incident_id"]),
        ]
        for case in clean
    }
    monkeypatch.setattr(inj, "_events_by_incident", lambda: fake_events)
    monkeypatch.setattr(inj, "_inject_times", lambda: {})
    monkeypatch.setattr(inj, "_category_message_corpus", lambda: {
        c["true_root_cause"]: ("borrowed root-cause text",) for c in clean
    })
    monkeypatch.setattr(inj, "_service_message_corpus", lambda: {
        c["true_root_cause"]: ("root service's own critical text",) for c in clean
    })

    first = build_adversarial_test_sets(str(EVAL_TEST_SET_JSON), full_graph, str(tmp_path / "a"))
    second = build_adversarial_test_sets(str(EVAL_TEST_SET_JSON), full_graph, str(tmp_path / "b"))
    for condition in inj.ADVERSARIAL_CONDITIONS:
        assert first[f"{condition}_hash"] == second[f"{condition}_hash"], (
            f"{condition} is not reproducible from its seed"
        )
