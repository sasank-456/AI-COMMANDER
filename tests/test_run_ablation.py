"""Tests for the signal ablation study generator.

The load-bearing test here is the cache-agreement guard: this module publishes a
document derived from a CACHED measurement, which is only defensible if a stale
or edited cache is refused rather than silently republished.
"""

import json

import pytest

from src.run_ablation import (
    PHASE3_PUBLISHED_CLEAN_HIT_RATE,
    SINGLE_SIGNAL_VERTICES,
    _assert_cache_agrees,
    adopted_weights,
    build_document,
    leave_one_out_target,
    load_frontier,
    mean_fooled,
    nearest_grid_row,
    row_for_weights,
)

CONDITIONS = (
    "flapping",
    "spurious",
    "spurious_v2",
    "natural_flapping",
    "natural_spurious",
)


def _row(weights, clean, fooled=0.0):
    row = {"weights": list(weights), "clean_hit_rate": clean}
    for condition in CONDITIONS:
        row[f"{condition}_fooled_rate"] = fooled
        row[f"{condition}_hit_rate"] = clean
    return row


def _frontier(rows):
    return {
        "rows": rows,
        "n_weight_vectors": len(rows),
        "n_clean_incidents": 30,
        "conditions": list(CONDITIONS),
        "most_robust": _row((0.0, 0.8, 0.2), 0.3667, 0.0),
        "generated_utc": "2026-07-30T12:53:04+00:00",
    }


def _minimal_rows():
    """Every vector build_document needs: three vertices, adopted, starting,
    and the two leave-one-out snap targets."""
    return [
        _row(SINGLE_SIGNAL_VERTICES["embedding"], 0.1333, 0.0),
        _row(SINGLE_SIGNAL_VERTICES["timestamp"], 0.3667, 0.0),
        _row(SINGLE_SIGNAL_VERTICES["graph"], 0.40, 0.3667),
        _row(adopted_weights(), PHASE3_PUBLISHED_CLEAN_HIT_RATE, 0.3333),
        _row((0.25, 0.40, 0.35), 0.4667, 0.0444),
        _row((0.0, 0.3, 0.7), 0.50, 0.4556),
        _row((0.05, 0.0, 0.95), 0.1667, 0.1222),
        _row((0.15, 0.85, 0.0), 0.3667, 0.0),
    ]


# ---------------------------------------------------------------------------
# Weight-vector arithmetic
# ---------------------------------------------------------------------------
def test_leave_one_out_zeroes_the_dropped_component_and_renormalizes():
    target = leave_one_out_target((0.05, 0.30, 0.65), 0)
    assert target[0] == 0.0
    assert sum(target) == pytest.approx(1.0)
    # The surviving components keep their RATIO to each other; only the scale
    # changes. That is what makes the ablation about the dropped signal.
    assert target[1] / target[2] == pytest.approx(0.30 / 0.65)


@pytest.mark.parametrize("drop_index", [0, 1, 2])
def test_leave_one_out_always_sums_to_one(drop_index):
    assert sum(leave_one_out_target((0.05, 0.30, 0.65), drop_index)) == pytest.approx(1.0)


def test_leave_one_out_rejects_dropping_the_only_nonzero_component():
    with pytest.raises(ValueError):
        leave_one_out_target((0.0, 0.0, 1.0), 2)


def test_row_for_weights_finds_exact_grid_point_and_returns_none_off_grid():
    rows = _minimal_rows()
    assert row_for_weights(rows, adopted_weights())["clean_hit_rate"] == pytest.approx(
        PHASE3_PUBLISHED_CLEAN_HIT_RATE
    )
    assert row_for_weights(rows, (0.111, 0.222, 0.667)) is None


def test_nearest_grid_row_snaps_to_the_closest_vector():
    rows = _minimal_rows()
    # Dropping embedding from the adopted vector renormalizes to
    # (0, 0.3158, 0.6842); the nearest present grid point is (0, 0.30, 0.70).
    snapped = nearest_grid_row(rows, leave_one_out_target(adopted_weights(), 0))
    assert snapped["weights"] == [0.0, 0.3, 0.7]


def test_nearest_grid_row_is_deterministic_on_ties():
    """Equidistant candidates must resolve the same way on every run, or the
    generated document is not reproducible."""
    rows = [_row((0.0, 0.5, 0.5), 0.4), _row((0.5, 0.5, 0.0), 0.4)]
    target = (0.25, 0.5, 0.25)
    first = nearest_grid_row(rows, target)["weights"]
    assert all(nearest_grid_row(rows, target)["weights"] == first for _ in range(5))


def test_mean_fooled_averages_only_the_named_conditions():
    row = _row((0.05, 0.3, 0.65), 0.5)
    row["flapping_fooled_rate"] = 0.3
    row["spurious_fooled_rate"] = 0.6
    assert mean_fooled(row, ("flapping", "spurious")) == pytest.approx(0.45)


# ---------------------------------------------------------------------------
# The cache-agreement guard
# ---------------------------------------------------------------------------
def test_assert_cache_agrees_accepts_a_cache_matching_phase3():
    adopted = _assert_cache_agrees(_minimal_rows())
    assert adopted["clean_hit_rate"] == pytest.approx(PHASE3_PUBLISHED_CLEAN_HIT_RATE)


def test_assert_cache_agrees_refuses_a_cache_that_drifted_from_phase3():
    """A cache reporting a different clean hit rate at the adopted weights was
    produced by a different pipeline; nothing derived from it may be published."""
    rows = _minimal_rows()
    row_for_weights(rows, adopted_weights())["clean_hit_rate"] = 0.90
    with pytest.raises(ValueError, match="refusing to publish"):
        _assert_cache_agrees(rows)


def test_assert_cache_agrees_refuses_when_adopted_weights_are_not_a_grid_point():
    rows = [r for r in _minimal_rows() if r["weights"] != list(adopted_weights())]
    with pytest.raises(ValueError, match="not a grid point"):
        _assert_cache_agrees(rows)


def test_load_frontier_rejects_a_payload_with_no_frontier_block(tmp_path):
    path = tmp_path / "cache.json"
    path.write_text(json.dumps({"generated_utc": "x"}), encoding="utf-8")
    with pytest.raises(KeyError, match="no 'frontier' block"):
        load_frontier(str(path))


# ---------------------------------------------------------------------------
# Document
# ---------------------------------------------------------------------------
def test_build_document_reports_the_fusion_gain_over_the_best_single_signal():
    document = build_document(_frontier(_minimal_rows()))
    # graph-only is the strongest single signal at 40.0%; adopted is 56.7%.
    assert "+16.7pp" in document
    assert "graph" in document


def test_build_document_discloses_that_weights_were_tuned_on_the_test_set():
    """The selection-bias disclosure is the point of the Limitations section; a
    silent regression that dropped it would make the document overclaim."""
    document = build_document(_frontier(_minimal_rows()))
    assert "selected on the same 30 incidents" in document
    assert "in-sample" in document


def test_build_document_shows_both_the_renormalized_and_snapped_vectors():
    document = build_document(_frontier(_minimal_rows()))
    assert "0 / 0.316 / 0.684" in document  # renormalized, rounded
    assert "0 / 0.3 / 0.7" in document  # snapped grid point
