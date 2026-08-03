"""Shared fixtures: a miniature RE3-OB-shaped dataset on disk."""

import getpass
import os
import tempfile
from pathlib import Path

import pandas as pd
import pytest

from src.data_loader import DATASET_DIR_NAME

# ---------------------------------------------------------------------------
# Temp-root guard (runs at import, before any tmp_path fixture is resolved)
# ---------------------------------------------------------------------------
# pytest builds every `tmp_path` under `<system temp>/pytest-of-<user>`. If that
# directory already exists with ACLs that deny creation inside it, EVERY test
# taking `tmp_path` errors at setup with PermissionError (WinError 5) — 23 tests
# on this machine, none of them for a reason in this repository. Deleting the
# stale directory requires elevation, so the suite guards itself instead.
#
# The probe is deliberately conditional: on a healthy environment (any fresh
# clone, any Linux/macOS box) it succeeds and nothing is redirected, so pytest's
# standard temp behaviour is preserved. The fallback only engages where the
# default is genuinely unusable, and says so out loud rather than silently
# relocating a reviewer's temp files.


def _default_temp_root_is_usable() -> bool:
    """Can pytest actually create its `pytest-of-<user>` working directory?"""
    if os.environ.get("PYTEST_DEBUG_TEMPROOT"):
        return True  # explicitly chosen by the caller; respect it
    try:
        user = getpass.getuser()
    except Exception:  # pragma: no cover - getpass is environment-dependent
        user = "unknown"
    candidate = Path(tempfile.gettempdir()) / f"pytest-of-{user}"
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        probe = candidate / ".write-probe"
        probe.touch()
        probe.unlink()
        return True
    except OSError:
        return False


if not _default_temp_root_is_usable():  # pragma: no cover - environment-dependent
    _fallback = Path(__file__).resolve().parent.parent / ".pytest_tmp"
    _fallback.mkdir(parents=True, exist_ok=True)
    os.environ["PYTEST_DEBUG_TEMPROOT"] = str(_fallback)
    print(
        f"conftest: default pytest temp root is not writable; "
        f"redirecting PYTEST_DEBUG_TEMPROOT to {_fallback}"
    )

INJECT_TIME = 1_731_903_960  # matches real RE3-OB adservice_f3/1 injection


@pytest.fixture()
def mini_raw_dir(tmp_path: Path) -> Path:
    """RE3-OB-shaped miniature dataset: 1 case (adservice_f3, instance 1)."""
    case = tmp_path / DATASET_DIR_NAME / "adservice_f3" / "1"
    case.mkdir(parents=True)
    (case / "inject_time.txt").write_text(str(INJECT_TIME))

    t0_us = INJECT_TIME * 1_000_000
    pd.DataFrame(
        {
            "time": ["04:14"] * 4,
            "traceID": ["t1", "t1", "t2", "t3"],
            "spanID": ["s1", "s2", "s3", "s4"],
            "serviceName": ["frontend", "adservice", "adservice", "frontend"],
            "methodName": ["", "GetAds", "GetAds", ""],
            "operationName": [
                "frontend",
                "hipstershop.AdService/GetAds",
                "hipstershop.AdService/GetAds",
                "frontend",
            ],
            "startTimeMillis": [t0_us // 1000] * 4,
            "startTime": [t0_us, t0_us + 1000, t0_us + 2000, t0_us + 3000],
            "duration": [500, 1200, 900, 450],
            "statusCode": [None, 0.0, 12.0, 0.0],
            "parentSpanID": [None, "s1", "s1", None],
        }
    ).to_csv(case / "traces.csv", index=False)

    t0_ns = INJECT_TIME * 1_000_000_000
    pd.DataFrame(
        {
            "time": ["04:14"] * 4,
            "timestamp": [t0_ns, t0_ns + 1, t0_ns + 2, t0_ns + 3],
            "container_name": ["frontend", "adservice", "adservice", ""],
            "message": [
                "request started",
                "rpc error: code = Unavailable desc = connection refused",
                "",
                "orphan message with empty container",
            ],
            "pod_name": ["p1", "p2", "p2", "p3"],
            "node_name": ["n1"] * 4,
        }
    ).to_csv(case / "logs.csv", index=False)

    pd.DataFrame(
        {
            "time": [INJECT_TIME - 60, INJECT_TIME, INJECT_TIME + 60],
            "adservice_container-cpu-usage-seconds-total": [0.02, 0.9, 0.021],
            "frontend_container-cpu-usage-seconds-total": [0.5, 0.51, None],
        }
    ).to_csv(case / "metrics.csv", index=False)

    return tmp_path
