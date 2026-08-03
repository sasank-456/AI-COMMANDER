"""Phase 7 backend: streams a real incident through the real pipeline.

Run: python src/websocket_server.py   (or -m src.websocket_server)

Nothing here is simulated except the pace of alert arrival. Rankings come from
Phase 2's `rank_incident`, confidence from Phase 3's `compute_confidence`,
escalation from Phase 6's `should_escalate_live`, and the escalation analysis
from a real local `llama3.2:3b` call whose latency is measured with
`time.perf_counter` and reported as measured.

Three honesty rules are enforced in code rather than left to the frontend:

1. **Only live triggers.** `should_escalate_live` can only return one of
   LIVE_ESCALATION_TRIGGERS, and `_escalation_payload` asserts it. The two dead
   indicators Phase 5 proposed can never appear in a client payload.
2. **Escalation latency is never scaled.** The replay speed control divides the
   sleep between alerts only. A 7-second model call is reported as 7 seconds at
   every speed, and the payload carries `speed` so the client can label any
   non-1x playback.
3. **The absent summarizer is reported, not faked.** Phase 4's LoRA adapter
   weights are checked on disk at startup; if they are missing the summary
   payload is `available: false` with a reason, and no substitute model is
   silently used in its place.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi import FastAPI, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402

from src.adversarial_eval import embeddings_for_alerts, load_centroids  # noqa: E402
from src.adversarial_injectors import (  # noqa: E402
    event_from_record,
    is_injected_event,
    load_adversarial_set,
)
from src.config import (  # noqa: E402
    DEMO_SELECTION_JSON,
    EVAL_MAX_ALERTS_PER_INCIDENT,
    LORA_OUTPUT_DIR,
    OLLAMA_SUMMARIZER_MODEL,
    RANKING_WEIGHTS,
    REPLAY_INTERVAL_SECONDS,
    ROUTING_LARGE_MODEL,
    SERVICE_GRAPH_GPICKLE,
    SPURIOUS_V2_TEST_SET_JSON,
    WEBSOCKET_HOST,
    WEBSOCKET_PORT,
)
from src.embeddings import event_id  # noqa: E402
from src.eval_metrics import top3_services  # noqa: E402
from src.graph_builder import load_graph  # noqa: E402
from src.latency_bench import escalation_path_analysis  # noqa: E402
from src.naive_baseline import rank_incident_naive  # noqa: E402
from src.ranker import compute_confidence, rank_incident, select_alerts  # noqa: E402
from src.routing import (  # noqa: E402
    LIVE_ESCALATION_TRIGGERS,
    detect_structural_risk_indicators,
    should_escalate_live,
)

logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Warm the pipeline before the first connection is accepted.

    `_warm_pipeline` is defined further down, once the state loaders it needs
    exist; the name is resolved when this runs, not when it is defined.
    """
    await _warm_pipeline()
    yield


app = FastAPI(title="AI Incident Commander — Phase 7", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # localhost demo only; nothing here is authenticated
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Summarizer availability — checked, never assumed
# ---------------------------------------------------------------------------
def summarizer_status() -> dict:
    """Is Phase 4's fine-tuned summarizer actually usable right now?

    Two independent things must hold: the LoRA adapter weights must exist on
    disk, and the model must be served by Ollama. Either missing means the
    dashboard renders an explicit unavailable state — never placeholder prose,
    and never a different model standing in unlabelled.
    """
    adapter_files = sorted(
        str(p.relative_to(LORA_OUTPUT_DIR.parent))
        for p in LORA_OUTPUT_DIR.rglob("adapter_model.*")
    )
    weights_present = bool(adapter_files)

    served = False
    served_models: list[str] = []
    ollama_error = None
    try:
        import requests

        tags = requests.get("http://localhost:11434/api/tags", timeout=5).json()
        served_models = [m["name"] for m in tags.get("models", [])]
        served = any(OLLAMA_SUMMARIZER_MODEL in name for name in served_models)
    except Exception as exc:  # pragma: no cover - depends on local Ollama
        ollama_error = str(exc)

    available = weights_present and served
    if available:
        reason = None
    elif not weights_present and not served:
        reason = (
            "LoRA adapter not yet trained (Phase 4 gap) — no adapter_model.safetensors "
            f"under {LORA_OUTPUT_DIR.name}/, and '{OLLAMA_SUMMARIZER_MODEL}' is not served "
            "by Ollama. No substitute model has been used in its place, because a different "
            "model's hedging behaviour is not comparable to the fine-tune Phase 4 measured."
        )
    elif not weights_present:
        reason = (
            "LoRA adapter not yet trained (Phase 4 gap) — no adapter_model.safetensors "
            f"under {LORA_OUTPUT_DIR.name}/, so the served model cannot be the Phase 4 "
            "fine-tune."
        )
    else:
        reason = (
            f"Adapter weights are present but '{OLLAMA_SUMMARIZER_MODEL}' is not served by "
            "Ollama — run the export step before the summary panel can populate."
        )

    return {
        "available": available,
        "unavailable_reason": reason,
        "adapter_weights_present": weights_present,
        "adapter_files": adapter_files,
        "model_served": served,
        "served_models": served_models,
        "ollama_error": ollama_error,
        "expected_model": OLLAMA_SUMMARIZER_MODEL,
    }


def summary_payload(alerts, ranking, confidence, incident_id: str) -> dict:
    """The `summary` block. Absent adapter -> explicit unavailable state."""
    status = summarizer_status()
    if not status["available"]:
        return {
            "available": False,
            "content": None,
            "unavailable_reason": status["unavailable_reason"],
        }

    from src.finetune_data_builder import build_summary_input  # pragma: no cover
    from src.summarizer_inference import generate_via_ollama  # pragma: no cover

    try:  # pragma: no cover - only reachable once Phase 4 is unblocked
        content = generate_via_ollama(
            build_summary_input(
                incident_id, alerts, {"ranking": ranking, "confidence": confidence}
            ),
            timeout_s=30,
        )
        if "_error" in content:
            return {
                "available": False,
                "content": None,
                "unavailable_reason": f"Summarizer call failed: {content['_error']}",
            }
        return {"available": True, "content": content, "unavailable_reason": None}
    except Exception as exc:  # pragma: no cover
        return {
            "available": False,
            "content": None,
            "unavailable_reason": f"Summarizer call failed: {exc}",
        }


# ---------------------------------------------------------------------------
# Incident loading
# ---------------------------------------------------------------------------
_STATE: dict = {}


def _state() -> dict:
    """Graph, centroids, and the frozen demo incident — loaded once."""
    if not _STATE:
        _STATE["graph"] = load_graph(str(SERVICE_GRAPH_GPICKLE))
        _STATE["centroids"] = load_centroids()
        _STATE["cases"] = {
            case["incident_id"]: case
            for case in load_adversarial_set(str(SPURIOUS_V2_TEST_SET_JSON))
        }
        _STATE["selection"] = (
            json.loads(DEMO_SELECTION_JSON.read_text(encoding="utf-8"))
            if DEMO_SELECTION_JSON.is_file()
            else None
        )
    return _STATE


async def _warm_pipeline() -> None:
    """Pay the cold-start cost at boot instead of on the first streamed frame.

    Measured before this existed: the first `build_update` of a session took
    ~84 s — loading 175,631 stored vectors out of ChromaDB, then cold-loading
    MiniLM (including HuggingFace Hub cache-validation round trips). That cost is
    unavoidable, but WHERE it is paid is a choice, and paying it on frame one
    means a dashboard that sits blank for a minute and a half in front of whoever
    is watching.

    So it is paid here, before the server accepts a connection, by running the
    real code path once on the demo incident's first alert and discarding the
    result. Warming a different path than the one that serves traffic would only
    move the surprise, not remove it.

    Deliberately non-fatal: a warm-up failure must not stop the server from
    booting, because every downstream consumer already handles a missing artifact
    with an explicit unavailable state. The failure is logged loudly instead.
    """
    import time as _time

    started = _time.perf_counter()
    try:
        state = await asyncio.to_thread(_state)
        case = state["cases"].get((state.get("selection") or {}).get("incident_id"))
        if case is None:
            case = next(iter(state["cases"].values()), None)
        if case is None:
            logger.warning("Warm-up skipped: no demo incident is loaded.")
            return

        alerts, _ = _case_alerts(case)
        if not alerts:
            logger.warning("Warm-up skipped: demo incident has no selected alerts.")
            return

        await asyncio.to_thread(embeddings_for_alerts, alerts[:1])
        logger.info(
            "Pipeline warm: ChromaDB + embedding model ready in %.1fs — the first "
            "streamed frame no longer pays this.",
            _time.perf_counter() - started,
        )
    except Exception as exc:  # pragma: no cover - depends on local artifacts
        logger.warning(
            "Warm-up failed after %.1fs (%s). The server is still up; the cost "
            "moves back to the first streamed frame.",
            _time.perf_counter() - started,
            exc,
        )


def _case_alerts(case: dict):
    events = [event_from_record(r) for r in case["events"]]
    after = (
        datetime.fromisoformat(case["inject_time"]) if case.get("inject_time") else None
    )
    alerts = select_alerts(events, EVAL_MAX_ALERTS_PER_INCIDENT, after=after)
    stream = [
        e
        for e in events
        if e.severity == "critical" and (after is None or e.timestamp >= after)
    ]
    return alerts, stream


def _alert_payload(alert, injected: bool) -> dict:
    return {
        "alert_id": event_id(alert),
        "service": alert.service,
        "severity": alert.severity,
        "signal_type": alert.signal_type,
        "timestamp": alert.timestamp.isoformat(),
        "message": alert.message,
        "is_injected": injected,
    }


def _ranking_payload(ranking: list[dict], injected_ids: set[str]) -> list[dict]:
    """Full per-candidate breakdown — no ranked row is ever a bare number."""
    return [
        {
            "rank": row["rank"],
            "alert_id": row["alert_id"],
            "service": row["service"],
            "final_score": row["final_score"],
            "embedding_score": row["embedding_score"],
            "timestamp_score": row["timestamp_score"],
            "graph_score": row["graph_score"],
            "embedding_matched_category": row.get("embedding_matched_category"),
            "embedding_reliable": row.get("embedding_reliable"),
            "component_contributions": row["component_contributions"],
            "component_weights_used": row.get("component_weights_used"),
            "dominant_signal_is_unreliable_embedding": row[
                "dominant_signal_is_unreliable_embedding"
            ],
            "is_injected": row["alert_id"] in injected_ids,
        }
        for row in ranking
    ]


def _escalation_payload(
    route: dict,
    started_at: float | None,
    latency_ms: float | None,
    result: dict | None,
) -> dict:
    """Escalation block, with the live-trigger guarantee enforced here.

    The assertion is deliberate: if a future change routes a dead indicator into
    this payload, the server fails loudly rather than shipping a discredited
    trigger to a dashboard where it would look like working machinery.
    """
    trigger = route["trigger"] if route["escalate"] else None
    if trigger is not None and trigger not in LIVE_ESCALATION_TRIGGERS:
        raise AssertionError(
            f"refusing to emit non-live escalation trigger {trigger!r}; "
            f"expected one of {LIVE_ESCALATION_TRIGGERS}"
        )
    return {
        "triggered": bool(route["escalate"]),
        "trigger_reason": trigger,
        "trigger_explanation": route["reason"] if route["escalate"] else None,
        "escalation_started_at": started_at,
        "escalation_latency_ms": latency_ms,
        "escalation_result": result,
        "large_model": ROUTING_LARGE_MODEL,
    }


def build_update(
    case: dict,
    alerts: list,
    new_alert,
    elapsed_seconds: float,
    graph,
    centroids: dict,
    escalation_state: dict,
    speed: float,
) -> dict:
    """One `update` frame: rank the alerts seen so far and route them."""
    embeddings = embeddings_for_alerts(alerts)
    causal = rank_incident(alerts, embeddings, centroids, graph)
    naive = rank_incident_naive(alerts, embeddings, centroids)
    confidence = compute_confidence(causal)

    injected_ids = {event_id(a) for a in alerts if is_injected_event(a)}
    ranker_output = {"ranking": causal, "confidence": confidence}
    structural = detect_structural_risk_indicators(
        escalation_state.get("stream", alerts), ranker_output, service_graph=graph
    )
    route = should_escalate_live(ranker_output, structural)

    truth = case.get("true_root_cause")
    return {
        "type": "update",
        "incident_id": case["incident_id"],
        "elapsed_seconds": elapsed_seconds,
        "speed": speed,
        "n_alerts": len(alerts),
        "new_alert": _alert_payload(new_alert, event_id(new_alert) in injected_ids)
        if new_alert is not None
        else None,
        "causal_ranking": _ranking_payload(causal, injected_ids),
        "naive_ranking": _ranking_payload(naive, injected_ids),
        "confidence": {
            "top_candidate_id": confidence["top_candidate_id"],
            "confidence": confidence["confidence"],
            "low_confidence": confidence["low_confidence"],
            "reason": confidence["reason"],
        },
        "escalation": _escalation_payload(
            route,
            escalation_state.get("started_at"),
            escalation_state.get("latency_ms"),
            escalation_state.get("result"),
        ),
        "summary": summary_payload(alerts, causal, confidence, case["incident_id"]),
        "truth": {
            "true_root_cause": truth,
            "causal_top1": causal[0]["service"],
            "naive_top1": naive[0]["service"],
            "causal_top3_hit": truth in top3_services(causal),
            "naive_top3_hit": truth in top3_services(naive),
            "causal_top1_is_injected": causal[0]["alert_id"] in injected_ids,
            "naive_top1_is_injected": naive[0]["alert_id"] in injected_ids,
        },
    }


# ---------------------------------------------------------------------------
# REST: what the dashboard needs before streaming
# ---------------------------------------------------------------------------
@app.get("/api/demo")
def demo_metadata() -> dict:
    """Selected incident, real graph topology, and the summarizer's real status."""
    state = _state()
    graph = state["graph"]
    selection = state["selection"]
    incident_id = (selection or {}).get("incident_id")
    case = state["cases"].get(incident_id) if incident_id else None
    injected_services = sorted(
        {r["service"] for r in case["events"] if r.get("is_injected")}
    ) if case else []

    return {
        "selection": selection,
        "incident_id": incident_id,
        "injected_services": injected_services,
        "summarizer": summarizer_status(),
        "weights": RANKING_WEIGHTS,
        "large_model": ROUTING_LARGE_MODEL,
        "live_triggers": list(LIVE_ESCALATION_TRIGGERS),
        # The real topology, exactly as measured in Phase 0 — 12 nodes, 16 edges.
        # No cosmetic nodes are added to make the picture look busier.
        "graph": {
            "nodes": sorted(str(n) for n in graph.nodes),
            "edges": [
                {
                    "source": str(u),
                    "target": str(v),
                    "provenance": data.get("provenance", "unknown"),
                    "weight": data.get("weight"),
                }
                for u, v, data in graph.edges(data=True)
            ],
            "n_nodes": graph.number_of_nodes(),
            "n_edges": graph.number_of_edges(),
        },
    }


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "summarizer": summarizer_status()["available"]}


# ---------------------------------------------------------------------------
# WebSocket stream
# ---------------------------------------------------------------------------
async def _run_escalation(alerts, ranking) -> dict:
    """Real llama3.2:3b call, off the event loop, with real measured latency."""
    started = time.perf_counter()
    result = await asyncio.to_thread(escalation_path_analysis, alerts, ranking[:2])
    measured_ms = (time.perf_counter() - started) * 1000
    # escalation_path_analysis times the call itself; this outer measurement
    # includes thread hand-off. Both are real; the inner one is reported.
    result["wall_ms"] = measured_ms
    return result


@app.websocket("/ws/incident/{incident_id}")
async def stream_incident(websocket: WebSocket, incident_id: str) -> None:
    """Stream the incident alert by alert through the real pipeline.

    Client may send {"action": "pause"|"resume"|"reset"} and
    {"action": "speed", "value": 1|5|10}. Speed divides the delay between
    alerts ONLY — escalation latency is whatever the local model takes, at every
    speed, and is reported as measured.
    """
    await websocket.accept()
    state = _state()
    case = state["cases"].get(incident_id)
    if case is None:
        await websocket.send_json(
            {"type": "error", "message": f"unknown incident {incident_id!r}"}
        )
        await websocket.close()
        return

    graph, centroids = state["graph"], state["centroids"]
    alerts, stream = _case_alerts(case)
    controls = {"paused": False, "speed": 1.0, "reset": False, "closed": False}

    async def read_controls() -> None:
        try:
            while not controls["closed"]:
                message = await websocket.receive_json()
                action = message.get("action")
                if action == "pause":
                    controls["paused"] = True
                elif action == "resume":
                    controls["paused"] = False
                elif action == "reset":
                    controls["reset"] = True
                elif action == "speed":
                    controls["speed"] = max(1.0, float(message.get("value", 1)))
        except (WebSocketDisconnect, RuntimeError, ValueError):
            controls["closed"] = True

    reader = asyncio.create_task(read_controls())

    try:
        while True:
            controls["reset"] = False
            escalation_state: dict = {
                "started_at": None,
                "latency_ms": None,
                "result": None,
                "stream": [],
            }
            escalation_task: asyncio.Task | None = None
            seen: list = []
            t0 = alerts[0].timestamp if alerts else None

            await websocket.send_json(
                {
                    "type": "start",
                    "incident_id": incident_id,
                    "n_alerts_total": len(alerts),
                    "true_root_cause": case.get("true_root_cause"),
                    "speed": controls["speed"],
                    "summarizer": summarizer_status(),
                }
            )

            for alert in alerts:
                while controls["paused"] and not controls["closed"]:
                    await asyncio.sleep(0.1)
                if controls["closed"] or controls["reset"]:
                    break

                seen.append(alert)
                # Structural detection sees the full critical stream up to this
                # alert's timestamp, not the deduped set — repeats matter.
                escalation_state["stream"] = [
                    e for e in stream if e.timestamp <= alert.timestamp
                ]
                elapsed = (alert.timestamp - t0).total_seconds() if t0 else 0.0

                # Off the event loop, for the same reason `_run_escalation`
                # already does it. build_update is CPU-bound (embedding encode
                # plus the three signal computations), and its FIRST call also
                # cold-loads MiniLM — measured long enough to blow past a
                # standard client's 20 s keepalive and drop the socket on frame
                # one, which is the worst possible moment for a demo. Awaiting a
                # thread keeps the connection answering pings while the work
                # happens.
                #
                # Concurrency note, stated rather than glossed: two simultaneous
                # connections can now run build_update in parallel threads where
                # they previously serialised on the event loop. The only shared
                # mutable state is the embedding memo dict, where a race costs
                # duplicate encoding work, never corruption. This server binds
                # loopback and streams one demo incident, so that is a deliberate
                # trade, not an oversight.
                update = await asyncio.to_thread(
                    build_update,
                    case, seen, alert, elapsed, graph, centroids,
                    escalation_state, controls["speed"],
                )

                # Fire escalation once, the first time a live trigger says so.
                if (
                    update["escalation"]["triggered"]
                    and escalation_task is None
                    and escalation_state["started_at"] is None
                ):
                    escalation_state["started_at"] = time.time()
                    escalation_state["fast_path_snapshot"] = {
                        "top1_service": update["causal_ranking"][0]["service"],
                        "top1_is_injected": update["causal_ranking"][0]["is_injected"],
                        "final_score": update["causal_ranking"][0]["final_score"],
                        "confidence": update["confidence"],
                        "trigger_reason": update["escalation"]["trigger_reason"],
                        "n_alerts": len(seen),
                    }
                    update["escalation"]["escalation_started_at"] = escalation_state[
                        "started_at"
                    ]
                    update["escalation"]["fast_path_snapshot"] = escalation_state[
                        "fast_path_snapshot"
                    ]
                    ranking_for_escalation = [
                        {
                            "rank": row["rank"],
                            "service": row["service"],
                            "final_score": row["final_score"],
                            "embedding_score": row["embedding_score"],
                            "timestamp_score": row["timestamp_score"],
                            "graph_score": row["graph_score"],
                        }
                        for row in update["causal_ranking"]
                    ]
                    escalation_task = asyncio.create_task(
                        _run_escalation(list(seen), ranking_for_escalation)
                    )

                if escalation_state.get("fast_path_snapshot"):
                    update["escalation"]["fast_path_snapshot"] = escalation_state[
                        "fast_path_snapshot"
                    ]
                await websocket.send_json(update)

                # Escalation completed while alerts kept streaming: report the
                # real measured latency the moment it lands.
                if escalation_task is not None and escalation_task.done():
                    escalation_state["result"] = escalation_task.result()
                    escalation_state["latency_ms"] = escalation_state["result"][
                        "elapsed_ms"
                    ]
                    escalation_task = None
                    await websocket.send_json(
                        {
                            "type": "escalation_complete",
                            "incident_id": incident_id,
                            "elapsed_seconds": elapsed,
                            "escalation": {
                                "triggered": True,
                                "trigger_reason": update["escalation"]["trigger_reason"],
                                "trigger_explanation": update["escalation"][
                                    "trigger_explanation"
                                ],
                                "escalation_started_at": escalation_state["started_at"],
                                "escalation_latency_ms": escalation_state["latency_ms"],
                                "escalation_result": escalation_state["result"],
                                "fast_path_snapshot": escalation_state[
                                    "fast_path_snapshot"
                                ],
                                "large_model": ROUTING_LARGE_MODEL,
                            },
                        }
                    )

                await asyncio.sleep(REPLAY_INTERVAL_SECONDS / controls["speed"])

            # Alerts exhausted; wait out any escalation still in flight rather
            # than dropping it — a truncated 7-second call would misreport cost.
            if escalation_task is not None and not controls["closed"]:
                escalation_state["result"] = await escalation_task
                escalation_state["latency_ms"] = escalation_state["result"]["elapsed_ms"]
                await websocket.send_json(
                    {
                        "type": "escalation_complete",
                        "incident_id": incident_id,
                        "escalation": {
                            "triggered": True,
                            "trigger_reason": escalation_state["fast_path_snapshot"][
                                "trigger_reason"
                            ],
                            "escalation_started_at": escalation_state["started_at"],
                            "escalation_latency_ms": escalation_state["latency_ms"],
                            "escalation_result": escalation_state["result"],
                            "fast_path_snapshot": escalation_state["fast_path_snapshot"],
                            "large_model": ROUTING_LARGE_MODEL,
                        },
                    }
                )

            if controls["closed"]:
                break
            await websocket.send_json(
                {"type": "complete", "incident_id": incident_id, "n_alerts": len(seen)}
            )
            if not controls["reset"]:
                break
    except WebSocketDisconnect:
        controls["closed"] = True
    finally:
        controls["closed"] = True
        reader.cancel()


def main() -> None:  # pragma: no cover - CLI
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    status = summarizer_status()
    logger.info(
        "Summarizer available=%s (%s)", status["available"], status["unavailable_reason"]
    )
    uvicorn.run(app, host=WEBSOCKET_HOST, port=WEBSOCKET_PORT)


if __name__ == "__main__":  # pragma: no cover
    main()
