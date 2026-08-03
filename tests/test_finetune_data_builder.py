"""Tests for fine-tune data construction — leakage lock and the
framing-from-flags-not-correctness rule."""

import json

import pytest

from src.config import (
    EVAL_TEST_SET_JSON,
    FRAMING_CONFIDENT,
    FRAMING_HEDGED,
    SUMMARY_INPUT_TOP_ALERTS,
)
from src.finetune_data_builder import (
    build_summary_input,
    build_target_summary,
    generate_synthetic_incidents,
)


def _ranker_output(n_alerts: int = 3, low_confidence: bool = False, top_flag: bool = False):
    ranking = []
    for i in range(n_alerts):
        ranking.append(
            {
                "alert_id": f"a{i}",
                "service": f"svc{i}",
                "rank": i + 1,
                "final_score": 1.0 - i * 0.1,
                "embedding_score": 0.5,
                "embedding_reliable": True,
                "timestamp_score": 0.5,
                "graph_score": 0.5,
                "dominant_signal_is_unreliable_embedding": top_flag if i == 0 else False,
            }
        )
    return {
        "ranking": ranking,
        "confidence": {
            "top_candidate_id": "a0",
            "confidence": 0.02 if low_confidence else 0.4,
            "low_confidence": low_confidence,
            "reason": "test reason",
        },
    }


def test_no_eval_test_set_incident_leaks_into_finetune_data():
    """Real assertion over the actual artifacts on disk: every finetune
    split's incident_ids are disjoint from the frozen eval set's."""
    frozen = {
        c["incident_id"]
        for c in json.loads(EVAL_TEST_SET_JSON.read_text(encoding="utf-8"))
    }
    assert len(frozen) == 30
    from src.config import FINETUNE_DIR

    checked = 0
    for split in ("train", "val", "test"):
        path = FINETUNE_DIR / f"{split}.jsonl"
        assert path.is_file(), f"{path} missing — run -m src.finetune_data_builder"
        with open(path, encoding="utf-8") as f:
            ids = {json.loads(line)["incident_id"] for line in f}
        assert ids.isdisjoint(frozen), f"{split} split leaks frozen incidents"
        checked += len(ids)
    assert checked > 0


def test_confidence_framing_derived_from_ranker_flags_not_correctness():
    """Low-confidence ranker + CORRECT answer must still hedge; confident
    ranker + WRONG answer must still read confident. Correctness cannot
    leak into framing."""
    low_conf = _ranker_output(low_confidence=True)
    hedged_but_correct = build_target_summary(
        "synthetic_cpu_spike_svc0_0001", low_conf, "svc0", ranker_was_correct=True
    )
    assert hedged_but_correct["confidence_framing"] == FRAMING_HEDGED

    confident = _ranker_output(low_confidence=False)
    confident_but_wrong = build_target_summary(
        "synthetic_cpu_spike_svc9_0002", confident, "svc9", ranker_was_correct=False
    )
    assert confident_but_wrong["confidence_framing"] == FRAMING_CONFIDENT

    # Flipping ONLY ranker_was_correct changes nothing at all.
    a = build_target_summary("synthetic_memory_leak_x_1", low_conf, "svc0", True)
    b = build_target_summary("synthetic_memory_leak_x_1", low_conf, "svc0", False)
    assert a == b


def test_unreliable_embedding_flag_also_forces_hedging():
    flagged = _ranker_output(low_confidence=False, top_flag=True)
    target = build_target_summary("synthetic_timeout_cascade_y_3", flagged, "svc0", True)
    assert target["confidence_framing"] == FRAMING_HEDGED
    assert "also check" in target["suggested_next_action"]


def test_build_summary_input_bounds_alert_list_length():
    big = _ranker_output(n_alerts=40)
    text = build_summary_input("inc-big", [], big)
    listed = [line for line in text.splitlines() if line.strip().startswith("#")]
    assert len(listed) == SUMMARY_INPUT_TOP_ALERTS
    assert f"(+{40 - SUMMARY_INPUT_TOP_ALERTS} more lower-ranked alerts omitted)" in text
    # Confidence signals must be present in the input.
    assert "low_confidence=" in text
    assert "dominant_signal_is_unreliable_embedding=" in text


def test_generate_synthetic_incidents_deterministic():
    import networkx as nx

    g = nx.DiGraph()
    g.add_edge("frontend", "checkout", weight=2.0)
    g.add_edge("checkout", "payment", weight=1.0)
    a = generate_synthetic_incidents(g, n_incidents=5, seed=7)
    b = generate_synthetic_incidents(g, n_incidents=5, seed=7)
    assert [i["incident_id"] for i in a] == [i["incident_id"] for i in b]
    assert all(x["alerts"][0].severity == "critical" for x in a)
    # Root alert is the incident's ground truth.
    for inc in a:
        assert inc["alerts"][0].service == inc["root_cause"]
