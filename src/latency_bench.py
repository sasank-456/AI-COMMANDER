"""Phase 6 latency benchmark.

Two paths are measured. The FAST path is the ranker plus the fine-tuned 0.5B
summarizer — what every incident gets. The ESCALATION path re-analyses the top-2
candidates with a larger local model, and only runs when `should_escalate` says
so. The number that decides whether the Phase 6 redesign works is not latency,
it is the escalation RATE per condition: structural triggers are supposed to
fire much more often under adversarial pressure than on clean data, and this
module measures whether they do.

Latency legs are reported separately (embedding / ranking / model) because they
have different honesty properties: the ranker leg is deterministic, the
embedding leg is memoized per message text so only the first run per incident is
cold, and the model leg depends on which Ollama models are actually served.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import networkx as nx

from src.adversarial_eval import embeddings_for_alerts
from src.adversarial_injectors import event_from_record
from src.config import (
    EVAL_MAX_ALERTS_PER_INCIDENT,
    EVAL_TEST_SET_JSON,
    LATENCY_RUNS_PER_INCIDENT,
    OLLAMA_SUMMARIZER_MODEL,
    ROUTING_ESCALATION_TIMEOUT_S,
    ROUTING_FAST_TIMEOUT_S,
    ROUTING_LARGE_MODEL,
    SERVICE_GRAPH_GPICKLE,
)
from src.ranker import compute_confidence, rank_incident, select_alerts
from src.routing import detect_structural_risk_indicators, should_escalate
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, round((pct / 100) * (len(ordered) - 1)))
    return ordered[index]


def _default_graph() -> nx.DiGraph:
    from src.graph_builder import load_graph

    return load_graph(str(SERVICE_GRAPH_GPICKLE))


def _events_for_case(case: dict) -> list[IncidentEvent]:
    """Every event for the incident: adversarial records carry their own."""
    if "events" in case:
        return [event_from_record(r) for r in case["events"]]
    from src.adversarial_injectors import _events_by_incident

    return _events_by_incident()[case["incident_id"]]


def _alerts_for_case(case: dict) -> tuple[list[IncidentEvent], list[IncidentEvent]]:
    """(ranked alert set, full critical stream).

    The ranker sees the per-service-deduped set Phase 3 defined. Structural risk
    detection sees the FULL post-injection critical stream, because the flapping
    signature lives exactly in the repeated events dedupe throws away.
    """
    from datetime import datetime

    events = _events_for_case(case)
    inject_time = case.get("inject_time")
    after = datetime.fromisoformat(inject_time) if inject_time else None
    alerts = select_alerts(events, EVAL_MAX_ALERTS_PER_INCIDENT, after=after)
    stream = [
        e
        for e in events
        if e.severity == "critical" and (after is None or e.timestamp >= after)
    ]
    return alerts, stream


def _format_summary_input(ranking: list[dict], confidence: dict) -> str:
    lines = ["RANKED ALERTS (top candidates first):"]
    for row in ranking[:5]:
        lines.append(
            f"  #{row['rank']} {row['service']} score={row['final_score']:.3f} "
            f"(emb={row['embedding_score']} ts={row['timestamp_score']} graph={row['graph_score']})"
        )
    lines.append("RANKER CONFIDENCE SIGNALS:")
    lines.append(f"  confidence_margin={confidence.get('confidence', 0.0):.3f}")
    lines.append(f"  low_confidence={confidence.get('low_confidence')}")
    lines.append(f"  reason: {confidence.get('reason', '')}")
    return "\n".join(lines)


def fast_path_triage(
    alerts: list[IncidentEvent],
    small_model_name: str = OLLAMA_SUMMARIZER_MODEL,
    graph: nx.DiGraph | None = None,
    centroids: dict | None = None,
    call_model: bool = True,
) -> dict:
    """Embed -> rank -> abstention gate -> small-model summary, timed per leg.

    A model failure is captured in the returned summary rather than hidden, and
    `model_available` records whether the model leg actually ran, so a missing
    `incident-summarizer` cannot be mistaken for a fast pipeline.
    """
    from src.adversarial_eval import load_centroids

    graph = graph if graph is not None else _default_graph()
    centroids = centroids or load_centroids()

    start = time.perf_counter()
    embeddings = embeddings_for_alerts(alerts)
    embed_ms = (time.perf_counter() - start) * 1000

    rank_start = time.perf_counter()
    ranking = rank_incident(alerts, embeddings, centroids, graph)
    confidence = compute_confidence(ranking)
    rank_ms = (time.perf_counter() - rank_start) * 1000

    summary: dict = {}
    model_ms = 0.0
    model_available = False
    if call_model:
        from src.summarizer_inference import generate_via_ollama

        model_start = time.perf_counter()
        try:
            summary = generate_via_ollama(
                _format_summary_input(ranking, confidence),
                model_name=small_model_name,
                timeout_s=ROUTING_FAST_TIMEOUT_S,
            )
            model_available = "_error" not in summary
        except Exception as exc:
            summary = {"_error": str(exc), "confidence_framing": ""}
        model_ms = (time.perf_counter() - model_start) * 1000

    return {
        "ranking": ranking,
        "confidence": confidence,
        "summary": summary,
        "elapsed_ms": (time.perf_counter() - start) * 1000,
        "embed_ms": embed_ms,
        "rank_ms": rank_ms,
        "model_ms": model_ms,
        "model_available": model_available,
        "alerts": alerts,
    }


def escalation_path_analysis(
    alerts: list[IncidentEvent],
    top2_candidates: list[dict],
    large_model_name: str = ROUTING_LARGE_MODEL,
) -> dict:
    """Larger-model comparison of the top-2 candidates, using ranker evidence only."""
    from src.summarizer_inference import generate_via_ollama

    start = time.perf_counter()
    prompt = (
        "Compare these two candidate root causes using only the supplied ranker evidence.\n"
        f"Incident has {len(alerts)} alerting services.\n"
        + "\n".join(
            f"#{row['rank']} {row['service']}: score={row['final_score']:.3f}, "
            f"embedding={row['embedding_score']}, timestamp={row['timestamp_score']}, "
            f"graph={row['graph_score']}"
            for row in top2_candidates[:2]
        )
    )
    try:
        # force_json because the escalation model is a stock Ollama model with no
        # Modelfile system prompt — without this it is never told the output
        # contract and its prose is parsed as JSON, yielding _parse_error on
        # every escalation. The fine-tuned summarizer path does not use this.
        analysis = generate_via_ollama(
            prompt,
            model_name=large_model_name,
            timeout_s=ROUTING_ESCALATION_TIMEOUT_S,
            force_json=True,
        )
        available = "_error" not in analysis
    except Exception as exc:
        analysis = {"_error": str(exc), "confidence_framing": "escalation unavailable"}
        available = False
    return {
        "analysis": analysis,
        "elapsed_ms": (time.perf_counter() - start) * 1000,
        "n_candidates_analyzed": min(2, len(top2_candidates)),
        "model_available": available,
    }


def run_latency_benchmark(
    test_incidents: list[dict],
    n_runs_per_incident: int = LATENCY_RUNS_PER_INCIDENT,
    small_model_name: str = OLLAMA_SUMMARIZER_MODEL,
    large_model_name: str = ROUTING_LARGE_MODEL,
    graph: nx.DiGraph | None = None,
    centroids: dict | None = None,
    condition: str = "clean",
    call_models: bool = True,
) -> dict:
    """Route + time every incident in one condition.

    Routing is deterministic given the alert set, so `n_runs_per_incident`
    affects latency percentiles only — the escalation decision is taken once per
    incident and reused, which also keeps the large-model call count honest.
    """
    from src.adversarial_eval import load_centroids

    graph = graph if graph is not None else _default_graph()
    centroids = centroids or load_centroids()

    fast_times: list[float] = []
    cold_fast_times: list[float] = []
    warm_fast_times: list[float] = []
    embed_times: list[float] = []
    rank_times: list[float] = []
    escalation_times: list[float] = []
    full_times: list[float] = []
    escalated = 0
    triggers: dict[str, int] = {}
    indicator_counts = {
        "embedding_signal_absent": 0,
        "flapping_signature_detected": 0,
        "single_signal_dominance": 0,
        "graph_position_contradiction": 0,
        "any_service_repeat_firing": 0,
    }
    rows: list[dict] = []
    fast_model_ok = 0
    escalation_model_ok = 0

    for case in test_incidents:
        alerts, stream = _alerts_for_case(case)
        if not alerts:
            logger.warning("No alerts for %s; skipped.", case["incident_id"])
            continue

        route: dict | None = None
        structural: dict | None = None
        case_fast_total = 0.0
        for run_index in range(n_runs_per_incident):
            fast = fast_path_triage(
                alerts,
                small_model_name=small_model_name,
                graph=graph,
                centroids=centroids,
                call_model=call_models,
            )
            fast_times.append(fast["elapsed_ms"])
            embed_times.append(fast["embed_ms"])
            rank_times.append(fast["rank_ms"])
            (cold_fast_times if run_index == 0 else warm_fast_times).append(
                fast["elapsed_ms"]
            )
            fast_model_ok += int(fast["model_available"])
            case_fast_total = fast["elapsed_ms"]

            if route is None:
                structural = detect_structural_risk_indicators(
                    stream, fast, service_graph=graph
                )
                route = should_escalate(
                    fast,
                    structural,
                    severity="critical" if stream else "warning",
                )

            total = fast["elapsed_ms"]
            if route["escalate"] and call_models:
                escalation = escalation_path_analysis(
                    alerts, fast["ranking"][:2], large_model_name
                )
                escalation_times.append(escalation["elapsed_ms"])
                escalation_model_ok += int(escalation["model_available"])
                total += escalation["elapsed_ms"]
            full_times.append(total)

        assert route is not None and structural is not None
        escalated += int(route["escalate"])
        if route["escalate"]:
            triggers[route["trigger"]] = triggers.get(route["trigger"], 0) + 1
        for name in indicator_counts:
            indicator_counts[name] += int(bool(structural.get(name)))

        # Whether routing actually catches the failure Phase 5 measured, not just
        # whether it fires more often. `top1_is_injected` is the Phase 5 headline
        # failure; `top3_hit` says whether the ranking was usable at all.
        from src.adversarial_injectors import is_injected_event
        from src.embeddings import event_id
        from src.eval_metrics import top3_services

        injected_ids = {event_id(a) for a in alerts if is_injected_event(a)}
        top1_is_injected = fast["ranking"][0]["alert_id"] in injected_ids
        top3_hit = case.get("true_root_cause") in top3_services(fast["ranking"])

        rows.append(
            {
                "incident_id": case["incident_id"],
                "true_root_cause": case.get("true_root_cause"),
                "top1_service": fast["ranking"][0]["service"],
                "top1_is_injected": top1_is_injected,
                "top3_hit": top3_hit,
                "confidence_margin": fast["confidence"]["confidence"],
                "low_confidence": fast["confidence"]["low_confidence"],
                "escalate": route["escalate"],
                "trigger": route["trigger"],
                "structural": {k: structural.get(k) for k in indicator_counts},
                "dominant_signal": structural.get("dominant_signal"),
                "dominance_share": structural.get("dominance_share"),
                "fast_ms": case_fast_total,
            }
        )

    n = len(rows)
    fooled = [r for r in rows if r["top1_is_injected"]]
    wrong = [r for r in rows if not r["top3_hit"]]
    right_and_confident = [
        r for r in rows if r["top3_hit"] and not r["low_confidence"]
    ]
    # The population Phase 6 exists to protect: incidents the ranker COMMITTED
    # on. Phase 3's abstention gate already escalates the ambiguous ones, so
    # measuring over all incidents would credit Phase 6 with Phase 3's work.
    committed = [r for r in rows if not r["low_confidence"]]
    committed_fooled = [r for r in committed if r["top1_is_injected"]]
    committed_wrong = [r for r in committed if not r["top3_hit"]]
    return {
        "condition": condition,
        "n_committed": len(committed),
        "n_committed_escalated": sum(1 for r in committed if r["escalate"]),
        "committed_escalation_rate": (
            sum(1 for r in committed if r["escalate"]) / len(committed)
            if committed
            else None
        ),
        "n_committed_fooled": len(committed_fooled),
        "n_committed_fooled_escalated": sum(
            1 for r in committed_fooled if r["escalate"]
        ),
        "n_committed_wrong": len(committed_wrong),
        "n_committed_wrong_escalated": sum(1 for r in committed_wrong if r["escalate"]),
        # Did routing catch the specific failure Phase 5 measured?
        "n_fooled": len(fooled),
        "n_fooled_escalated": sum(1 for r in fooled if r["escalate"]),
        "fooled_capture_rate": (
            sum(1 for r in fooled if r["escalate"]) / len(fooled) if fooled else None
        ),
        "n_wrong": len(wrong),
        "n_wrong_escalated": sum(1 for r in wrong if r["escalate"]),
        "wrong_capture_rate": (
            sum(1 for r in wrong if r["escalate"]) / len(wrong) if wrong else None
        ),
        "n_right_confident": len(right_and_confident),
        "n_right_confident_escalated": sum(
            1 for r in right_and_confident if r["escalate"]
        ),
        "fast_path_p50_ms": _percentile(fast_times, 50),
        "fast_path_p95_ms": _percentile(fast_times, 95),
        "fast_path_cold_p50_ms": _percentile(cold_fast_times, 50),
        "fast_path_warm_p50_ms": _percentile(warm_fast_times, 50),
        "embed_p50_ms": _percentile(embed_times, 50),
        "embed_p95_ms": _percentile(embed_times, 95),
        "rank_p50_ms": _percentile(rank_times, 50),
        "rank_p95_ms": _percentile(rank_times, 95),
        "escalation_path_p50_ms": _percentile(escalation_times, 50),
        "escalation_path_p95_ms": _percentile(escalation_times, 95),
        "full_pipeline_p50_ms": _percentile(full_times, 50),
        "full_pipeline_p95_ms": _percentile(full_times, 95),
        "pct_incidents_escalated": escalated / n if n else 0.0,
        "n_escalated": escalated,
        "trigger_counts": triggers,
        "structural_indicator_counts": indicator_counts,
        "n_incidents": n,
        "n_runs_per_incident": n_runs_per_incident,
        "n_escalation_calls": len(escalation_times),
        "fast_model_calls_ok": fast_model_ok,
        "escalation_model_calls_ok": escalation_model_ok,
        "rows": rows,
    }


def load_default_test_incidents(limit: int | None = None) -> list[dict]:
    incidents = json.loads(Path(EVAL_TEST_SET_JSON).read_text(encoding="utf-8"))
    return incidents[:limit] if limit else incidents
