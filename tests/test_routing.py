"""Phase 6 routing tests.

Ranker outputs are constructed by hand rather than produced by a real ranking
run, so each escalation decision has a known answer and no test depends on the
dataset or on MiniLM.

The load-bearing test here is
`test_should_escalate_does_not_require_close_margin_when_structural_risk_present`:
Phase 5 measured that injection WIDENS the winning margin rather than narrowing
it, so a margin-based gate cannot see the failure. That test constructs exactly
that case — wide, confident-looking margin plus a flapping signature — and
asserts escalation still fires.
"""

from datetime import datetime, timedelta, timezone

import networkx as nx
import pytest

from src.config import (
    CONFIDENCE_MARGIN_THRESHOLD,
    EMBEDDING_CONTRIBUTION_FLOOR,
    FLAPPING_SIGNATURE_MIN_CRITICALS,
    SINGLE_SIGNAL_DOMINANCE_SHARE,
)
from src.routing import detect_structural_risk_indicators, should_escalate
from src.schema import IncidentEvent

T0 = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)


def _event(service, offset_s, severity="critical", message=None):
    return IncidentEvent(
        timestamp=T0 + timedelta(seconds=offset_s),
        service=service,
        signal_type="alert",
        severity=severity,
        message=message or f"alert from {service} at +{offset_s}s",
        incident_id="inc-1",
        ground_truth_root_cause="adservice",
    )


def _candidate(
    service,
    final_score,
    embedding=0.0,
    timestamp=0.0,
    graph=0.0,
    rank=1,
    unreliable_embedding=False,
    graph_score=None,
):
    """A ranker row with the fields routing actually reads."""
    return {
        "alert_id": f"{service}-{rank}",
        "service": service,
        "rank": rank,
        "final_score": final_score,
        "embedding_score": embedding,
        "timestamp_score": timestamp,
        "graph_score": graph_score if graph_score is not None else graph,
        "component_contributions": {
            "embedding": embedding,
            "timestamp": timestamp,
            "graph": graph,
        },
        "dominant_signal_is_unreliable_embedding": unreliable_embedding,
    }


def _confidence(margin, low=False, reason="constructed"):
    return {
        "top_candidate_id": "top",
        "confidence": margin,
        "low_confidence": low,
        "reason": reason,
    }


@pytest.fixture()
def graph():
    g = nx.DiGraph()
    g.add_edge("frontend", "adservice", weight=5.0)
    g.add_edge("frontend", "checkoutservice", weight=5.0)
    g.add_edge("checkoutservice", "emailservice", weight=5.0)
    g.add_node("farservice")
    return g


# ---------------------------------------------------------------------------
def test_detect_structural_risk_indicators_flags_known_flapping_fixture(graph):
    """The TOP-1 candidate's service repeat-firing is the signature; background isn't.

    The literal "any service repeat-fires" reading was measured to fire on 30/30
    clean incidents, so the indicator is scoped to the service that actually won
    rank 1. `any_service_repeat_firing` is still reported, and this test pins the
    distinction: the same stream flags one and not the other depending on which
    service is on top.
    """
    ranker_output = {
        "ranking": [
            _candidate("checkoutservice", 0.60, embedding=0.02, timestamp=0.28, graph=0.30),
            _candidate("adservice", 0.40, embedding=0.02, timestamp=0.18, graph=0.20, rank=2),
        ],
        "confidence": _confidence(0.20),
    }
    flapping_stream = [_event("adservice", 0)] + [
        _event("checkoutservice", 1 + 13 * i)
        for i in range(FLAPPING_SIGNATURE_MIN_CRITICALS)
    ]

    risk = detect_structural_risk_indicators(flapping_stream, ranker_output, graph)
    assert risk["flapping_signature_detected"] is True
    assert risk["top_service_criticals"] == FLAPPING_SIGNATURE_MIN_CRITICALS
    assert risk["any_service_repeat_firing"] is True
    assert any("flapping signature" in reason for reason in risk["risk_reasons"])

    # Same stream, but a service that did NOT win rank 1 is the one repeat-firing:
    # background flapping is not the exploit, so the signature must not fire.
    other_on_top = {
        "ranking": [
            _candidate("adservice", 0.60, embedding=0.02, timestamp=0.28, graph=0.30),
            _candidate("checkoutservice", 0.40, embedding=0.02, timestamp=0.18, graph=0.20, rank=2),
        ],
        "confidence": _confidence(0.20),
    }
    background = detect_structural_risk_indicators(flapping_stream, other_on_top, graph)
    assert background["flapping_signature_detected"] is False
    assert background["any_service_repeat_firing"] is True, (
        "the raw repeat-firing evidence must still be reported"
    )

    # One critical per service is a normal incident, not a flapping signature.
    quiet_stream = [_event("adservice", 0), _event("frontend", 5), _event("checkoutservice", 9)]
    quiet = detect_structural_risk_indicators(quiet_stream, ranker_output, graph)
    assert quiet["flapping_signature_detected"] is False
    assert quiet["any_service_repeat_firing"] is False

    # Warnings do not count — only criticals, matching what the ranker consumes.
    warning_stream = [_event("adservice", 0)] + [
        _event("checkoutservice", 1 + i, severity="warning")
        for i in range(FLAPPING_SIGNATURE_MIN_CRITICALS + 3)
    ]
    warnings_only = detect_structural_risk_indicators(warning_stream, ranker_output, graph)
    assert warnings_only["flapping_signature_detected"] is False


def test_detect_structural_risk_indicators_flags_absent_embedding_signal(graph):
    """The measured discriminator: a winner that owes nothing to embedding.

    Phase 5's margin decomposition found the embedding term negative for every
    injected winner, so a top-1 whose score comes entirely from timestamp and
    graph won on exactly the two signals injection moves.
    """
    stream = [_event("adservice", 0), _event("farservice", 1)]

    # 0.001 of 0.626 = 0.16% — the injected-winner profile.
    injected_profile = {
        "ranking": [
            _candidate("farservice", 0.626, embedding=0.001, timestamp=0.300, graph=0.325),
            _candidate("adservice", 0.330, embedding=0.020, timestamp=0.060, graph=0.250, rank=2),
        ],
        "confidence": _confidence(0.296),
    }
    risk = detect_structural_risk_indicators(stream, injected_profile, graph)
    assert risk["embedding_signal_absent"] is True
    assert risk["embedding_share"] < EMBEDDING_CONTRIBUTION_FLOOR
    assert any("embedding signal absent" in r for r in risk["risk_reasons"])

    # A winner the embedding signal also supports must NOT fire, even though its
    # graph term is still the largest single contributor.
    supported = {
        "ranking": [
            _candidate("adservice", 0.500, embedding=0.045, timestamp=0.180, graph=0.275),
            _candidate("frontend", 0.300, embedding=0.020, timestamp=0.080, graph=0.200, rank=2),
        ],
        "confidence": _confidence(0.20),
    }
    assert (
        detect_structural_risk_indicators(stream, supported, graph)["embedding_signal_absent"]
        is False
    )


def test_detect_structural_risk_indicators_flags_single_signal_dominance(graph):
    """Dominance is about the SHARE one signal contributes, not the total score."""
    stream = [_event("adservice", 0), _event("farservice", 1)]

    # Graph alone supplies 0.273 of 0.293 = 93% — the Phase 5 spurious pattern.
    graph_only = {
        "ranking": [
            _candidate("farservice", 0.293, embedding=0.005, timestamp=0.015, graph=0.273),
            _candidate("adservice", 0.180, embedding=0.010, timestamp=0.080, graph=0.090, rank=2),
        ],
        "confidence": _confidence(0.113),
    }
    risk = detect_structural_risk_indicators(stream, graph_only, graph)
    assert risk["single_signal_dominance"] is True
    assert risk["dominant_signal"] == "graph"
    assert risk["dominance_share"] > SINGLE_SIGNAL_DOMINANCE_SHARE

    # Convergent agreement across signals must NOT be flagged, even though its
    # final score is higher than the dominated candidate's above.
    balanced = {
        "ranking": [
            _candidate("adservice", 0.60, embedding=0.18, timestamp=0.20, graph=0.22),
            _candidate("frontend", 0.30, embedding=0.10, timestamp=0.10, graph=0.10, rank=2),
        ],
        "confidence": _confidence(0.30),
    }
    assert (
        detect_structural_risk_indicators(stream, balanced, graph)["single_signal_dominance"]
        is False
    )


def test_detect_structural_risk_indicators_flags_graph_position_contradiction(graph):
    """High graph-position score while far from every other alerting service."""
    stream = [_event("emailservice", 0), _event("farservice", 1)]
    ranker_output = {
        "ranking": [
            _candidate("farservice", 0.55, graph=0.50, graph_score=0.90),
            _candidate("emailservice", 0.30, graph=0.25, graph_score=0.40, rank=2),
        ],
        "confidence": _confidence(0.25),
    }
    risk = detect_structural_risk_indicators(stream, ranker_output, graph)
    assert risk["graph_position_contradiction"] is True
    assert any("graph-position contradiction" in r for r in risk["risk_reasons"])

    # An adjacent service scoring high on graph position is consistent, not a
    # contradiction, so it must not fire.
    adjacent = {
        "ranking": [
            _candidate("adservice", 0.55, graph=0.50, graph_score=0.90),
            _candidate("frontend", 0.30, graph=0.25, graph_score=0.40, rank=2),
        ],
        "confidence": _confidence(0.25),
    }
    near_stream = [_event("adservice", 0), _event("frontend", 1)]
    assert (
        detect_structural_risk_indicators(near_stream, adjacent, graph)[
            "graph_position_contradiction"
        ]
        is False
    )


def test_should_escalate_triggers_on_single_signal_dominance():
    """A one-signal win escalates even with a comfortable margin."""
    ranker_output = {
        "ranking": [
            _candidate("farservice", 0.293, embedding=0.005, timestamp=0.015, graph=0.273),
            _candidate("adservice", 0.180, embedding=0.010, timestamp=0.080, graph=0.090, rank=2),
        ],
        "confidence": _confidence(0.113),
    }
    structural = {
        "flapping_signature_detected": False,
        "single_signal_dominance": True,
        "graph_position_contradiction": False,
        "dominant_signal": "graph",
        "dominance_share": 0.93,
        "risk_reasons": ["single-signal dominance: 93% from graph"],
    }

    route = should_escalate(ranker_output, structural, severity="critical")
    assert route["escalate"] is True
    assert route["trigger"] == "single_signal_dominance"
    assert route["escalation_trigger"] == "single_signal_dominance"
    assert "graph" in route["reason"]

    # With no structural risk and a wide margin, the same ranking does not escalate
    # — so the trigger above is doing the work, not a blanket "always escalate".
    clear = should_escalate(
        ranker_output,
        {
            "flapping_signature_detected": False,
            "single_signal_dominance": False,
            "graph_position_contradiction": False,
            "risk_reasons": [],
        },
        severity="critical",
    )
    assert clear["escalate"] is False
    assert clear["trigger"] == "none"


def test_should_escalate_does_not_require_close_margin_when_structural_risk_present():
    """The test that proves the redesign catches what margin logic would miss.

    Phase 5's failure mode is a CONFIDENT wrong answer: injection widens the
    rank-1/rank-2 gap instead of narrowing it, so `low_confidence` is False and a
    margin-based gate stays silent. Here the margin is 0.35 — seven times
    CONFIDENCE_MARGIN_THRESHOLD — and the embedding signal is reliable, so every
    pre-Phase-6 trigger declines. Escalation must still fire on the flapping
    signature alone.
    """
    wide_margin = 0.35
    assert wide_margin > CONFIDENCE_MARGIN_THRESHOLD * 5

    ranker_output = {
        "ranking": [
            _candidate("checkoutservice", 0.70, embedding=0.04, timestamp=0.28, graph=0.38),
            _candidate("adservice", 0.35, embedding=0.03, timestamp=0.12, graph=0.20, rank=2),
        ],
        "confidence": _confidence(
            wide_margin, low=False, reason=f"margin {wide_margin} >= threshold"
        ),
    }

    # Every margin-based and embedding-based trigger declines on this input.
    no_structural = should_escalate(
        ranker_output,
        {
            "flapping_signature_detected": False,
            "single_signal_dominance": False,
            "graph_position_contradiction": False,
            "risk_reasons": [],
        },
        severity="critical",
    )
    assert no_structural["escalate"] is False, (
        "pre-Phase-6 logic must NOT catch this case — that is the whole point"
    )

    # Add only the flapping signature: escalation fires, on structural grounds.
    with_flapping = should_escalate(
        ranker_output,
        {
            "flapping_signature_detected": True,
            "single_signal_dominance": False,
            "graph_position_contradiction": False,
            "risk_reasons": ["flapping signature: checkoutservice x4"],
            "flapping_services": ["checkoutservice"],
        },
        severity="critical",
    )
    assert with_flapping["escalate"] is True
    assert with_flapping["trigger"] == "structural_flapping_signature"
    assert "checkoutservice" in with_flapping["reason"]

    # The graph contradiction alone reaches escalation through the critical-severity
    # clause, which exists precisely so a wide margin cannot suppress it.
    contradiction_only = should_escalate(
        ranker_output,
        {
            "flapping_signature_detected": False,
            "single_signal_dominance": False,
            "graph_position_contradiction": True,
            "risk_reasons": ["graph-position contradiction"],
        },
        severity="critical",
    )
    assert contradiction_only["escalate"] is True
    assert contradiction_only["trigger"] == "critical_with_structural_risk"
    assert "wide margin" in contradiction_only["reason"]


def test_should_escalate_keeps_the_margin_and_embedding_triggers():
    """Phase 3's gate is kept — ambiguity is a real, different failure."""
    low_confidence = {
        "ranking": [_candidate("adservice", 0.30, embedding=0.05, timestamp=0.10, graph=0.15)],
        "confidence": _confidence(0.01, low=True, reason="top two within 0.0100"),
    }
    route = should_escalate(low_confidence, {}, severity="warning")
    assert route["escalate"] is True
    assert route["trigger"] == "confidence_margin"

    unreliable = {
        "ranking": [
            _candidate(
                "adservice", 0.30, embedding=0.20, timestamp=0.05, graph=0.05,
                unreliable_embedding=True,
            )
        ],
        "confidence": _confidence(0.20),
    }
    route = should_escalate(unreliable, {}, severity="warning")
    assert route["escalate"] is True
    assert route["trigger"] == "unreliable_embedding_dominant"


def test_should_escalate_handles_empty_and_missing_inputs():
    """Routing must not crash on an empty ranking or absent structural input."""
    route = should_escalate({"ranking": [], "confidence": {}}, None, severity="warning")
    assert route["escalate"] is False
    assert route["trigger"] == "none"

    risk = detect_structural_risk_indicators([], {"ranking": []}, None)
    assert risk["flapping_signature_detected"] is False
    assert risk["single_signal_dominance"] is False
    assert risk["graph_position_contradiction"] is False
    assert risk["dominant_signal"] is None
