# Fine-Tune Model Choice

## Base Model

- **Model:** `Qwen/Qwen2.5-0.5B-Instruct`
- **Parameters:** 494M (0.5B class)
- **License:** Apache-2.0
- **Serving:** merged model converted to GGUF, served via local Ollama (`incident-summarizer`); training via HuggingFace PEFT/LoRA. No hosted services anywhere.

## Why this size (CPU-only machine)

Phase 1 measured this machine as CPU-only (torch reports `cuda: False`; MiniLM embedding at 17.19 ms/line single, 11.50 ms/line batched — see docs/embedding_choice.md). LoRA fine-tuning at 1B+ on CPU was estimated to exceed the project's 4-hour training budget (`CPU_TRAINING_BUDGET_HOURS` in src/config.py), and the task — verbalizing structured ranker output into a four-field JSON summary — is a constrained generation task, not open-ended prose, so the smallest credible instruct model was selected (user-approved). Alternatives considered: Llama-3.2-1B-Instruct (2–3× slower training, custom license), Qwen2.5-1.5B-Instruct (est. 3–6 h, risks the budget).

## Training time — estimate BEFORE running

Recorded before training, per the phase contract:

- Dataset: 168 train / 36 val examples, chat-format, ≤1024 tokens
- Config: LoRA r=8, α=16, targets q/k/v/o_proj, 3 epochs, batch 2 × grad-accum 4 (effective 8), lr 2e-4, fp32 CPU
- **Estimate: 30–90 minutes** (≈63 optimizer steps; forward+backward on a 0.5B fp32 CPU at ~600-token sequences estimated 20–60 s per effective batch)

## Training time — actual measured

- **Actual: 612.8 minutes wall clock — but ~192 minutes of actual compute.** The wall-clock figure (36,767s) includes ~7h of laptop suspend mid-run (step 59's tqdm delta alone shows 7,784s of sleep); step logs before/after the suspend show a true pace of ~70–230s/step over 63 steps ≈ 3.2h of compute. Even the compute-only figure exceeds the 30–90 min estimate by ~2×: the estimate assumed an idle machine, while the run competed with interactive use (observed step times doubled under load). Hardware: CPU (Intel64 Family 6 Model 186, GenuineIntel). Train loss by epoch [1.2984, 0.3849, 0.1365]; val loss [0.6324, 0.2053, 0.1046] — val tracks train, no overfit signal. Within the 4h compute budget; estimate-vs-actual documented per contract.
