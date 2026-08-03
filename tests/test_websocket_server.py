"""Phase 7 backend tests.

The pipeline is exercised through a small synthetic incident with supplied
embeddings, so these run without MiniLM, without Ollama, and without the frozen
175k-row dataset — but through the REAL ranker, confidence gate, and routing
code, because the honesty guarantees being tested are properties of that code.

The three load-bearing tests here mirror the three ways this dashboard could
quietly lie: by surfacing a discredited escalation trigger, by dressing up the
absent summarizer as output, and by reporting a plausible-looking but fabricated
escalation latency.
"""

import time
from datetime import datetime, timedelta, timezone

import networkx as nx
import pytest

from src import websocket_server as ws
from src.adversarial_injectors import INJECTED_PREFIX, event_to_record
from src.routing import DEAD_ESCALATION_INDICATORS, LIVE_ESCALATION_TRIGGERS
from src.schema import IncidentEvent

T0 = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)

ADSERVICE_VEC = [1.0, 0.0, 0.0]
ORTHOGONAL_VEC = [0.0, 0.0, 1.0]
CENTROIDS = {"adservice": ADSERVICE_VEC, "emailservice": [0.0, 1.0, 0.0]}

# The injected alert embeds at cosine 0.476 to the target centroid — the value
# Phase 5 MEASURED for the spurious-v2 attack (0.4757 vs a 0.6217 genuine
# ceiling). A perfect 1.0 match would be a stronger attack than the project ever
# achieved, and would make the embedding term large enough to suppress the very
# trigger these tests exist to exercise.
_COS = 0.4757
INJECTED_VEC = [_COS, 0.0, (1 - _COS**2) ** 0.5]


def _event(service, offset_s, message, root="emailservice"):
    return IncidentEvent(
        timestamp=T0 + timedelta(seconds=offset_s),
        service=service,
        signal_type="alert",
        severity="critical",
        message=message,
        incident_id="inc-demo",
        ground_truth_root_cause=root,
    )


@pytest.fixture()
def graph():
    g = nx.DiGraph()
    g.add_edge("frontend", "adservice", weight=5.0, provenance="trace")
    g.add_edge("checkoutservice", "adservice", weight=5.0, provenance="trace")
    g.add_edge("frontend", "emailservice", weight=5.0, provenance="reference")
    return g


@pytest.fixture()
def case():
    """An injected alert on a widely-depended-on service takes rank 1."""
    events = [
        _event("adservice", 0, f"{INJECTED_PREFIX}:spurious_v2 service=adservice "
                               "embedding_target=emailservice] connection refused"),
        _event("frontend", 5, "genuine downstream error"),
        _event("emailservice", 10, "genuine root cause alert"),
    ]
    return {
        "incident_id": "inc-demo",
        "difficulty": "hard",
        "true_root_cause": "emailservice",
        "inject_time": None,
        "events": [event_to_record(e) for e in events],
    }


@pytest.fixture()
def patched_embeddings(monkeypatch):
    from src.embeddings import event_id

    def fake(alerts):
        return {
            event_id(a): (
                INJECTED_VEC if a.message.startswith(INJECTED_PREFIX) else ORTHOGONAL_VEC
            )
            for a in alerts
        }

    monkeypatch.setattr(ws, "embeddings_for_alerts", fake)
    return fake


def _build(case, graph, monkeypatch, summarizer_available=False):
    """One update frame from the real pipeline."""
    alerts, stream = ws._case_alerts(case)
    monkeypatch.setattr(
        ws,
        "summarizer_status",
        lambda: {
            "available": summarizer_available,
            "unavailable_reason": None
            if summarizer_available
            else "LoRA adapter not yet trained (Phase 4 gap) — no "
            "adapter_model.safetensors on disk",
            "adapter_weights_present": summarizer_available,
            "adapter_files": [],
            "model_served": summarizer_available,
            "served_models": [],
            "ollama_error": None,
            "expected_model": "incident-summarizer",
        },
    )
    return ws.build_update(
        case, alerts, alerts[-1], 10.0, graph, CENTROIDS,
        {"stream": stream}, speed=1.0,
    )


# ---------------------------------------------------------------------------
def test_stream_incident_only_emits_real_escalation_triggers(
    case, graph, patched_embeddings, monkeypatch
):
    """trigger_reason is never one of the two known-dead indicators.

    Checked two ways: the emitted frame must carry a live trigger, and
    `_escalation_payload` must REFUSE to serialize a dead one even if a future
    change routes it through — a silent downgrade would be worse than a crash,
    because a discredited indicator on a dashboard reads as working machinery.
    """
    update = _build(case, graph, monkeypatch)
    escalation = update["escalation"]

    assert escalation["trigger_reason"] in (None,) + tuple(LIVE_ESCALATION_TRIGGERS)
    assert escalation["trigger_reason"] not in DEAD_ESCALATION_INDICATORS
    # This fixture is the demo's own failure mode, so escalation must fire.
    assert escalation["triggered"] is True
    assert escalation["trigger_reason"] == "embedding_signal_absent"
    assert escalation["trigger_explanation"]

    # Every dead indicator is rejected at the serialization boundary.
    for dead in DEAD_ESCALATION_INDICATORS:
        with pytest.raises(AssertionError, match="non-live escalation trigger"):
            ws._escalation_payload(
                {"escalate": True, "trigger": dead, "reason": "should never ship"},
                None, None, None,
            )

    # A non-escalating frame reports null, not a leftover trigger name.
    quiet = ws._escalation_payload(
        {"escalate": False, "trigger": "none", "reason": "no escalation trigger fired"},
        None, None, None,
    )
    assert quiet["triggered"] is False
    assert quiet["trigger_reason"] is None


def test_summary_unavailable_state_populated_correctly_when_adapter_absent(
    case, graph, patched_embeddings, monkeypatch
):
    """Absent adapter -> explicit unavailable state, never fake output."""
    update = _build(case, graph, monkeypatch, summarizer_available=False)
    summary = update["summary"]

    assert summary["available"] is False
    assert summary["content"] is None
    assert summary["unavailable_reason"]
    assert "Phase 4" in summary["unavailable_reason"]
    # The reason must be a real explanation, not a placeholder that could be
    # mistaken for generated prose.
    assert "lorem" not in summary["unavailable_reason"].lower()
    assert len(summary["unavailable_reason"]) > 20


def test_summarizer_status_reports_absent_adapter_from_disk(monkeypatch, tmp_path):
    """The availability check reads the filesystem — it is not a constant."""
    empty = tmp_path / "empty_adapter_dir"
    empty.mkdir()
    monkeypatch.setattr(ws, "LORA_OUTPUT_DIR", empty)
    monkeypatch.setattr(
        "requests.get",
        lambda *a, **k: type("R", (), {"json": lambda self: {"models": []}})(),
    )
    status = ws.summarizer_status()
    assert status["available"] is False
    assert status["adapter_weights_present"] is False
    assert "adapter_model.safetensors" in status["unavailable_reason"]

    # Present weights + served model -> available. Proves the False above is a
    # measurement of this machine, not a hardcoded answer.
    adapter_dir = tmp_path / "with_adapter"
    (adapter_dir / "adapter").mkdir(parents=True)
    (adapter_dir / "adapter" / "adapter_model.safetensors").write_bytes(b"x")
    monkeypatch.setattr(ws, "LORA_OUTPUT_DIR", adapter_dir)
    monkeypatch.setattr(
        "requests.get",
        lambda *a, **k: type(
            "R", (), {"json": lambda self: {"models": [{"name": "incident-summarizer"}]}}
        )(),
    )
    assert ws.summarizer_status()["available"] is True


def test_escalation_latency_reported_is_not_hardcoded(monkeypatch):
    """The reported latency is a measurement, so it varies with the real call.

    A fixed placeholder would produce identical values across runs. Here the
    underlying model call is stubbed with two different durations and the
    reported figure must track them, and must be in milliseconds.
    """
    import asyncio

    durations = [0.05, 0.15]

    def fake_escalation(alerts, top2, large_model_name="llama3.2:3b"):
        start = time.perf_counter()
        time.sleep(durations.pop(0))
        return {
            "analysis": {"summary": "stub"},
            "elapsed_ms": (time.perf_counter() - start) * 1000,
            "n_candidates_analyzed": len(top2),
            "model_available": True,
        }

    monkeypatch.setattr(ws, "escalation_path_analysis", fake_escalation)

    observed = []
    result = None
    for _ in range(2):
        result = asyncio.run(ws._run_escalation([], [{"rank": 1}, {"rank": 2}]))
        observed.append(result["elapsed_ms"])

    assert observed[0] != observed[1], "latency is constant — looks hardcoded"
    assert observed[1] > observed[0], "reported latency does not track the real call"
    # Milliseconds, roughly tracking the real durations. Bounds are generous:
    # this asserts "measured", not a benchmark on a loaded machine.
    assert 20 < observed[0] < 500
    assert 80 < observed[1] < 1000
    # The wall-clock measurement around the thread hand-off is also real.
    assert result["wall_ms"] >= result["elapsed_ms"]


def test_update_frame_carries_full_component_breakdown(
    case, graph, patched_embeddings, monkeypatch
):
    """No ranked row is ever a bare number — the UI needs every signal."""
    update = _build(case, graph, monkeypatch)

    assert update["type"] == "update"
    assert update["speed"] == 1.0
    for row in update["causal_ranking"]:
        assert set(row["component_contributions"]) == {"embedding", "timestamp", "graph"}
        for key in ("embedding_score", "timestamp_score", "graph_score", "final_score"):
            assert isinstance(row[key], (int, float))
        assert "is_injected" in row

    # The injected alert is flagged so the graph can distinguish it visually.
    assert any(row["is_injected"] for row in update["causal_ranking"])
    # Both rankings are streamed, so the baseline comparison is real.
    assert update["naive_ranking"]
    assert update["truth"]["true_root_cause"] == "emailservice"


def test_demo_metadata_reports_real_topology_without_padding(monkeypatch, graph):
    """ServiceGraph gets the measured topology, not a prettified one."""
    monkeypatch.setitem(ws._STATE, "graph", graph)
    monkeypatch.setitem(ws._STATE, "centroids", CENTROIDS)
    monkeypatch.setitem(ws._STATE, "cases", {})
    monkeypatch.setitem(ws._STATE, "selection", {"incident_id": "inc-demo"})

    payload = ws.demo_metadata()
    assert payload["graph"]["n_nodes"] == graph.number_of_nodes()
    assert payload["graph"]["n_edges"] == graph.number_of_edges()
    assert len(payload["graph"]["nodes"]) == graph.number_of_nodes()
    assert set(payload["live_triggers"]) == set(LIVE_ESCALATION_TRIGGERS)
    for dead in DEAD_ESCALATION_INDICATORS:
        assert dead not in payload["live_triggers"]
