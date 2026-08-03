# Project Audit Report — 2026-07-15

## Reproducibility Check

| Phase | Script re-run? | Numbers matched doc? | Discrepancies found |
|---|---|---|---|
| Phase 0 — Data & Graph | Yes. `python -m src.data_loader` and `python -m src.graph_builder` were rerun. | Yes. Data loader reproduced 178,107 records in, 175,631 valid events, 2,476 rejected. Graph builder reproduced provenance `real`, 12 nodes, 16 edges: 9 trace and 7 reference. | Root-level `config.py` requested by the audit prompt does not exist; the repo uses `src/config.py`. |
| Phase 1 — Embeddings | Attempted. `python src/run_embedding_validation.py` failed before embedding because Torch could not load `c10.dll` in this Windows venv. | Not verified. Silhouette 0.3403, Davies-Bouldin 1.7233, and the six overlap pairs could not be independently reproduced in this session. | `data/processed/chroma_store` currently contains collection `incident_events` with 0 records, so downstream embedding-dependent scripts cannot reproduce their documented metrics. |
| Phase 2 — Ranking Engine | Partially. `python -m src.centroids` was rerun, but failed when centroid separation was computed with zero stored embeddings. Code was traced for ranker abstention. | Filter counts matched: 175,631 total, 5,253 retained, 1,665 templated messages excluded. Centroid distance numbers were not reproduced because embeddings are absent. | `compute_confidence()` implements the embedding-reliability override explicitly in `src/ranker.py` lines 104-132. Filter logic matches `docs/centroid_construction.md` in `src/centroids.py` lines 28-75. |
| Phase 3 — Eval Harness | Attempted. `python src/run_eval.py` verified the frozen test-set hash, then failed due missing alert embeddings. | Hash matched both docs: `65a9d944265d0de6304d4a8bfe6bd38884dad00804a95de41cd1c3113bc9ba4a`. Top-3 hit rate, false-confidence rate, and abstention metrics were not reproduced. | `src/config.py` active `RANKING_WEIGHTS` are `embedding=0.05`, `timestamp=0.30`, `graph=0.65`, matching `docs/eval_results.md`. |
| Phase 4 / 4b — Fine-Tuning | Not fully feasible. Fine-tune eval paths require Torch, which failed to import. | Phase 4 metrics were not rerun. Phase 4b has no generated `docs/finetune_v2_results.md` in the repo. | Downstream serving/export defaults still point to v1: `src/summarizer_inference.py` defaults to `models/incident_summarizer_lora/adapter`, and `src/export_to_ollama.py` merges `LORA_OUTPUT_DIR`. v2 has a checkpoint but no top-level `adapter/` folder and no results doc. |

## Cross-Phase Consistency Issues

- `README.md` is stale: it lists only Phases 0-3 and says `pytest tests/` covers 23 tests, but the current suite collected 93 tests.
- `docs/ranking_design.md` still says `RANKING_WEIGHTS` are Phase 2 starting values. The actual `src/config.py` separates `PHASE2_STARTING_WEIGHTS` from active tuned `RANKING_WEIGHTS`, so code is correct, but the Phase 2 doc wording is now historically stale.
- Phase 4b is incomplete or drifted in documentation: `src/config.py` names `docs/finetune_v2_results.md`, and `src/run_finetune_eval_v2.py` can generate a v2 ship/no-ship decision, but that doc is absent from `docs/`.
- Later pasted specs assume Phase 5 and final Phase 6/7 exist, but this repo currently has no adversarial, routing, latency, websocket, or frontend files. I did not build them.
- Open limitations remain open in code/docs: embedding overlap, 50% Phase 3 false-confidence rate, weak hedge calibration, and the emailservice leaf-node blind spot are still described as risks; I found no evidence that ranking logic has silently fixed them.

## Constraint Compliance

- No hosted inference API calls found. External URLs are for Zenodo download, GitHub documentation/repo references, and local Ollama at `http://localhost:11434/api/generate`.
- No black-box ranking step found. `rank_incident()` publishes component scores, weights, and contributions per candidate.
- No silent normalized-record drops in Phase 0: `normalize_to_unified_schema()` asserts `valid + rejected == raw input`, and rejected records carry `rejection_reason`. However, case/source files missing during discovery are logged and skipped rather than represented in the rejection ledger.
- The "no magic numbers outside config.py" claim is not strictly true. Examples include `src/summarizer_inference.py` default `max_new_tokens=300` and `timeout_s=300`, `src/export_to_ollama.py` timeouts `1800` and `600`, and synthetic generation constants in `src/finetune_data_builder.py`.

## Test Suite Integrity

- Actual pass/fail count from re-running now: 82 passed / 93 collected, with 10 errors and 1 skipped.
- The 10 errors are all `tests/test_embeddings.py`; after moving HuggingFace cache into the workspace, they fail on Torch DLL initialization: `Error loading ... torch\lib\c10.dll`.
- Meaningful tests found: data-loader accounting/rejection tests, graph provenance/reference-edge tests, ranker contribution/abstention tests, eval metric known-case tests, and fine-tune data leakage/framing tests all assert concrete outputs.
- Weak/trivial tests flagged: `test_summarizer_loads_via_ollama_and_generates_output` is skipped whenever the local Ollama model is absent, so the production summarizer path is not actually enforced by the default suite. No test currently catches the v1/v2 adapter shipping drift.

## Overall Verdict

The project is partly accurate but not presentation-ready as-is. Phase 0 reproduces cleanly, the graph provenance claims check out, Phase 2's filtering counts and abstention override are real, and Phase 3's frozen test hash and active tuned weights match the docs. The major gap is reproducibility of every embedding-dependent claim: the current repo/session has an empty Chroma store and Torch cannot load, so Phase 1 metrics, Phase 2 centroid separation, Phase 3 eval metrics, and Phase 4 fine-tune results were not independently reproduced. The clearest documentation/code drift is Phase 4b: v2 is referenced as a concept in code, but no v2 results doc exists and downstream serving/export still defaults to v1. Before presenting this project as-is, fix the reproducibility environment or commit usable embedding artifacts, generate or remove the Phase 4b decision doc, and update stale docs/README claims.
