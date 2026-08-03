"""Clustering and cluster-separation metrics for embedding validation.

Metrics use sklearn implementations directly (no reimplementation).
Silhouette is O(n^2), so for large inputs it runs on a seeded subsample
(sklearn's own sample_size parameter); Davies-Bouldin runs on the full
input. Sample sizes live in src/config.py.
"""

import logging

import numpy as np
import pandas as pd

from src.config import DEFAULT_SEED, SILHOUETTE_SAMPLE_SIZE

logger = logging.getLogger(__name__)


def run_clustering(
    embeddings: np.ndarray,
    method: str = "kmeans",
    n_clusters: int | None = None,
    seed: int = DEFAULT_SEED,
    ground_truth_categories: list[str] | None = None,
) -> np.ndarray:
    """Cluster embeddings; returns one label per row.

    method: "kmeans" (default) or "hdbscan" (sklearn.cluster.HDBSCAN;
    n_clusters is ignored, noise points get label -1).

    If n_clusters is None for kmeans, it is set to the number of distinct
    ground_truth_root_cause categories, which must be supplied via
    ground_truth_categories (the documented rule — never guessed).
    Deterministic given the same seed.
    """
    if method == "kmeans":
        from sklearn.cluster import KMeans

        if n_clusters is None:
            if not ground_truth_categories:
                raise ValueError(
                    "n_clusters=None requires ground_truth_categories to derive "
                    "k from the number of distinct root-cause categories"
                )
            n_clusters = len(set(ground_truth_categories))
            logger.info(
                "n_clusters derived from %d distinct ground-truth categories", n_clusters
            )
        model = KMeans(n_clusters=n_clusters, random_state=seed, n_init=10)
        return model.fit_predict(embeddings)

    if method == "hdbscan":
        from sklearn.cluster import HDBSCAN

        model = HDBSCAN(copy=True)  # density-based: k not applicable, -1 = noise
        return model.fit_predict(embeddings)

    raise ValueError(f"unknown clustering method {method!r}")


def compute_separation_metrics(
    embeddings: np.ndarray,
    cluster_labels: np.ndarray,
) -> dict:
    """Silhouette score + Davies-Bouldin index via sklearn.

    Silhouette uses sklearn's sample_size (seeded) when the input exceeds
    SILHOUETTE_SAMPLE_SIZE; Davies-Bouldin always runs on the full input.
    """
    from sklearn.metrics import davies_bouldin_score, silhouette_score

    n_samples = len(embeddings)
    sample_size = SILHOUETTE_SAMPLE_SIZE if n_samples > SILHOUETTE_SAMPLE_SIZE else None
    silhouette = silhouette_score(
        embeddings,
        cluster_labels,
        sample_size=sample_size,
        random_state=DEFAULT_SEED,
    )
    davies_bouldin = davies_bouldin_score(embeddings, cluster_labels)
    return {
        "silhouette_score": float(silhouette),
        "davies_bouldin_index": float(davies_bouldin),
        "n_clusters": int(len(set(cluster_labels.tolist()) - {-1})),
        "n_samples": int(n_samples),
    }


def build_confusion_matrix(
    cluster_labels: np.ndarray,
    ground_truth_categories: list[str],
) -> pd.DataFrame:
    """Cross-tab: rows = ground-truth category, cols = cluster id, values
    = event counts. Unlabeled events appear as the "unknown" row — they
    are reported, never dropped."""
    if len(cluster_labels) != len(ground_truth_categories):
        raise ValueError(
            f"length mismatch: {len(cluster_labels)} labels vs "
            f"{len(ground_truth_categories)} categories"
        )
    truth = pd.Series(
        [c if c else "unknown" for c in ground_truth_categories], name="ground_truth"
    )
    clusters = pd.Series(cluster_labels, name="cluster")
    return pd.crosstab(truth, clusters)


def identify_overlap_pairs(
    confusion_df: pd.DataFrame,
    threshold: float = 0.3,
) -> list[tuple[str, str, float]]:
    """Category pairs whose cluster distributions overlap above threshold.

    Overlap(A, B) = sum over clusters c of min(P(c|A), P(c|B)) — the
    overlap coefficient of the two categories' cluster distributions
    (1.0 = identically distributed across clusters, 0.0 = perfectly
    separated). Returns (category_a, category_b, overlap) sorted by
    overlap descending, for every pair with overlap > threshold.
    """
    row_dists = confusion_df.div(confusion_df.sum(axis=1), axis=0)
    categories = list(row_dists.index)
    pairs: list[tuple[str, str, float]] = []
    for i, cat_a in enumerate(categories):
        for cat_b in categories[i + 1 :]:
            overlap = float(np.minimum(row_dists.loc[cat_a], row_dists.loc[cat_b]).sum())
            if overlap > threshold:
                pairs.append((cat_a, cat_b, overlap))
    pairs.sort(key=lambda t: -t[2])
    return pairs
