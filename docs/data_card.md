# Data Card: AI Incident Commander

## Source

- **Dataset:** RCAEval RE3-OB (Online Boutique, multi-source: metrics + logs + traces)
- **Version:** Zenodo record [14590730](https://zenodo.org/records/14590730) (DOI: 10.5281/zenodo.14590730), file `RE3-OB.zip` (190,838,064 bytes)
- **Download date:** 2026-07-04
- **License:** MIT (per the [RCAEval repository](https://github.com/phamquiluan/RCAEval): "For the code implemented by us and for our datasets, we distribute them under the MIT LICENSE")
- **Contents:** 30 labeled failure cases (10 `{service}_{fault}` combinations × 3 instances) with code-level faults f1–f5 injected into Google's Online Boutique microservice demo. Each case provides `metrics.csv` (wide, 394 columns), `logs.csv` (~70K lines), `traces.csv` (~165K spans), and `inject_time.txt` (fault injection Unix timestamp).

## Real vs. Synthetic Breakdown

- **Events: 100% derived from real RCAEval data, 0% synthetic.** All 175,631 events in `events.parquet` originate from RE3-OB telemetry records. Severity labels are *derived* (heuristics documented below), but every timestamp, service name, message, and metric value is real.
- **Service dependency graph: "real"** (provenance return value of `build_service_graph`), with a documented augmentation:
  - **9 of 16 edges** are trace-measured (`provenance="trace"`): inferred from parent→child span relationships across **all 30 cases' complete trace files** (~5.3M spans, no subsampling). Edge weight = observed call count (e.g. `frontend → productcatalogservice` = 1,019,344 calls).
  - **7 of 16 edges** are documented reference edges (`provenance="reference"`, weight = 1.0 placeholder, call frequency unmeasured): `frontend→adservice`, `frontend→cartservice`, `frontend→shippingservice`, `checkoutservice→cartservice`, `checkoutservice→shippingservice`, `cartservice→redis`, `loadgenerator→frontend`. Source: [Google microservices-demo architecture](https://github.com/GoogleCloudPlatform/microservices-demo).
  - **Why augmentation was necessary:** the full RE3-OB trace corpus yields exactly 9 distinct caller→callee edges — RE3-OB tracing never covers adservice, cartservice, redis, or shippingservice call paths, yet adservice alone is the ground-truth root cause in 9/30 cases and cartservice in 3/30. Without reference edges, 12/30 incidents would have no graph-position signal. `MIN_REAL_EDGES = 8` in `src/config.py` documents the threshold decision relative to this measured count.
  - Every edge carries a `provenance` attribute; nothing is presented as measured that is not.

## Preprocessing Applied

- Case discovery: incident cases enumerated from `RE3-OB/{service}_{fault}/{instance}/` directory layout; `ground_truth_root_cause` = the `{service}` prefix of the case directory (RCAEval's labeling convention); `incident_id` = `re3-ob_{service}_{fault}_{instance}`.
- Incident windowing: each case's records sliced to `[inject_time − 300 s, inject_time + 600 s]` (`INCIDENT_WINDOW_BEFORE_S` / `INCIDENT_WINDOW_AFTER_S` in `src/config.py`).
- Volume cap: deterministic **stride subsampling** to ≤ 2,000 records per source type per case (`MAX_RECORDS_PER_CASE_PER_SOURCE`) — every k-th row of the time-ordered stream, so coverage spans pre-, during-, and post-injection (an earlier head-based cap was rejected because it biased selection to pre-injection traffic).
- Traces: caller service resolved by joining `parentSpanID` against the case's **full** `spanID → serviceName` map (built before windowing so window-edge parents still resolve); severity = `critical` iff gRPC `statusCode` ∉ {0, empty} else `info`; message = `span {operationName} caller={service} duration_us={n} status={code}`.
- Logs: `container_name` → `service`; severity via case-insensitive keyword lists (`LOG_CRITICAL_KEYWORDS` / `LOG_WARNING_KEYWORDS` in config); message whitespace-trimmed, otherwise verbatim.
- Metrics: wide → long melt (one record per `(time, column)` sample); column split into `{service}_{metric-name}` on first underscore; severity from robust z-score per `(incident, column)` group — `z = 0.6745·(x − median)/MAD`, warning at |z| ≥ 3, critical at |z| ≥ 6 (`METRIC_*_Z` in config); `metric_value` = raw float, unmodified.
- Timestamps: epoch seconds (metrics), microseconds (traces), nanoseconds (logs) all parsed to timezone-aware UTC datetimes.
- Global ordering: stable sort by `(timestamp, incident_id, service, message)`.
- Validation: every record passes the pydantic `IncidentEvent` schema or is rejected with an explicit reason (below). No coercion, no fills.

## Rejected Records

- **Total records in:** 178,107
- **Valid events out:** 175,631
- **Rejected: 2,476 (1.39%)**
- Rejection reason breakdown:

| Reason | Count |
|---|---|
| `metric value is NaN/missing for column '<name>'` (raw gaps in RE3-OB metric time series; column name preserved per record in `rejected_records.jsonl`) | 2,476 |
| any other reason | 0 |

Per-source accounting (valid + rejected = in, enforced by assertion):

| Source | In | Valid | Rejected |
|---|---|---|---|
| trace | 59,477 | 59,477 | 0 |
| log | 58,732 | 58,732 | 0 |
| metric | 59,898 | 57,422 | 2,476 |

## Known Limitations

- **Skewed root-cause label distribution:** emailservice 15/30, adservice 9/30, cartservice 3/30, currencyservice 3/30. Seven of the eleven application services never appear as a root cause, which limits per-service generalization claims in later eval phases.
- **Partial tracing coverage:** RE3-OB traces observe only 8 services; the 7 reference edges carry placeholder weight 1.0 (topology real per upstream docs, traffic volume unmeasured).
- **Non-service telemetry entities:** metric columns include Kubernetes node hosts (`ip-192-168-*`), the `frontend-external` gateway, and `loadgenerator`. These are kept as events (they are real signals) but only application services + `loadgenerator`/`redis` appear in the dependency graph.
- **Derived severity:** severity labels come from documented heuristics (log keywords, robust z-scores, gRPC status), not operator annotations. The z-scores are computed on the stride-subsampled window (≤ 2,000 samples/case), so per-column medians rest on few samples for sparsely sampled metrics.
- **Single system, code-level faults only:** one microservice system (Online Boutique), 5 fault types (f1–f5). No cross-system topology diversity in Phase 0.
- **`alert` signal type reserved but unused:** RE3-OB ships no alerting records; the unified schema supports `signal_type="alert"` for later phases.
- **Timestamp granularity mismatch:** metrics are sampled at a coarse scrape interval while logs/traces have ns/µs precision — timestamp-ordering signals in Phase 2 must respect this asymmetry.
- **Subsampling is documented selection, not rejection:** records outside the incident window or skipped by the stride cap never enter normalization and are not counted in the rejection ledger (which covers 100% of records that enter `normalize_to_unified_schema`).
