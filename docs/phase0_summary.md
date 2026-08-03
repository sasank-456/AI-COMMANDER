# Phase 0 Summary — Foundations & Data

Run date: 2026-07-04. All numbers below are from the actual pipeline run
on this machine (commands in README.md), not estimates.

## Events processed

| Source | Records in | Valid out | Rejected |
|---|---|---|---|
| trace | 59,477 | 59,477 | 0 |
| log | 58,732 | 58,732 | 0 |
| metric | 59,898 | 57,422 | 2,476 |
| **total** | **178,107** | **175,631** | **2,476 (1.39%)** |

- All 2,476 rejections are NaN/missing metric values in the raw RE3-OB
  time series; each carries a per-record `rejection_reason` (with column
  name) in `data/processed/rejected_records.jsonl`.
- Accounting `valid + rejected == in` is asserted at runtime and covered
  by `test_no_record_is_silently_dropped`.
- 30 labeled incidents; ground-truth root causes: emailservice ×15,
  adservice ×9, cartservice ×3, currencyservice ×3.
- Severity distribution: 169,135 info / 1,595 warning / 4,901 critical.
- Determinism: two consecutive full-pipeline runs produced
  byte-identical `events.parquet` (sha256 prefix `f1a0be06ddb164e7`
  both times).

## Service dependency graph

- **Provenance: "real"** — trace-inferred from all 30 cases' complete
  trace files (~5.3M spans), augmented with documented reference edges.
- **12 nodes, 16 edges**: 9 trace-measured (weights = observed call
  counts, from 1,019,344 for frontend→productcatalogservice down to
  6,096 for checkoutservice→emailservice) + 7 documented reference
  edges (weight 1.0 placeholder) covering services RE3-OB tracing never
  observes (adservice, cartservice, redis, shippingservice paths).
  Per-edge `provenance` attribute records which is which; see
  docs/data_card.md for the full rationale.
- `validate_graph()` returns **no problems** (no orphan nodes, weakly
  connected, all edge weights positive).
- Artifacts: `data/processed/service_graph.gpickle`,
  `data/processed/service_graph.png`.

## Tests

`pytest tests/` → **23 passed, 0 failed** (schema strictness, loader
normalization + rejection reasons, no-silent-drop accounting, pipeline
determinism, stride-cap behavior, trace/file-based graph inference,
reference-edge augmentation, synthetic-graph determinism, graph
validation, provenance labels).

## Acceptance criteria

- [x] `python -m src.data_loader` runs end-to-end on RCAEval and produces `data/processed/events.parquet` (175,631 rows, 3.76 MB)
- [x] `rejected_records.jsonl` exists; all 2,476 entries have populated `rejection_reason`
- [x] Graph built via `build_service_graph()`, saved to `service_graph.gpickle`, visualized to `service_graph.png`
- [x] `validate_graph()` returns an empty list on the final graph
- [x] `docs/data_card.md` has all five required sections with real run values
- [x] All tests pass (23/23)
- [x] README documents download, single-command regeneration, and seed (42)

## Deviations from the phase prompt (explicit)

1. **Hybrid graph augmentation (user-approved):** the full trace corpus
   yields exactly 9 caller→callee edges; rather than discarding measured
   reality for a synthetic topology, the real graph is augmented with 7
   documented Online Boutique reference edges (per-edge provenance,
   placeholder weight 1.0). `MIN_REAL_EDGES` set to 8 (below the
   measured 9) with the rationale documented in `src/config.py` and the
   data card.
2. **Volume control:** ingestion caps each case at 2,000 records per
   source via deterministic stride subsampling over the
   [inject−300s, inject+600s] window (raw corpus is ~7M+ records).
   Documented in the data card; selection, not silent dropping — the
   rejection ledger covers 100% of records entering normalization.
3. **Dataset scope:** RE3-OB only (190 MB) rather than all nine RCAEval
   datasets (RE2 alone is 4.2 GB); RE3-OB is the multi-source suite
   (metrics + logs + traces) matching this project's needs.
