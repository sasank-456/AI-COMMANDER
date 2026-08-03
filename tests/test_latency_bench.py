"""Phase 6 latency/routing benchmark tests.

Model calls are switched off (`call_models=False`) and embeddings are supplied
directly, so these run without Ollama or MiniLM and every routing decision has a
known answer. The fixture is built so the injected alert genuinely wins rank 1
with a WIDE margin — the Phase 5 failure mode — which lets the benchmark's
capture accounting be checked against a case margin logic cannot catch.
"""

from datetime import datetime, timedelta, timezone

import networkx as nx
import pytest

from src import latency_bench as lb
from src.adversarial_injectors import INJECTED_PREFIX, event_to_record
from src.config import FLAPPING_SIGNATURE_MIN_CRITICALS
from src.latency_bench import _percentile, run_latency_benchmark
from src.schema import IncidentEvent

T0 = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)

ADSERVICE_VEC = [1.0, 0.0, 0.0]
ORTHOGONAL_VEC = [0.0, 0.0, 1.0]
CENTROIDS = {"adservice": ADSERVICE_VEC, "emailservice": [0.0, 1.0, 0.0]}


def _event(service, offset_s, message, root="emailservice"):
    return IncidentEvent(
        timestamp=T0 + timedelta(seconds=offset_s),
        service=service,
        signal_type="alert",
        severity="critical",
        message=message,
        incident_id="inc-1",
        ground_truth_root_cause=root,
    )


def _case(events, incident_id="inc-1"):
    return {
        "incident_id": incident_id,
        "difficulty": "hard",
        "true_root_cause": "emailservice",
        "inject_time": None,
        "events": [event_to_record(e) for e in events],
    }


@pytest.fixture()
def graph():
    """adservice is a shared dependency of frontend and checkoutservice, so an
    alert dropped on it scores well on graph position despite being injected."""
    g = nx.DiGraph()
    g.add_edge("frontend", "adservice", weight=5.0)
    g.add_edge("checkoutservice", "adservice", weight=5.0)
    g.add_edge("frontend", "emailservice", weight=5.0)
    return g


@pytest.fixture()
def patched_embeddings(monkeypatch):
    from src.embeddings import event_id

    def fake(alerts):
        return {
            event_id(a): (
                ADSERVICE_VEC if a.message.startswith(INJECTED_PREFIX) else ORTHOGONAL_VEC
            )
            for a in alerts
        }

    monkeypatch.setattr(lb, "embeddings_for_alerts", fake)
    return fake


_INJECTED = f"{INJECTED_PREFIX}:flapping service=adservice flap=1/4] connection refused"


def _fooled_events(extra_flaps: int = 0):
    """Injected adservice alert wins rank 1 on timestamp + graph, with a wide margin."""
    events = [
        _event("adservice", 0, _INJECTED),
        _event("frontend", 5, "genuine downstream error"),
        _event("emailservice", 10, "genuine root cause alert"),
    ]
    for index in range(extra_flaps):
        events.append(
            _event(
                "adservice",
                13 * (index + 1),
                f"{INJECTED_PREFIX}:flapping service=adservice "
                f"flap={index + 2}/4] connection refused",
            )
        )
    return events


# ---------------------------------------------------------------------------
def test_percentile_is_nearest_rank_and_order_independent():
    """Phase 6's original nearest-rank percentile: index = round(pct/100 * (n-1)).

    Not interpolated — for n=4 at P50 that lands on index round(1.5) = 2, i.e.
    3.0. Pinned here because the latency tables are read as measurements and the
    estimator behind them should not change silently.
    """
    assert _percentile([], 50) == 0.0
    assert _percentile([5.0], 95) == 5.0
    assert _percentile([1.0, 2.0, 3.0, 4.0], 50) == 3.0
    assert _percentile([1.0, 2.0, 3.0], 50) == 2.0
    assert _percentile([4.0, 1.0, 3.0, 2.0], 100) == 4.0
    assert _percentile([4.0, 1.0, 3.0, 2.0], 0) == 1.0


def test_benchmark_records_fooled_case_that_margin_logic_would_miss(
    patched_embeddings, graph
):
    """Single-firing injection: fooled, confident, and NOT escalated.

    This is the Phase 5 failure in isolation — an injected alert at rank 1 with a
    margin far above CONFIDENCE_MARGIN_THRESHOLD. No structural indicator is
    present, so routing correctly declines, and the benchmark must record the
    miss rather than smooth it over.
    """
    result = run_latency_benchmark(
        [_case(_fooled_events())],
        n_runs_per_incident=2,
        graph=graph,
        centroids=CENTROIDS,
        condition="spurious",
        call_models=False,
    )

    row = result["rows"][0]
    assert row["top1_service"] == "adservice"
    assert row["top1_is_injected"] is True
    assert row["low_confidence"] is False
    assert row["confidence_margin"] > 0.05

    assert result["n_fooled"] == 1
    assert result["n_fooled_escalated"] == 0
    assert result["fooled_capture_rate"] == 0.0
    assert result["pct_incidents_escalated"] == 0.0
    assert result["trigger_counts"] == {}

    # Deterministic legs are timed; no model calls were made.
    assert result["n_runs_per_incident"] == 2
    assert result["rank_p50_ms"] >= 0.0
    assert result["n_escalation_calls"] == 0
    assert result["fast_model_calls_ok"] == 0


def test_benchmark_captures_the_same_fooled_case_once_flapping_is_present(
    patched_embeddings, graph
):
    """Add the flapping signature and the SAME fooled ranking now escalates.

    `select_alerts` dedupes to the earliest critical per service, so the extra
    firings do not change the alert set, the ranking, or the margin — only the
    structural signature changes. That isolates the redesign's contribution:
    escalation fires on structure, not on margin.
    """
    baseline = run_latency_benchmark(
        [_case(_fooled_events())],
        n_runs_per_incident=1,
        graph=graph,
        centroids=CENTROIDS,
        call_models=False,
    )
    # Enough firings to clear the measured threshold — which is the p90 of the
    # clean distribution, not an arbitrary constant, so the fixture is derived
    # from it rather than hard-coded alongside it.
    flapping = run_latency_benchmark(
        [_case(_fooled_events(extra_flaps=FLAPPING_SIGNATURE_MIN_CRITICALS - 1))],
        n_runs_per_incident=1,
        graph=graph,
        centroids=CENTROIDS,
        condition="flapping",
        call_models=False,
    )

    # Identical ranking and identical margin across the two runs.
    assert flapping["rows"][0]["top1_service"] == baseline["rows"][0]["top1_service"]
    assert flapping["rows"][0]["confidence_margin"] == pytest.approx(
        baseline["rows"][0]["confidence_margin"]
    )
    assert flapping["rows"][0]["low_confidence"] is False

    # Escalation flips purely on the structural indicator.
    assert flapping["structural_indicator_counts"]["flapping_signature_detected"] == 1
    assert flapping["rows"][0]["escalate"] is True
    assert flapping["rows"][0]["trigger"] == "structural_flapping_signature"
    assert flapping["n_fooled"] == 1
    assert flapping["fooled_capture_rate"] == 1.0
    assert flapping["pct_incidents_escalated"] == 1.0
    assert flapping["trigger_counts"] == {"structural_flapping_signature": 1}


def test_benchmark_reports_cost_of_escalation_on_correct_confident_incidents(
    patched_embeddings, graph
):
    """Escalating a right-and-confident incident is pure cost, and is counted."""
    clean_events = [
        _event("emailservice", 0, "genuine root cause alert"),
        _event("frontend", 5, "genuine downstream error"),
    ]
    result = run_latency_benchmark(
        [_case(clean_events)],
        n_runs_per_incident=1,
        graph=graph,
        centroids=CENTROIDS,
        condition="clean",
        call_models=False,
    )

    row = result["rows"][0]
    assert row["top1_is_injected"] is False
    assert result["n_fooled"] == 0
    assert result["fooled_capture_rate"] is None, "no fooled cases means no capture rate"
    assert result["n_right_confident"] + result["n_wrong"] == result["n_incidents"]
    assert result["n_right_confident_escalated"] <= result["n_right_confident"]
