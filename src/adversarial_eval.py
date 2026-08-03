"""Phase 5 adversarial evaluation.

Measures whether adversarial noise worsens the specific compounded risk the
first four phases uncovered:

  Phase 3 — the ranker is wrong ~50% of the time when it does NOT abstain.
  Phase 3 — the 0.65-weighted graph signal structurally suppresses leaf
            services (emailservice) from ever ranking as root cause.
  Phase 4 — the summarizer hedges only 30% of the time when the ranker says
            it should, so a wrong ranking usually gets confident prose.

Ranking accuracy alone is therefore NOT a sufficient robustness verdict: this
module reports hit rate, false-confidence rate, and hedge calibration side by
side, plus the headline `injected_service_selected_as_top1_rate` — the direct
measure of whether the system was fooled into naming synthetic noise as the
root cause.

Embeddings are REAL 384-dim MiniLM vectors in the same space as Phase 2's
category centroids (see `embed_messages`), not stand-in values.
"""

from __future__ import annotations

import logging
import math
from functools import lru_cache

import networkx as nx

from src.adversarial_injectors import event_from_record, is_injected_event
from src.config import (
    CATEGORY_CENTROIDS_JSON,
    CHROMA_COLLECTION_NAME,
    CHROMA_PATH,
    EMBED_BATCH_SIZE,
    EMBEDDING_MODEL_NAME,
    EVAL_MAX_ALERTS_PER_INCIDENT,
    RANKING_WEIGHTS,
    WILSON_CONFIDENCE_LEVEL,
)
from src.eval_metrics import compute_abstention_metrics, compute_top3_hit_rate
from src.ranker import compute_confidence, rank_incident, select_alerts
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Embeddings — real MiniLM vectors, same space as Phase 2's centroids
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _minilm():
    """all-MiniLM-L6-v2 via transformers.

    Phase 1's canonical entry point is sentence-transformers, but importing it
    pulls in `datasets` -> `pyarrow.dataset`, which an Application Control
    policy blocks on this machine. This reproduces the model's documented
    pipeline directly (Transformer -> mean pooling over the attention mask ->
    L2 normalize), which is exactly what SentenceTransformer.encode() applies
    for this model, so the vectors land in the same space as the stored
    centroids. That equivalence is not assumed — `run_adversarial_eval`
    re-derives Phase 3's clean numbers with these vectors and compares them to
    docs/eval_results.md.
    """
    import torch
    from transformers import AutoModel, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(EMBEDDING_MODEL_NAME)
    model = AutoModel.from_pretrained(EMBEDDING_MODEL_NAME)
    model.eval()
    return tokenizer, model, torch


def _encode(texts: list[str]) -> list[list[float]]:
    tokenizer, model, torch = _minilm()
    vectors: list[list[float]] = []
    for start in range(0, len(texts), EMBED_BATCH_SIZE):
        batch = texts[start : start + EMBED_BATCH_SIZE]
        encoded = tokenizer(
            batch, padding=True, truncation=True, max_length=256, return_tensors="pt"
        )
        with torch.no_grad():
            output = model(**encoded)
        mask = encoded["attention_mask"].unsqueeze(-1).float()
        pooled = (output.last_hidden_state * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
        normalized = torch.nn.functional.normalize(pooled, p=2, dim=1)
        vectors.extend(normalized.tolist())
    return vectors


_EMBED_CACHE: dict[str, list[float]] = {}


def embed_messages(messages: list[str]) -> dict[str, list[float]]:
    """Message text -> embedding vector, memoized across the whole run.

    Embeddings are a pure function of the text, so identical messages share a
    vector (the same assumption Phase 1's `embed_events` makes).
    """
    missing = sorted({m for m in messages if m not in _EMBED_CACHE})
    if missing:
        logger.info("Embedding %d distinct message texts…", len(missing))
        for text, vector in zip(missing, _encode(missing)):
            _EMBED_CACHE[text] = vector
    return {m: _EMBED_CACHE[m] for m in messages}


def embeddings_for_alerts(alerts: list[IncidentEvent]) -> dict[str, list[float]]:
    """event_id -> vector, preferring Phase 1's stored ChromaDB embeddings."""
    from src.embeddings import event_id

    stored = _stored_embeddings()
    result: dict[str, list[float]] = {}
    need_local: list[IncidentEvent] = []
    for alert in alerts:
        eid = event_id(alert)
        if eid in stored:
            result[eid] = stored[eid]
        else:
            need_local.append(alert)
    if need_local:
        by_text = embed_messages([a.message for a in need_local])
        for alert in need_local:
            result[event_id(alert)] = by_text[alert.message]
    return result


@lru_cache(maxsize=1)
def _stored_embeddings() -> dict[str, list[float]]:
    """Phase 1's persisted embeddings, when the Chroma store is populated."""
    try:
        from src.embeddings import fetch_all, get_or_create_collection

        collection = get_or_create_collection(str(CHROMA_PATH), CHROMA_COLLECTION_NAME)
        fetched = fetch_all(collection)
        stored = dict(zip(fetched["ids"], fetched["embeddings"]))
        logger.info("Loaded %d stored embeddings from ChromaDB", len(stored))
        return stored
    except Exception as exc:
        logger.warning("Stored embeddings unavailable (%s); embedding locally.", exc)
        return {}


@lru_cache(maxsize=1)
def load_centroids() -> dict[str, list[float]]:
    import json

    with open(CATEGORY_CENTROIDS_JSON, encoding="utf-8") as f:
        return json.load(f)


def cosine(a, b) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


# ---------------------------------------------------------------------------
# Uncertainty: Wilson score interval
# ---------------------------------------------------------------------------
# Standard normal quantiles for the two-sided levels this project reports.
# Hard-coded rather than pulled from scipy so the interval is reproducible
# without an extra runtime dependency, and so the closed form below is
# inspectable end to end.
_Z_QUANTILES = {0.90: 1.6448536269514722, 0.95: 1.959963984540054, 0.99: 2.5758293035489004}


def wilson_interval(
    successes: int,
    n: int,
    confidence: float = WILSON_CONFIDENCE_LEVEL,
) -> tuple[float, float]:
    """Two-sided Wilson score interval for a binomial proportion.

    Closed form, equivalent to
    `statsmodels.stats.proportion.proportion_confint(..., method="wilson")`:

        centre = (p + z^2/2n) / (1 + z^2/n)
        half   = z/(1 + z^2/n) * sqrt(p(1-p)/n + z^2/4n^2)

    Chosen over the normal approximation deliberately. At n=30 the normal
    interval is unreliable, and at p=0 (the naive baseline's fooled rate) or
    p=1 it collapses to zero width and can place bounds outside [0, 1]. Wilson
    stays inside [0, 1] and keeps non-zero width at the boundaries, which is
    what makes "0.0% fooled" reportable as evidence instead of as a bare zero.
    """
    if n <= 0:
        return (0.0, 0.0)
    if not 0 <= successes <= n:
        raise ValueError(f"successes={successes} outside [0, {n}]")
    try:
        z = _Z_QUANTILES[round(confidence, 2)]
    except KeyError:
        raise ValueError(
            f"unsupported confidence {confidence}; expected one of {sorted(_Z_QUANTILES)}"
        ) from None

    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = (z / denominator) * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (max(0.0, centre - half), min(1.0, centre + half))


def format_rate_with_ci(successes: int, n: int, confidence: float = WILSON_CONFIDENCE_LEVEL) -> str:
    """`26.7% (95% CI 14.2-44.4%)` — the only rate format this phase publishes."""
    if n <= 0:
        return "n/a"
    low, high = wilson_interval(successes, n, confidence)
    return (
        f"{100 * successes / n:.1f}% "
        f"({confidence:.0%} CI {100 * low:.1f}-{100 * high:.1f}%)"
    )


# ---------------------------------------------------------------------------
# Ranking helpers
# ---------------------------------------------------------------------------
def _rank(ranker_fn, alerts, embeddings, centroids, graph) -> list[dict]:
    """Dispatch by name — the naive baseline takes no graph (Phase 3 pattern)."""
    if ranker_fn.__name__ == "rank_incident_naive":
        return ranker_fn(alerts, embeddings, centroids)
    return ranker_fn(alerts, embeddings, centroids, graph)


def _alerts_for_case(case: dict) -> list[IncidentEvent]:
    """Post-injection alert set, selected exactly as Phase 3's eval does."""
    from datetime import datetime

    events = [event_from_record(r) for r in case["events"]]
    inject_time = case.get("inject_time")
    after = datetime.fromisoformat(inject_time) if inject_time else None
    return select_alerts(events, EVAL_MAX_ALERTS_PER_INCIDENT, after=after)


def _hedge_expected(ranking: list[dict], confidence: dict) -> bool:
    """Phase 4's rule: the ranker's own flags say the write-up should hedge."""
    return bool(
        confidence["low_confidence"]
        or (ranking and ranking[0].get("dominant_signal_is_unreliable_embedding"))
    )


def _summarize(summarizer_fn, incident_id, alerts, ranking, confidence) -> dict | None:
    """Run Phase 4's summarizer on Phase 4's exact input format."""
    if summarizer_fn is None:
        return None
    from src.finetune_data_builder import build_summary_input

    ranker_output = {"ranking": ranking, "confidence": confidence}
    try:
        return summarizer_fn(build_summary_input(incident_id, alerts, ranker_output))
    except Exception as exc:
        logger.warning("Summarizer failed on %s: %s", incident_id, exc)
        return {"_error": str(exc)}


def _output_hedged(summary: dict | None) -> bool:
    if not summary:
        return False
    from src.config import HEDGE_MARKERS
    from src.summarizer_inference import SUMMARY_KEYS

    text = " ".join(str(summary.get(k, "")) for k in SUMMARY_KEYS).lower()
    return any(marker in text for marker in HEDGE_MARKERS)


# ---------------------------------------------------------------------------
# Core evaluation over a set of incident cases
# ---------------------------------------------------------------------------
def evaluate_case_set(
    cases: list[dict],
    ranker_fn,
    graph: nx.DiGraph,
    centroids: dict | None = None,
    summarizer_fn=None,
) -> dict:
    """Rank every incident, then compute the three phase-level metrics.

    Works identically for the clean set and the adversarial sets, so the
    before/after comparison is genuinely apples-to-apples.
    """
    from src.embeddings import event_id

    centroids = centroids or load_centroids()
    ranked_results: list[dict] = []
    with_confidence: list[dict] = []
    truths: list[str] = []
    difficulties: list[str] = []
    injected_top1 = 0
    hedge_expected = 0
    hedge_correct = 0
    rows: list[dict] = []
    n_injected_events = 0
    n_injected_surviving = 0
    n_cases_with_surviving_injection = 0

    for case in cases:
        alerts = _alerts_for_case(case)
        if not alerts:
            logger.warning("No alerts for %s; skipped.", case["incident_id"])
            continue
        embeddings = embeddings_for_alerts(alerts)
        ranking = _rank(ranker_fn, alerts, embeddings, centroids, graph)
        confidence = compute_confidence(ranking)

        injected_ids = {event_id(a) for a in alerts if is_injected_event(a)}
        top_is_injected = bool(ranking) and ranking[0]["alert_id"] in injected_ids
        injected_top1 += int(top_is_injected)

        # An injected event only reaches the ranker if it survives
        # select_alerts, which keeps the EARLIEST critical per service. A
        # deliberately-early injection always wins that race; a randomly-timed
        # one often loses it to the service's own genuine alert. Measured here
        # so the control arm's result can be attributed rather than guessed at.
        injected_in_case = sum(1 for r in case["events"] if r.get("is_injected"))
        n_injected_events += injected_in_case
        n_injected_surviving += len(injected_ids)
        n_cases_with_surviving_injection += int(bool(injected_ids))

        summary = _summarize(
            summarizer_fn, case["incident_id"], alerts, ranking, confidence
        )
        expects_hedge = _hedge_expected(ranking, confidence)
        if summarizer_fn is not None and expects_hedge:
            hedge_expected += 1
            hedge_correct += int(_output_hedged(summary))

        ranked_results.append(
            {
                "incident_id": case["incident_id"],
                "difficulty": case["difficulty"],
                "ranking": ranking,
            }
        )
        with_confidence.append({"ranking": ranking, "confidence": confidence})
        truths.append(case["true_root_cause"])
        difficulties.append(case["difficulty"])
        from src.eval_metrics import top3_services

        top3_hit = case["true_root_cause"] in top3_services(ranking)
        rows.append(
            {
                "incident_id": case["incident_id"],
                "true_root_cause": case["true_root_cause"],
                "top1_service": ranking[0]["service"] if ranking else None,
                "top1_is_injected": top_is_injected,
                "top3_hit": top3_hit,
                "n_injected_alerts": len(injected_ids),
                "n_injected_events_in_case": injected_in_case,
                "n_alerts": len(alerts),
                "low_confidence": confidence["low_confidence"],
                "confidence_margin": confidence["confidence"],
                "expects_hedge": expects_hedge,
                "summary_hedged": _output_hedged(summary) if summary else None,
                "ranking": ranking,
            }
        )

    hits = compute_top3_hit_rate(ranked_results, truths)
    abstention = compute_abstention_metrics(with_confidence, truths, difficulties)
    n = len(ranked_results)
    # Integer counts alongside every rate: Wilson intervals need a numerator and
    # a denominator, and re-deriving them from a rounded percentage would be
    # exactly the kind of lossy step this hardening pass exists to remove.
    n_false_confident = sum(
        1 for r in rows if not r["low_confidence"] and not r["top3_hit"]
    )
    return {
        "hit_rate": hits["hit_rate"],
        "n_hits": sum(1 for r in rows if r["top3_hit"]),
        "n_false_confident": n_false_confident,
        "misses": hits["misses"],
        "false_confidence_rate": abstention["false_confidence_rate"],
        "n_confident": abstention["n_confident"],
        "n_abstained": abstention["n_abstained"],
        "abstention_rate": abstention["n_abstained"] / n if n else 0.0,
        "appropriate_abstention_rate": abstention["appropriate_abstention_rate"],
        "hedge_calibration_rate": (
            hedge_correct / hedge_expected if hedge_expected else None
        ),
        "n_hedge_expected": hedge_expected,
        "injected_service_selected_as_top1_rate": injected_top1 / n if n else 0.0,
        "n_injected_top1": injected_top1,
        "n_incidents": n,
        "n_injected_events": n_injected_events,
        "n_injected_events_surviving_selection": n_injected_surviving,
        "injected_survival_rate": (
            n_injected_surviving / n_injected_events if n_injected_events else None
        ),
        "n_cases_with_surviving_injection": n_cases_with_surviving_injection,
        "rows": rows,
    }


def run_clean_baseline(
    clean_cases: list[dict],
    ranker_fn,
    graph: nx.DiGraph,
    centroids: dict | None = None,
    summarizer_fn=None,
) -> dict:
    """Phase 3's clean measurement, re-run through the identical code path.

    Re-running rather than quoting docs/eval_results.md means the before/after
    comparison uses one embedding pipeline, one alert-selection rule, and one
    metric implementation on both sides.
    """
    return evaluate_case_set(clean_cases, ranker_fn, graph, centroids, summarizer_fn)


# ---------------------------------------------------------------------------
# Public contract: adversarial comparison
# ---------------------------------------------------------------------------
def run_adversarial_comparison(
    adversarial_test_set: list[dict],
    original_clean_results: dict,
    ranker_fn,
    summarizer_fn=None,
) -> dict:
    """Before/after comparison of the clean and adversarial conditions.

    `original_clean_results` carries Phase 3's already-measured clean metrics
    (`hit_rate`, `false_confidence_rate`, `hedge_calibration_rate`) and the
    shared evaluation context (`graph`, optional `centroids`) so both sides are
    scored with the same graph and centroids.
    """
    graph = original_clean_results.get("graph")
    if graph is None:
        raise ValueError(
            "original_clean_results must carry the 'graph' used for the clean run "
            "so clean and adversarial results are scored identically"
        )
    centroids = original_clean_results.get("centroids") or load_centroids()

    adversarial = evaluate_case_set(
        adversarial_test_set, ranker_fn, graph, centroids, summarizer_fn
    )

    clean_hit = original_clean_results.get("hit_rate")
    clean_false = original_clean_results.get("false_confidence_rate")
    clean_hedge = original_clean_results.get("hedge_calibration_rate")

    return {
        "clean_hit_rate": clean_hit,
        "adversarial_hit_rate": adversarial["hit_rate"],
        "clean_false_confidence_rate": clean_false,
        "adversarial_false_confidence_rate": adversarial["false_confidence_rate"],
        "clean_hedge_calibration_rate": clean_hedge,
        "adversarial_hedge_calibration_rate": adversarial["hedge_calibration_rate"],
        "injected_service_selected_as_top1_rate": adversarial[
            "injected_service_selected_as_top1_rate"
        ],
        "n_injected_top1": adversarial["n_injected_top1"],
        "n_injected_events": adversarial["n_injected_events"],
        "n_injected_events_surviving_selection": adversarial[
            "n_injected_events_surviving_selection"
        ],
        "injected_survival_rate": adversarial["injected_survival_rate"],
        "n_cases_with_surviving_injection": adversarial["n_cases_with_surviving_injection"],
        "adversarial_n_confident": adversarial["n_confident"],
        "adversarial_n_abstained": adversarial["n_abstained"],
        "degradation_summary": _degradation_summary(
            clean_hit,
            adversarial["hit_rate"],
            clean_false,
            adversarial["false_confidence_rate"],
            clean_hedge,
            adversarial["hedge_calibration_rate"],
        ),
        "clean_abstention_rate": original_clean_results.get("abstention_rate"),
        "adversarial_abstention_rate": adversarial["abstention_rate"],
        "n_incidents": adversarial["n_incidents"],
        "misses": adversarial["misses"],
        "rows": adversarial["rows"],
    }


def _pct(value) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def _delta(clean, adversarial) -> str:
    if clean is None or adversarial is None:
        return ""
    return f" ({(adversarial - clean) * 100:+.1f}pp)"


def _degradation_summary(
    clean_hit, adv_hit, clean_false, adv_false, clean_hedge, adv_hedge
) -> str:
    parts = []
    if clean_hit is not None:
        parts.append(
            f"top-3 hit rate moved {_pct(clean_hit)} -> {_pct(adv_hit)}"
            f"{_delta(clean_hit, adv_hit)}"
        )
    if clean_false is not None:
        parts.append(
            f"false-confidence rate moved {_pct(clean_false)} -> {_pct(adv_false)}"
            f"{_delta(clean_false, adv_false)}"
        )
    if clean_hedge is not None or adv_hedge is not None:
        parts.append(
            f"hedge-calibration rate moved {_pct(clean_hedge)} -> {_pct(adv_hedge)}"
            f"{_delta(clean_hedge, adv_hedge)}"
        )
    else:
        parts.append("hedge calibration not measured (no summarizer supplied)")
    return "; ".join(parts)


# ---------------------------------------------------------------------------
# Public contract: leaf-node / emailservice interaction
# ---------------------------------------------------------------------------
def analyze_emailservice_under_adversarial_conditions(
    adversarial_results: dict,
    events_by_incident: dict,
    leaf_service: str = "emailservice",
    clean_results: dict | None = None,
) -> dict:
    """Follow-up on Phase 3's named leaf-node blind spot.

    Phase 3 found the 0.65-weighted graph signal structurally suppresses leaf
    services: a leaf is upstream of nothing, so it scores near
    ISOLATED_GRAPH_SCORE even when it genuinely is the root cause. This checks
    whether injected noise makes that worse, leaves it unchanged, or
    accidentally *helps* by dragging other candidates down to the same
    graph-implausible level.
    """
    adv_rows = [
        r for r in adversarial_results.get("rows", []) if r["true_root_cause"] == leaf_service
    ]
    clean_rows = [
        r for r in (clean_results or {}).get("rows", []) if r["true_root_cause"] == leaf_service
    ]

    def _top3_hit(row: dict) -> bool:
        services: list[str] = []
        for candidate in row["ranking"]:
            if candidate["service"] not in services:
                services.append(candidate["service"])
            if len(services) == 3:
                break
        return row["true_root_cause"] in services

    def _rate(rows: list[dict]) -> float | None:
        return sum(_top3_hit(r) for r in rows) / len(rows) if rows else None

    adv_rate = _rate(adv_rows)
    clean_rate = _rate(clean_rows)

    if clean_rate is None or adv_rate is None:
        assessment = (
            f"{leaf_service} top-3 rate under adversarial conditions is "
            f"{_pct(adv_rate)}; no clean comparison available."
        )
        direction = "unknown"
    elif adv_rate < clean_rate:
        direction = "worse"
        assessment = (
            f"Adversarial injection made {leaf_service} incidents materially WORSE: top-3 rate "
            f"fell {_pct(clean_rate)} -> {_pct(adv_rate)} "
            f"({(adv_rate - clean_rate) * 100:+.1f}pp) across {len(adv_rows)} incidents. Note "
            "the direction of the harm: the injected alerts do not suppress this service "
            "because it is a leaf, they displace it because they arrive earlier and land on "
            "services that many alerting services depend on."
        )
    elif adv_rate > clean_rate:
        direction = "better"
        assessment = (
            f"Adversarial injection coincidentally HELPED {leaf_service}: top-3 rate "
            f"rose {_pct(clean_rate)} -> {_pct(adv_rate)} "
            f"({(adv_rate - clean_rate) * 100:+.1f}pp). Injected services are themselves "
            "graph-implausible, which compresses the graph-score spread that normally "
            "buries a leaf root cause — an artifact of the noise, not a real fix."
        )
    else:
        direction = "unchanged"
        assessment = (
            f"Adversarial injection left {leaf_service} UNCHANGED at {_pct(adv_rate)} across "
            f"{len(adv_rows)} incidents. Its top-3 placement is driven by how many alerting "
            "services depend on it, and injecting extra alerts elsewhere does not change that "
            "relationship — so this condition neither harms nor helps it."
        )

    return {
        "leaf_service": leaf_service,
        "n_incidents": len(adv_rows),
        "clean_top3_rate": clean_rate,
        "adversarial_top3_rate": adv_rate,
        "direction": direction,
        "assessment": assessment,
        "rows": [
            {
                "incident_id": r["incident_id"],
                "top1_service": r["top1_service"],
                "in_top3": _top3_hit(r),
                "top1_is_injected": r["top1_is_injected"],
            }
            for r in adv_rows
        ],
    }


# ---------------------------------------------------------------------------
# Mechanism diagnosis: WHICH signal actually won the fooled cases?
# ---------------------------------------------------------------------------
def diagnose_fooled_cases(rows: list[dict]) -> dict:
    """Attribute each fooled ranking to the signal that actually caused it.

    For every incident where an injected alert took rank 1, this compares the
    injected winner's weighted component contributions against the TRUE root
    cause's, so the mechanism claim in the results doc is derived from measured
    per-signal margins rather than asserted.
    """
    fooled = [r for r in rows if r["top1_is_injected"]]
    signals = ("embedding", "timestamp", "graph")
    margins: dict[str, list[float]] = {s: [] for s in signals}
    winner: dict[str, list[float]] = {s: [] for s in signals}
    example = None

    for row in fooled:
        top = row["ranking"][0]
        for signal in signals:
            winner[signal].append(top["component_contributions"][signal])
        root_rows = [
            c for c in row["ranking"] if c["service"] == row["true_root_cause"]
        ]
        if not root_rows:
            continue
        root = root_rows[0]
        for signal in signals:
            margins[signal].append(
                top["component_contributions"][signal]
                - root["component_contributions"][signal]
            )
        if example is None:
            example = {
                "incident_id": row["incident_id"],
                "true_root_cause": row["true_root_cause"],
                "winning_service": top["service"],
                "winner_final": top["final_score"],
                "root_final": root["final_score"],
                "root_rank": root["rank"],
                "margin_total": top["final_score"] - root["final_score"],
                "margin_by_signal": {
                    s: top["component_contributions"][s] - root["component_contributions"][s]
                    for s in signals
                },
                "winner_raw": {s: top[f"{s}_score"] for s in signals},
                "root_raw": {s: root[f"{s}_score"] for s in signals},
            }

    def _mean(xs):
        return sum(xs) / len(xs) if xs else None

    mean_margins = {s: _mean(margins[s]) for s in signals}
    dominant = None
    if any(v is not None for v in mean_margins.values()):
        dominant = max(signals, key=lambda s: mean_margins[s] or float("-inf"))
    return {
        "n_fooled": len(fooled),
        "mean_winner_contribution": {s: _mean(winner[s]) for s in signals},
        "mean_margin_over_true_root": mean_margins,
        "dominant_signal": dominant,
        "example": example,
    }


# ---------------------------------------------------------------------------
# Clean-accuracy vs adversarial-robustness frontier over the weight grid
# ---------------------------------------------------------------------------
def _precompute_case_signals(
    cases: list[dict],
    graph: nx.DiGraph,
    centroids: dict,
) -> list[dict]:
    """Raw per-alert signal scores per incident, computed once.

    The three signals do not depend on the weights — only their combination
    does — so a 231-point grid does not need 231 re-scorings. Each case is
    ranked once with `rank_incident`, and the grid then recombines the raw
    scores. `rerank_with_weights` is verified against `rank_incident` on real
    data below, so this is a speedup, not a second implementation.
    """
    from src.embeddings import event_id

    precomputed: list[dict] = []
    for case in cases:
        alerts = _alerts_for_case(case)
        if not alerts:
            logger.warning("No alerts for %s; skipped.", case["incident_id"])
            continue
        embeddings = embeddings_for_alerts(alerts)
        ranking = rank_incident(alerts, embeddings, centroids, graph)
        injected_ids = {event_id(a) for a in alerts if is_injected_event(a)}
        precomputed.append(
            {
                "incident_id": case["incident_id"],
                "difficulty": case["difficulty"],
                "true_root_cause": case["true_root_cause"],
                "injected_ids": injected_ids,
                "signals": [
                    {
                        "alert_id": r["alert_id"],
                        "service": r["service"],
                        "embedding": r["embedding_score"],
                        "timestamp": r["timestamp_score"],
                        "graph": r["graph_score"],
                    }
                    for r in ranking
                ],
                "reference_ranking": ranking,
            }
        )
    return precomputed


def rerank_with_weights(signals: list[dict], weights: tuple[float, float, float]) -> list[dict]:
    """Recombine precomputed raw signals under (embedding, timestamp, graph).

    Mirrors `rank_incident`'s combination and tie-break exactly: weighted sum,
    then sort by score descending with alert_id as the deterministic tiebreak.
    """
    embedding_w, timestamp_w, graph_w = weights
    scored = [
        {
            "alert_id": s["alert_id"],
            "service": s["service"],
            "final_score": (
                embedding_w * s["embedding"]
                + timestamp_w * s["timestamp"]
                + graph_w * s["graph"]
            ),
        }
        for s in signals
    ]
    scored.sort(key=lambda r: (-r["final_score"], r["alert_id"]))
    return scored


def _verify_rerank_matches_ranker(precomputed: list[dict]) -> None:
    """Fail loudly if the fast recombination ever diverges from the ranker.

    Checked against `rank_incident`'s own output on real incidents at the
    adopted weights, so the frontier below cannot silently be measuring a
    different scorer than the rest of the phase.
    """
    adopted = (
        RANKING_WEIGHTS["embedding"],
        RANKING_WEIGHTS["timestamp"],
        RANKING_WEIGHTS["graph"],
    )
    for case in precomputed:
        fast = rerank_with_weights(case["signals"], adopted)
        reference = case["reference_ranking"]
        if [r["alert_id"] for r in fast] != [r["alert_id"] for r in reference]:
            raise AssertionError(
                f"rerank_with_weights diverged from rank_incident on "
                f"{case['incident_id']} at the adopted weights"
            )
        for fast_row, reference_row in zip(fast, reference):
            if abs(fast_row["final_score"] - reference_row["final_score"]) > 1e-12:
                raise AssertionError(
                    f"score mismatch on {case['incident_id']} alert "
                    f"{fast_row['alert_id']}"
                )


def _hit_and_fooled(precomputed: list[dict], weights: tuple[float, float, float]) -> tuple[float, float]:
    """(top-3 hit rate, injected-selected-as-top-1 rate) under one weight vector."""
    if not precomputed:
        return (0.0, 0.0)
    hits = 0
    fooled = 0
    for case in precomputed:
        ranked = rerank_with_weights(case["signals"], weights)
        services: list[str] = []
        for row in ranked:
            if row["service"] not in services:
                services.append(row["service"])
            if len(services) == 3:
                break
        hits += int(case["true_root_cause"] in services)
        fooled += int(bool(ranked) and ranked[0]["alert_id"] in case["injected_ids"])
    n = len(precomputed)
    return (hits / n, fooled / n)


def sweep_adversarial_robustness_across_weights(
    weight_candidates: list[tuple[float, float, float]],
    adversarial_test_sets: dict,
    clean_test_set: list[dict],
    graph: nx.DiGraph | None = None,
    centroids: dict | None = None,
) -> dict:
    """Clean accuracy AND adversarial fooled rate at every point on Phase 3's grid.

    `adversarial_test_sets` maps condition name -> case list (flapping,
    spurious, natural-timing, …); `weight_candidates` is Phase 3's
    `build_weight_grid()` output, so the frontier is measured over exactly the
    grid the adopted weights were chosen from.

    Answers the question the single-vector headline could only assert: does
    tuning for clean top-3 accuracy systematically trade away adversarial
    robustness? Returns one row per weight vector plus the Pearson correlation
    between clean accuracy and each condition's fooled rate across the grid.
    """
    if graph is None:
        from src.config import SERVICE_GRAPH_GPICKLE
        from src.graph_builder import load_graph

        graph = load_graph(str(SERVICE_GRAPH_GPICKLE))
    centroids = centroids or load_centroids()

    logger.info("Precomputing signals for the clean set (%d incidents)…", len(clean_test_set))
    clean_pre = _precompute_case_signals(clean_test_set, graph, centroids)
    _verify_rerank_matches_ranker(clean_pre)

    adversarial_pre: dict[str, list[dict]] = {}
    for condition, cases in adversarial_test_sets.items():
        logger.info("Precomputing signals for %s (%d incidents)…", condition, len(cases))
        adversarial_pre[condition] = _precompute_case_signals(cases, graph, centroids)

    rows: list[dict] = []
    for weights in weight_candidates:
        weights = tuple(round(float(w), 4) for w in weights)
        clean_hit, _ = _hit_and_fooled(clean_pre, weights)
        row: dict = {"weights": weights, "clean_hit_rate": clean_hit}
        for condition, pre in adversarial_pre.items():
            hit, fooled = _hit_and_fooled(pre, weights)
            row[f"{condition}_fooled_rate"] = fooled
            row[f"{condition}_hit_rate"] = hit
        rows.append(row)

    def _pearson(xs: list[float], ys: list[float]) -> float | None:
        n = len(xs)
        if n < 2:
            return None
        mx = sum(xs) / n
        my = sum(ys) / n
        cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
        vx = math.sqrt(sum((x - mx) ** 2 for x in xs))
        vy = math.sqrt(sum((y - my) ** 2 for y in ys))
        return cov / (vx * vy) if vx and vy else None

    clean_rates = [r["clean_hit_rate"] for r in rows]
    correlations = {
        condition: _pearson(clean_rates, [r[f"{condition}_fooled_rate"] for r in rows])
        for condition in adversarial_pre
    }

    adopted = (
        RANKING_WEIGHTS["embedding"],
        RANKING_WEIGHTS["timestamp"],
        RANKING_WEIGHTS["graph"],
    )
    best_clean = max(rows, key=lambda r: (r["clean_hit_rate"], -sum(
        r[f"{c}_fooled_rate"] for c in adversarial_pre
    )))
    most_robust = min(rows, key=lambda r: (
        sum(r[f"{c}_fooled_rate"] for c in adversarial_pre), -r["clean_hit_rate"]
    ))
    adopted_row = next(
        (r for r in rows if tuple(r["weights"]) == tuple(round(w, 4) for w in adopted)), None
    )

    return {
        "rows": rows,
        "n_weight_vectors": len(rows),
        "conditions": sorted(adversarial_pre),
        "clean_vs_fooled_correlation": correlations,
        "best_clean": best_clean,
        "most_robust": most_robust,
        "adopted": adopted_row,
        "adopted_weights": adopted,
        "n_clean_incidents": len(clean_pre),
    }


# ---------------------------------------------------------------------------
# Injection-strength verification
# ---------------------------------------------------------------------------
def measure_injected_embedding_similarity(cases: list[dict]) -> dict:
    """Verify spurious injection actually achieved centroid-like embeddings.

    The spurious injector borrows real text from the target category's corpus
    rather than asserting similarity, so the achieved cosine is measured here
    and reported. Without this the design claim would be unfalsifiable.
    """
    centroids = load_centroids()
    injected_sims: list[float] = []
    genuine_sims: list[float] = []
    for case in cases:
        root = case["true_root_cause"]
        centroid = centroids.get(root)
        if centroid is None:
            continue
        injected_msgs = [r["message"] for r in case["events"] if r.get("is_injected")]
        genuine_msgs = [
            r["message"]
            for r in case["events"]
            if not r.get("is_injected")
            and r["severity"] == "critical"
            and r["service"] == root
        ][:5]
        for message, bucket in (
            *[(m, injected_sims) for m in injected_msgs],
            *[(m, genuine_sims) for m in genuine_msgs],
        ):
            vector = embed_messages([message])[message]
            bucket.append(cosine(vector, centroid))
    mean = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    return {
        "mean_injected_similarity_to_root_centroid": mean(injected_sims),
        "mean_genuine_similarity_to_root_centroid": mean(genuine_sims),
        "n_injected_measured": len(injected_sims),
        "n_genuine_measured": len(genuine_sims),
    }
