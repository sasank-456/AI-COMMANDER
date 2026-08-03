"""Fine-tune dataset construction for the incident summarizer.

DATA PROVENANCE (user-approved design): all 30 real incidents are frozen
in Phase 3's eval test set and are therefore off-limits for fine-tuning.
Training data is SYNTHETIC incidents built from real project artifacts:
the real service dependency graph (fault propagation follows real edges,
callee -> caller, per Phase 2's validated direction), real message
templates from the dataset, and — critically — the REAL Phase 2 ranker
run on every synthetic incident, so confidence flags in the training
data have the ranker's authentic distribution, not invented labels.

THE most important construction rule (spec-mandated): confidence_framing
in training targets derives ONLY from the ranker's own flags
(low_confidence, dominant_signal_is_unreliable_embedding) — NEVER from
whether the ranker happened to be right on that example. Framing from
correctness would teach the model to be confidently wrong on unseen
cases with the same flag pattern.
"""

import json
import logging
import random
from datetime import datetime, timedelta, timezone

from src.config import (
    DEFAULT_SEED,
    EVAL_TEST_SET_JSON,
    FINETUNE_DIR,
    FINETUNE_TRAIN_FRAC,
    FINETUNE_VAL_FRAC,
    FRAMING_CONFIDENT,
    FRAMING_HEDGED,
    SUMMARY_INPUT_TOP_ALERTS,
    SYNTHETIC_FAULT_TYPES,
    SYNTHETIC_INCIDENT_COUNT,
)
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)

T0 = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)  # synthetic epoch

# Message templates lifted from real RE3-OB telemetry shapes.
_FAULT_MESSAGES = {
    "cpu_spike": 'container-cpu-usage-seconds-total = {v:.3f} (robust z={z:.1f})',
    "memory_leak": 'container-memory-working-set-bytes = {v:.3e} (robust z={z:.1f})',
    "connection_refused": "rpc error: code = Unavailable desc = connection refused to {svc}",
    "timeout_cascade": "context deadline exceeded calling {svc} after 5000ms",
    "deploy_regression": "panic: nil pointer dereference in handler (build {v:.0f})",
}
_PROPAGATED_MESSAGES = (
    "rpc error: code = Unavailable desc = upstream connect error to {svc}",
    "request to {svc} failed: context deadline exceeded",
    "retry budget exhausted calling {svc}",
)
_FAULT_ACTIONS = {
    "cpu_spike": "check {svc} CPU throttling and recent load; scale or cap the offender",
    "memory_leak": "inspect {svc} heap growth; restart the pod and capture a heap dump first",
    "connection_refused": "verify {svc} is listening and its service/port config is intact",
    "timeout_cascade": "raise timeouts is wrong — find {svc}'s slow dependency and fix that",
    "deploy_regression": "roll back {svc} to the previous build",
}


# ---------------------------------------------------------------------------
# Synthetic incident generation (real graph, real ranker)
# ---------------------------------------------------------------------------
def generate_synthetic_incidents(
    service_graph,
    n_incidents: int = SYNTHETIC_INCIDENT_COUNT,
    seed: int = DEFAULT_SEED,
) -> list[dict]:
    """Seeded synthetic incidents: root cause service + fault type,
    alerts propagated to real graph ancestors (callers) with jitter,
    plus unrelated noise alerts. Returns
    {incident_id, root_cause, fault_type, alerts: list[IncidentEvent]}."""
    import networkx as nx

    rng = random.Random(seed)
    services = sorted(service_graph.nodes)
    incidents = []
    for i in range(n_incidents):
        root = rng.choice(services)
        fault = rng.choice(SYNTHETIC_FAULT_TYPES)
        incident_id = f"synthetic_{fault}_{root}_{i:04d}"
        t0 = T0 + timedelta(hours=i)

        alerts: list[IncidentEvent] = []
        # Root alert: earliest, critical.
        v, z = rng.uniform(0.5, 300), rng.uniform(6, 150)
        alerts.append(
            IncidentEvent(
                timestamp=t0,
                service=root,
                signal_type="metric" if fault in ("cpu_spike", "memory_leak") else "log",
                severity="critical",
                message=_FAULT_MESSAGES[fault].format(v=v, z=z, svc=root),
                metric_value=v if fault in ("cpu_spike", "memory_leak") else None,
                incident_id=incident_id,
                ground_truth_root_cause=root,
            )
        )
        # Propagation: failures surface at CALLERS (ancestors), delayed.
        ancestors = sorted(nx.ancestors(service_graph, root))
        rng.shuffle(ancestors)
        for j, caller in enumerate(ancestors[: rng.randint(1, max(1, len(ancestors)))]):
            delay = rng.uniform(2, 60) * (j + 1)
            # ~15% of the time telemetry lag inverts arrival order (the
            # real adservice_f3_1 case) so the model sees realistic noise.
            if rng.random() < 0.15:
                delay = -rng.uniform(1, 20)
            alerts.append(
                IncidentEvent(
                    timestamp=t0 + timedelta(seconds=delay),
                    service=caller,
                    signal_type="log",
                    severity=rng.choice(["critical", "critical", "warning"]),
                    message=rng.choice(_PROPAGATED_MESSAGES).format(svc=root),
                    incident_id=incident_id,
                    ground_truth_root_cause=root,
                )
            )
        # ~40% of incidents get a "confuser": an unrelated service with a
        # near-simultaneous critical alert — mirrors the real dataset's
        # ambiguous cases (Phase 3 measured 60% ranker abstention on real
        # incidents; without confusers synthetic incidents came out far
        # too clean, only 10% hedged).
        noise_pool = [s for s in services if s != root and s not in ancestors]
        if noise_pool and rng.random() < 0.4:
            confuser = rng.choice(noise_pool)
            confuser_fault = rng.choice(SYNTHETIC_FAULT_TYPES)
            cv, cz = rng.uniform(0.5, 300), rng.uniform(6, 150)
            alerts.append(
                IncidentEvent(
                    timestamp=t0 + timedelta(seconds=rng.uniform(-5, 10)),
                    service=confuser,
                    signal_type="metric" if confuser_fault in ("cpu_spike", "memory_leak") else "log",
                    severity="critical",
                    message=_FAULT_MESSAGES[confuser_fault].format(v=cv, z=cz, svc=confuser),
                    metric_value=cv if confuser_fault in ("cpu_spike", "memory_leak") else None,
                    incident_id=incident_id,
                    ground_truth_root_cause=root,
                )
            )
        # Unrelated noise services (warning-level background anomalies).
        for noise_svc in rng.sample(noise_pool, k=min(len(noise_pool), rng.randint(1, 5))):
            alerts.append(
                IncidentEvent(
                    timestamp=t0 + timedelta(seconds=rng.uniform(-120, 300)),
                    service=noise_svc,
                    signal_type="metric",
                    severity="warning",
                    message=f"container-cpu-usage-seconds-total = {rng.uniform(0.1, 2):.3f} "
                    f"(robust z={rng.uniform(3, 5):.1f})",
                    metric_value=rng.uniform(0.1, 2),
                    incident_id=incident_id,
                    ground_truth_root_cause=root,
                )
            )
        incidents.append(
            {
                "incident_id": incident_id,
                "root_cause": root,
                "fault_type": fault,
                "alerts": alerts,
            }
        )
    return incidents


# ---------------------------------------------------------------------------
# (input, target) construction
# ---------------------------------------------------------------------------
def build_summary_input(
    incident_id: str,
    events: list[IncidentEvent],
    ranker_output: dict,
) -> str:
    """Bounded model input: top-K alerts by ranker score with component
    breakdowns, a count of the rest, and the ranker's confidence signals
    (the model conditions its language on these — that is the point)."""
    ranking = ranker_output["ranking"]
    confidence = ranker_output["confidence"]
    top = ranking[:SUMMARY_INPUT_TOP_ALERTS]
    remaining = len(ranking) - len(top)

    lines = [f"INCIDENT {incident_id}", "RANKED ALERTS (top candidates first):"]
    for r in top:
        lines.append(
            f"  #{r['rank']} {r['service']} score={r['final_score']:.3f} "
            f"(emb={r['embedding_score']:.2f}{'!unreliable' if not r['embedding_reliable'] else ''} "
            f"ts={r['timestamp_score']:.2f} graph={r['graph_score']:.2f})"
        )
    if remaining > 0:
        lines.append(f"  (+{remaining} more lower-ranked alerts omitted)")
    lines.append("RANKER CONFIDENCE SIGNALS:")
    lines.append(f"  confidence_margin={confidence['confidence']:.3f}")
    lines.append(f"  low_confidence={confidence['low_confidence']}")
    top_flag = ranking[0].get("dominant_signal_is_unreliable_embedding", False)
    lines.append(f"  dominant_signal_is_unreliable_embedding={top_flag}")
    lines.append(f"  reason: {confidence['reason']}")
    return "\n".join(lines)


def _fault_type_from_incident(incident_id: str) -> str:
    for fault in SYNTHETIC_FAULT_TYPES:
        if f"_{fault}_" in incident_id:
            return fault
    return "connection_refused"  # default template for non-synthetic ids


def build_target_summary(
    incident_id: str,
    ranker_output: dict,
    ground_truth_root_cause: str,
    ranker_was_correct: bool,
) -> dict:
    """Target structured summary.

    confidence_framing derives ONLY from the ranker's flags — the
    ranker_was_correct argument is deliberately unused for framing (and
    everything else): using it would leak ground-truth correctness into
    the confidence language and teach false confidence on future cases
    with identical flags. It stays in the signature for the explicit
    regression test that proves it has no effect.
    """
    ranking = ranker_output["ranking"]
    confidence = ranker_output["confidence"]
    top = ranking[0]
    hedged = confidence["low_confidence"] or top.get(
        "dominant_signal_is_unreliable_embedding", False
    )
    framing = FRAMING_HEDGED if hedged else FRAMING_CONFIDENT

    alerting_services = []
    for r in ranking:
        if r["service"] not in alerting_services:
            alerting_services.append(r["service"])
    fault = _fault_type_from_incident(incident_id)

    what_broke = (
        f"{top['service']} — {fault.replace('_', ' ')} "
        f"(top-ranked at {top['final_score']:.2f}; "
        f"signals: emb {top['embedding_score']:.2f}, ts {top['timestamp_score']:.2f}, "
        f"graph {top['graph_score']:.2f})"
    )
    if hedged and len(ranking) > 1:
        what_broke += f"; runner-up candidate: {ranking[1]['service']}"

    blast_radius = (
        f"{len(alerting_services)} services alerting: "
        f"{', '.join(alerting_services[:6])}"
        + ("…" if len(alerting_services) > 6 else "")
    )

    action = _FAULT_ACTIONS[fault].format(svc=top["service"])
    if hedged and len(ranking) > 1:
        action = (
            f"{action}; confidence is low — also check {ranking[1]['service']} "
            "before committing to a fix"
        )

    return {
        "what_broke": what_broke,
        "blast_radius": blast_radius,
        "suggested_next_action": action,
        "confidence_framing": framing,
    }


SYSTEM_PROMPT = (
    "You are an incident summarizer for on-call engineers. Given ranked "
    "alerts and the ranker's confidence signals, produce a JSON object with "
    'keys "what_broke", "blast_radius", "suggested_next_action", '
    '"confidence_framing". Match your language to the confidence signals: '
    "hedge explicitly when low_confidence or unreliable-embedding flags are "
    "set; state the cause plainly only when the ranker is confident."
)


def build_finetune_dataset(
    all_incidents: list[dict],
    ranker_outputs_by_incident: dict,
    train_frac: float = FINETUNE_TRAIN_FRAC,
    val_frac: float = FINETUNE_VAL_FRAC,
    seed: int = DEFAULT_SEED,
) -> dict:
    """Build chat-format (input, target) pairs, excluding — and asserting
    the exclusion of — every incident_id in Phase 3's frozen eval set.
    Writes train/val/test jsonl; returns split counts + example stats."""
    frozen_ids: set[str] = set()
    if EVAL_TEST_SET_JSON.is_file():
        frozen = json.loads(EVAL_TEST_SET_JSON.read_text(encoding="utf-8"))
        frozen_ids = {c["incident_id"] for c in frozen}

    usable = [i for i in all_incidents if i["incident_id"] not in frozen_ids]
    leaked = [i["incident_id"] for i in all_incidents if i["incident_id"] in frozen_ids]
    if leaked:
        raise ValueError(
            f"{len(leaked)} incidents overlap Phase 3's frozen eval set "
            f"(e.g. {leaked[:3]}) — refusing to build fine-tune data with leakage."
        )

    examples = []
    hedged_count = 0
    for inc in usable:
        iid = inc["incident_id"]
        ranker_output = ranker_outputs_by_incident[iid]
        input_text = build_summary_input(iid, inc["alerts"], ranker_output)
        ranker_was_correct = (
            ranker_output["ranking"][0]["service"] == inc["root_cause"]
        )
        target = build_target_summary(iid, ranker_output, inc["root_cause"], ranker_was_correct)
        if target["confidence_framing"] == FRAMING_HEDGED:
            hedged_count += 1
        examples.append(
            {
                "incident_id": iid,
                "ranker_was_correct": ranker_was_correct,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": input_text},
                    {"role": "assistant", "content": json.dumps(target)},
                ],
            }
        )

    rng = random.Random(seed)
    rng.shuffle(examples)
    n = len(examples)
    n_train = int(n * train_frac)
    n_val = int(n * val_frac)
    splits = {
        "train": examples[:n_train],
        "val": examples[n_train : n_train + n_val],
        "test": examples[n_train + n_val :],
    }

    FINETUNE_DIR.mkdir(parents=True, exist_ok=True)
    for name, rows in splits.items():
        path = FINETUNE_DIR / f"{name}.jsonl"
        with open(path, "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")
        logger.info("Wrote %d examples -> %s", len(rows), path)

    stats = {
        "n_total": n,
        "n_train": len(splits["train"]),
        "n_val": len(splits["val"]),
        "n_test": len(splits["test"]),
        "hedged_fraction": hedged_count / n if n else 0.0,
        "frozen_ids_checked": len(frozen_ids),
    }
    logger.info("Dataset stats: %s", stats)
    return stats


def _main() -> None:
    """CLI: generate synthetic incidents, run the REAL ranker on each,
    build and write the fine-tune dataset."""
    from src.centroids import load_centroids
    from src.config import SERVICE_GRAPH_GPICKLE
    from src.embeddings import event_id, load_embedding_model
    from src.graph_builder import load_graph
    from src.ranker import compute_confidence, rank_incident

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    graph = load_graph(str(SERVICE_GRAPH_GPICKLE))
    centroids = load_centroids()
    model = load_embedding_model()

    incidents = generate_synthetic_incidents(graph)
    logger.info("Generated %d synthetic incidents", len(incidents))

    # Embed all synthetic alert messages in one batch (fast, local).
    all_alerts = [a for inc in incidents for a in inc["alerts"]]
    texts = sorted({a.message for a in all_alerts})
    vectors = model.encode(texts, batch_size=256, convert_to_numpy=True)
    vec_by_text = dict(zip(texts, vectors))
    embeddings = {event_id(a): vec_by_text[a.message].tolist() for a in all_alerts}

    ranker_outputs = {}
    for inc in incidents:
        ranking = rank_incident(inc["alerts"], embeddings, centroids, graph)
        ranker_outputs[inc["incident_id"]] = {
            "ranking": ranking,
            "confidence": compute_confidence(ranking),
        }

    stats = build_finetune_dataset(incidents, ranker_outputs)
    correct = sum(
        1
        for inc in incidents
        if ranker_outputs[inc["incident_id"]]["ranking"][0]["service"] == inc["root_cause"]
    )
    print("=" * 70)
    print("finetune dataset summary")
    print("=" * 70)
    print(f"  incidents        : {stats['n_total']} synthetic")
    print(f"  splits           : train {stats['n_train']} / val {stats['n_val']} / test {stats['n_test']}")
    print(f"  hedged targets   : {stats['hedged_fraction']:.1%} (driven by real ranker flags)")
    print(f"  ranker top-1 acc : {correct}/{len(incidents)} on synthetic incidents")
    print(f"  frozen ids checked: {stats['frozen_ids_checked']} (zero overlap enforced)")


if __name__ == "__main__":
    _main()
