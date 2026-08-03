"""Tests for RCAEval ingestion and normalization.

Uses the mini_raw_dir fixture (tests/conftest.py): a miniature
RE3-OB-shaped dataset materialized on disk so every loader function is
exercised end-to-end without requiring the real 190 MB download.
"""

import json

import pandas as pd

from src.data_loader import (
    _stride_cap,
    build_unified_dataset,
    discover_cases,
    load_raw_logs,
    load_raw_metrics,
    load_raw_traces,
    normalize_to_unified_schema,
)
from tests.conftest import INJECT_TIME


def test_discover_cases_finds_case_with_ground_truth(mini_raw_dir):
    cases = discover_cases(str(mini_raw_dir))
    assert len(cases) == 1
    assert cases[0]["incident_id"] == "re3-ob_adservice_f3_1"
    assert cases[0]["root_cause_service"] == "adservice"
    assert cases[0]["inject_time"] == INJECT_TIME


def test_normalize_produces_valid_events_for_well_formed_raw_records(mini_raw_dir):
    raw = load_raw_traces(str(mini_raw_dir))
    valid, rejected = normalize_to_unified_schema(raw, "trace")
    assert len(valid) == 4 and rejected == []

    # Caller resolution: child spans carry caller=frontend in the message.
    child_messages = [e.message for e in valid if "caller=" in e.message]
    assert len(child_messages) == 2
    assert all("caller=frontend" in m for m in child_messages)

    # gRPC status 12 -> critical; status 0 / root span -> info.
    severities = sorted(e.severity for e in valid)
    assert severities == ["critical", "info", "info", "info"]


def test_normalize_rejects_malformed_records_with_reason(mini_raw_dir):
    raw = load_raw_logs(str(mini_raw_dir))
    valid, rejected = normalize_to_unified_schema(raw, "log")
    # 4 raw logs: 2 good, 1 empty message, 1 empty container_name.
    assert len(valid) == 2
    assert len(rejected) == 2
    reasons = sorted(r["rejection_reason"] for r in rejected)
    assert any("empty log message" in r for r in reasons)
    assert any("service" in r for r in reasons)

    # Keyword severity: the rpc error line must be critical.
    error_events = [e for e in valid if "rpc error" in e.message]
    assert error_events and error_events[0].severity == "critical"


def test_metric_nan_rejected_and_spike_flagged(mini_raw_dir):
    raw = load_raw_metrics(str(mini_raw_dir))
    valid, rejected = normalize_to_unified_schema(raw, "metric")
    # 6 melted samples (2 columns x 3 rows): 1 NaN rejected, 5 valid.
    assert len(valid) == 5
    assert len(rejected) == 1
    assert "NaN" in rejected[0]["rejection_reason"]

    # The adservice CPU spike (0.02 -> 0.9 -> 0.021) must not be "info".
    spike = [
        e
        for e in valid
        if e.service == "adservice" and e.metric_value is not None and e.metric_value > 0.5
    ]
    assert spike and spike[0].severity in ("warning", "critical")


def test_no_record_is_silently_dropped(mini_raw_dir):
    for loader, source_type in (
        (load_raw_traces, "trace"),
        (load_raw_logs, "log"),
        (load_raw_metrics, "metric"),
    ):
        raw = loader(str(mini_raw_dir))
        valid, rejected = normalize_to_unified_schema(raw, source_type)
        assert len(valid) + len(rejected) == len(raw)


def test_build_unified_dataset_is_deterministic_given_same_seed(mini_raw_dir, tmp_path):
    out1 = tmp_path / "processed1"
    out2 = tmp_path / "processed2"
    build_unified_dataset(str(mini_raw_dir), str(out1), seed=42)
    build_unified_dataset(str(mini_raw_dir), str(out2), seed=42)

    df1 = pd.read_parquet(out1 / "events.parquet")
    df2 = pd.read_parquet(out2 / "events.parquet")
    pd.testing.assert_frame_equal(df1, df2)

    r1 = (out1 / "rejected_records.jsonl").read_text()
    r2 = (out2 / "rejected_records.jsonl").read_text()
    assert r1 == r2


def test_stride_cap_spans_whole_window_deterministically():
    df = pd.DataFrame({"t": range(10_000)})
    capped = _stride_cap(df, cap=100)
    assert len(capped) == 100
    # Must reach deep into the tail, not just the head of the window.
    assert capped["t"].iloc[-1] >= 9_000
    # Deterministic: same input -> same selection.
    pd.testing.assert_frame_equal(capped, _stride_cap(df, cap=100))
    # Under cap: untouched.
    small = pd.DataFrame({"t": range(50)})
    pd.testing.assert_frame_equal(_stride_cap(small, cap=100), small)


def test_build_unified_dataset_outputs_and_rejection_reasons(mini_raw_dir, tmp_path):
    out = tmp_path / "processed"
    build_unified_dataset(str(mini_raw_dir), str(out), seed=42)

    events = pd.read_parquet(out / "events.parquet")
    assert set(events["signal_type"]) == {"trace_span", "log", "metric"}
    assert (events["incident_id"] == "re3-ob_adservice_f3_1").all()
    assert (events["ground_truth_root_cause"] == "adservice").all()

    with open(out / "rejected_records.jsonl", encoding="utf-8") as f:
        rejected = [json.loads(line) for line in f]
    assert rejected, "mini dataset intentionally contains rejectable records"
    assert all(r.get("rejection_reason") for r in rejected)
