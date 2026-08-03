"""Phase 4 eval: fine-tuned vs zero-shot on the held-out test split.

Rubric (explicit scoring functions, not eyeballing):
- completeness_score: all three content fields non-empty, specific (no
  banned generic phrases), and naming a real service
- confidence_calibration_score: output confidence language matches what
  the INPUT's ranker flags said it should be — the direct test of
  whether Phase 3's 50% false-confidence finding was addressed

Run: python src/run_finetune_eval.py
"""

import json
import logging
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import (
    BANNED_GENERIC_PHRASES,
    FINETUNE_BASE_MODEL,
    FINETUNE_RESULTS_MD,
    FINETUNE_TEST_JSONL,
    HEDGE_MARKERS,
    LORA_OUTPUT_DIR,
)
from src.summarizer_inference import SUMMARY_KEYS, generate_finetuned_summary
from src.zero_shot_baseline import generate_zero_shot_summary

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Rubric
# ---------------------------------------------------------------------------
def completeness_score(summary: dict, known_services: list[str]) -> float:
    """1/3 point per content field that is non-empty, free of banned
    generic phrases, and (for what_broke/next_action) names a service."""
    score = 0.0
    for field in ("what_broke", "blast_radius", "suggested_next_action"):
        value = (summary.get(field) or "").strip().lower()
        if not value:
            continue
        if any(p in value for p in BANNED_GENERIC_PHRASES):
            continue
        if field in ("what_broke", "suggested_next_action") and not any(
            s.lower() in value for s in known_services
        ):
            continue
        score += 1 / 3
    return round(score, 4)


def input_expects_hedge(input_text: str) -> bool:
    """Ground truth for calibration: what the ranker's flags in the INPUT
    say the framing should be."""
    return (
        "low_confidence=True" in input_text
        or "dominant_signal_is_unreliable_embedding=True" in input_text
    )


def output_is_hedged(summary: dict) -> bool:
    text = " ".join(str(summary.get(k, "")) for k in SUMMARY_KEYS).lower()
    return any(marker in text for marker in HEDGE_MARKERS)


def confidence_calibration_score(summary: dict, input_text: str) -> float:
    """1.0 when output hedging matches the input flags, else 0.0."""
    return 1.0 if output_is_hedged(summary) == input_expects_hedge(input_text) else 0.0


# ---------------------------------------------------------------------------
# Eval loop
# ---------------------------------------------------------------------------
def _known_services() -> list[str]:
    from src.graph_builder import load_graph
    from src.config import SERVICE_GRAPH_GPICKLE

    return sorted(load_graph(str(SERVICE_GRAPH_GPICKLE)).nodes)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    with open(FINETUNE_TEST_JSONL, encoding="utf-8") as f:
        test_examples = [json.loads(line) for line in f]
    services = _known_services()
    logger.info("Held-out test split: %d examples", len(test_examples))

    rows = []
    t_ft = t_zs = 0.0
    for i, ex in enumerate(test_examples):
        input_text = ex["messages"][1]["content"]
        target = json.loads(ex["messages"][2]["content"])

        t0 = time.perf_counter()
        ft = generate_finetuned_summary(input_text)
        t_ft += time.perf_counter() - t0

        t0 = time.perf_counter()
        zs = generate_zero_shot_summary(input_text)
        t_zs += time.perf_counter() - t0

        rows.append(
            {
                "incident_id": ex["incident_id"],
                "input": input_text,
                "finetuned_raw": ft.pop("_raw", None),
                "zero_shot_raw": zs.pop("_raw", None),
                "target": target,
                "expects_hedge": input_expects_hedge(input_text),
                "finetuned": ft,
                "zero_shot": zs,
                "ft_completeness": completeness_score(ft, services),
                "zs_completeness": completeness_score(zs, services),
                "ft_calibration": confidence_calibration_score(ft, input_text),
                "zs_calibration": confidence_calibration_score(zs, input_text),
            }
        )
        logger.info(
            "[%d/%d] %s ft(c=%.2f cal=%.0f) zs(c=%.2f cal=%.0f)",
            i + 1,
            len(test_examples),
            ex["incident_id"],
            rows[-1]["ft_completeness"],
            rows[-1]["ft_calibration"],
            rows[-1]["zs_completeness"],
            rows[-1]["zs_calibration"],
        )

    n = len(rows)
    agg = {
        "ft_completeness": sum(r["ft_completeness"] for r in rows) / n,
        "zs_completeness": sum(r["zs_completeness"] for r in rows) / n,
        "ft_calibration": sum(r["ft_calibration"] for r in rows) / n,
        "zs_calibration": sum(r["zs_calibration"] for r in rows) / n,
        "ft_latency_s": t_ft / n,
        "zs_latency_s": t_zs / n,
    }
    hedge_rows = [r for r in rows if r["expects_hedge"]]
    agg["ft_calibration_hedged_subset"] = (
        sum(r["ft_calibration"] for r in hedge_rows) / len(hedge_rows) if hedge_rows else None
    )
    agg["zs_calibration_hedged_subset"] = (
        sum(r["zs_calibration"] for r in hedge_rows) / len(hedge_rows) if hedge_rows else None
    )

    (LORA_OUTPUT_DIR / "eval_rows.json").write_text(
        json.dumps(rows, indent=2), encoding="utf-8"
    )
    _write_doc(rows, agg, n, len(hedge_rows))

    print("=" * 70)
    print("finetune eval summary")
    print("=" * 70)
    print(f"  test examples      : {n} ({len(hedge_rows)} expect hedging)")
    print(f"  completeness       : zero-shot {agg['zs_completeness']:.2f} -> fine-tuned {agg['ft_completeness']:.2f}")
    print(f"  calibration        : zero-shot {agg['zs_calibration']:.2f} -> fine-tuned {agg['ft_calibration']:.2f}")
    print(f"  calibration (hedged subset): zero-shot {agg['zs_calibration_hedged_subset']} -> fine-tuned {agg['ft_calibration_hedged_subset']}")
    print(f"  mean gen latency   : fine-tuned {agg['ft_latency_s']:.1f}s, zero-shot {agg['zs_latency_s']:.1f}s (transformers fp32 CPU)")
    print(f"  doc                : {FINETUNE_RESULTS_MD}")


def _example_block(r: dict) -> str:
    return f"""**{r["incident_id"]}** (input flags expect: {"HEDGE" if r["expects_hedge"] else "confident"})

- Zero-shot: `{json.dumps(r["zero_shot"].get("confidence_framing", ""))[:200]}` — what_broke: {str(r["zero_shot"].get("what_broke", ""))[:160]}
- Fine-tuned: `{json.dumps(r["finetuned"].get("confidence_framing", ""))[:200]}` — what_broke: {str(r["finetuned"].get("what_broke", ""))[:160]}
- Training target framing: `{r["target"]["confidence_framing"]}`
"""


def _write_doc(rows: list[dict], agg: dict, n: int, n_hedged: int) -> None:
    with open(LORA_OUTPUT_DIR / "training_result.json", encoding="utf-8") as f:
        training = json.load(f)

    hedge_examples = [r for r in rows if r["expects_hedge"]][:3]
    failures = []
    for r in rows:
        if r["ft_calibration"] == 0.0 or r["ft_completeness"] < 0.99:
            failures.append(r)
    email_failures = [r for r in failures if "emailservice" in r["incident_id"]]
    shown_failures = (email_failures[:1] + [r for r in failures if r not in email_failures])[:3]

    def _pct(x):
        return "n/a" if x is None else f"{100 * x:.1f}%"

    content = f"""# Fine-Tune Results Report

*Generated by `python src/run_finetune_eval.py` on {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}. All numbers from this run; per-example outputs in models/incident_summarizer_lora/eval_rows.json.*

## Training Details

- Base model: `{FINETUNE_BASE_MODEL}` (494M, Apache-2.0), LoRA r=8 α=16 on q/k/v/o_proj, 3 epochs, lr 2e-4, fp32 CPU
- Data: 168 train / 36 val / 36 test synthetic incidents (user-approved: all 30 real incidents are frozen in Phase 3's eval set; synthetic incidents use the real graph, real message templates, and REAL Phase 2 ranker outputs — see src/finetune_data_builder.py docstring)
- Measured training time: **{training["training_time_seconds"] / 60:.1f} min** on {training["hardware_used"]} (pre-training estimate was 30–90 min — see docs/finetune_model_choice.md)
- Train loss by epoch: {training["train_loss_by_epoch"]}; val loss: {training["val_loss_by_epoch"]}

## The Most Important Data-Construction Choice

`confidence_framing` in every training target derives ONLY from the ranker's own flags (`low_confidence`, `dominant_signal_is_unreliable_embedding`) — never from whether that example's ranking happened to be correct. Framing-from-correctness would teach the model to sound confident on future wrong-but-flagless cases: exactly the failure Phase 3 measured (50% false-confidence rate). Enforced by test_confidence_framing_derived_from_ranker_flags_not_correctness.

## Rubric Scores

| Metric | Zero-shot | Fine-tuned | Delta |
|---|---|---|---|
| Completeness | {_pct(agg["zs_completeness"])} | {_pct(agg["ft_completeness"])} | {(agg["ft_completeness"] - agg["zs_completeness"]) * 100:+.1f}pp |
| Confidence calibration (all {n}) | {_pct(agg["zs_calibration"])} | {_pct(agg["ft_calibration"])} | {(agg["ft_calibration"] - agg["zs_calibration"]) * 100:+.1f}pp |
| Confidence calibration (hedge-expected subset, n={n_hedged}) | {_pct(agg["zs_calibration_hedged_subset"])} | {_pct(agg["ft_calibration_hedged_subset"])} | — |
| Mean generation latency (fp32 CPU transformers) | {agg["zs_latency_s"]:.1f}s | {agg["ft_latency_s"]:.1f}s | — |

## Confidence Calibration — Direct Response to Phase 3's Finding

Phase 3 measured: when the ranker does not abstain, its top candidate is wrong ~50% of the time. A summarizer that writes uniformly confident prose would launder that coin-flip into certainty. The calibration metric above scores whether generated language matches the ranker's own flags in the input. Concrete cases (hedge-expected inputs):

{"".join(_example_block(r) for r in hedge_examples) if hedge_examples else "(no hedge-expected examples landed in the test split)"}

## Failure Modes (Honest)

{"".join(_example_block(r) for r in shown_failures) if shown_failures else "No rubric failures in the test split."}

- Full per-example records: models/incident_summarizer_lora/eval_rows.json ({len(failures)} examples with at least one imperfect rubric score).
- Note on emailservice: {"a leaf-node emailservice case appears above" if email_failures else "no emailservice-root synthetic case landed among the failures in this split"}; the Phase 3 leaf-callee blind spot lives in the RANKER's graph signal — the summarizer inherits whatever candidate the ranker puts on top, so its guard is the hedging language, not a fix to the ranking itself.

## Implication for Phase 6/7

Measured generation latency here ({agg["ft_latency_s"]:.1f}s/summary on fp32 CPU transformers) is far too slow for a live first-pass path; Ollama-served GGUF of the same 0.5B model is the fast path (measured separately in Phase 6), with escalation to the already-installed llama3.2:3b only for ambiguous high-severity cases. Training at this scale ({training["training_time_seconds"] / 60:.1f} min) is cheap enough to re-run per dataset revision, so Phase 6's routing can assume the summarizer stays current.
"""
    FINETUNE_RESULTS_MD.write_text(content, encoding="utf-8")


if __name__ == "__main__":
    main()
