"""Tests for the Phase 4b hedge rebalancer."""

import json

import networkx as nx
import pytest

from src.hedge_rebalancer import (
    audit_hedge_distribution,
    build_rebalanced_dataset,
    generate_additional_hedge_examples,
    generate_ambiguous_incidents,
)


def _example(incident_id: str, hedge: bool) -> dict:
    flags = (
        "low_confidence=True" if hedge else "low_confidence=False"
    ) + "\n  dominant_signal_is_unreliable_embedding=False"
    return {
        "incident_id": incident_id,
        "ranker_was_correct": True,
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": f"INCIDENT {incident_id}\nRANKER CONFIDENCE SIGNALS:\n  {flags}"},
            {"role": "assistant", "content": "{}"},
        ],
    }


def _write_jsonl(path, examples):
    with open(path, "w", encoding="utf-8") as f:
        for ex in examples:
            f.write(json.dumps(ex) + "\n")


def test_audit_hedge_distribution_matches_manual_count_on_small_fixture(tmp_path):
    examples = [_example("a", True), _example("b", False), _example("c", True), _example("d", False)]
    path = tmp_path / "train.jsonl"
    _write_jsonl(path, examples)
    audit = audit_hedge_distribution(str(path))
    assert audit == {
        "total_examples": 4,
        "hedge_required_count": 2,
        "hedge_required_pct": 0.5,
        "non_hedge_count": 2,
    }


def _mini_graph():
    g = nx.DiGraph()
    g.add_edge("frontend", "checkout", weight=5.0)
    g.add_edge("checkout", "payment", weight=2.0)
    g.add_edge("frontend", "cart", weight=3.0)
    return g


def _ranker_outputs(incidents):
    """Real Phase 2 ranker on synthetic incidents (no Chroma required —
    embeddings faked as constants so embedding signal is uniform; the
    ambiguity comes from timestamps/graph, which is what the generator
    engineers)."""
    from src.embeddings import event_id
    from src.ranker import compute_confidence, rank_incident

    outputs = {}
    for inc in incidents:
        embeddings = {event_id(a): [1.0, 0.0] for a in inc["alerts"]}
        centroids = {"cat_x": [1.0, 0.0], "cat_y": [0.0, 1.0]}
        ranking = rank_incident(inc["alerts"], embeddings, centroids, _mini_graph())
        outputs[inc["incident_id"]] = {
            "ranking": ranking,
            "confidence": compute_confidence(ranking),
        }
    return outputs


def test_generate_additional_hedge_examples_all_flagged_low_confidence():
    incidents = generate_ambiguous_incidents(_mini_graph(), n_incidents=30, seed=7)
    outputs = _ranker_outputs(incidents)
    examples = generate_additional_hedge_examples(incidents, outputs, target_hedge_count=10, seed=7)
    assert examples, "ambiguity-engineered incidents must yield hedge-flagged cases"
    assert len(examples) <= 10
    for ex in examples:
        text = ex["messages"][1]["content"]
        assert (
            "low_confidence=True" in text
            or "dominant_signal_is_unreliable_embedding=True" in text
        ), f"non-hedge example slipped through: {ex['incident_id']}"


def test_build_rebalanced_dataset_no_leakage_from_phase3_eval_set(tmp_path):
    """Combined-set check: planting a frozen Phase 3 incident id in the
    ADDITIONAL examples must raise (the check runs on the union)."""
    original = tmp_path / "orig_train.jsonl"
    _write_jsonl(original, [_example("synthetic_ok_1", False)])
    frozen_id = json.loads(
        open("data/processed/eval_test_set.json", encoding="utf-8").read()
    )[0]["incident_id"]
    bad = [_example(frozen_id, True)]
    with pytest.raises(ValueError, match="leaked into v2 train"):
        build_rebalanced_dataset(str(original), bad, str(tmp_path / "out.jsonl"), seed=42)

    # Clean additional examples pass and are counted.
    good = [_example("synthetic-v2-amb_x_1", True)]
    stats = build_rebalanced_dataset(str(original), good, str(tmp_path / "out2.jsonl"), seed=42)
    assert stats["total_examples"] == 2
    assert stats["hedge_required_count"] == 1


def test_build_rebalanced_dataset_deterministic_given_seed(tmp_path):
    original = tmp_path / "orig_train.jsonl"
    _write_jsonl(original, [_example(f"synthetic_ok_{i}", i % 2 == 0) for i in range(10)])
    extra = [_example(f"synthetic-v2-amb_{i}", True) for i in range(5)]
    p1, p2 = tmp_path / "o1.jsonl", tmp_path / "o2.jsonl"
    build_rebalanced_dataset(str(original), extra, str(p1), seed=42)
    build_rebalanced_dataset(str(original), extra, str(p2), seed=42)
    assert p1.read_text() == p2.read_text()
