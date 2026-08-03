"""Phase 4b orchestrator: hedge-rebalanced v2 adapter + three-way comparison.

Stages (runnable separately because CPU training is hours long and must
survive session restarts as a detached process):

  python -m src.run_finetune_eval_v2 --build-data   # audit + rebalance + leakage checks
  python -m src.run_finetune_eval_v2 --train        # LoRA training (same hyperparams as Phase 4)
  python -m src.run_finetune_eval_v2 --eval         # v2 on the identical 36-example test split,
                                                     # three-way table, verdict, doc

No stage flag = all three in sequence.
"""

import argparse
import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import (
    COMPLETENESS_MAX_REGRESSION_PP,
    DEFAULT_SEED,
    FINETUNE_TEST_JSONL,
    FINETUNE_TRAIN_JSONL,
    FINETUNE_TRAIN_V2_JSONL,
    FINETUNE_V2_RESULTS_MD,
    FINETUNE_VAL_JSONL,
    FINETUNE_VAL_V2_JSONL,
    HEDGE_MEANINGFUL_GAIN_PP,
    LORA_OUTPUT_DIR,
    LORA_V2_OUTPUT_DIR,
    TARGET_HEDGE_COUNT,
    V2_HEDGE_VAL_FRAC,
)
from src.hedge_rebalancer import (
    audit_hedge_distribution,
    build_rebalanced_dataset,
    generate_additional_hedge_examples,
    generate_ambiguous_incidents,
)

logger = logging.getLogger(__name__)

# Ambiguity-engineered incidents to generate; the ranker flags a large
# fraction (not all) as hedge-required, so oversize the pool vs target.
V2_CANDIDATE_INCIDENTS = 600


def stage_build_data() -> None:
    from src.centroids import load_centroids
    from src.config import SERVICE_GRAPH_GPICKLE
    from src.embeddings import event_id, load_embedding_model
    from src.graph_builder import load_graph
    from src.ranker import compute_confidence, rank_incident

    audit_before = audit_hedge_distribution(str(FINETUNE_TRAIN_JSONL))
    print(f"AUDIT (original train.jsonl): {audit_before}")

    graph = load_graph(str(SERVICE_GRAPH_GPICKLE))
    centroids = load_centroids()
    model = load_embedding_model()
    incidents = generate_ambiguous_incidents(graph, V2_CANDIDATE_INCIDENTS, seed=DEFAULT_SEED)

    all_alerts = [a for inc in incidents for a in inc["alerts"]]
    texts = sorted({a.message for a in all_alerts})
    vectors = model.encode(texts, batch_size=256, convert_to_numpy=True)
    vec_by_text = dict(zip(texts, vectors))
    embeddings = {event_id(a): vec_by_text[a.message].tolist() for a in all_alerts}

    outputs = {}
    for inc in incidents:
        ranking = rank_incident(inc["alerts"], embeddings, centroids, graph)
        outputs[inc["incident_id"]] = {
            "ranking": ranking,
            "confidence": compute_confidence(ranking),
        }
    hedge_rate = sum(
        1
        for o in outputs.values()
        if o["confidence"]["low_confidence"]
        or o["ranking"][0].get("dominant_signal_is_unreliable_embedding", False)
    ) / len(outputs)
    print(f"ambiguity-engineered pool: {len(incidents)} incidents, {hedge_rate:.0%} hedge-flagged by the real ranker")

    extra = generate_additional_hedge_examples(
        incidents, outputs, target_hedge_count=TARGET_HEDGE_COUNT, seed=DEFAULT_SEED
    )
    print(f"additional hedge examples: {len(extra)} (target {TARGET_HEDGE_COUNT})")

    # Hold a slice of the new hedge examples out into the v2 val split so
    # val loss reflects the rebalanced distribution.
    n_val = int(len(extra) * V2_HEDGE_VAL_FRAC)
    extra_val, extra_train = extra[:n_val], extra[n_val:]

    audit_after = build_rebalanced_dataset(
        str(FINETUNE_TRAIN_JSONL), extra_train, str(FINETUNE_TRAIN_V2_JSONL), seed=DEFAULT_SEED
    )
    with open(FINETUNE_VAL_JSONL, encoding="utf-8") as f:
        val_examples = [json.loads(line) for line in f]
    val_examples.extend(extra_val)
    with open(FINETUNE_VAL_V2_JSONL, "w", encoding="utf-8") as f:
        for ex in val_examples:
            f.write(json.dumps(ex) + "\n")

    print(f"REBALANCED (train_rebalanced_v2.jsonl): {audit_after}")
    (LORA_V2_OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
    (LORA_V2_OUTPUT_DIR / "data_stats.json").write_text(
        json.dumps(
            {
                "audit_before": audit_before,
                "audit_after": audit_after,
                "additional_hedge_examples": len(extra),
                "target": TARGET_HEDGE_COUNT,
                "candidate_pool": V2_CANDIDATE_INCIDENTS,
                "pool_hedge_rate": hedge_rate,
                "v2_val_hedge_holdout": n_val,
            },
            indent=2,
        )
    )


def stage_train() -> None:
    from src.lora_finetune import train_lora_adapter

    result = train_lora_adapter(
        train_path=str(FINETUNE_TRAIN_V2_JSONL),
        val_path=str(FINETUNE_VAL_V2_JSONL),
        output_dir=str(LORA_V2_OUTPUT_DIR),
    )
    print("v2 training:", json.dumps(result, indent=1))


def stage_eval() -> None:
    from src.run_finetune_eval import (
        completeness_score,
        confidence_calibration_score,
        input_expects_hedge,
        _known_services,
    )
    from src.summarizer_inference import generate_finetuned_summary

    with open(FINETUNE_TEST_JSONL, encoding="utf-8") as f:
        test_examples = [json.loads(line) for line in f]
    services = _known_services()

    # Phase 4's stored per-example results provide the zero-shot and v1
    # columns — same test set, same rubric, same parser.
    v1_rows = json.loads((LORA_OUTPUT_DIR / "eval_rows.json").read_text(encoding="utf-8"))

    adapter_dir = str(LORA_V2_OUTPUT_DIR / "adapter")
    rows = []
    t_gen = 0.0
    for i, ex in enumerate(test_examples):
        input_text = ex["messages"][1]["content"]
        t0 = time.perf_counter()
        v2 = generate_finetuned_summary(input_text, adapter_dir=adapter_dir)
        t_gen += time.perf_counter() - t0
        rows.append(
            {
                "incident_id": ex["incident_id"],
                "expects_hedge": input_expects_hedge(input_text),
                "v2": v2,
                "v2_completeness": completeness_score(v2, services),
                "v2_calibration": confidence_calibration_score(v2, input_text),
            }
        )
        logger.info(
            "[%d/%d] %s v2(c=%.2f cal=%.0f)",
            i + 1, len(test_examples), ex["incident_id"],
            rows[-1]["v2_completeness"], rows[-1]["v2_calibration"],
        )

    n = len(rows)
    hedge_rows = [r for r in rows if r["expects_hedge"]]
    v2_scores = {
        "completeness": sum(r["v2_completeness"] for r in rows) / n,
        "calibration": sum(r["v2_calibration"] for r in rows) / n,
        "calibration_hedged": (
            sum(r["v2_calibration"] for r in hedge_rows) / len(hedge_rows)
            if hedge_rows else None
        ),
        "latency_s": t_gen / n,
    }
    v1_scores = {
        "completeness": sum(r["ft_completeness"] for r in v1_rows) / len(v1_rows),
        "calibration": sum(r["ft_calibration"] for r in v1_rows) / len(v1_rows),
        "calibration_hedged": (
            sum(r["ft_calibration"] for r in v1_rows if r["expects_hedge"])
            / max(1, sum(1 for r in v1_rows if r["expects_hedge"]))
        ),
    }
    zs_scores = {
        "completeness": sum(r["zs_completeness"] for r in v1_rows) / len(v1_rows),
        "calibration": sum(r["zs_calibration"] for r in v1_rows) / len(v1_rows),
        "calibration_hedged": (
            sum(r["zs_calibration"] for r in v1_rows if r["expects_hedge"])
            / max(1, sum(1 for r in v1_rows if r["expects_hedge"]))
        ),
    }

    (LORA_V2_OUTPUT_DIR / "eval_rows_v2.json").write_text(json.dumps(rows, indent=2))

    hedge_gain_pp = (v2_scores["calibration_hedged"] - v1_scores["calibration_hedged"]) * 100
    completeness_delta_pp = (v2_scores["completeness"] - v1_scores["completeness"]) * 100
    confirmed = hedge_gain_pp > HEDGE_MEANINGFUL_GAIN_PP
    ship_v2 = confirmed and completeness_delta_pp > -COMPLETENESS_MAX_REGRESSION_PP

    _write_doc(zs_scores, v1_scores, v2_scores, hedge_gain_pp, completeness_delta_pp,
               confirmed, ship_v2, len(hedge_rows))

    print("=" * 70)
    print("finetune v2 eval summary (identical 36-example test split)")
    print("=" * 70)
    print(f"  completeness       : zs {zs_scores['completeness']:.2f} | v1 {v1_scores['completeness']:.2f} | v2 {v2_scores['completeness']:.2f}")
    print(f"  calibration (36)   : zs {zs_scores['calibration']:.2f} | v1 {v1_scores['calibration']:.2f} | v2 {v2_scores['calibration']:.2f}")
    print(f"  calibration (hedge): zs {zs_scores['calibration_hedged']:.2f} | v1 {v1_scores['calibration_hedged']:.2f} | v2 {v2_scores['calibration_hedged']:.2f}")
    print(f"  hedge gain         : {hedge_gain_pp:+.0f}pp (meaningful threshold {HEDGE_MEANINGFUL_GAIN_PP:.0f}pp)")
    print(f"  hypothesis         : {'CONFIRMED' if confirmed else 'NOT CONFIRMED'}")
    print(f"  ships              : {'v2' if ship_v2 else 'v1'}")
    print(f"  doc                : {FINETUNE_V2_RESULTS_MD}")


def _write_doc(zs, v1, v2, hedge_gain_pp, completeness_delta_pp, confirmed, ship_v2,
               n_hedged) -> None:
    data_stats = json.loads((LORA_V2_OUTPUT_DIR / "data_stats.json").read_text())
    training = json.loads((LORA_V2_OUTPUT_DIR / "training_result.json").read_text())
    b, a = data_stats["audit_before"], data_stats["audit_after"]

    def pct(x):
        return "n/a" if x is None else f"{100 * x:.1f}%"

    if confirmed:
        verdict = f"""**CONFIRMED.** Hedge-calibration moved {hedge_gain_pp:+.0f}pp (v1 {pct(v1["calibration_hedged"])} → v2 {pct(v2["calibration_hedged"])}), above the {HEDGE_MEANINGFUL_GAIN_PP:.0f}pp meaningfulness bar (n=10 hedge cases → 1 case = 10pp; ≥2 flipped cases required). Completeness moved {completeness_delta_pp:+.1f}pp alongside — {"no meaningful tradeoff" if completeness_delta_pp > -COMPLETENESS_MAX_REGRESSION_PP else "A REAL REGRESSION, weighed in the ship decision below"}."""
    else:
        verdict = f"""**NOT CONFIRMED.** Hedge-calibration moved only {hedge_gain_pp:+.0f}pp (v1 {pct(v1["calibration_hedged"])} → v2 {pct(v2["calibration_hedged"])}), below the {HEDGE_MEANINGFUL_GAIN_PP:.0f}pp bar. Data imbalance is not the primary cause of weak flag→hedge mapping at this model/rank. Proposed next step: do NOT chase hyperparameters here — Phase 6/7 must surface the ranker's confidence signals directly in the routing logic and dashboard UI (show low_confidence and the margin numerically) rather than relying on the summarizer's prose to self-correct; a larger base model on the escalation path (Phase 6) can also be evaluated for calibration."""

    ship = (
        "**v2 ships.** It becomes the adapter behind `incident-summarizer` for Phases 6/7; v1 is preserved at models/incident_summarizer_lora/ for provenance."
        if ship_v2
        else "**v1 remains in use.** v2 did not clearly improve the target metric (or regressed completeness beyond the documented bound); Phases 6/7 continue to reference the Phase 4 adapter, and the false-confidence risk stays surfaced via ranker signals in the UI instead."
    )

    content = f"""# Fine-Tune v2 Results — Hedge Rebalancing

*Generated by `python -m src.run_finetune_eval_v2 --eval` on {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}. Per-example records: models/incident_summarizer_lora_v2/eval_rows_v2.json.*

## Hypothesis

Hedge-calibration weakness (30% in Phase 4) is a data-imbalance problem, fixable by oversampling hedge-required training examples.

## Data Change

- Original: {b["hedge_required_count"]} hedge-required / {b["total_examples"]} total ({b["hedge_required_pct"]:.1%}) — re-derived from train.jsonl on disk, not quoted from the Phase 4 report
- Rebalanced: {a["hedge_required_count"]} hedge-required / {a["total_examples"]} total ({a["hedge_required_pct"]:.1%})
- Method: **path (a)** — {data_stats["candidate_pool"]} ambiguity-engineered synthetic incidents (id prefix `synthetic-v2-amb_`, always 1-2 near-simultaneous critical confusers, disjoint timestamp range), of which the REAL Phase 2 ranker hedge-flagged {data_stats["pool_hedge_rate"]:.0%}; {data_stats["additional_hedge_examples"]} hedge examples kept (target {data_stats["target"]}), {data_stats["v2_hedge_holdout"] if "v2_hedge_holdout" in data_stats else data_stats["v2_val_hedge_holdout"]} held out into the v2 val split
- Leakage checks on the COMBINED set: Phase 3 frozen eval ids AND Phase 4 val/test ids (self-leakage guard) — both enforced by `build_rebalanced_dataset`, covered by tests

## Training

- Same hyperparameters as Phase 4: **confirmed** (train_lora_adapter reused unmodified: LoRA r=8 α=16 q/k/v/o_proj, 3 epochs, lr 2e-4, batch 1 × accum 8, fp32 CPU)
- Training time: **{training["training_time_seconds"] / 60:.1f} min wall** vs Phase 4's ~192 min compute ({training["hardware_used"]})
- Loss: train {training["train_loss_by_epoch"][0]} → {training["train_loss_by_epoch"][-1]}, val {training["val_loss_by_epoch"][0]} → {training["val_loss_by_epoch"][-1]}

## Results — Three-Way Comparison (identical 36-example test set)

| Metric | Zero-shot | Fine-tuned v1 (Phase 4) | Fine-tuned v2 (rebalanced) |
|---|---|---|---|
| Completeness | {pct(zs["completeness"])} | {pct(v1["completeness"])} | {pct(v2["completeness"])} |
| Calibration (all 36) | {pct(zs["calibration"])} | {pct(v1["calibration"])} | {pct(v2["calibration"])} |
| Calibration ({n_hedged} hedge-expected) | {pct(zs["calibration_hedged"])} | {pct(v1["calibration_hedged"])} | {pct(v2["calibration_hedged"])} |

Zero-shot and v1 columns reuse Phase 4's stored per-example results (same split, same rubric, same parser); v2 generated fresh this run (mean {v2["latency_s"]:.1f}s/summary, fp32 CPU).

## Hypothesis Verdict

{verdict}

## Which Adapter Ships

{ship}
"""
    FINETUNE_V2_RESULTS_MD.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-data", action="store_true")
    parser.add_argument("--train", action="store_true")
    parser.add_argument("--eval", action="store_true")
    args = parser.parse_args()
    if not (args.build_data or args.train or args.eval):
        args.build_data = args.train = args.eval = True
    if args.build_data:
        stage_build_data()
    if args.train:
        stage_train()
    if args.eval:
        stage_eval()
