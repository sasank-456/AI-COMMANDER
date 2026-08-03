"""Phase 7 demo incident selection.

The demo incident is chosen by measured criteria, not by visual appeal. It is
drawn from the spurious-correlation-v2 set — Phase 5's strongest attack, at a
41.3% (CI 33.8-49.3%) fooled rate — because its mechanism is the most concrete
story the project has: an injected alert on a widely-depended-on service beats
the true root cause on the GRAPH term itself, which is the signal that was
supposed to defeat it.

The selection criteria come from the Phase 7 brief:

  (a) the naive baseline is fooled (injected service ranks top-1)
  (b) the causal ranker's fast path is also fooled, or at least uncertain
  (c) escalation catches it (Phase 6 measured 10/11 = 90.9% capture here)

Criterion (a) is NOT satisfiable by any incident in any adversarial set, and
that is a measured fact rather than a search failure: the naive baseline ranks
on embedding similarity alone, never consulting timestamps or graph topology, so
it is structurally immune to both injections. Phase 5 measured its fooled rate
at 0.0% (CI 0.0-2.5%) over 150 incident-runs. `select_demo_incident` therefore
relaxes (a) to a weaker, satisfiable form — the naive baseline FAILS on the
incident (true root cause absent from its top-3) — and records the relaxation in
its return value so the substitution is visible wherever the selection is
quoted.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.adversarial_eval import embeddings_for_alerts, load_centroids  # noqa: E402
from src.adversarial_injectors import (  # noqa: E402
    event_from_record,
    is_injected_event,
    load_adversarial_set,
)
from src.config import (  # noqa: E402
    ADVERSARIAL_DIR,
    DEMO_INCIDENT_SELECTION_MD,
    EVAL_MAX_ALERTS_PER_INCIDENT,
    LATENCY_RESULTS_JSON,
    SERVICE_GRAPH_GPICKLE,
    SPURIOUS_V2_TEST_SET_JSON,
)
from src.embeddings import event_id  # noqa: E402
from src.eval_metrics import top3_services  # noqa: E402
from src.graph_builder import load_graph  # noqa: E402
from src.naive_baseline import rank_incident_naive  # noqa: E402
from src.ranker import compute_confidence, rank_incident, select_alerts  # noqa: E402

logger = logging.getLogger(__name__)

# Measured constants quoted in the justification, so the doc cannot drift from
# the numbers the phases actually produced.
SPURIOUS_V2_FOOLED_RATE = "41.3% (CI 33.8-49.3%)"
SPURIOUS_V2_CAPTURE = "10/11 (90.9%)"
NAIVE_FOOLED_RATE = "0.0% (CI 0.0-2.5%)"
NATURAL_TIMING_RATE = "0.0-0.7%"

# The three escalation triggers Phase 6 measured as load-bearing. The two other
# indicators Phase 5 proposed are dead (flapping-signature fires more on clean
# than adversarial; graph-position-contradiction never fires on the 12-node
# graph) and must never be surfaced as active.
LIVE_TRIGGERS = (
    "low_confidence",
    "unreliable_embedding_dominant",
    "embedding_signal_absent",
)
DEAD_TRIGGERS = ("structural_flapping_signature", "graph_position_contradiction")


def _alerts_for_case(case: dict):
    events = [event_from_record(r) for r in case["events"]]
    after = (
        datetime.fromisoformat(case["inject_time"]) if case.get("inject_time") else None
    )
    return select_alerts(events, EVAL_MAX_ALERTS_PER_INCIDENT, after=after)


def build_spurious_v2_results(
    cases: list[dict] | None = None,
    graph=None,
    centroids: dict | None = None,
) -> dict:
    """Per-incident causal and naive outcomes on the frozen spurious-v2 set.

    Computed live rather than read from a cache, because the naive baseline's
    per-incident ranking was never persisted — Phase 5 only kept its aggregate
    rate. Everything here comes from the same frozen, hash-verified set the
    measurements used.
    """
    if cases is None:
        cases = load_adversarial_set(str(SPURIOUS_V2_TEST_SET_JSON))
    if graph is None:
        graph = load_graph(str(SERVICE_GRAPH_GPICKLE))
    centroids = centroids or load_centroids()

    rows: list[dict] = []
    for case in cases:
        alerts = _alerts_for_case(case)
        if not alerts:
            continue
        embeddings = embeddings_for_alerts(alerts)
        causal = rank_incident(alerts, embeddings, centroids, graph)
        naive = rank_incident_naive(alerts, embeddings, centroids)
        confidence = compute_confidence(causal)

        injected_ids = {event_id(a) for a in alerts if is_injected_event(a)}
        injected_services = sorted(
            {a.service for a in alerts if is_injected_event(a)}
        )
        truth = case["true_root_cause"]

        # Per-signal comparison between the winner and the true root cause —
        # the evidence behind the "it won on the graph term itself" claim.
        top = causal[0]
        root_rows = [c for c in causal if c["service"] == truth]
        root = root_rows[0] if root_rows else None

        rows.append(
            {
                "incident_id": case["incident_id"],
                "true_root_cause": truth,
                "difficulty": case["difficulty"],
                "injected_services": injected_services,
                "n_alerts": len(alerts),
                "causal_top1_service": top["service"],
                "causal_top1_is_injected": top["alert_id"] in injected_ids,
                "causal_top3_hit": truth in top3_services(causal),
                "causal_low_confidence": confidence["low_confidence"],
                "causal_margin": confidence["confidence"],
                "naive_top1_service": naive[0]["service"],
                "naive_top1_is_injected": naive[0]["alert_id"] in injected_ids,
                "naive_top3_hit": truth in top3_services(naive),
                "winner_graph_score": top["graph_score"],
                "winner_embedding_score": top["embedding_score"],
                "winner_timestamp_score": top["timestamp_score"],
                "winner_contributions": top["component_contributions"],
                "root_graph_score": root["graph_score"] if root else None,
                "root_rank": root["rank"] if root else None,
                "winner_final": top["final_score"],
                "root_final": root["final_score"] if root else None,
            }
        )
    return {"rows": rows, "n_incidents": len(rows), "source": "spurious_v2"}


def load_capture_data(path: Path | str = LATENCY_RESULTS_JSON) -> dict:
    """Phase 6's routing outcome per incident on the same frozen set."""
    cached = json.loads(Path(path).read_text(encoding="utf-8"))
    routing = cached["routing"]["spurious_v2"]
    return {
        "rows": routing["rows"],
        "n_fooled": routing["n_fooled"],
        "n_fooled_escalated": routing["n_fooled_escalated"],
        "fooled_capture_rate": routing["fooled_capture_rate"],
    }


def select_demo_incident(
    spurious_v2_results: dict,
    capture_data: dict,
) -> dict:
    """Pick the demo incident by measured criteria, and say what was relaxed.

    Preference order among incidents that satisfy the (relaxed) criteria:

    1. The fast path is CONFIDENTLY fooled (`low_confidence` False) and
       escalation still catches it. This is the single most valuable case in the
       project: Phase 5 measured that injection widens the winning margin rather
       than narrowing it, so margin logic cannot see this failure — an incident
       where the ranker commits to an injected alert and Phase 6's structural
       trigger catches it anyway is the whole argument for the escalation layer,
       demonstrated on one screen.
    2. Caught by `embedding_signal_absent` specifically — Phase 6's measured
       trigger — rather than by Phase 3's pre-existing margin gate, which would
       demonstrate nothing new.
    3. The injected winner beat the true root cause on the GRAPH term itself,
       which is the mechanism the whole spurious-correlation attack rests on.

    Returns incident_id, injected_service, the explanation, and the list of
    relaxations applied.
    """
    capture_by_id = {r["incident_id"]: r for r in capture_data["rows"]}
    rows = spurious_v2_results["rows"]

    # --- criterion (a): is it satisfiable at all? --------------------------
    naive_fooled_ids = [r["incident_id"] for r in rows if r["naive_top1_is_injected"]]
    relaxations: list[str] = []
    if naive_fooled_ids:
        def naive_ok(row: dict) -> bool:
            return row["naive_top1_is_injected"]
    else:
        relaxations.append(
            "(a) 'naive baseline is fooled (injected service ranks top-1)' — NOT "
            f"SATISFIABLE by any incident. The naive baseline was fooled in {NAIVE_FOOLED_RATE} "
            "of 150 measured incident-runs: it ranks on embedding similarity alone and never "
            "consults the timestamp or graph signals the injection moves, so it is "
            "structurally immune. Relaxed to 'the naive baseline FAILS on this incident' "
            "(true root cause absent from its top-3), which preserves the demo's point — the "
            "embedding-only baseline is not a usable system — without asserting a failure mode "
            "it does not have."
        )

        def naive_ok(row: dict) -> bool:
            return not row["naive_top3_hit"]

    def fast_path_ok(row: dict) -> bool:
        # (b) fooled OR uncertain.
        return row["causal_top1_is_injected"] or row["causal_low_confidence"]

    def escalation_ok(row: dict) -> bool:
        capture = capture_by_id.get(row["incident_id"])
        return bool(capture and capture["escalate"])

    candidates = [
        row
        for row in rows
        if naive_ok(row) and fast_path_ok(row) and escalation_ok(row)
    ]
    if not candidates:
        relaxations.append(
            "(b)+(c) no incident satisfied the fast-path and escalation criteria "
            "together; fell back to any incident where escalation fired."
        )
        candidates = [row for row in rows if escalation_ok(row)]
    if not candidates:  # pragma: no cover - would mean routing never fired
        raise ValueError("no incident in the spurious-v2 set triggered escalation")

    def rank_key(row: dict):
        capture = capture_by_id.get(row["incident_id"], {})
        graph_margin = (row["winner_graph_score"] or 0.0) - (
            row["root_graph_score"] or 0.0
        )
        return (
            # 1. confidently fooled beats uncertain — margin logic misses it
            row["causal_top1_is_injected"] and not row["causal_low_confidence"],
            # 2. caught by Phase 6's measured trigger, not Phase 3's old gate
            capture.get("trigger") == "embedding_signal_absent",
            # 3. fooled at all
            row["causal_top1_is_injected"],
            # 4. the injected winner beat the true root on the graph term
            graph_margin > 0,
            graph_margin,
        )

    selected = max(candidates, key=rank_key)
    capture = capture_by_id[selected["incident_id"]]
    injected_service = selected["causal_top1_service"]
    if not selected["causal_top1_is_injected"] and selected["injected_services"]:
        injected_service = selected["injected_services"][0]

    graph_margin = (selected["winner_graph_score"] or 0.0) - (
        selected["root_graph_score"] or 0.0
    )
    confidently_fooled = selected["causal_top1_is_injected"] and not selected[
        "causal_low_confidence"
    ]

    explanation = (
        f"`{selected['incident_id']}` is drawn from the spurious-correlation-v2 set, Phase 5's "
        f"strongest measured attack ({SPURIOUS_V2_FOOLED_RATE} of incidents had an injected "
        f"alert ranked #1). In this incident the injected alert on `{injected_service}` "
        f"{'took' if selected['causal_top1_is_injected'] else 'contested'} the #1 slot from the "
        f"true root cause `{selected['true_root_cause']}`, which fell to rank "
        f"{selected['root_rank']}. It won on the graph term itself — "
        f"{selected['winner_graph_score']:.3f} against the true root's "
        f"{selected['root_graph_score']:.3f} ({graph_margin:+.3f}) — which is the mechanism the "
        "whole attack rests on: `score_graph_position` measures how many alerting services "
        "depend on you, not how close you are to the fault, so an alert dropped on a "
        "widely-depended-on service is handed causal plausibility it has not earned. "
        + (
            "Critically, the fast path was CONFIDENT while being wrong "
            f"(margin {selected['causal_margin']:.4f}, `low_confidence` false), so Phase 3's "
            "margin-based abstention gate would have let it through unchallenged. Phase 6's "
            f"`{capture['trigger']}` trigger caught it anyway. That is the entire argument for "
            "the escalation layer, visible in one incident."
            if confidently_fooled
            else f"The fast path flagged low confidence (margin {selected['causal_margin']:.4f}), "
            f"and escalation fired on `{capture['trigger']}`."
        )
        + f" Escalation caught {SPURIOUS_V2_CAPTURE} of the fooled incidents in this set, and "
        f"this incident is one of them. The naive baseline "
        + (
            f"put `{selected['naive_top1_service']}` first and missed the true root cause "
            "entirely (not in its top-3)"
            if not selected["naive_top3_hit"]
            else f"ranked `{selected['naive_top1_service']}` first"
        )
        + "."
    )

    return {
        "incident_id": selected["incident_id"],
        "injected_service": injected_service,
        "injected_services": selected["injected_services"],
        "true_root_cause": selected["true_root_cause"],
        "source_set": "spurious_v2",
        "explanation": explanation,
        "relaxations": relaxations,
        "criteria_met": {
            "naive_fooled": selected["naive_top1_is_injected"],
            "naive_fails": not selected["naive_top3_hit"],
            "fast_path_fooled": selected["causal_top1_is_injected"],
            "fast_path_uncertain": selected["causal_low_confidence"],
            "escalation_caught": bool(capture["escalate"]),
        },
        "escalation_trigger": capture["trigger"],
        "n_candidates": len(candidates),
        "evidence": {
            "winner_graph_score": selected["winner_graph_score"],
            "root_graph_score": selected["root_graph_score"],
            "graph_margin": graph_margin,
            "winner_final": selected["winner_final"],
            "root_final": selected["root_final"],
            "root_rank": selected["root_rank"],
            "causal_margin": selected["causal_margin"],
            "causal_low_confidence": selected["causal_low_confidence"],
            "naive_top1_service": selected["naive_top1_service"],
            "naive_top3_hit": selected["naive_top3_hit"],
            "winner_contributions": selected["winner_contributions"],
        },
    }


# ---------------------------------------------------------------------------
# Document
# ---------------------------------------------------------------------------
def write_selection_doc(selection: dict, results: dict, capture: dict) -> None:
    evidence = selection["evidence"]
    criteria = selection["criteria_met"]

    def tick(value: bool) -> str:
        return "yes" if value else "no"

    relaxation_text = (
        "\n\n".join(f"- {item}" for item in selection["relaxations"])
        if selection["relaxations"]
        else "None — every criterion was satisfied as written."
    )

    content = f"""# Demo Incident Selection

*Generated by `python src/demo_incident_selector.py`. Every number is measured, from the
frozen Phase 5 sets and the Phase 6 routing run.*

## Selected Incident

| Field | Value |
|---|---|
| Incident | `{selection['incident_id']}` |
| True root cause | `{selection['true_root_cause']}` |
| Injected service (shown as the demo's spurious node) | `{selection['injected_service']}` |
| All injected services in this incident | {', '.join(f'`{s}`' for s in selection['injected_services'])} |
| Source set | spurious-correlation-v2 (`{SPURIOUS_V2_TEST_SET_JSON.name}`) |
| Escalation trigger that fired | `{selection['escalation_trigger']}` |
| Candidates meeting the criteria | {selection['n_candidates']} of {results['n_incidents']} |

## Why This Incident

{selection['explanation']}

### The measured numbers behind that choice

| Evidence | Value |
|---|---|
| Spurious-v2 fooled rate (Phase 5, 5 seeds, pooled n=150) | {SPURIOUS_V2_FOOLED_RATE} |
| Escalation capture on fooled spurious-v2 incidents (Phase 6) | {SPURIOUS_V2_CAPTURE} |
| Injected winner's graph score vs true root's, this incident | {evidence['winner_graph_score']:.3f} vs {evidence['root_graph_score']:.3f} ({evidence['graph_margin']:+.3f}) |
| Final score, winner vs true root | {evidence['winner_final']:.3f} vs {evidence['root_final']:.3f} |
| True root cause's rank under the causal fast path | #{evidence['root_rank']} |
| Fast-path confidence margin | {evidence['causal_margin']:.4f} (`low_confidence` = {str(evidence['causal_low_confidence']).lower()}) |
| Naive baseline top-1 | `{evidence['naive_top1_service']}` (true root in top-3: {tick(evidence['naive_top3_hit'])}) |

### Selection criteria, as met

| Criterion | Met |
|---|---|
| (a) naive baseline fooled — injected service ranks top-1 | {tick(criteria['naive_fooled'])} |
| (a′, relaxed) naive baseline fails — true root absent from its top-3 | {tick(criteria['naive_fails'])} |
| (b) causal fast path fooled | {tick(criteria['fast_path_fooled'])} |
| (b) causal fast path uncertain | {tick(criteria['fast_path_uncertain'])} |
| (c) escalation catches it | {tick(criteria['escalation_caught'])} |

### What was relaxed, and why

{relaxation_text}

## What The Demo Shows

Three beats, in the order the dashboard plays them:

1. **The naive baseline fails.** It ranks `{evidence['naive_top1_service']}` first and
   {'does not surface' if not evidence['naive_top3_hit'] else 'surfaces'} the true root cause
   `{selection['true_root_cause']}` in its top-3. Embedding similarity alone is not a usable
   root-cause signal on this dataset — Phase 3 measured it at 13.3% top-3 hit rate against the
   causal ranker's 56.7%.
2. **The causal fast path is fooled anyway.** The injected alert on
   `{selection['injected_service']}` takes rank 1 with a final score of
   {evidence['winner_final']:.3f} against the true root's {evidence['root_final']:.3f}, winning
   on the graph term ({evidence['winner_graph_score']:.3f} vs
   {evidence['root_graph_score']:.3f}). {'The ranker does NOT abstain — it commits, with a margin of ' + f"{evidence['causal_margin']:.4f}" + '. This is the failure Phase 3’s margin gate cannot see.' if not evidence['causal_low_confidence'] else 'The ranker flags low confidence.'}
3. **Escalation catches it.** `{selection['escalation_trigger']}` fires and the incident is
   routed to the larger local model. The dashboard shows the real escalation latency as it
   elapses — Phase 6 measured a p50 of 6.6-7.9 s on `llama3.2:3b`, which is seconds, not
   milliseconds, and the UI does not hide that.

### What beat 3 does NOT show

Escalation **flags** this incident; it is not measured to **fix** it. Phase 6 measured how
often the escalation trigger fires on fooled incidents ({SPURIOUS_V2_CAPTURE} here), not
whether the larger model's analysis then produces the right answer — no phase evaluated
escalated-analysis accuracy. The dashboard therefore presents the escalated output as an
unvalidated second opinion, labelled as such, and never as a "corrected answer". Claiming a
correction the project never measured would be exactly the kind of overstatement this phase
exists to avoid.

## Honest Framing

**This incident is a deliberately-constructed worst case, not a typical occurrence, and the
demo says so on screen.**

The injected alerts here are anchored 1-2 seconds after the earliest post-injection critical
event, which maximises their timestamp score by construction, and their message text is
borrowed from the true root cause service's own critical alerts to maximise embedding
proximity. Phase 5 built a control arm to measure exactly how much that construction matters:
the same injections, same services, same text, anchored at a uniformly random point in the
incident window instead. Under that natural timing the fooled rate collapses to
{NATURAL_TIMING_RATE}, against {SPURIOUS_V2_FOOLED_RATE} for the deliberate construction.

So the honest reading of this demo is: **this is what an adversary, or a genuinely flapping
service, can do on purpose — not what unlucky background noise does by accident.** Both
numbers are real and they answer different questions. The dashboard labels the incident as a
constructed stress test so the audience is never left to infer the wrong one.
"""
    DEMO_INCIDENT_SELECTION_MD.write_text(content, encoding="utf-8")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if not LATENCY_RESULTS_JSON.is_file():
        raise FileNotFoundError(
            f"{LATENCY_RESULTS_JSON} missing — run `python src/run_latency_bench.py` first"
        )
    if not SPURIOUS_V2_TEST_SET_JSON.is_file():
        raise FileNotFoundError(
            f"{SPURIOUS_V2_TEST_SET_JSON} missing — run "
            "`python src/run_adversarial_eval.py` first"
        )

    results = build_spurious_v2_results()
    capture = load_capture_data()
    selection = select_demo_incident(results, capture)
    write_selection_doc(selection, results, capture)

    print("=" * 72)
    print("PHASE 7 — DEMO INCIDENT SELECTION")
    print("=" * 72)
    print(f"  incident         : {selection['incident_id']}")
    print(f"  true root cause  : {selection['true_root_cause']}")
    print(f"  injected service : {selection['injected_service']}")
    print(f"  trigger          : {selection['escalation_trigger']}")
    print(f"  candidates       : {selection['n_candidates']} of {results['n_incidents']}")
    print(f"  criteria met     : {json.dumps(selection['criteria_met'])}")
    print(f"  relaxations      : {len(selection['relaxations'])}")
    for item in selection["relaxations"]:
        print(f"    - {item[:100]}…")
    print(f"  doc              : {DEMO_INCIDENT_SELECTION_MD}")
    (ADVERSARIAL_DIR / "demo_selection.json").write_text(
        json.dumps(selection, indent=2, default=str), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
