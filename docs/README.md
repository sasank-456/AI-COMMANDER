# Document Index

Most documents here are **generated** by a script and every number in them comes
from that script's run. A few are hand-written narrative or design rationale.
Which is which is marked, because "generated" is a provenance claim: it means the
numbers cannot drift from the code that produced them.

## Start Here

| Document | Kind | What it is |
|---|---|---|
| [project_completion_summary.md](project_completion_summary.md) | hand-written | Every headline number with its source, and what remains open |
| [claims_we_killed.md](claims_we_killed.md) | hand-written | The six conclusions this project falsified, and what replaced them |
| [ablation_study.md](ablation_study.md) | generated (`src/run_ablation.py`) | Does fusing three signals beat the best single one? |

## Phase 0 — Data Foundation

| Document | Kind | What it is |
|---|---|---|
| [data_card.md](data_card.md) | hand-written | Dataset source, preprocessing, rejection accounting, known limitations |
| [phase0_summary.md](phase0_summary.md) | hand-written | Ingestion + graph construction outcome |

## Phase 1 — Embeddings

| Document | Kind | What it is |
|---|---|---|
| [embedding_choice.md](embedding_choice.md) | hand-written | Why MiniLM-L6-v2, and the transformers-fallback loader note |
| [embedding_validation.md](embedding_validation.md) | generated (`src/run_embedding_validation.py`) | Silhouette/DBI, the 98%+ category-overlap finding, retrieval proof |

## Phase 2 — Causal Ranking

| Document | Kind | What it is |
|---|---|---|
| [centroid_construction.md](centroid_construction.md) | hand-written | The high-signal filter used to build category centroids |
| [ranking_design.md](ranking_design.md) | generated (`python -m src.ranker`) | Signal design, weight justification, abstention logic, worked example |

## Phase 3 — Evaluation

| Document | Kind | What it is |
|---|---|---|
| [eval_test_set.md](eval_test_set.md) | generated (`src/eval_test_set_builder.py`) | The frozen 30-incident test set and its locked SHA-256 |
| [eval_results.md](eval_results.md) | generated (`src/run_eval.py`) | Hit rate vs baseline, time-to-diagnosis, abstention validation, weight tuning |
| [ablation_study.md](ablation_study.md) | generated (`src/run_ablation.py`) | Single-signal and leave-one-signal-out ablations |

## Phase 4 — Summarization

| Document | Kind | What it is |
|---|---|---|
| [finetune_model_choice.md](finetune_model_choice.md) | hand-written | Base-model selection under a CPU-only budget |
| [finetune_results.md](finetune_results.md) | generated (`src/run_finetune_eval.py`) | Rubric scores, confidence-calibration measurement, honest failure modes |

## Phase 5 — Adversarial Robustness

| Document | Kind | What it is |
|---|---|---|
| [adversarial_results.md](adversarial_results.md) | generated (`src/run_adversarial_eval.py`) | 5 conditions × 5 seeds with Wilson intervals, the natural-timing control arm, the weight frontier, margin decomposition |

## Phase 6 — Routing

| Document | Kind | What it is |
|---|---|---|
| [latency_report.md](latency_report.md) | generated (`src/run_latency_bench.py`) | Per-indicator benchmark, escalation rates, measured latency |

## Phase 7 — Dashboard

| Document | Kind | What it is |
|---|---|---|
| [demo_incident_selection.md](demo_incident_selection.md) | generated (`src/demo_incident_selector.py`) | Which incident the demo streams, why, and what it does *not* show |

## Verification

| Document | Kind | What it is |
|---|---|---|
| [final_verification_report.md](final_verification_report.md) | hand-written | Full-pipeline verification pass: 7 bugs found and fixed, 0 findings altered |
| [project_audit_report.md](project_audit_report.md) | hand-written | Earlier audit pass |

## Assets

- `cluster_visualization.png` — t-SNE diagnostic scatter from Phase 1.

## Historical / Process Notes

Not part of the evidence chain — kept because they record how the repository got
into its current shape, not what it measures.

- `phase5_7_removal_report.md` (and its uncompressed `.original.md`) — the
  2026-07-29 cleanup that cleared Phases 5–7 for a fresh rebuild. Describes
  deleting code that has since been rebuilt, so read it as history rather than
  as a description of the current tree.

---

## A Note On Reading These

Two documents deliberately contradict earlier versions of themselves, and the
revisions are left visible rather than smoothed over:

- [adversarial_results.md](adversarial_results.md) carries a follow-up block
  recording that Phase 6 refuted two of the three structural indicators this
  document recommended.
- [project_completion_summary.md](project_completion_summary.md) carries a dated
  correction about escalation output that turned out to be a code defect rather
  than a model limitation.

[claims_we_killed.md](claims_we_killed.md) collects both, and four more, in one
place.
