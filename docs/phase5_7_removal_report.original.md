# Phase 5/6/7 Removal Report

*Cleanup performed 2026-07-29 to clear Phases 5, 6, and 7 ahead of a fresh rebuild. Phases 0–4b were left untouched.*

Files were classified by reading their actual contents — function bodies, imports, and
operational behavior — not by filename or folder. Every removal below is justified by what
the code did, and the "keeping" list was verified the same way so that misnamed Phase 0–4b
content could not be deleted by accident.

**Restore point:** commit `472834a` ("chore: restore point before Phase 5/6/7 removal")
captures the complete pre-cleanup state. The repository had a `.git` directory but no
`HEAD` or refs (not a functioning repo), so git was initialized and the full tree committed
before a single file was deleted. Everything removed here is recoverable from that commit.

---

## Identified as Phase 0-4b — KEEPING

### src/ (24 files)

| File | What it actually does |
|---|---|
| `__init__.py` | Package marker. |
| `config.py` | All paths, seeds, thresholds. Audited line by line: contains **zero** Phase 5/6/7-specific constants. |
| `schema.py` | Pydantic `IncidentEvent`, strict validation (Phase 0). |
| `data_loader.py` | RCAEval RE3-OB ingestion, normalization, rejection accounting (Phase 0). |
| `graph_builder.py` | Service dependency graph from trace spans + reference edges (Phase 0). |
| `embeddings.py` | sentence-transformers encoding, ChromaDB persistence, retrieval (Phase 1). |
| `clustering.py` | k-means/HDBSCAN, silhouette, Davies-Bouldin, overlap pairs (Phase 1). |
| `run_embedding_validation.py` | Phase 1 orchestrator; writes embedding_validation.md + embedding_choice.md. |
| `centroids.py` | Filtered category centroid construction, the Phase 1 overlap mitigation (Phase 2). |
| `ranking_signals.py` | The three independent signals: embedding, timestamp, graph position (Phase 2). |
| `ranker.py` | Weighted combiner + abstention gate with embedding-reliability override (Phase 2). |
| `naive_baseline.py` | Embedding-only baseline ranker for the eval comparison (Phase 3). |
| `eval_test_set_builder.py` | Frozen test-set selection + SHA-256 anti-cherry-picking lock (Phase 3). |
| `eval_metrics.py` | Top-3 hit rate, time-to-diagnosis, abstention metrics (Phase 3). |
| `weight_tuning.py` | Grid search over the 3-simplex against the frozen set (Phase 3). |
| `run_eval.py` | Phase 3 orchestrator; writes eval_results.md. |
| `finetune_data_builder.py` | Synthetic incident generation + (input, target) pairs (Phase 4). |
| `lora_finetune.py` | LoRA training via PEFT (Phase 4). |
| `summarizer_inference.py` | Fine-tuned inference, transformers + Ollama paths, JSON parsing (Phase 4). |
| `zero_shot_baseline.py` | Un-fine-tuned base model comparison (Phase 4). |
| `export_to_ollama.py` | Adapter merge → GGUF → Ollama serving (Phase 4). |
| `run_finetune_eval.py` | Phase 4 rubric eval; writes finetune_results.md. |
| `hedge_rebalancer.py` | Hedge oversampling, leakage guards (Phase 4b). |
| `run_finetune_eval_v2.py` | Phase 4b orchestrator, three-way comparison. |

**Two deliberate near-misses that were kept, and why:**

- **`eval_metrics.py`** — its `simulate_incremental_arrival()` was *imported by* the deleted
  Phase 7 WebSocket server. The function itself is Phase 3's time-to-diagnosis machinery and
  predates the dashboard; Phase 7 was the consumer, not the owner. Kept.
- **`config.py: LATENCY_BENCH_SINGLES / LATENCY_BENCH_BATCH`** — these *look* like Phase 6
  latency constants. They are not: they drive `embeddings.py:measure_latency()`, Phase 1's
  embedding-encode benchmark. Verified by import. Kept.

### tests/ (17 files)

`__init__.py`, `conftest.py`, and the 15 test modules whose only `src.*` imports target the
modules above: `test_centroids`, `test_clustering`, `test_data_loader`, `test_embeddings`,
`test_eval_metrics`, `test_eval_test_set_builder`, `test_finetune_data_builder`,
`test_graph_builder`, `test_hedge_rebalancer`, `test_naive_baseline`, `test_ranker`,
`test_ranking_signals`, `test_schema`, `test_summarizer_inference`.

### docs/ (11 files)

`centroid_construction.md`, `cluster_visualization.png`, `data_card.md`,
`embedding_choice.md`, `embedding_validation.md`, `eval_results.md`, `eval_test_set.md`,
`finetune_model_choice.md`, `finetune_results.md`, `phase0_summary.md`, `ranking_design.md`
— each is the generated evidence doc of a kept script.

### data/ and models/

`data/raw/**`, `data/processed/**`, `data/finetune/*.jsonl`,
`models/incident_summarizer_lora/`, `models/incident_summarizer_lora_v2/`, and the four
Phase 4/4b training logs.

---

## Identified as Phase 5 — REMOVING

| File | Reason (what the code actually did) |
|---|---|
| `src/adversarial_injectors.py` | Injected flapping alerts (repeated fire/clear from graph-plausible services) and spurious-correlation alerts (graph-distant services carrying `embedding_target=<root>` wording); built and SHA-256-froze the adversarial sets from Phase 3's incidents. |
| `src/adversarial_eval.py` | Ran naive-vs-causal comparison under adversarial pressure; computed `injected_service_selected_as_top1_rate` — the "does the ranker get fooled" metric. |
| `src/run_adversarial_eval.py` | Phase 5 entry point; wrote `docs/adversarial_results.md`. |
| `tests/test_adversarial_injectors.py` | Tested injector determinism and `[INJECTED:…]` tagging. |
| `tests/test_adversarial_eval.py` | Tested the injected-top-1 rate computation. |
| `data/adversarial/flapping_test_set.json` | Frozen flapping adversarial set. |
| `data/adversarial/spurious_correlation_test_set.json` | Frozen spurious-correlation set. |
| `docs/adversarial_results.md` | Adversarial-vs-clean comparison metrics doc. |

## Identified as Phase 6 — REMOVING

| File | Reason (what the code actually did) |
|---|---|
| `src/routing.py` | `should_escalate()` decided fast/small → large/slow model escalation across four triggers; `fast_path_triage()` and `escalation_path_analysis()` ran the two model tiers. |
| `src/latency_bench.py` | Measured P50/P95 for fast path, escalation path, and blended pipeline; wrote the latency report. |
| `src/run_latency_bench.py` | Phase 6 entry point. |
| `tests/test_routing.py` | Tested the escalation triggers. |
| `tests/test_latency_bench.py` | Tested percentile computation. |
| `docs/latency_report.md` | P50/P95 + escalation-rate report. |

## Identified as Phase 7 — REMOVING

| File | Reason (what the code actually did) |
|---|---|
| `src/websocket_server.py` | FastAPI app: `/ws/incident/{id}` WebSocket streaming incremental replay with play/pause/reset, plus `/api/incidents` and `/api/service-graph`. |
| `src/demo_incident_selection.py` | Selected the real frozen incident used for dashboard replay; wrote the selection doc. |
| `docs/demo_incident_selection.md` | Demo incident selection doc. |
| `frontend/` (entire tree) | React 19 + Vite 7 + D3 dashboard: `App.jsx`, `useIncidentSocket.js` (WebSocket hook), `ServiceGraph.jsx` (D3 force graph), `ConfidenceIndicator.jsx`, `RankedCandidates.jsx`, `BaselineComparison.jsx`, `ReplayControls.jsx`, `styles.css`, `index.html`, `vite.config.js` (proxies `/api` and `/ws` to :8000), `package.json`, `package-lock.json`, `dist/`, `node_modules/`. |
| `.npm-cache/` | Root-level npm cache produced solely by installing the frontend dependencies. Regenerable, no source content. |

**Total removed:** 8 `src/` modules, 4 test modules, 3 docs, 2 data files, and the entire
`frontend/` tree (33 tracked files) plus the untracked npm cache.

---

## Ambiguous — FLAGGED, NOT REMOVED

Left untouched by explicit decision; classification by content was not possible.

| File | Why it is ambiguous |
|---|---|
| `tests/test_websocket_server.py` | Entire contents are the single line `# Deleted during undo`. No imports, no test functions. Its **name** matches a removed Phase 7 module, but there is no code to classify — and the rule is to classify by behavior, not filename. |
| `docs/quality_parity_report.md` | Entire contents are `<!-- Deleted during undo -->`. No attributable phase. |
| `run_tests.py` (root) | Entire contents are `# Deleted during undo`. README invokes `pytest tests/` directly, so it may already be dead, but its original purpose cannot be recovered from the stub. |
| `docs/project_audit_report.md` | Real content, but a **stale** Phase 0–4b audit dated 2026-07-15 asserting *"this repo currently has no adversarial, routing, latency, websocket, or frontend files."* That was false at cleanup time. It is a Phase 0–4b audit, not Phase 5/6/7 functionality, so it fails the removal criteria — but it contradicts observed repo state and needs a human decision. Kept as a historical record. |
| `models/sleep_settings_backup.txt` | Contains Windows power-plan registry values (`Current AC/DC Power Setting Index`) — unrelated to any phase or to this project. Almost certainly stray redirected command output. Out of scope for a phase-based cleanup. |

> The three `"Deleted during undo"` stubs suggest a prior tooling session ran an undo that
> gutted these files instead of restoring or removing them. Worth investigating
> independently of this cleanup.

---

## Dangling References — Found and Fixed

Every kept file was grepped for references to the removed modules.

| Reference | Location | Action |
|---|---|---|
| `fastapi>=0.139` | `requirements.txt` | **Removed.** Only ever imported by the deleted `src/websocket_server.py`. |
| `uvicorn>=0.51` | `requirements.txt` | **Removed.** Present solely to serve the deleted WebSocket app; no import anywhere else. |

**Verified as requiring no change:**

- `src/config.py` — no Phase 5/6/7 constants existed, so no entries were removed.
- All other `requirements.txt` entries (networkx, chromadb, transformers, peft, matplotlib,
  scikit-learn, …) are genuinely used by Phase 0–4b code.
- `README.md` — documents only Phases 0–3; contained no Phase 5/6/7 references to strip.

**False positives deliberately left in place** (matched a keyword but are not references to
deleted code):

- `"frontend"` / `"adservice"` in `config.py`, `ranker.py`, `ranking_signals.py` — these are
  **Online Boutique service names** in the dependency graph, not the deleted `frontend/` app.
- `LATENCY_BENCH_*` in `config.py` / `embeddings.py` — Phase 1 embedding-encode benchmark.
- `"No Ollama routing for embeddings"` in `run_embedding_validation.py` — prose.
- `"Implication for Phase 6/7"` paragraphs in `run_finetune_eval.py:231` and
  `run_finetune_eval_v2.py:240` — forward-looking **prose inside doc-generation f-strings**.
  No imports, no code dependency. Kept intentionally: these recommendations remain valid
  input for the upcoming Phase 6/7 rebuild.

**Import verification:** all 23 remaining `src/` modules were imported individually.
**23 of 23 succeeded, 0 failures** — no broken imports anywhere.

---

## Test Suite — Post-Cleanup

Run both under the default configuration and with pytest's temp dir redirected (the default
`%TEMP%` location is blocked by a system policy on this machine, which errors out every
fixture-using test at setup regardless of cleanup).

| Configuration | Before cleanup | After cleanup | Delta |
|---|---|---|---|
| Redirected `--basetemp` | 91 passed, 1 skipped, 10 errors | **82 passed, 1 skipped, 10 errors** | **−9 passed** |
| Default temp dir | 78 passed, 1 skipped, 23 errors | **69 passed, 1 skipped, 23 errors** | **−9 passed** |

The −9 is **exactly** the 9 tests contained in the four removed Phase 5/6/7 test modules
(`test_adversarial_eval` 2, `test_adversarial_injectors` 3, `test_routing` 3,
`test_latency_bench` 1). Both configurations agree on the same delta.

**Zero Phase 0-4b tests changed state. No new failures, no new errors.**

The 10 persistent errors are all in `tests/test_embeddings.py` and are **pre-existing and
environmental**, not cleanup-related:

```
ImportError: The pyarrow installation is not built with support for 'dataset'
(DLL load failed while importing _dataset: An Application Control policy has blocked this file.)
```

The additional 13 errors under the default configuration are
`PermissionError: [WinError 5] Access is denied: 'C:\Users\...\Temp\pytest-of-sasan'` —
the blocked temp directory, unrelated to any code.

---

## Phase 0-4b Key Numbers — Unchanged

### Byte-level artifact verification

SHA-256 was recorded for every kept doc, data artifact, source file, and test file *before*
deletion and re-verified afterward:

**63 of 63 files byte-identical. 0 mismatches.**

This covers `eval_results.md`, `eval_test_set.md`, `finetune_results.md`,
`eval_test_set.json`, `category_centroids.json`, `events.parquet`, `service_graph.gpickle`,
`rejected_records.jsonl`, all five fine-tune JSONL splits, and every kept `src/` and
`tests/` file. The only intentionally modified file is `requirements.txt` (two lines
removed, documented above).

### Recorded metrics

| Number | Recorded value | Status after cleanup |
|---|---|---|
| Frozen test-set SHA-256 | `65a9d944265d0de6304d4a8bfe6bd38884dad00804a95de41cd1c3113bc9ba4a` | **Re-verified live.** `run_eval.py` hash-checked the frozen set against `docs/eval_test_set.md` and passed: *"Frozen test set verified: 30 incidents, sha256 65a9d944…"* |
| Top-3 hit rate (causal) | 46.7% (naive 13.3%, +33.3pp) | Source doc byte-identical; not re-derivable this session (see blockers). |
| False-confidence rate | 50.0% of 12 confident calls | Source doc byte-identical; not re-derivable this session. |
| Fine-tune rubric — completeness | 53.7% → 96.3% (+42.6pp) | Source doc byte-identical; not re-derivable this session. |
| Fine-tune rubric — calibration (all 36) | 72.2% → 80.6% (+8.3pp) | Source doc byte-identical; not re-derivable this session. |
| Fine-tune rubric — calibration (hedge subset, n=10) | 0.0% → 30.0% | Source doc byte-identical; not re-derivable this session. |

### Entry-point re-runs

| Entry point | Result |
|---|---|
| `python -m src.graph_builder` | **Fully reproduced.** provenance `real`, 12 nodes, 16 edges (9 trace + 7 reference), validation OK — matching README and the prior audit. Regenerated `service_graph.gpickle` is **byte-identical** (`00b3a437…`) to the committed artifact, both pre- and post-cleanup. |
| `python src/run_eval.py` | Verified the frozen test-set hash, then halted on missing embeddings. **Proven pre-existing** (see below). |
| `python -m src.centroids` | `ValueError: need at least two centroids to measure separation` — zero stored embeddings. Pre-existing. |
| `python src/run_embedding_validation.py` | `ImportError` — pyarrow `_dataset` DLL blocked by Application Control policy. Pre-existing, environmental. |
| `python src/run_finetune_eval.py` | Torch loads and the base model is fetched, but the eval cannot complete — the LoRA weights are absent (see below). Pre-existing. |
| `python -m src.data_loader` | Long-running ingestion; exceeded this session's time budget. Its module imports cleanly and its source is byte-identical, so behavior is unchanged by the cleanup. |

### Proof the eval blocker is pre-existing, not caused by this cleanup

Rather than assume, the pre-cleanup commit was checked out into a separate git worktree and
`run_eval.py` executed there against the same data. It failed at the **identical line with
the identical error on the identical alert ID**:

```
KeyError: 'no embedding provided for alert
re3-ob_adservice_f3_1_2024-11-18T04:26:06+00:00_f0b6a6c3082e8ef6 — refusing to silently score it as zero'
```

Root cause: `data/processed/chroma_store` contains the `incident_events` collection with
**0 embedding rows**. This is the same condition `docs/project_audit_report.md` recorded on
2026-07-15, well before this cleanup. Regenerating them requires
`run_embedding_validation.py`, which is itself blocked by the pyarrow DLL policy.

---

## Pre-Existing Issues Found (not caused by, and not fixed by, this cleanup)

1. **LoRA adapter weights are missing from the repository.** Neither
   `models/incident_summarizer_lora/adapter/`, `.../checkpoint-63/`, nor
   `models/incident_summarizer_lora_v2/checkpoint-37/` contains any
   `adapter_model.safetensors`, `.bin`, or `.pt` file — only configs and tokenizers. PEFT
   consequently treats the local path as a Hub repo id and fails. **Phase 4/4b rubric scores
   cannot be independently reproduced until these weights are restored or retrained.**
2. **`docs/finetune_v2_results.md` does not exist.** The verification step called for
   comparing against it, but it was never generated — consistent with the prior audit's note
   that Phase 4b's results doc is absent. `src/config.py` still names the path and
   `run_finetune_eval_v2.py` still writes it.
3. **Empty Chroma store** blocks every embedding-dependent script (Phases 1, 2, 3).
4. **pyarrow `_dataset` DLL blocked** by Windows Application Control policy, blocking all
   parquet reads.
5. **`README.md` is stale** — documents only Phases 0–3 and claims a 23-test suite.

Item 1 and 2 mean the fine-tune numbers in the table above rest on the byte-identity of
their source docs rather than on a live re-derivation. That limitation predates this
cleanup and is stated here rather than papered over.

---

## Summary

- Phases 5, 6, and 7 removed: **33 tracked files** plus the frontend `node_modules`/npm cache.
- Classification done by reading code behavior; 2 near-miss files (`eval_metrics.py`,
  `LATENCY_BENCH_*`) correctly retained despite surface resemblance to later phases.
- 5 genuinely ambiguous files flagged and left untouched.
- 2 dangling dependencies removed; 23/23 remaining modules import cleanly.
- Phase 0–4b test results unchanged: **−9 passed, exactly the removed phases' own tests**.
- **63/63 kept artifacts byte-identical**; frozen test-set hash re-verified live; the
  service graph reproduces byte-for-byte.
- Restore point: commit `472834a`.

Phases 5, 6, and 7 are ready to be rebuilt from scratch.
