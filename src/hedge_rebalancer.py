"""Phase 4b: oversample hedge-required training examples.

Hypothesis under test: Phase 4's weak hedge-calibration (3/10) is a data
imbalance problem (~29% hedge-required in train), not a model/rank
limitation. This module audits the real distribution on disk, generates
additional AMBIGUITY-ENGINEERED synthetic incidents (id prefix
"synthetic-v2-amb_" — provenance-distinguishable from Phase 4's pool),
keeps only those the REAL ranker actually flags as hedge-required, and
writes the rebalanced train/val splits.

Self-leakage guard: new examples must not collide with Phase 4's val or
test splits (same-generator incidents could otherwise leak into v2
training), in addition to the Phase 3 frozen-eval check.
"""

import json
import logging
import random
from datetime import timedelta

from src.config import (
    DEFAULT_SEED,
    EVAL_TEST_SET_JSON,
    FINETUNE_TEST_JSONL,
    FINETUNE_VAL_JSONL,
    SYNTHETIC_FAULT_TYPES,
    TARGET_HEDGE_COUNT,
)
from src.finetune_data_builder import (
    _FAULT_MESSAGES,
    _PROPAGATED_MESSAGES,
    SYSTEM_PROMPT,
    T0,
    build_summary_input,
    build_target_summary,
)
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)


def _input_is_hedge_required(input_text: str) -> bool:
    return (
        "low_confidence=True" in input_text
        or "dominant_signal_is_unreliable_embedding=True" in input_text
    )


def audit_hedge_distribution(train_path: str) -> dict:
    """Re-derive the hedge/non-hedge split from the actual file on disk
    (never trust a prior report's number without recounting)."""
    hedge = total = 0
    with open(train_path, encoding="utf-8") as f:
        for line in f:
            ex = json.loads(line)
            total += 1
            if _input_is_hedge_required(ex["messages"][1]["content"]):
                hedge += 1
    return {
        "total_examples": total,
        "hedge_required_count": hedge,
        "hedge_required_pct": hedge / total if total else 0.0,
        "non_hedge_count": total - hedge,
    }


def generate_ambiguous_incidents(
    service_graph,
    n_incidents: int,
    seed: int = DEFAULT_SEED,
) -> list[dict]:
    """Synthetic incidents deliberately engineered for ranker ambiguity:
    every incident gets 1-2 confuser services with near-simultaneous
    critical alerts and overlapping propagation, so the real ranker's
    margin collapses and low_confidence fires. Same message templates and
    graph as Phase 4's pool; id prefix 'synthetic-v2-amb_' marks the
    provenance."""
    rng = random.Random(seed)
    services = sorted(service_graph.nodes)
    incidents = []
    for i in range(n_incidents):
        root = rng.choice(services)
        fault = rng.choice(SYNTHETIC_FAULT_TYPES)
        incident_id = f"synthetic-v2-amb_{fault}_{root}_{i:04d}"
        t0 = T0 + timedelta(hours=5000 + i)  # disjoint time range from Phase 4 pool

        alerts: list[IncidentEvent] = []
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
        # 1-2 confusers, always, nearly simultaneous with the root alert —
        # AND each confuser gets its own propagation story (alerts naming
        # it as the failing dependency), so the ranker faces two complete,
        # competing causal narratives. A bare confuser alert alone rarely
        # collapses the margin because the graph signal (weight 0.65 after
        # Phase 3 tuning) still cleanly separates the true root.
        pool = [s for s in services if s != root]
        for confuser in rng.sample(pool, k=min(len(pool), rng.randint(1, 2))):
            cfault = rng.choice(SYNTHETIC_FAULT_TYPES)
            cv, cz = rng.uniform(0.5, 300), rng.uniform(6, 150)
            alerts.append(
                IncidentEvent(
                    timestamp=t0 + timedelta(seconds=rng.uniform(-3, 3)),
                    service=confuser,
                    signal_type="metric" if cfault in ("cpu_spike", "memory_leak") else "log",
                    severity="critical",
                    message=_FAULT_MESSAGES[cfault].format(v=cv, z=cz, svc=confuser),
                    metric_value=cv if cfault in ("cpu_spike", "memory_leak") else None,
                    incident_id=incident_id,
                    ground_truth_root_cause=root,
                )
            )
            confuser_pool = [s for s in services if s not in (root, confuser)]
            for caller in rng.sample(confuser_pool, k=min(len(confuser_pool), rng.randint(1, 2))):
                alerts.append(
                    IncidentEvent(
                        timestamp=t0 + timedelta(seconds=rng.uniform(1, 40)),
                        service=caller,
                        signal_type="log",
                        severity="critical",
                        message=rng.choice(_PROPAGATED_MESSAGES).format(svc=confuser),
                        incident_id=incident_id,
                        ground_truth_root_cause=root,
                    )
                )
        # Light propagation noise pointing at the true root.
        for j, caller in enumerate(rng.sample(pool, k=min(len(pool), rng.randint(1, 3)))):
            alerts.append(
                IncidentEvent(
                    timestamp=t0 + timedelta(seconds=rng.uniform(1, 45)),
                    service=caller,
                    signal_type="log",
                    severity=rng.choice(["critical", "warning"]),
                    message=rng.choice(_PROPAGATED_MESSAGES).format(svc=root),
                    incident_id=incident_id,
                    ground_truth_root_cause=root,
                )
            )
        incidents.append(
            {"incident_id": incident_id, "root_cause": root, "fault_type": fault, "alerts": alerts}
        )
    return incidents


def generate_additional_hedge_examples(
    source_incidents: list[dict],
    ranker_outputs_by_incident: dict,
    target_hedge_count: int = TARGET_HEDGE_COUNT,
    seed: int = DEFAULT_SEED,
) -> list[dict]:
    """Build chat-format examples ONLY for incidents whose REAL ranker
    output is hedge-flagged, up to target_hedge_count. If the source pool
    yields fewer, returns what exists and logs the shortfall (path (b)) —
    never pads with duplicates."""
    examples = []
    for inc in source_incidents:
        if len(examples) >= target_hedge_count:
            break
        iid = inc["incident_id"]
        out = ranker_outputs_by_incident[iid]
        top_flag = out["ranking"][0].get("dominant_signal_is_unreliable_embedding", False)
        if not (out["confidence"]["low_confidence"] or top_flag):
            continue
        input_text = build_summary_input(iid, inc["alerts"], out)
        if not _input_is_hedge_required(input_text):
            continue  # defense in depth: the INPUT text must carry the flag
        target = build_target_summary(
            iid, out, inc["root_cause"],
            out["ranking"][0]["service"] == inc["root_cause"],
        )
        examples.append(
            {
                "incident_id": iid,
                "ranker_was_correct": out["ranking"][0]["service"] == inc["root_cause"],
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": input_text},
                    {"role": "assistant", "content": json.dumps(target)},
                ],
            }
        )
    if len(examples) < target_hedge_count:
        logger.warning(
            "Hedge shortfall: %d/%d available from source pool — reported, not padded.",
            len(examples),
            target_hedge_count,
        )
    return examples


def build_rebalanced_dataset(
    original_train_path: str,
    additional_hedge_examples: list[dict],
    output_path: str,
    seed: int = DEFAULT_SEED,
) -> dict:
    """Original train + new hedge examples, deterministically shuffled.

    Leakage checks on the COMBINED set: (1) Phase 3's frozen real-incident
    eval set; (2) Phase 4's own val/test splits (self-leakage through the
    shared synthetic generator). Raises on any hit."""
    with open(original_train_path, encoding="utf-8") as f:
        combined = [json.loads(line) for line in f]
    combined.extend(additional_hedge_examples)

    frozen_ids = {
        c["incident_id"] for c in json.loads(EVAL_TEST_SET_JSON.read_text(encoding="utf-8"))
    }
    held_out_ids = set()
    for path in (FINETUNE_VAL_JSONL, FINETUNE_TEST_JSONL):
        with open(path, encoding="utf-8") as f:
            held_out_ids |= {json.loads(line)["incident_id"] for line in f}

    combined_ids = [ex["incident_id"] for ex in combined]
    leaked_frozen = frozen_ids.intersection(combined_ids)
    if leaked_frozen:
        raise ValueError(f"Phase 3 frozen eval incidents leaked into v2 train: {sorted(leaked_frozen)[:5]}")
    leaked_self = held_out_ids.intersection(combined_ids)
    if leaked_self:
        raise ValueError(f"Phase 4 val/test incidents leaked into v2 train: {sorted(leaked_self)[:5]}")

    rng = random.Random(seed)
    rng.shuffle(combined)
    with open(output_path, "w", encoding="utf-8") as f:
        for ex in combined:
            f.write(json.dumps(ex) + "\n")

    hedge = sum(
        1 for ex in combined if _input_is_hedge_required(ex["messages"][1]["content"])
    )
    total = len(combined)
    stats = {
        "total_examples": total,
        "hedge_required_count": hedge,
        "hedge_required_pct": hedge / total if total else 0.0,
        "non_hedge_count": total - hedge,
    }
    logger.info("Rebalanced dataset -> %s: %s", output_path, stats)
    return stats
