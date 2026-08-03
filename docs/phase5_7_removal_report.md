# Phase 5/6/7 Removal Report

*Cleanup 2026-07-29. Clear Phases 5, 6, 7 for fresh rebuild. Phases 0–4b untouched.*

Files classified by reading actual contents — function bodies, imports, behavior — not
filename or folder. Every removal justified by what code did. "Keeping" list verified same
way, so misnamed Phase 0–4b content not deleted by accident.

**Restore point:** commit `472834a` ("chore: restore point before Phase 5/6/7 removal") holds
complete pre-cleanup state. Repo had `.git` dir but no `HEAD`, no refs (not working repo), so
git initialized + full tree committed before any file deleted. Everything removed here
recoverable from that commit.

---

## Identified as Phase 0-4b — KEEPING

### src/ (24 files)

| File | What it actually does |
|---|---|
| `__init__.py` | Package marker. |
| `config.py` | Paths, seeds, thresholds. Audited line by line: **zero** Phase 5/6/7 constants. |
| `schema.py` | Pydantic `IncidentEvent`, strict validation (Phase 0). |
| `data_loader.py` | RCAEval RE3-OB ingestion, normalization, rejection accounting (Phase 0). |
| `graph_builder.py` | Service dependency graph from trace spans + reference edges (Phase 0). |
| `embeddings.py` | sentence-transformers encoding, ChromaDB persistence, retrieval (Phase 1). |
| `clustering.py` | k-means/HDBSCAN, silhouette, Davies-Bouldin, overlap pairs (Phase 1). |
| `run_embedding_validation.py` | Phase 1 orchestrator; writes embedding_validation.md + embedding_choice.md. |
| `centroids.py` | Filtered category centroids, Phase 1 overlap mitigation (Phase 2). |
| `ranking_signals.py` | Three independent signals: embedding, timestamp, graph position (Phase 2). |
| `ranker.py` | Weighted combiner + abstention gate, embedding-reliability override (Phase 2). |
| `naive_baseline.py` | Embedding-only baseline ranker for eval comparison (Phase 3). |
| `eval_test_set_builder.py` | Frozen test-set selection + SHA-256 anti-cherry-picking lock (Phase 3). |
| `eval_metrics.py` | Top-3 hit rate, time-to-diagnosis, abstention metrics (Phase 3). |
| `weight_tuning.py` | Grid search over 3-simplex against frozen set (Phase 3). |
| `run_eval.py` | Phase 3 orchestrator; writes eval_results.md. |
| `finetune_data_builder.py` | Synthetic incident generation + (input, target) pairs (Phase 4). |
| `lora_finetune.py` | LoRA training via PEFT (Phase 4). |
| `summarizer_inference.py` | Fine-tuned inference, transformers + Ollama paths, JSON parsing (Phase 4). |
| `zero_shot_baseline.py` | Un-fine-tuned base model comparison (Phase 4). |
| `export_to_ollama.py` | Adapter merge → GGUF → Ollama serving (Phase 4). |
| `run_finetune_eval.py` | Phase 4 rubric eval; writes finetune_results.md. |
| `hedge_rebalancer.py` | Hedge oversampling, leakage guards (Phase 4b). |
| `run_finetune_eval_v2.py` | Phase 4b orchestrator, three-way comparison. |

**Two deliberate near-misses kept, and why:**

- **`eval_metrics.py`** — its `simulate_incremental_arrival()` was *imported by* deleted
  Phase 7 WebSocket server. Function is Phase 3 time-to-diagnosis machinery, predates
  dashboard. Phase 7 was consumer, not owner. Kept.
- **`config.py: LATENCY_BENCH_SINGLES / LATENCY_BENCH_BATCH`** — *look* like Phase 6 latency
  constants. Not: they drive `embeddings.py:measure_latency()`, Phase 1 embedding-encode
  benchmark. Verified by import. Kept.

### tests/ (17 files)

`__init__.py`, `conftest.py`, plus 15 test modules whose only `src.*` imports target modules
above: `test_centroids`, `test_clustering`, `test_data_loader`, `test_embeddings`,
`test_eval_metrics`, `test_eval_test_set_builder`, `test_finetune_data_builder`,
`test_graph_builder`, `test_hedge_rebalancer`, `test_naive_baseline`, `test_ranker`,
`test_ranking_signals`, `test_schema`, `test_summarizer_inference`.

### docs/ (11 files)

`centroid_construction.md`, `cluster_visualization.png`, `data_card.md`,
`embedding_choice.md`, `embedding_validation.md`, `eval_results.md`, `eval_test_set.md`,
`finetune_model_choice.md`, `finetune_results.md`, `phase0_summary.md`, `ranking_design.md`
— each the generated evidence doc of a kept script.

### data/ and models/

`data/raw/**`, `data/processed/**`, `data/finetune/*.jsonl`,
`models/incident_summarizer_lora/`, `models/incident_summarizer_lora_v2/`, four Phase 4/4b
training logs.

---

## Identified as Phase 5 — REMOVING

| File | Reason (what the code actually did) |
|---|---|
| `src/adversarial_injectors.py` | Injected flapping alerts (repeated fire/clear from graph-plausible services) + spurious-correlation alerts (graph-distant services carrying `embedding_target=<root>` wording); built and SHA-256-froze adversarial sets from Phase 3 incidents. |
| `src/adversarial_eval.py` | Ran naive-vs-causal comparison under adversarial pressure; computed `injected_service_selected_as_top1_rate` — the "does ranker get fooled" metric. |
| `src/run_adversarial_eval.py` | Phase 5 entry point; wrote `docs/adversarial_results.md`. |
| `tests/test_adversarial_injectors.py` | Tested injector determinism + `[INJECTED:…]` tagging. |
| `tests/test_adversarial_eval.py` | Tested injected-top-1 rate computation. |
| `data/adversarial/flapping_test_set.json` | Frozen flapping adversarial set. |
| `data/adversarial/spurious_correlation_test_set.json` | Frozen spurious-correlation set. |
| `docs/adversarial_results.md` | Adversarial-vs-clean comparison metrics doc. |

## Identified as Phase 6 — REMOVING

| File | Reason (what the code actually did) |
|---|---|
| `src/routing.py` | `should_escalate()` decided fast/small → large/slow model escalation across four triggers; `fast_path_triage()` + `escalation_path_analysis()` ran the two model tiers. |
| `src/latency_bench.py` | Measured P50/P95 for fast path, escalation path, blended pipeline; wrote latency report. |
| `src/run_latency_bench.py` | Phase 6 entry point. |
| `tests/test_routing.py` | Tested escalation triggers. |
| `tests/test_latency_bench.py` | Tested percentile computation. |
| `docs/latency_report.md` | P50/P95 + escalation-rate report. |

## Identified as Phase 7 — REMOVING

| File | Reason (what the code actually did) |
|---|---|
| `src/websocket_server.py` | FastAPI app: `/ws/incident/{id}` WebSocket streaming incremental replay with play/pause/reset, plus `/api/incidents` + `/api/service-graph`. |
| `src/demo_incident_selection.py` | Selected real frozen incident for dashboard replay; wrote selection doc. |
| `docs/demo_incident_selection.md` | Demo incident selection doc. |
| `frontend/` (entire tree) | React 19 + Vite 7 + D3 dashboard: `App.jsx`, `useIncidentSocket.js` (WebSocket hook), `ServiceGraph.jsx` (D3 force graph), `ConfidenceIndicator.jsx`, `RankedCandidates.jsx`, `BaselineComparison.jsx`, `ReplayControls.jsx`, `styles.css`, `index.html`, `vite.config.js` (proxies `/api` + `/ws` to :8000), `package.json`, `package-lock.json`, `dist/`, `node_modules/`. |
| `.npm-cache/` | Root npm cache produced solely by installing frontend deps. Regenerable, no source. |

**Total removed:** 8 `src/` modules, 4 test modules, 3 docs, 2 data files, entire
`frontend/` tree (33 tracked files) plus untracked npm cache.

---

## Ambiguous — FLAGGED, NOT REMOVED

Left untouched by explicit decision; classification by content not possible.

| File | Why it is ambiguous |
|---|---|
| `tests/test_websocket_server.py` | Entire contents = single line `# Deleted during undo`. No imports, no test functions. **Name** matches removed Phase 7 module, but no code to classify — rule is classify by behavior, not filename. |
| `docs/quality_parity_report.md` | Entire contents = `<!-- Deleted during undo -->`. No attributable phase. |
| `run_tests.py` (root) | Entire contents = `# Deleted during undo`. README invokes `pytest tests/` directly, so may already be dead, but original purpose unrecoverable from stub. |
| `docs/project_audit_report.md` | Real content, but **stale** Phase 0–4b audit dated 2026-07-15 asserting *"this repo currently has no adversarial, routing, latency, websocket, or frontend files."* False at cleanup time. It is a Phase 0–4b audit, not Phase 5/6/7 functionality, so fails removal criteria — but contradicts observed repo state, needs human decision. Kept as historical record. |
| `models/sleep_settings_backup.txt` | Windows power-plan registry values (`Current AC/DC Power Setting Index`) — unrelated to any phase or this project. Almost certainly stray redirected command output. Out of scope for phase-based cleanup. |

> Three `"Deleted during undo"` stubs suggest prior tooling session ran an undo that gutted
> these files instead of restoring or removing them. Worth investigating independently.

---

## Dangling References — Found and Fixed

Every kept file grepped for references to removed modules.

| Reference | Location | Action |
|---|---|---|
| `fastapi>=0.139` | `requirements.txt` | **Removed.** Only ever imported by deleted `src/websocket_server.py`. |
| `uvicorn>=0.51` | `requirements.txt` | **Removed.** Present solely to serve deleted WebSocket app; no import elsewhere. |

**Verified as requiring no change:**

- `src/config.py` — no Phase 5/6/7 constants existed, so no entries removed.
- All other `requirements.txt` entries (networkx, chromadb, transformers, peft, matplotlib,
  scikit-learn, …) genuinely used by Phase 0–4b code.
- `README.md` — documents only Phases 0–3; no Phase 5/6/7 references to strip.

**False positives deliberately left in place** (matched keyword, not references to deleted
code):

- `"frontend"` / `"adservice"` in `config.py`, `ranker.py`, `ranking_signals.py` — these are
  **Online Boutique service names** in dependency graph, not deleted `frontend/` app.
- `LATENCY_BENCH_*` in `config.py` / `embeddings.py` — Phase 1 embedding-encode benchmark.
- `"No Ollama routing for embeddings"` in `run_embedding_validation.py` — prose.
- `"Implication for Phase 6/7"` paragraphs in `run_finetune_eval.py:231` +
  `run_finetune_eval_v2.py:240` — forward-looking **prose inside doc-generation f-strings**.
  No imports, no code dependency. Kept intentionally: recommendations remain valid input for
  upcoming Phase 6/7 rebuild.

**Import verification:** all 23 remaining `src/` modules imported individually.
**23 of 23 succeeded, 0 failures** — no broken imports anywhere.

---

## Test Suite — Post-Cleanup

Run under default config and with pytest temp dir redirected (default `%TEMP%` location
blocked by system policy on this machine, which errors every fixture-using test at setup
regardless of cleanup).

| Configuration | Before cleanup | After cleanup | Delta |
|---|---|---|---|
| Redirected `--basetemp` | 91 passed, 1 skipped, 10 errors | **82 passed, 1 skipped, 10 errors** | **−9 passed** |
| Default temp dir | 78 passed, 1 skipped, 23 errors | **69 passed, 1 skipped, 23 errors** | **−9 passed** |

The −9 is **exactly** the 9 tests in the four removed Phase 5/6/7 test modules
(`test_adversarial_eval` 2, `test_adversarial_injectors` 3, `test_routing` 3,
`test_latency_bench` 1). Both configs agree on same delta.

**Zero Phase 0-4b tests changed state. No new failures, no new errors.**

The 10 persistent errors all in `tests/test_embeddings.py`, **pre-existing and
environmental**, not cleanup-related:

```
ImportError: The pyarrow installation is not built with support for 'dataset'
(DLL load failed while importing _dataset: An Application Control policy has blocked this file.)
```

Additional 13 errors under default config are
`PermissionError: [WinError 5] Access is denied: 'C:\Users\...\Temp\pytest-of-sasan'` —
blocked temp directory, unrelated to any code.

---

## Phase 0-4b Key Numbers — Unchanged

### Byte-level artifact verification

SHA-256 recorded for every kept doc, data artifact, source file, test file *before* deletion,
re-verified after:

**63 of 63 files byte-identical. 0 mismatches.**

Covers `eval_results.md`, `eval_test_set.md`, `finetune_results.md`, `eval_test_set.json`,
`category_centroids.json`, `events.parquet`, `service_graph.gpickle`,
`rejected_records.jsonl`, all five fine-tune JSONL splits, every kept `src/` and `tests/`
file. Only intentionally modified file is `requirements.txt` (two lines removed, documented
above).

### Recorded metrics

| Number | Recorded value | Status after cleanup |
|---|---|---|
| Frozen test-set SHA-256 | `65a9d944265d0de6304d4a8bfe6bd38884dad00804a95de41cd1c3113bc9ba4a` | **Re-verified live.** `run_eval.py` hash-checked frozen set against `docs/eval_test_set.md`, passed: *"Frozen test set verified: 30 incidents, sha256 65a9d944…"* |
| Top-3 hit rate (causal) | 46.7% (naive 13.3%, +33.3pp) | Source doc byte-identical; not re-derivable this session (see blockers). |
| False-confidence rate | 50.0% of 12 confident calls | Source doc byte-identical; not re-derivable this session. |
| Fine-tune rubric — completeness | 53.7% → 96.3% (+42.6pp) | Source doc byte-identical; not re-derivable this session. |
| Fine-tune rubric — calibration (all 36) | 72.2% → 80.6% (+8.3pp) | Source doc byte-identical; not re-derivable this session. |
| Fine-tune rubric — calibration (hedge subset, n=10) | 0.0% → 30.0% | Source doc byte-identical; not re-derivable this session. |

### Entry-point re-runs

| Entry point | Result |
|---|---|
| `python -m src.graph_builder` | **Fully reproduced.** provenance `real`, 12 nodes, 16 edges (9 trace + 7 reference), validation OK — matches README + prior audit. Regenerated `service_graph.gpickle` **byte-identical** (`00b3a437…`) to committed artifact, both pre- and post-cleanup. |
| `python src/run_eval.py` | Verified frozen test-set hash, then halted on missing embeddings. **Proven pre-existing** (below). |
| `python -m src.centroids` | `ValueError: need at least two centroids to measure separation` — zero stored embeddings. Pre-existing. |
| `python src/run_embedding_validation.py` | `ImportError` — pyarrow `_dataset` DLL blocked by Application Control policy. Pre-existing, environmental. |
| `python src/run_finetune_eval.py` | Torch loads, base model fetched, but eval cannot complete — LoRA weights absent (below). Pre-existing. |
| `python -m src.data_loader` | Long-running ingestion; exceeded session time budget. Module imports cleanly, source byte-identical, so behavior unchanged by cleanup. |

### Proof the eval blocker is pre-existing, not caused by this cleanup

Rather than assume: pre-cleanup commit checked out into separate git worktree,
`run_eval.py` executed there against same data. Failed at **identical line with identical
error on identical alert ID**:

```
KeyError: 'no embedding provided for alert
re3-ob_adservice_f3_1_2024-11-18T04:26:06+00:00_f0b6a6c3082e8ef6 — refusing to silently score it as zero'
```

Root cause: `data/processed/chroma_store` holds `incident_events` collection with
**0 embedding rows**. Same condition `docs/project_audit_report.md` recorded 2026-07-15, well
before this cleanup. Regenerating them requires `run_embedding_validation.py`, itself blocked
by pyarrow DLL policy.

---

## Pre-Existing Issues Found (not caused by, and not fixed by, this cleanup)

1. **LoRA adapter weights missing from repo.** Neither
   `models/incident_summarizer_lora/adapter/`, `.../checkpoint-63/`, nor
   `models/incident_summarizer_lora_v2/checkpoint-37/` holds any
   `adapter_model.safetensors`, `.bin`, or `.pt` — only configs + tokenizers. PEFT therefore
   treats local path as Hub repo id and fails. **Phase 4/4b rubric scores cannot be
   independently reproduced until weights restored or retrained.**
2. **`docs/finetune_v2_results.md` does not exist.** Verification step called for comparing
   against it, but never generated — consistent with prior audit's note that Phase 4b results
   doc is absent. `src/config.py` still names the path, `run_finetune_eval_v2.py` still writes
   it.
3. **Empty Chroma store** blocks every embedding-dependent script (Phases 1, 2, 3).
4. **pyarrow `_dataset` DLL blocked** by Windows Application Control policy, blocking all
   parquet reads.
5. **`README.md` stale** — documents only Phases 0–3, claims 23-test suite.

Items 1 and 2 mean fine-tune numbers above rest on byte-identity of source docs, not live
re-derivation. That limitation predates this cleanup, stated here rather than papered over.

---

## Summary

- Phases 5, 6, 7 removed: **33 tracked files** plus frontend `node_modules`/npm cache.
- Classification by reading code behavior; 2 near-miss files (`eval_metrics.py`,
  `LATENCY_BENCH_*`) correctly retained despite surface resemblance to later phases.
- 5 genuinely ambiguous files flagged, left untouched.
- 2 dangling deps removed; 23/23 remaining modules import cleanly.
- Phase 0–4b test results unchanged: **−9 passed, exactly the removed phases' own tests**.
- **63/63 kept artifacts byte-identical**; frozen test-set hash re-verified live; service
  graph reproduces byte-for-byte.
- Restore point: commit `472834a`.

Phases 5, 6, 7 ready to rebuild from scratch.
