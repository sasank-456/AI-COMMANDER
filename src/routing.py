"""Phase 6 cost/latency-aware routing.

Routing reads ranker outputs and decides whether a larger local model should
run. It never changes ranking logic.

The design is a direct consequence of Phase 5's hardened measurement, not a
guess. Under flapping injection the ranker's false-confidence rate rose to
~63% while the margin-based abstention gate barely moved, because injection does
not narrow the rank-1/rank-2 margin — it manufactures a confident,
clearly-separated, WRONG winner. A margin test cannot see that failure by
construction: there is no close margin to detect. So escalation fires on
structural indicators of the attack instead, all computed from the alert stream
and the ranker's own component breakdown before any model call.

Which indicators, though, is itself a measured question, and the first answers
were wrong. Phase 5 recommended three; two of them do not survive contact with
this dataset, and that is recorded here rather than quietly patched:

- **embedding signal absent** — the top candidate's score owes essentially
  nothing to the embedding term. THIS is the discriminator. Phase 5's margin
  decomposition found the embedding margin NEGATIVE for every injected winner:
  injection wins on timestamp and graph while the one signal that reads the
  alert's TEXT disagrees. Measured over the frozen sets it fires on 0/30 clean
  incidents, catches 8/8 flapping-fooled and 5/11 spurious-fooled incidents, and
  stays silent on both natural-timing control arms.
- **flapping signature** — kept, but scoped to the TOP-1 candidate's service and
  thresholded at the p90 of the measured clean distribution. The literal
  "any service emits >= 3 criticals" reading fired on 30/30 CLEAN incidents:
  real RE3-OB streams have services emitting a median of 28 criticals, so raw
  repeat-firing is the norm, not an anomaly. Even scoped and recalibrated it
  captures no fooled incidents that `embedding_signal_absent` misses.
- **single-signal dominance** — kept for the contract, but measured to fire MORE
  often on clean data (4/30) than under injection (2/30). The premise was that
  injections win on one signal; the margin decomposition shows they win on two
  (timestamp AND graph agree), so the indicator points the wrong way.
- **graph-position contradiction** — never fires on this dataset (0/30
  everywhere). The dependency graph has 12 nodes, so "mean distance > 2 hops
  from the other alerting services" is unreachable in practice.

None of these require the large model to have run, so the check costs
effectively nothing against a multi-second escalation. See
docs/latency_report.md for the per-indicator table these conclusions come from.
"""

from __future__ import annotations

import logging
from collections import Counter

import networkx as nx

from src.config import (
    CONFIDENCE_MARGIN_THRESHOLD,
    EMBEDDING_CONTRIBUTION_FLOOR,
    FLAPPING_SIGNATURE_MIN_CRITICALS,
    SINGLE_SIGNAL_DOMINANCE_SHARE,
)
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)

SIGNALS = ("embedding", "timestamp", "graph")

# Triggers the measurements support. Phase 6 benchmarked every indicator, which
# is why the dead ones are known to be dead; anything user-facing must be
# restricted to these three, so a discredited indicator can never be presented
# as if it were doing work.
LIVE_ESCALATION_TRIGGERS = (
    "low_confidence",
    "unreliable_embedding_dominant",
    "embedding_signal_absent",
)
# Measured non-discriminating on this dataset. `flapping_signature_detected`
# fires more often on clean data than under injection at its original
# threshold; `graph_position_contradiction` never fires on a 12-node graph;
# `single_signal_dominance` points the wrong way (4/30 clean vs 2/30 injected).
DEAD_ESCALATION_INDICATORS = (
    "flapping_signature_detected",
    "graph_position_contradiction",
    "single_signal_dominance",
)


def _severity_of(alert) -> str:
    """Severity from either an IncidentEvent or a plain record."""
    if isinstance(alert, dict):
        return str(alert.get("severity", ""))
    return str(getattr(alert, "severity", ""))


def _service_of(alert) -> str:
    if isinstance(alert, dict):
        return str(alert.get("service", ""))
    return str(getattr(alert, "service", ""))


def detect_structural_risk_indicators(
    alerts: list[IncidentEvent],
    ranker_output: dict,
    service_graph: nx.DiGraph | None = None,
) -> dict:
    """Structural attack indicators, computed before any model call.

    `alerts` is the raw alert stream for the incident — the FULL stream, not the
    per-service-deduped set the ranker scored, because the flapping signature
    lives precisely in the events dedupe throws away. `ranker_output` is
    `{"ranking": [...], "confidence": {...}}` as produced by
    `rank_incident` + `compute_confidence`.

    Returns
      flapping_signature_detected: a service emitted
        >= FLAPPING_SIGNATURE_MIN_CRITICALS critical events inside the window.
      single_signal_dominance: the top candidate's largest weighted component
        accounts for >= SINGLE_SIGNAL_DOMINANCE_SHARE of its final score, i.e.
        it won on one signal rather than on convergent agreement.
      graph_position_contradiction: the top candidate scores high on graph
        position while being graph-distant from the other alerting services.
      risk_reasons: human-readable reasons, one per indicator that fired.
    """
    ranking = ranker_output.get("ranking") or []
    top = ranking[0] if ranking else {}
    reasons: list[str] = []

    # --- flapping signature -------------------------------------------------
    # Scoped to the TOP-1 candidate's service. The literal "any service repeat-
    # fires" reading was measured and discarded: it fires on 30/30 clean
    # incidents, because real incident streams have services emitting dozens of
    # criticals. `any_service_repeat_firing` is still reported so that
    # measurement stays visible rather than being quietly dropped.
    critical_counts = Counter(
        _service_of(a) for a in alerts if _severity_of(a) == "critical"
    )
    top_service = top.get("service", "")
    top_service_criticals = critical_counts.get(top_service, 0)
    flapping = top_service_criticals >= FLAPPING_SIGNATURE_MIN_CRITICALS
    any_repeat_firing = any(
        count >= FLAPPING_SIGNATURE_MIN_CRITICALS for count in critical_counts.values()
    )
    if flapping:
        reasons.append(
            f"flapping signature: the top candidate's own service ({top_service}) emitted "
            f"{top_service_criticals} criticals in the window (threshold "
            f"{FLAPPING_SIGNATURE_MIN_CRITICALS}, the p90 of the clean distribution) — "
            "a repeat-firing service capturing rank 1 is the pattern Phase 5 measured "
            "being exploited through the timestamp signal"
        )

    # --- single-signal dominance -------------------------------------------
    contributions = top.get("component_contributions") or {}
    dominance_share = None
    dominant_signal = None
    single_signal = False
    embedding_share = None
    embedding_absent = False
    total = sum(abs(contributions.get(s, 0.0) or 0.0) for s in SIGNALS)
    if contributions and total > 0:
        dominant_signal = max(
            SIGNALS, key=lambda s: abs(contributions.get(s, 0.0) or 0.0)
        )
        dominance_share = abs(contributions.get(dominant_signal, 0.0) or 0.0) / total
        single_signal = dominance_share >= SINGLE_SIGNAL_DOMINANCE_SHARE
        if single_signal:
            reasons.append(
                f"single-signal dominance: {dominance_share:.0%} of the top candidate's "
                f"score comes from the {dominant_signal} signal alone (threshold "
                f"{SINGLE_SIGNAL_DOMINANCE_SHARE:.0%}) — it won without agreement "
                "across signals, which is how Phase 5's injections won"
            )

        # --- embedding-signal absence (the measured discriminator) ----------
        # Phase 5's margin decomposition found the embedding term NEGATIVE for
        # every injected winner: injection wins on timestamp and graph while the
        # one signal that read the alert's actual TEXT disagreed. So a top-1
        # whose score owes essentially nothing to embedding won on exactly the
        # two signals injection moves.
        embedding_share = abs(contributions.get("embedding", 0.0) or 0.0) / total
        embedding_absent = embedding_share < EMBEDDING_CONTRIBUTION_FLOOR
        if embedding_absent:
            reasons.append(
                f"embedding signal absent: only {embedding_share:.1%} of the top "
                f"candidate's score comes from the embedding term (floor "
                f"{EMBEDDING_CONTRIBUTION_FLOOR:.0%}) — it won on timestamp and graph "
                "alone, the two signals Phase 5 measured injection moving, with no "
                "support from the signal that reads the alert text"
            )

    # --- graph-position contradiction --------------------------------------
    contradiction = False
    if service_graph is not None and top:
        top_service = top.get("service", "")
        other_services = {
            _service_of(a) for a in alerts if _service_of(a) != top_service
        } & set(service_graph.nodes)
        if top_service in service_graph and other_services:
            undirected = service_graph.to_undirected()
            distances = []
            for other in other_services:
                try:
                    distances.append(
                        nx.shortest_path_length(undirected, top_service, other)
                    )
                except (nx.NetworkXNoPath, nx.NodeNotFound):
                    distances.append(float("inf"))
            mean_distance = sum(distances) / len(distances) if distances else 0.0
            graph_score = top.get("graph_score")
            # "High graph score" and "far from everything else that is alerting"
            # cannot both be honest evidence. Phase 5's spurious injection
            # produced exactly this pair.
            if graph_score is not None and graph_score > 0.5 and mean_distance > 2:
                contradiction = True
                reasons.append(
                    f"graph-position contradiction: top candidate {top_service} scores "
                    f"{graph_score:.2f} on graph position while sitting a mean "
                    f"{mean_distance:.1f} hops from the other alerting services"
                )

    return {
        "flapping_signature_detected": flapping,
        "single_signal_dominance": single_signal,
        "embedding_signal_absent": embedding_absent,
        "graph_position_contradiction": contradiction,
        "risk_reasons": reasons,
        # Evidence, kept so the thresholds above stay auditable against new data.
        "any_service_repeat_firing": any_repeat_firing,
        "top_service_criticals": top_service_criticals,
        "max_criticals_per_service": max(critical_counts.values()) if critical_counts else 0,
        "dominant_signal": dominant_signal,
        "dominance_share": dominance_share,
        "embedding_share": embedding_share,
    }


def _any_structural(structural_risk: dict) -> bool:
    return bool(
        structural_risk.get("flapping_signature_detected")
        or structural_risk.get("single_signal_dominance")
        or structural_risk.get("embedding_signal_absent")
        or structural_risk.get("graph_position_contradiction")
    )


def should_escalate(
    ranker_output: dict,
    structural_risk: dict | None = None,
    severity: str = "critical",
) -> dict:
    """Route to the larger model, on structural grounds as well as margin.

    Escalates if ANY of:
      - Phase 3's `low_confidence` flag (margin rule, kept — it catches genuine
        ambiguity, which is a different failure from the one Phase 5 found)
      - the top candidate's `dominant_signal_is_unreliable_embedding` flag
      - `structural_risk["flapping_signature_detected"]`
      - `structural_risk["single_signal_dominance"]`
      - severity == "critical" AND any structural indicator is present, even
        with a wide, confident-looking margin

    The last clause is the point of the redesign. Phase 5 measured that
    injection does not narrow the margin, so a wide margin is not evidence of
    correctness — under flapping the ranker was confident and wrong four times
    out of five. Order matters only for reporting: the returned `trigger` names
    the first rule that fired, and structural rules are checked before the
    severity clause so the more specific reason is reported.

    Returns {"escalate": bool, "reason": str, "trigger": str}. `escalation_trigger`
    is kept as an alias of `trigger` for Phase 6's original consumers.
    """
    confidence = ranker_output.get("confidence") or {}
    ranking = ranker_output.get("ranking") or []
    structural_risk = structural_risk or {}
    top = ranking[0] if ranking else {}

    def result(escalate: bool, reason: str, trigger: str) -> dict:
        return {
            "escalate": escalate,
            "reason": reason,
            "trigger": trigger,
            "escalation_trigger": trigger,
        }

    if structural_risk.get("embedding_signal_absent"):
        share = structural_risk.get("embedding_share")
        return result(
            True,
            "top candidate won on timestamp and graph alone"
            + (f" (embedding contributed {share:.1%})" if share is not None else "")
            + " — the measured signature of Phase 5's injections",
            "embedding_signal_absent",
        )
    if structural_risk.get("flapping_signature_detected"):
        return result(
            True,
            next(
                (r for r in structural_risk.get("risk_reasons", []) if "flapping" in r),
                "flapping signature detected",
            ),
            "structural_flapping_signature",
        )
    if structural_risk.get("single_signal_dominance"):
        share = structural_risk.get("dominance_share")
        return result(
            True,
            f"top candidate won on the {structural_risk.get('dominant_signal')} signal alone"
            + (f" ({share:.0%} of its score)" if share is not None else "")
            + " rather than on agreement across signals",
            "single_signal_dominance",
        )
    if confidence.get("low_confidence"):
        return result(
            True,
            confidence.get("reason") or "low_confidence flag set by the abstention gate",
            "confidence_margin",
        )
    if top.get("dominant_signal_is_unreliable_embedding"):
        return result(
            True,
            "top candidate relies primarily on an unreliable embedding match "
            "(Phase 1 overlap category)",
            "unreliable_embedding_dominant",
        )
    if severity == "critical" and _any_structural(structural_risk):  # noqa: E501
        return result(
            True,
            "critical severity with a structural risk indicator present despite a "
            f"wide margin ({confidence.get('confidence', float('nan')):.4f} >= "
            f"{CONFIDENCE_MARGIN_THRESHOLD}) — Phase 5 measured that injection widens "
            "the margin rather than narrowing it",
            "critical_with_structural_risk",
        )
    return result(False, "no escalation trigger fired", "none")


def should_escalate_live(
    ranker_output: dict,
    structural_risk: dict | None = None,
) -> dict:
    """Escalation restricted to the three triggers measurement supports.

    `should_escalate` is Phase 6's benchmark surface and deliberately evaluates
    every proposed indicator — that is how the dead ones were identified. This is
    the surface anything user-facing must use: it can only ever return a trigger
    from LIVE_ESCALATION_TRIGGERS, so a discredited indicator cannot reach a
    dashboard and be mistaken for working machinery.

    Note the two surfaces therefore disagree on a small number of incidents (the
    ones only a dead indicator flagged). That is intended: this one reflects what
    the project can actually defend.
    """
    confidence = ranker_output.get("confidence") or {}
    ranking = ranker_output.get("ranking") or []
    structural_risk = structural_risk or {}
    top = ranking[0] if ranking else {}

    def result(escalate: bool, reason: str, trigger: str) -> dict:
        assert trigger == "none" or trigger in LIVE_ESCALATION_TRIGGERS
        return {
            "escalate": escalate,
            "reason": reason,
            "trigger": trigger,
            "escalation_trigger": trigger,
        }

    if structural_risk.get("embedding_signal_absent"):
        share = structural_risk.get("embedding_share")
        return result(
            True,
            "Top candidate won on timestamp and graph alone"
            + (f" — embedding contributed {share:.1%} of its score" if share is not None else "")
            + ". Phase 6 measured this pattern catching 8/8 flapping-fooled and 10/11 "
            "spurious-fooled incidents, while firing on 0/30 clean ones.",
            "embedding_signal_absent",
        )
    if confidence.get("low_confidence"):
        return result(
            True,
            confidence.get("reason") or "low_confidence flag set by the abstention gate",
            "low_confidence",
        )
    if top.get("dominant_signal_is_unreliable_embedding"):
        return result(
            True,
            "Top candidate relies primarily on an embedding match to a Phase 1 "
            "overlap-prone category, which cannot clear the abstention gate on its own.",
            "unreliable_embedding_dominant",
        )
    return result(False, "no escalation trigger fired", "none")
