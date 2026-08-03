"""RCAEval RE3-OB ingestion and normalization into the unified event schema.

Pipeline stages:
  1. download_rcaeval      — idempotent Zenodo download + extraction
  2. load_raw_*            — bounded, deterministic raw record loading
  3. normalize_to_unified_schema — strict validation; every rejected
     record carries a rejection_reason (silent drops are forbidden)
  4. build_unified_dataset — full pipeline to events.parquet +
     rejected_records.jsonl with a printed summary

Volume control (documented, deterministic — see data_card.md): each
incident case is sliced to the window [inject_time -
INCIDENT_WINDOW_BEFORE_S, inject_time + INCIDENT_WINDOW_AFTER_S] and
capped at MAX_RECORDS_PER_CASE_PER_SOURCE records per source type,
taking the head of the time-ordered stream. Records outside this
selection are out of scope by design, not "dropped": rejection
accounting applies to every record that enters normalization.
"""

import json
import logging
import math
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests
from tqdm import tqdm

from src.config import (
    DEFAULT_SEED,
    GRPC_OK_STATUS,
    INCIDENT_WINDOW_AFTER_S,
    INCIDENT_WINDOW_BEFORE_S,
    LOG_CRITICAL_KEYWORDS,
    LOG_WARNING_KEYWORDS,
    MAD_Z_SCALE,
    MAX_RECORDS_PER_CASE_PER_SOURCE,
    METRIC_CRITICAL_Z,
    METRIC_WARNING_Z,
    RCAEVAL_DATASET_KEY,
    RCAEVAL_DOWNLOAD_URL,
)
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)

DATASET_DIR_NAME = RCAEVAL_DATASET_KEY.removesuffix(".zip")  # "RE3-OB"
_DOWNLOAD_CHUNK_BYTES = 1 << 20


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------
def download_rcaeval(dest_dir: str) -> None:
    """Download and extract RCAEval RE3-OB into dest_dir. Idempotent."""
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    extracted = dest / DATASET_DIR_NAME
    if extracted.is_dir() and any(extracted.iterdir()):
        logger.info("Dataset already extracted at %s — skipping download.", extracted)
        return

    zip_path = dest / RCAEVAL_DATASET_KEY
    if not zip_path.is_file():
        logger.info("Downloading %s -> %s", RCAEVAL_DOWNLOAD_URL, zip_path)
        with requests.get(RCAEVAL_DOWNLOAD_URL, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("content-length", 0))
            with open(zip_path, "wb") as f, tqdm(
                total=total, unit="B", unit_scale=True, desc=RCAEVAL_DATASET_KEY
            ) as bar:
                for chunk in resp.iter_content(chunk_size=_DOWNLOAD_CHUNK_BYTES):
                    f.write(chunk)
                    bar.update(len(chunk))
    else:
        logger.info("Zip already present at %s — skipping download.", zip_path)

    logger.info("Extracting %s", zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(dest)


# ---------------------------------------------------------------------------
# Case discovery
# ---------------------------------------------------------------------------
def discover_cases(raw_dir: str) -> list[dict]:
    """Enumerate incident case instances under raw_dir.

    Each case dict: {case_dir, incident_id, root_cause_service,
    fault_type, inject_time}. Case layout: RE3-OB/{service}_{fault}/{instance}/.
    Cases missing inject_time.txt are logged and skipped from discovery
    (they cannot be windowed); this is reported, not silent.
    """
    dataset_root = Path(raw_dir) / DATASET_DIR_NAME
    if not dataset_root.is_dir():
        raise FileNotFoundError(
            f"Dataset root {dataset_root} not found — run download_rcaeval first."
        )
    cases: list[dict] = []
    for combo_dir in sorted(dataset_root.iterdir()):
        if not combo_dir.is_dir():
            continue
        service, _, fault = combo_dir.name.rpartition("_")
        for instance_dir in sorted(combo_dir.iterdir(), key=lambda p: p.name):
            if not instance_dir.is_dir():
                continue
            inject_file = instance_dir / "inject_time.txt"
            if not inject_file.is_file():
                logger.warning("Case %s has no inject_time.txt — skipped.", instance_dir)
                continue
            cases.append(
                {
                    "case_dir": instance_dir,
                    "incident_id": f"re3-ob_{service}_{fault}_{instance_dir.name}",
                    "root_cause_service": service,
                    "fault_type": fault,
                    "inject_time": int(inject_file.read_text().strip()),
                }
            )
    return cases


def _window_bounds(inject_time: int) -> tuple[int, int]:
    return (
        inject_time - INCIDENT_WINDOW_BEFORE_S,
        inject_time + INCIDENT_WINDOW_AFTER_S,
    )


def _stride_cap(df: "pd.DataFrame", cap: int = MAX_RECORDS_PER_CASE_PER_SOURCE) -> "pd.DataFrame":
    """Deterministic stride subsample: every k-th row of the time-ordered
    frame, so the selection spans the whole incident window (before,
    during, and after injection) instead of biasing to the window head.
    """
    if len(df) <= cap:
        return df
    stride = math.ceil(len(df) / cap)
    return df.iloc[::stride].head(cap)


# ---------------------------------------------------------------------------
# Raw loading (no value transformation — selection and reshaping only)
# ---------------------------------------------------------------------------
def load_raw_traces(raw_dir: str) -> list[dict]:
    """Load raw trace-span records from disk, no transformation yet.

    Caller resolution: parentSpanID is joined against the case's full
    spanID->serviceName map (before windowing) so callers are not lost at
    the window edge. Each record keeps raw field values.
    """
    records: list[dict] = []
    for case in discover_cases(raw_dir):
        path = case["case_dir"] / "traces.csv"
        if not path.is_file():
            logger.warning("%s missing traces.csv — no trace records for this case.", path)
            continue
        df = pd.read_csv(
            path,
            usecols=[
                "traceID",
                "spanID",
                "serviceName",
                "operationName",
                "startTime",
                "duration",
                "statusCode",
                "parentSpanID",
            ],
            dtype={"spanID": str, "parentSpanID": str, "serviceName": str},
        )
        span_to_service = dict(zip(df["spanID"], df["serviceName"]))
        start_s, end_s = _window_bounds(case["inject_time"])
        df = df[(df["startTime"] >= start_s * 1_000_000) & (df["startTime"] <= end_s * 1_000_000)]
        df = _stride_cap(df.sort_values(["startTime", "spanID"], kind="mergesort"))
        for row in df.itertuples(index=False):
            parent = row.parentSpanID if isinstance(row.parentSpanID, str) else None
            records.append(
                {
                    "start_time_us": row.startTime,
                    "service": row.serviceName,
                    "operation": row.operationName,
                    "duration_us": row.duration,
                    "status_code": row.statusCode,
                    "caller_service": span_to_service.get(parent) if parent else None,
                    "incident_id": case["incident_id"],
                    "ground_truth_root_cause": case["root_cause_service"],
                }
            )
    return records


def load_raw_logs(raw_dir: str) -> list[dict]:
    """Load raw log records from disk, no transformation yet."""
    records: list[dict] = []
    for case in discover_cases(raw_dir):
        path = case["case_dir"] / "logs.csv"
        if not path.is_file():
            logger.warning("%s missing logs.csv — no log records for this case.", path)
            continue
        df = pd.read_csv(
            path,
            usecols=["timestamp", "container_name", "message"],
            dtype={"container_name": str},
        )
        start_s, end_s = _window_bounds(case["inject_time"])
        df = df[
            (df["timestamp"] >= start_s * 1_000_000_000)
            & (df["timestamp"] <= end_s * 1_000_000_000)
        ]
        df = _stride_cap(df.sort_values("timestamp", kind="mergesort"))
        for row in df.itertuples(index=False):
            records.append(
                {
                    "timestamp_ns": row.timestamp,
                    "service": row.container_name,
                    "message": row.message,
                    "incident_id": case["incident_id"],
                    "ground_truth_root_cause": case["root_cause_service"],
                }
            )
    return records


def load_raw_metrics(raw_dir: str) -> list[dict]:
    """Load raw metric samples from disk, no transformation yet.

    metrics.csv is wide ({service}_{metric-name} columns); it is melted to
    one record per (time, column) sample. Melting reshapes — it does not
    alter values. NaN samples are kept so normalization can reject them
    with an explicit reason instead of silently dropping them here.
    """
    records: list[dict] = []
    for case in discover_cases(raw_dir):
        path = case["case_dir"] / "metrics.csv"
        if not path.is_file():
            logger.warning("%s missing metrics.csv — no metric records for this case.", path)
            continue
        df = pd.read_csv(path)
        start_s, end_s = _window_bounds(case["inject_time"])
        df = df[(df["time"] >= start_s) & (df["time"] <= end_s)]
        df = df.sort_values("time", kind="mergesort")
        long = df.melt(id_vars=["time"], var_name="column", value_name="value")
        # Deterministic cap: time-ordered, then column name as tiebreak.
        long = _stride_cap(long.sort_values(["time", "column"], kind="mergesort"))
        for row in long.itertuples(index=False):
            records.append(
                {
                    "timestamp_s": row.time,
                    "column": row.column,
                    "value": row.value,
                    "incident_id": case["incident_id"],
                    "ground_truth_root_cause": case["root_cause_service"],
                }
            )
    return records


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------
def _reject(record: dict, reason: str, rejected: list[dict]) -> None:
    rejected.append({**record, "rejection_reason": reason})


def _log_severity(message: str) -> str:
    lowered = message.lower()
    if any(k in lowered for k in LOG_CRITICAL_KEYWORDS):
        return "critical"
    if any(k in lowered for k in LOG_WARNING_KEYWORDS):
        return "warning"
    return "info"


def _metric_z_scores(records: list[dict]) -> dict[int, float]:
    """Robust z-score per metric sample, grouped by (incident_id, column).

    z = MAD_Z_SCALE * (x - median) / MAD within the group. MAD == 0 with
    x != median yields inf (any deviation from an otherwise-constant
    metric is treated as maximal). Returns {record index -> z}.
    NaN values get z = NaN (they will be rejected downstream anyway).
    """
    groups: dict[tuple, list[int]] = {}
    for i, r in enumerate(records):
        groups.setdefault((r.get("incident_id"), r.get("column")), []).append(i)

    z_by_index: dict[int, float] = {}
    for indices in groups.values():
        values = pd.Series([records[i].get("value") for i in indices], dtype="float64")
        median = values.median()
        mad = (values - median).abs().median()
        for i, x in zip(indices, values):
            if pd.isna(x):
                z_by_index[i] = float("nan")
            elif mad == 0:
                z_by_index[i] = 0.0 if x == median else float("inf")
            else:
                z_by_index[i] = MAD_Z_SCALE * (x - median) / mad
    return z_by_index


def _metric_severity(z: float) -> str:
    if abs(z) >= METRIC_CRITICAL_Z:
        return "critical"
    if abs(z) >= METRIC_WARNING_Z:
        return "warning"
    return "info"


def _split_metric_column(column: str) -> tuple[str, str] | None:
    """'adservice_container-cpu-usage-seconds-total' -> (service, metric)."""
    service, sep, metric = column.partition("_")
    if not sep or not service or not metric:
        return None
    return service, metric


def normalize_to_unified_schema(
    raw_records: list[dict],
    source_type: str,  # "trace" | "log" | "metric"
) -> tuple[list[IncidentEvent], list[dict]]:
    """Convert raw records to validated IncidentEvents.

    Returns (valid_events, rejected_records). Every rejected record dict
    gains a "rejection_reason" key. len(valid) + len(rejected) always
    equals len(raw_records) — nothing is silently dropped.
    """
    if source_type not in ("trace", "log", "metric"):
        raise ValueError(f"unknown source_type {source_type!r}")

    valid: list[IncidentEvent] = []
    rejected: list[dict] = []

    metric_z = _metric_z_scores(raw_records) if source_type == "metric" else {}

    for i, record in enumerate(raw_records):
        try:
            if source_type == "trace":
                event = _normalize_trace(record)
            elif source_type == "log":
                event = _normalize_log(record)
            else:
                event = _normalize_metric(record, metric_z[i])
        except _RejectRecord as e:
            _reject(record, str(e), rejected)
            continue
        except Exception as e:  # pydantic ValidationError or anything unexpected
            _reject(record, f"schema validation failed: {e}", rejected)
            continue
        valid.append(event)

    assert len(valid) + len(rejected) == len(raw_records), (
        "accounting violation: valid + rejected != raw input"
    )
    return valid, rejected


class _RejectRecord(Exception):
    """Raised internally to reject a record with an explicit reason."""


def _parse_epoch(value, unit_divisor: float, field: str) -> datetime:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        raise _RejectRecord(f"missing {field}")
    try:
        return datetime.fromtimestamp(float(value) / unit_divisor, tz=timezone.utc)
    except (ValueError, OSError, OverflowError) as e:
        raise _RejectRecord(f"unparseable {field} ({value!r}): {e}") from e


def _require_service(record: dict, field: str = "service") -> str:
    service = record.get(field)
    if not isinstance(service, str) or not service.strip():
        raise _RejectRecord(f"missing or empty {field}")
    return service.strip()


def _normalize_trace(record: dict) -> IncidentEvent:
    timestamp = _parse_epoch(record.get("start_time_us"), 1_000_000, "startTime")
    service = _require_service(record)

    status = record.get("status_code")
    has_status = status is not None and not (isinstance(status, float) and math.isnan(status))
    severity = "critical" if has_status and float(status) != GRPC_OK_STATUS else "info"

    operation = record.get("operation")
    op_text = operation if isinstance(operation, str) and operation else "unknown-op"
    parts = [f"span {op_text}"]
    caller = record.get("caller_service")
    if isinstance(caller, str) and caller.strip():
        parts.append(f"caller={caller.strip()}")
    duration = record.get("duration_us")
    if duration is not None and not (isinstance(duration, float) and math.isnan(duration)):
        parts.append(f"duration_us={int(duration)}")
    if has_status:
        parts.append(f"status={float(status):g}")

    return IncidentEvent(
        timestamp=timestamp,
        service=service,
        signal_type="trace_span",
        severity=severity,
        message=" ".join(parts),
        metric_value=None,
        incident_id=record["incident_id"],
        ground_truth_root_cause=record.get("ground_truth_root_cause"),
    )


def _normalize_log(record: dict) -> IncidentEvent:
    timestamp = _parse_epoch(record.get("timestamp_ns"), 1_000_000_000, "timestamp")
    service = _require_service(record)
    message = record.get("message")
    if not isinstance(message, str) or not message.strip():
        raise _RejectRecord("missing or empty log message")

    return IncidentEvent(
        timestamp=timestamp,
        service=service,
        signal_type="log",
        severity=_log_severity(message),
        message=message.strip(),
        metric_value=None,
        incident_id=record["incident_id"],
        ground_truth_root_cause=record.get("ground_truth_root_cause"),
    )


def _normalize_metric(record: dict, z: float) -> IncidentEvent:
    timestamp = _parse_epoch(record.get("timestamp_s"), 1, "time")
    column = record.get("column")
    if not isinstance(column, str) or not column.strip():
        raise _RejectRecord("missing metric column name")
    split = _split_metric_column(column)
    if split is None:
        raise _RejectRecord(f"metric column {column!r} does not match {{service}}_{{metric}} format")
    service, metric_name = split

    value = record.get("value")
    if value is None or (isinstance(value, float) and math.isnan(value)):
        raise _RejectRecord(f"metric value is NaN/missing for column {column!r}")

    z_text = "inf" if math.isinf(z) else f"{z:.2f}"
    return IncidentEvent(
        timestamp=timestamp,
        service=service,
        signal_type="metric",
        severity=_metric_severity(z),
        message=f"{metric_name} = {float(value):.6g} (robust z={z_text})",
        metric_value=float(value),
        incident_id=record["incident_id"],
        ground_truth_root_cause=record.get("ground_truth_root_cause"),
    )


# ---------------------------------------------------------------------------
# Full pipeline
# ---------------------------------------------------------------------------
def build_unified_dataset(raw_dir: str, processed_dir: str, seed: int = DEFAULT_SEED) -> None:
    """Load all three sources, normalize, write parquet + rejected jsonl.

    Deterministic given the same raw_dir: loading is time-ordered with
    stable sorts and head-capping; no random sampling occurs (`seed` is
    accepted for interface stability and future use).
    """
    processed = Path(processed_dir)
    processed.mkdir(parents=True, exist_ok=True)

    all_events: list[IncidentEvent] = []
    all_rejected: list[dict] = []
    totals: dict[str, tuple[int, int]] = {}

    for source_type, loader in (
        ("trace", load_raw_traces),
        ("log", load_raw_logs),
        ("metric", load_raw_metrics),
    ):
        raw = loader(raw_dir)
        valid, rejected = normalize_to_unified_schema(raw, source_type)
        totals[source_type] = (len(raw), len(valid))
        all_events.extend(valid)
        all_rejected.extend(rejected)

    # Canonical global ordering: timestamp, then incident/service for ties.
    all_events.sort(key=lambda e: (e.timestamp, e.incident_id, e.service, e.message))

    events_df = pd.DataFrame([e.model_dump() for e in all_events])
    events_path = processed / "events.parquet"
    events_df.to_parquet(events_path, index=False)

    rejected_path = processed / "rejected_records.jsonl"
    with open(rejected_path, "w", encoding="utf-8") as f:
        for record in all_rejected:
            f.write(json.dumps(record, default=str) + "\n")

    reason_counts: dict[str, int] = {}
    for record in all_rejected:
        reason_counts[record["rejection_reason"]] = (
            reason_counts.get(record["rejection_reason"], 0) + 1
        )

    total_in = sum(n for n, _ in totals.values())
    total_valid = sum(v for _, v in totals.values())
    print("=" * 70)
    print("build_unified_dataset summary")
    print("=" * 70)
    for source_type, (n_in, n_valid) in totals.items():
        print(f"  {source_type:>7}: {n_in:>8} in -> {n_valid:>8} valid, {n_in - n_valid} rejected")
    print(f"  total records in : {total_in}")
    print(f"  valid events out : {total_valid}")
    print(f"  rejected out     : {len(all_rejected)}")
    print("  rejection reasons:")
    if reason_counts:
        for reason, count in sorted(reason_counts.items(), key=lambda kv: -kv[1]):
            print(f"    {count:>7}  {reason}")
    else:
        print("    (none)")
    print(f"  events parquet   : {events_path}")
    print(f"  rejected jsonl   : {rejected_path}")
    assert total_in == total_valid + len(all_rejected), (
        "accounting violation: totals do not balance"
    )


def load_events_parquet(path: str) -> list[IncidentEvent]:
    """Read events.parquet back into validated IncidentEvent objects."""
    df = pd.read_parquet(path)
    df = df.astype(object).where(pd.notna(df), None)
    return [IncidentEvent(**row) for row in df.to_dict(orient="records")]


if __name__ == "__main__":
    from src.config import PROCESSED_DIR, RAW_DIR

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    download_rcaeval(str(RAW_DIR))
    build_unified_dataset(str(RAW_DIR), str(PROCESSED_DIR), seed=DEFAULT_SEED)
