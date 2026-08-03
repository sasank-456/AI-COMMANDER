"""Tests for clustering and separation metrics."""

import numpy as np
import pandas as pd
import pytest

from src.clustering import (
    build_confusion_matrix,
    compute_separation_metrics,
    identify_overlap_pairs,
    run_clustering,
)


def _blobs(seed: int = 7) -> tuple[np.ndarray, list[str]]:
    """Three well-separated gaussian blobs with category labels."""
    rng = np.random.default_rng(seed)
    a = rng.normal(loc=(0, 0), scale=0.1, size=(50, 2))
    b = rng.normal(loc=(5, 5), scale=0.1, size=(50, 2))
    c = rng.normal(loc=(0, 5), scale=0.1, size=(50, 2))
    embeddings = np.vstack([a, b, c]).astype(np.float32)
    labels = ["mem_leak"] * 50 + ["db_exhaustion"] * 50 + ["timeout_cascade"] * 50
    return embeddings, labels


def test_run_clustering_deterministic_given_same_seed():
    embeddings, truth = _blobs()
    l1 = run_clustering(embeddings, method="kmeans", n_clusters=3, seed=42)
    l2 = run_clustering(embeddings, method="kmeans", n_clusters=3, seed=42)
    assert np.array_equal(l1, l2)
    assert len(l1) == len(embeddings)


def test_run_clustering_derives_k_from_categories():
    embeddings, truth = _blobs()
    labels = run_clustering(
        embeddings, method="kmeans", n_clusters=None, seed=42,
        ground_truth_categories=truth,
    )
    assert len(set(labels.tolist())) == 3  # 3 distinct categories -> k=3


def test_run_clustering_requires_categories_when_k_none():
    embeddings, _ = _blobs()
    with pytest.raises(ValueError, match="ground_truth_categories"):
        run_clustering(embeddings, method="kmeans", n_clusters=None, seed=42)


def test_run_clustering_hdbscan_runs():
    embeddings, _ = _blobs()
    labels = run_clustering(embeddings, method="hdbscan", seed=42)
    assert len(labels) == len(embeddings)
    assert len(set(labels.tolist()) - {-1}) >= 2  # finds real clusters


def test_compute_separation_metrics_returns_expected_keys():
    embeddings, truth = _blobs()
    labels = run_clustering(embeddings, method="kmeans", n_clusters=3, seed=42)
    metrics = compute_separation_metrics(embeddings, labels)
    assert set(metrics.keys()) == {
        "silhouette_score",
        "davies_bouldin_index",
        "n_clusters",
        "n_samples",
    }
    assert metrics["n_clusters"] == 3
    assert metrics["n_samples"] == 150
    # Well-separated blobs: strong silhouette, low DBI.
    assert metrics["silhouette_score"] > 0.8
    assert metrics["davies_bouldin_index"] < 0.5


def test_build_confusion_matrix_handles_unknown_ground_truth_gracefully():
    labels = np.array([0, 0, 1, 1])
    truth = ["mem_leak", "mem_leak", "unknown", "unknown"]
    confusion = build_confusion_matrix(labels, truth)
    assert "unknown" in confusion.index  # reported as its own row, not dropped
    assert confusion.loc["unknown"].sum() == 2
    assert confusion.loc["mem_leak", 0] == 2

    # Empty-string categories also map to "unknown".
    confusion2 = build_confusion_matrix(np.array([0]), [""])
    assert confusion2.loc["unknown"].sum() == 1


def test_build_confusion_matrix_length_mismatch_raises():
    with pytest.raises(ValueError, match="length mismatch"):
        build_confusion_matrix(np.array([0, 1]), ["a"])


def test_identify_overlap_pairs_correctly_flags_known_synthetic_overlap():
    # Constructed confusion matrix with a KNOWN answer:
    # cat_x and cat_y both split 50/50 across clusters 0 and 1 -> overlap 1.0.
    # cat_z sits entirely in cluster 2 -> overlap 0.0 with both.
    confusion = pd.DataFrame(
        {0: [50, 50, 0], 1: [50, 50, 0], 2: [0, 0, 100]},
        index=pd.Index(["cat_x", "cat_y", "cat_z"], name="ground_truth"),
    )
    pairs = identify_overlap_pairs(confusion, threshold=0.3)
    assert pairs == [("cat_x", "cat_y", 1.0)]

    # Partial known overlap: cat_a 80/20, cat_b 20/80 -> overlap 0.4.
    confusion2 = pd.DataFrame(
        {0: [80, 20], 1: [20, 80]},
        index=pd.Index(["cat_a", "cat_b"], name="ground_truth"),
    )
    pairs2 = identify_overlap_pairs(confusion2, threshold=0.3)
    assert len(pairs2) == 1
    assert pairs2[0][2] == pytest.approx(0.4)
    # Same matrix, higher threshold -> not flagged.
    assert identify_overlap_pairs(confusion2, threshold=0.5) == []


def test_end_to_end_separated_blobs_have_no_overlap():
    embeddings, truth = _blobs()
    labels = run_clustering(embeddings, method="kmeans", n_clusters=3, seed=42)
    confusion = build_confusion_matrix(labels, truth)
    assert identify_overlap_pairs(confusion, threshold=0.3) == []
