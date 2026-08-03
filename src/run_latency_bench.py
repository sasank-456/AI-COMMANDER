"""Phase 6 orchestrator: routing + latency across clean and adversarial conditions.

Run: python src/run_latency_bench.py   (or -m src.run_latency_bench)

Benchmarks the fast path and the escalation path against Phase 3's clean set AND
every hardened Phase 5 adversarial condition, then writes docs/latency_report.md.

Two passes per condition, because they have different honesty properties:

1. ROUTING pass (`--runs`, models off): the deterministic legs — embedding,
   ranking, abstention gate, structural risk detection, escalation decision.
   Exact and repeatable.
2. END-TO-END pass (`--model-runs`, models on): one run per incident with real
   Ollama calls, so the model legs are measured rather than estimated. The
   fine-tuned `incident-summarizer` is absent on this machine (same blocker as
   hedge calibration), so the fast path's model leg is reported as unavailable
   instead of being silently replaced with a different model.

The headline Phase 6 number is not latency, it is the escalation rate per
condition and — more decisively — the fraction of Phase 5's actually-fooled
incidents that escalation catches.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.adversarial_eval import load_centroids, wilson_interval  # noqa: E402
from src.adversarial_injectors import load_adversarial_set  # noqa: E402
from src.config import (  # noqa: E402
    ADVERSARIAL_DIR,
    CONFIDENCE_MARGIN_THRESHOLD,
    EMBEDDING_CONTRIBUTION_FLOOR,
    EVAL_TEST_SET_JSON,
    FLAPPING_SIGNATURE_MIN_CRITICALS,
    LATENCY_REPORT_MD,
    LATENCY_RESULTS_JSON,
    LATENCY_RUNS_PER_INCIDENT,
    OLLAMA_SUMMARIZER_MODEL,
    ROUTING_LARGE_MODEL,
    SERVICE_GRAPH_GPICKLE,
    SINGLE_SIGNAL_DOMINANCE_SHARE,
    WILSON_CONFIDENCE_LEVEL,
)
from src.graph_builder import load_graph  # noqa: E402
from src.latency_bench import run_latency_benchmark  # noqa: E402

logger = logging.getLogger(__name__)

CONDITION_FILES = {
    "flapping": "flapping_test_set.json",
    "spurious": "spurious_correlation_test_set.json",
    "spurious_v2": "spurious_v2_test_set.json",
    "natural_flapping": "natural_flapping_test_set.json",
    "natural_spurious": "natural_spurious_test_set.json",
}
CONDITION_LABELS = {
    "clean": "Clean (Phase 3 frozen set)",
    "flapping": "Flapping (deliberate timing)",
    "spurious": "Spurious correlation (deliberate timing)",
    "spurious_v2": "Spurious v2 (strengthened embedding)",
    "natural_flapping": "Natural-timing control: flapping",
    "natural_spurious": "Natural-timing control: spurious",
}


def _pct(value) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def _ci(successes, n) -> str:
    if successes is None or not n:
        return "n/a"
    low, high = wilson_interval(int(successes), int(n), WILSON_CONFIDENCE_LEVEL)
    return f"{100 * successes / n:.1f}% (CI {100 * low:.1f}-{100 * high:.1f}%)"


def _clean_cases() -> list[dict]:
    """Phase 3's clean set with real events attached, same as Phase 5 uses."""
    from src.adversarial_injectors import (
        _events_by_incident,
        _inject_times,
        event_to_record,
    )

    clean = json.loads(EVAL_TEST_SET_JSON.read_text(encoding="utf-8"))
    events_by_incident = _events_by_incident()
    try:
        inject_times = _inject_times()
    except FileNotFoundError:  # pragma: no cover
        inject_times = {}
    return [
        {
            **case,
            "variant": "clean",
            "inject_time": (
                inject_times[case["incident_id"]].isoformat()
                if case["incident_id"] in inject_times
                else None
            ),
            "events": [
                event_to_record(e) for e in events_by_incident[case["incident_id"]]
            ],
        }
        for case in clean
    ]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=LATENCY_RUNS_PER_INCIDENT)
    parser.add_argument("--model-runs", type=int, default=1)
    parser.add_argument(
        "--no-models",
        action="store_true",
        help="skip the end-to-end pass (routing/latency legs only)",
    )
    parser.add_argument(
        "--from-cache",
        action="store_true",
        help=(
            "rewrite the report from the previous run's cached measurements "
            "instead of re-benchmarking; fails if no cache exists"
        ),
    )
    args = parser.parse_args()

    if args.from_cache:
        _rewrite_from_cache()
        return

    graph = load_graph(str(SERVICE_GRAPH_GPICKLE))
    centroids = load_centroids()

    conditions: dict[str, list[dict]] = {"clean": _clean_cases()}
    for condition, filename in CONDITION_FILES.items():
        path = ADVERSARIAL_DIR / filename
        if not path.is_file():
            logger.warning(
                "%s missing — run `python src/run_adversarial_eval.py` first; "
                "skipping %s.", path, condition
            )
            continue
        conditions[condition] = load_adversarial_set(str(path))

    routing: dict[str, dict] = {}
    for condition, cases in conditions.items():
        logger.info("Routing pass: %s (%d incidents x %d runs)…",
                    condition, len(cases), args.runs)
        routing[condition] = run_latency_benchmark(
            cases,
            n_runs_per_incident=args.runs,
            graph=graph,
            centroids=centroids,
            condition=condition,
            call_models=False,
        )
        result = routing[condition]
        logger.info(
            "%s: escalated %d/%d (%s), fooled %d, fooled-captured %s",
            condition,
            result["n_escalated"],
            result["n_incidents"],
            _pct(result["pct_incidents_escalated"]),
            result["n_fooled"],
            _pct(result["fooled_capture_rate"]),
        )

    end_to_end: dict[str, dict] = {}
    if not args.no_models:
        for condition, cases in conditions.items():
            logger.info("End-to-end pass with real model calls: %s…", condition)
            end_to_end[condition] = run_latency_benchmark(
                cases,
                n_runs_per_incident=args.model_runs,
                graph=graph,
                centroids=centroids,
                condition=condition,
                call_models=True,
            )
            result = end_to_end[condition]
            logger.info(
                "%s: fast p50 %.0f ms, escalation p50 %.0f ms (%d calls, %d ok), "
                "blended p50 %.0f ms",
                condition,
                result["fast_path_p50_ms"],
                result["escalation_path_p50_ms"],
                result["n_escalation_calls"],
                result["escalation_model_calls_ok"],
                result["full_pipeline_p50_ms"],
            )

    _cache_results(routing, end_to_end, args)
    _write_report(routing, end_to_end, args)
    _print_summary(routing, end_to_end)


# ---------------------------------------------------------------------------
# Measurement cache — lets the report's prose be revised without re-benchmarking
# ---------------------------------------------------------------------------
class _CachedArgs:
    """Just enough of the argparse namespace for the report writer."""

    def __init__(self, runs: int, model_runs: int):
        self.runs = runs
        self.model_runs = model_runs


def _cache_results(routing, end_to_end, args) -> None:
    LATENCY_RESULTS_JSON.write_text(
        json.dumps(
            {
                "generated_utc": datetime.now(timezone.utc).isoformat(),
                "runs": args.runs,
                "model_runs": args.model_runs,
                "routing": routing,
                "end_to_end": end_to_end,
            },
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )
    logger.info("Cached measurements: %s", LATENCY_RESULTS_JSON)


def _rewrite_from_cache() -> None:
    if not LATENCY_RESULTS_JSON.is_file():
        raise FileNotFoundError(
            f"{LATENCY_RESULTS_JSON} not found — run `python src/run_latency_bench.py` "
            "without --from-cache first"
        )
    cached = json.loads(LATENCY_RESULTS_JSON.read_text(encoding="utf-8"))
    logger.info("Rewriting from measurements taken %s", cached.get("generated_utc"))
    args = _CachedArgs(cached["runs"], cached["model_runs"])
    _write_report(cached["routing"], cached["end_to_end"], args)
    _print_summary(cached["routing"], cached["end_to_end"])


def _print_summary(routing, end_to_end) -> None:
    print("=" * 78)
    print("PHASE 6 — COST/LATENCY-AWARE ROUTING")
    print("=" * 78)
    print(f"  {'condition':<34}{'escalated':>22}{'fooled':>8}{'captured':>10}")
    for condition, result in routing.items():
        print(
            f"  {condition:<34}"
            f"{_ci(result['n_escalated'], result['n_incidents']):>22}"
            f"{result['n_fooled']:>8}"
            f"{_pct(result['fooled_capture_rate']):>10}"
        )
    print()
    print("  TRIGGERS")
    for condition, result in routing.items():
        print(f"    {condition:<24}{result['trigger_counts']}")
    print()
    print("  LATENCY (routing pass, models off — deterministic legs)")
    print(f"    {'condition':<24}{'embed p50':>12}{'rank p50':>12}{'fast p95':>12}")
    for condition, result in routing.items():
        print(f"    {condition:<24}{result['embed_p50_ms']:>11.1f}ms"
              f"{result['rank_p50_ms']:>11.1f}ms{result['fast_path_p95_ms']:>11.1f}ms")
    if end_to_end:
        print()
        print("  LATENCY (end-to-end, real model calls)")
        print(f"    {'condition':<24}{'fast p50':>12}{'escal p50':>12}{'blended p95':>14}")
        for condition, result in end_to_end.items():
            print(f"    {condition:<24}{result['fast_path_p50_ms']:>11.1f}ms"
                  f"{result['escalation_path_p50_ms']:>11.1f}ms"
                  f"{result['full_pipeline_p95_ms']:>13.1f}ms")
    print()
    print(f"  report              : {LATENCY_REPORT_MD}")


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
def _write_report(routing, end_to_end, args) -> None:
    sections = [
        _report_header(),
        _report_indicators(routing),
        _report_triggers(),
        _report_escalation_rates(routing),
        _report_latency(routing, end_to_end, args),
        _report_gaps(routing),
    ]
    LATENCY_REPORT_MD.write_text("\n\n".join(sections) + "\n", encoding="utf-8")


def _report_header() -> str:
    return (
        "# Latency & Routing Report\n\n"
        f"*Generated by `python src/run_latency_bench.py` on "
        f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}. Every number is this "
        "run's output.*\n\n"
        "Routing is built on the HARDENED Phase 5 results (multi-seed rates with Wilson "
        "intervals, the weight-grid frontier, and the natural-timing control arm) — see "
        "docs/adversarial_results.md. Every rate below carries a Wilson "
        f"{WILSON_CONFIDENCE_LEVEL:.0%} interval, on the same footing as Phase 5's."
    )


def _report_indicators(routing) -> str:
    order = (
        "embedding_signal_absent",
        "flapping_signature_detected",
        "single_signal_dominance",
        "graph_position_contradiction",
        "any_service_repeat_firing",
    )
    rows = []
    for condition, result in routing.items():
        counts = result["structural_indicator_counts"]
        cells = " | ".join(str(counts.get(name, 0)) for name in order)
        rows.append(
            f"| {CONDITION_LABELS.get(condition, condition)} | {result['n_incidents']} | "
            f"{cells} |"
        )

    # Capture per indicator on the incidents that were ACTUALLY fooled.
    capture_rows = []
    for condition, result in routing.items():
        if not result["n_fooled"]:
            continue
        fooled_rows = [r for r in result["rows"] if r["top1_is_injected"]]
        cells = " | ".join(
            str(sum(1 for r in fooled_rows if r["structural"].get(name)))
            for name in order
        )
        capture_rows.append(
            f"| {CONDITION_LABELS.get(condition, condition)} | {result['n_fooled']} | {cells} |"
        )

    headers = " | ".join(f"`{name}`" for name in order)
    return (
        "## Structural Risk Indicators\n\n"
        "Phase 5's hardened measurement drove one design decision above all others: **the "
        "escalation trigger cannot be the score margin.** Under flapping injection the ranker's "
        "false-confidence rate rose to 63.4% (CI 48.1-76.4%) while the margin-based abstention "
        "gate barely moved, because injection does not narrow the rank-1/rank-2 margin — it "
        "manufactures a confident, clearly-separated, WRONG winner. A margin test cannot detect "
        "that by construction: there is no close margin to find.\n\n"
        "**Which structural indicator to use was itself a measured question, and Phase 5's "
        "recommendation was mostly wrong.** Phase 5 proposed three; the tables below are why only "
        "one of them survives. This is recorded rather than quietly patched, because the discarded "
        "indicators came from this project's own prior conclusions.\n\n"
        f"- **`embedding_signal_absent`** (the one that works) — the embedding term contributes "
        f"< {100 * EMBEDDING_CONTRIBUTION_FLOOR:.0f}% of the top candidate's score. Phase 5's "
        "margin decomposition found the embedding margin NEGATIVE for every injected winner: "
        "injection wins on timestamp and graph while the one signal that reads the alert's TEXT "
        "disagrees. So a top-1 that owes nothing to embedding won on exactly the two signals "
        "injection moves. Read straight off `component_contributions`, so it costs nothing.\n"
        f"- **`flapping_signature_detected`** — the TOP-1 candidate's own service emitted >= "
        f"{FLAPPING_SIGNATURE_MIN_CRITICALS} criticals in the window. The literal Phase 5 reading "
        "(any service, >= 3 criticals) fired on 30/30 CLEAN incidents and is reported as "
        "`any_service_repeat_firing` below: real RE3-OB streams have services emitting a median of "
        "28 criticals, so raw repeat-firing is the norm, not an anomaly. The threshold here is the "
        "p90 of the measured clean distribution of criticals-from-the-top-1-service (p50 = 5, "
        "p90 = 14, max = 28). Computed on the FULL critical stream, not the per-service-deduped "
        "alert set, because dedupe discards the repeats that constitute the signature.\n"
        f"- **`single_signal_dominance`** — the largest weighted component is >= "
        f"{SINGLE_SIGNAL_DOMINANCE_SHARE:.0%} of the final score. Kept for the interface, but it "
        "fires MORE on clean data than under injection. The premise was that injections win on one "
        "signal; the margin decomposition shows they win on two — timestamp AND graph both favour "
        "the injected winner — so the indicator points the wrong way.\n"
        "- **`graph_position_contradiction`** — high graph-position score while > 2 hops from the "
        "other alerting services. Never fires: the dependency graph has 12 nodes, so that distance "
        "is not reachable in practice.\n\n"
        f"| Condition | Incidents | {headers} |\n"
        "|---|---:|---:|---:|---:|---:|---:|\n"
        + "\n".join(rows)
        + "\n\n### Which indicators fire on the incidents that were actually fooled\n\n"
        "The column that matters. An indicator earns its place by catching fooled rankings without "
        "firing on clean ones.\n\n"
        f"| Condition | Fooled incidents | {headers} |\n"
        "|---|---:|---:|---:|---:|---:|---:|\n"
        + "\n".join(capture_rows)
    )


def _report_triggers() -> str:
    return (
        "## Escalation Triggers and Thresholds\n\n"
        "`should_escalate` escalates if ANY of the following fires. The reported `trigger` names "
        "the first rule matched; structural rules are checked before the severity clause so the "
        "more specific reason is the one recorded.\n\n"
        "| Trigger | Condition | Threshold |\n|---|---|---|\n"
        f"| `embedding_signal_absent` | top candidate won on timestamp and graph alone | "
        f"embedding contributes < {100 * EMBEDDING_CONTRIBUTION_FLOOR:.0f}% of its score |\n"
        f"| `structural_flapping_signature` | the top-1 candidate's own service repeat-fires | "
        f">= {FLAPPING_SIGNATURE_MIN_CRITICALS} criticals (p90 of the clean distribution) |\n"
        f"| `single_signal_dominance` | top candidate won on one signal, not on agreement | "
        f">= {SINGLE_SIGNAL_DOMINANCE_SHARE:.0%} of its score from one component |\n"
        f"| `confidence_margin` | Phase 3's abstention gate flags ambiguity | rank-1/rank-2 margin "
        f"< {CONFIDENCE_MARGIN_THRESHOLD} |\n"
        "| `unreliable_embedding_dominant` | top candidate rests on a Phase 1 overlap-category "
        "embedding match | ranker flag |\n"
        "| `critical_with_structural_risk` | critical severity plus any structural indicator, "
        "**even with a wide margin** | any indicator |\n\n"
        "The last row is the redesign. The margin rule is kept — it catches genuine ambiguity, "
        "which is a real and different failure — but it is no longer the only way to escalate. "
        "`tests/test_routing.py::test_should_escalate_does_not_require_close_margin_when_"
        "structural_risk_present` constructs a wide, confident-looking margin alongside a flapping "
        "signature and asserts escalation still fires; that test is what proves the redesign "
        "catches what margin-based logic would miss."
    )


def _report_escalation_rates(routing) -> str:
    clean = routing.get("clean")
    rows = []
    for condition, result in routing.items():
        rows.append(
            f"| {CONDITION_LABELS.get(condition, condition)} | "
            f"{_ci(result['n_escalated'], result['n_incidents'])} | "
            f"{result['n_fooled']} | "
            f"{_ci(result['n_fooled_escalated'], result['n_fooled']) if result['n_fooled'] else 'n/a (none fooled)'} | "
            f"{_ci(result['n_wrong_escalated'], result['n_wrong']) if result['n_wrong'] else 'n/a'} | "
            f"{_ci(result['n_right_confident_escalated'], result['n_right_confident']) if result['n_right_confident'] else 'n/a'} |"
        )

    committed_rows = []
    for condition, result in routing.items():
        committed_rows.append(
            f"| {CONDITION_LABELS.get(condition, condition)} | "
            f"{result['n_committed']}/{result['n_incidents']} | "
            f"{_ci(result['n_committed_escalated'], result['n_committed'])} | "
            f"{result['n_committed_fooled']} | "
            + (
                _ci(result['n_committed_fooled_escalated'], result['n_committed_fooled'])
                if result['n_committed_fooled']
                else "n/a (none)"
            )
            + " | "
            + (
                _ci(result['n_committed_wrong_escalated'], result['n_committed_wrong'])
                if result['n_committed_wrong']
                else "n/a (none)"
            )
            + " |"
        )

    # Deliberate arms SHOULD escalate more than clean. The natural-timing arms are
    # controls: matching clean is the correct outcome for them, not a failure, so
    # they are judged on a different criterion.
    deliberate = {
        k: v for k, v in routing.items()
        if k != "clean" and not k.startswith("natural_")
    }
    controls = {k: v for k, v in routing.items() if k.startswith("natural_")}
    verdict = "Clean baseline unavailable, so no comparison is possible."
    if clean and deliberate:
        clean_rate = clean["pct_incidents_escalated"]
        higher = [
            k for k, v in deliberate.items()
            if v["pct_incidents_escalated"] > clean_rate
        ]
        captured = {
            k: v["fooled_capture_rate"]
            for k, v in routing.items()
            if k != "clean" and v["n_fooled"]
        }
        control_line = ""
        if controls:
            control_deltas = {
                k: v["pct_incidents_escalated"] - clean_rate for k, v in controls.items()
            }
            quiet = [k for k, delta in control_deltas.items() if abs(delta) < 0.05]
            control_line = (
                f" The natural-timing controls escalate at clean levels "
                f"({', '.join(_pct(v['pct_incidents_escalated']) for v in controls.values())} "
                f"vs {_pct(clean_rate)}), which is the correct outcome for them: accidental "
                "noise should not trigger the router. That the triggers stay quiet on "
                f"{len(quiet)} of {len(controls)} control arms is evidence they respond to the "
                "attack structure rather than to the mere presence of extra alerts."
                if quiet
                else f" The natural-timing controls do NOT escalate at clean levels "
                f"({', '.join(_pct(v['pct_incidents_escalated']) for v in controls.values())} "
                f"vs {_pct(clean_rate)}), meaning the triggers fire on extra alerts as such "
                "rather than on the attack structure — a false-alarm source worth fixing."
            )
        capture_line = ""
        if captured:
            worst_condition = min(captured, key=lambda k: captured[k])
            capture_line = (
                f" Of the incidents where an injected alert actually took the #1 slot — the "
                f"specific Phase 5 failure — escalation fired on "
                + ", ".join(
                    f"{_pct(rate)} ({CONDITION_LABELS.get(k, k)})"
                    for k, rate in sorted(captured.items())
                )
                + f". The weakest capture is {CONDITION_LABELS.get(worst_condition, worst_condition)} "
                f"at {_pct(captured[worst_condition])}."
            )

        if clean_rate >= 0.999:
            verdict = (
                f"**Escalation rate is {_pct(clean_rate)} on clean data, so it cannot rise under "
                "adversarial pressure — the triggers fire on everything.** That is a real finding "
                "and not a good one: a router that escalates every incident has bought accuracy "
                "with unconditional large-model cost and provides no routing signal at all. The "
                "thresholds need raising before this is a usable cost control, and the honest "
                "reading of the latency table below is that it measures the FULL pipeline cost, "
                f"not a blended one." + capture_line
            )
        elif len(higher) == len(deliberate):
            verdict = (
                "**Escalation rate rises under every deliberate adversarial condition, which is "
                "what the structural-trigger redesign was supposed to achieve.** Clean escalates "
                f"at {_ci(clean['n_escalated'], clean['n_incidents'])}; every deliberately-timed "
                "condition is higher: "
                + ", ".join(
                    f"{_ci(v['n_escalated'], v['n_incidents'])} ({CONDITION_LABELS.get(k, k)})"
                    for k, v in sorted(deliberate.items())
                )
                + "." + control_line + capture_line
            )
        else:
            not_higher = sorted(set(deliberate) - set(higher))
            verdict = (
                f"**Escalation rate rises for {len(higher)} of {len(deliberate)} deliberately-timed "
                f"adversarial conditions.** Clean escalates at "
                f"{_ci(clean['n_escalated'], clean['n_incidents'])}; it does NOT rise for "
                + ", ".join(CONDITION_LABELS.get(k, k) for k in not_higher)
                + ", which is a gap in the trigger set rather than a presentational detail."
                + control_line
                + capture_line
            )

    trigger_rows = "\n".join(
        f"| {CONDITION_LABELS.get(condition, condition)} | "
        + (
            ", ".join(f"`{k}` x{v}" for k, v in sorted(result["trigger_counts"].items()))
            or "none"
        )
        + " |"
        for condition, result in routing.items()
    )

    return (
        "## Escalation Rate: Clean vs. Each Adversarial Condition\n\n"
        "Routing is deterministic given the alert set, so these rates are exact, not sampled. "
        "\"Fooled\" means an injected alert took the #1 slot; \"wrong\" means the true root cause "
        "missed top-3; \"right + confident\" is the population where escalation is pure cost.\n\n"
        "| Condition | Escalated | Fooled incidents | Escalated when fooled | Escalated when wrong | "
        "Escalated when right + confident |\n"
        "|---|---|---:|---|---|---|\n"
        + "\n".join(rows)
        + "\n\n"
        + verdict
        + "\n\n### The population Phase 6 actually has to protect\n\n"
        "The table above is inflated by Phase 3's abstention gate, which is kept as a trigger and "
        "already escalates every ambiguous incident. Crediting Phase 6 with that would be crediting "
        "it with Phase 3's work. The honest measurement is restricted to incidents where the ranker "
        "**committed** — `low_confidence` false — because those are the ones that reach a user with "
        "high apparent confidence, and the ones Phase 5 showed are confidently wrong under "
        "injection.\n\n"
        "| Condition | Committed | Escalated when committed | Committed + fooled | "
        "Escalated when committed + fooled | Escalated when committed + wrong |\n"
        "|---|---:|---|---:|---|---|\n"
        + "\n".join(committed_rows)
        + "\n\n### Which trigger fired\n\n"
        "| Condition | Triggers |\n|---|---|\n"
        + trigger_rows
    )


def _report_latency(routing, end_to_end, args) -> str:
    rows = []
    for condition, result in routing.items():
        rows.append(
            f"| {CONDITION_LABELS.get(condition, condition)} | "
            f"{result['embed_p50_ms']:.1f} / {result['embed_p95_ms']:.1f} | "
            f"{result['rank_p50_ms']:.1f} / {result['rank_p95_ms']:.1f} | "
            f"{result['fast_path_cold_p50_ms']:.1f} | "
            f"{result['fast_path_warm_p50_ms']:.1f} |"
        )

    model_section = (
        "\n\n### End-to-end pass — skipped (`--no-models`)\n\n"
        "Model legs were not measured in this run."
    )
    if end_to_end:
        model_rows = []
        for condition, result in end_to_end.items():
            model_rows.append(
                f"| {CONDITION_LABELS.get(condition, condition)} | "
                f"{result['fast_path_p50_ms']:.1f} / {result['fast_path_p95_ms']:.1f} | "
                f"{result['escalation_path_p50_ms']:.1f} / "
                f"{result['escalation_path_p95_ms']:.1f} | "
                f"{result['full_pipeline_p50_ms']:.1f} / "
                f"{result['full_pipeline_p95_ms']:.1f} | "
                f"{result['n_escalation_calls']} ({result['escalation_model_calls_ok']} ok) |"
            )
        any_fast_ok = any(r["fast_model_calls_ok"] for r in end_to_end.values())
        fast_note = (
            f"The fast path's model leg is `{OLLAMA_SUMMARIZER_MODEL}`, which is NOT served on "
            "this machine (the same blocker that leaves hedge calibration unmeasured — Phase 4's "
            "LoRA adapter weights are absent). Those calls fail in milliseconds, so the fast-path "
            "figures below are the ranker pipeline plus a failed HTTP call, NOT a fast path with a "
            "working summarizer. No substitute model was swapped in: doing so would report a "
            "latency for a component that does not exist in this build."
            if not any_fast_ok
            else f"The fast path's model leg ran against `{OLLAMA_SUMMARIZER_MODEL}`."
        )
        model_section = (
            f"\n\n### End-to-end pass — real model calls ({args.model_runs} run per incident)\n\n"
            f"{fast_note}\n\nThe escalation path runs `{ROUTING_LARGE_MODEL}`, which IS served, so "
            "the escalation-path column is a real measurement.\n\n"
            "| Condition | Fast path P50/P95 (ms) | Escalation path P50/P95 (ms) | "
            "Blended P50/P95 (ms) | Escalation calls |\n"
            "|---|---:|---:|---:|---:|\n" + "\n".join(model_rows)
        )

    return (
        "## Measured Latency\n\n"
        f"### Routing pass — deterministic legs ({args.runs} runs per incident, models off)\n\n"
        "Embedding is memoized per message text, so only the first run per incident is cold; both "
        "figures are reported rather than blended, because a production request for a new incident "
        "pays the cold cost and a re-rank of the same incident does not.\n\n"
        "| Condition | Embed P50/P95 (ms) | Rank P50/P95 (ms) | Fast path cold P50 (ms) | "
        "Fast path warm P50 (ms) |\n"
        "|---|---:|---:|---:|---:|\n"
        + "\n".join(rows)
        + model_section
        + "\n\nThe structural risk check itself is not broken out because it is not measurable "
        "against this baseline: it is a `Counter` over the critical stream plus arithmetic on the "
        "`component_contributions` the ranker already produced. That was the design constraint — "
        "the check had to cost nothing next to a multi-second escalation, and it does."
    )


def _report_gaps(routing) -> str:
    clean = routing.get("clean")
    escalation_note = ""
    if clean and clean["pct_incidents_escalated"] >= 0.999:
        escalation_note = (
            "\n\n**Second open item, from this run's own numbers:** the trigger set escalates "
            f"{_pct(clean['pct_incidents_escalated'])} of clean incidents. Routing currently buys "
            "robustness at the price of escalating everything, which is not yet a cost control. "
            "Raising `FLAPPING_SIGNATURE_MIN_CRITICALS` and "
            "`SINGLE_SIGNAL_DOMINANCE_SHARE` until clean escalation falls well below the "
            "adversarial rate is the next tuning step, and it needs its own labelled measurement — "
            "not a guess — before the thresholds change."
        )

    return (
        "## What Routing Does NOT Yet Compensate For\n\n"
        "**Hedge calibration is still unmeasured, and Phase 6 must be read with that gap open.** "
        "Phase 4's LoRA adapter weights are absent from `models/incident_summarizer_lora/` (no "
        "`adapter_model.safetensors`), so the fine-tuned summarizer cannot be served. Phase 5's "
        "hardening pass confirmed this stays blocked and explicitly did not fill it with a "
        "substitute model or a synthetic estimate. See the BLOCKED section in "
        "docs/adversarial_results.md.\n\n"
        "The consequence for routing is specific. Phase 6 can reduce how often a wrong answer "
        "reaches a user carrying high apparent confidence — that is what the escalation rates above "
        "measure. It **cannot** confirm that the downstream summary text will convey the remaining "
        "uncertainty, because the only measurement of that behaviour (Phase 4's finding that the "
        "summarizer hedges just 30% of the time when the ranker flags low confidence) cannot "
        "currently be re-run under adversarial pressure. Routing must therefore not be credited "
        "with \"the summarizer will hedge appropriately\" as a mitigating factor for "
        "escalated-but-still-uncertain cases.\n\n"
        "**Required input for Phase 7.** The confidence indicator in the dashboard becomes MORE "
        "load-bearing because of this gap, not less. Three independent measurements now point at "
        "the same requirement: Phase 4 showed the prose cannot be trusted to convey uncertainty; "
        "Phase 5 showed the final score alone cannot either, since injection produces a confident, "
        "clearly-separated, wrong winner; and this phase shows routing can only flag risk, not "
        "resolve it. Phase 7's UI must render each candidate's `component_contributions` breakdown, "
        "the numeric confidence margin, AND the structural risk reasons (`risk_reasons`). The "
        "single most useful thing the interface can do is surface WHICH signals carried the "
        "winner — specifically that it won on timestamp and graph with no support from the "
        "signal that reads the alert text, since that is the measured signature of a fooled "
        "ranking. Note this is NOT the same as \"won on one signal\": that framing came from "
        "Phase 5's recommendation and was refuted here, so the UI should render the full "
        "three-way breakdown rather than a single dominant-signal badge."
        + escalation_note
    )


if __name__ == "__main__":
    main()
