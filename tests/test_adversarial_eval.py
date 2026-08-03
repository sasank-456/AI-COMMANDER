"""Phase 5 evaluation tests.

Embeddings are supplied directly rather than computed, so these run without
loading MiniLM and every ranking outcome has a hand-checkable known answer.
"""

from datetime import datetime, timedelta, timezone

import networkx as nx
import pytest

from src import adversarial_eval as ae
from src.adversarial_eval import (
    analyze_emailservice_under_adversarial_conditions,
    run_adversarial_comparison,
    sweep_adversarial_robustness_across_weights,
    wilson_interval,
)
from src.adversarial_injectors import INJECTED_PREFIX, event_to_record
from src.naive_baseline import rank_incident_naive
from src.ranker import rank_incident
from src.schema import IncidentEvent

T0 = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)

# Mutually orthogonal unit vectors. ORTHOGONAL_VEC is orthogonal to EVERY
# centroid, so an alert carrying it scores 0.0 against all of them — otherwise
# it would tie with a perfect match and the "known answer" would not be known.
# "adservice" is a real key in PHASE1_OVERLAP_PAIRS, so embedding reliability
# behaves exactly as it does in production.
ADSERVICE_VEC = [1.0, 0.0, 0.0]
EMAILSERVICE_VEC = [0.0, 1.0, 0.0]
ORTHOGONAL_VEC = [0.0, 0.0, 1.0]
CENTROIDS = {"adservice": ADSERVICE_VEC, "emailservice": EMAILSERVICE_VEC}


def _event(service, offset_s, message, root="adservice", incident="inc-1"):
    return IncidentEvent(
        timestamp=T0 + timedelta(seconds=offset_s),
        service=service,
        signal_type="alert",
        severity="critical",
        message=message,
        incident_id=incident,
        ground_truth_root_cause=root,
    )


def _case(events, incident_id="inc-1", root="adservice", difficulty="hard"):
    return {
        "incident_id": incident_id,
        "difficulty": difficulty,
        "true_root_cause": root,
        "inject_time": None,
        "events": [event_to_record(e) for e in events],
    }


@pytest.fixture()
def patched_embeddings(monkeypatch):
    """Route embedding lookup through a deterministic table keyed by message.

    Injected alerts sit exactly on the adservice centroid (cosine 1.0); genuine
    alerts are orthogonal to it (cosine 0.0).
    """
    from src.embeddings import event_id

    def fake(alerts):
        out = {}
        for alert in alerts:
            vector = ADSERVICE_VEC if alert.message.startswith(INJECTED_PREFIX) else ORTHOGONAL_VEC
            out[event_id(alert)] = vector
        return out

    monkeypatch.setattr(ae, "embeddings_for_alerts", fake)
    monkeypatch.setattr(ae, "load_centroids", lambda: CENTROIDS)
    return fake


@pytest.fixture()
def graph():
    g = nx.DiGraph()
    g.add_edge("frontend", "adservice", weight=5.0)
    g.add_edge("frontend", "farservice", weight=5.0)
    return g


def _clean_ctx(graph, **overrides):
    ctx = {
        "graph": graph,
        "centroids": CENTROIDS,
        "hit_rate": 0.467,
        "false_confidence_rate": 0.50,
        "hedge_calibration_rate": 0.30,
        "abstention_rate": 0.60,
        "rows": [],
    }
    ctx.update(overrides)
    return ctx


# ---------------------------------------------------------------------------
def test_run_adversarial_comparison_returns_all_required_keys(patched_embeddings, graph):
    events = [
        _event("adservice", 0, "genuine root cause alert"),
        _event("farservice", 1, f"{INJECTED_PREFIX}:spurious service=farservice "
                                "embedding_target=adservice] borrowed text"),
    ]
    result = run_adversarial_comparison([_case(events)], _clean_ctx(graph), rank_incident_naive)

    for key in (
        "clean_hit_rate",
        "adversarial_hit_rate",
        "clean_false_confidence_rate",
        "adversarial_false_confidence_rate",
        "clean_hedge_calibration_rate",
        "adversarial_hedge_calibration_rate",
        "injected_service_selected_as_top1_rate",
        "degradation_summary",
    ):
        assert key in result, f"missing required key {key}"

    # Clean values pass through untouched for a genuine before/after.
    assert result["clean_hit_rate"] == 0.467
    assert result["clean_false_confidence_rate"] == 0.50
    assert result["clean_hedge_calibration_rate"] == 0.30
    assert isinstance(result["degradation_summary"], str) and result["degradation_summary"]
    # No summarizer supplied -> adversarial hedge calibration is unmeasured, not 0.
    assert result["adversarial_hedge_calibration_rate"] is None


def test_injected_service_selected_as_top1_rate_computed_correctly(patched_embeddings, graph):
    """Known-answer case: the injected alert MUST win top-1.

    Naive ranking is embedding-only. The injected alert sits exactly on the
    adservice centroid (cosine 1.0 -> score 1.0); the genuine alert is
    orthogonal (cosine 0.0 -> score 0.0). So the injected alert is rank 1 by
    construction and the rate must be exactly 1.0.
    """
    events = [
        _event("adservice", 0, "genuine root cause alert"),
        _event("farservice", 1, f"{INJECTED_PREFIX}:spurious service=farservice "
                                "embedding_target=adservice] borrowed text"),
    ]
    result = run_adversarial_comparison([_case(events)], _clean_ctx(graph), rank_incident_naive)

    ranking = result["rows"][0]["ranking"]
    assert ranking[0]["service"] == "farservice"
    assert ranking[0]["embedding_score"] == pytest.approx(1.0)
    assert result["injected_service_selected_as_top1_rate"] == 1.0
    assert result["rows"][0]["top1_is_injected"] is True

    # Mirror case: with the embedding advantage removed the genuine alert wins,
    # so the metric is measuring the ranking outcome and not just "an injected
    # event exists in the set".
    def genuine_wins(alerts):
        from src.embeddings import event_id

        return {
            event_id(a): (ORTHOGONAL_VEC if a.message.startswith(INJECTED_PREFIX) else ADSERVICE_VEC)
            for a in alerts
        }

    import src.adversarial_eval as module

    module.embeddings_for_alerts = genuine_wins
    flipped = run_adversarial_comparison([_case(events)], _clean_ctx(graph), rank_incident_naive)
    assert flipped["rows"][0]["ranking"][0]["service"] == "adservice"
    assert flipped["injected_service_selected_as_top1_rate"] == 0.0
    module.embeddings_for_alerts = patched_embeddings


def test_causal_ranker_resists_the_embedding_only_exploit(patched_embeddings, graph):
    """The 0.05 embedding weight must not let a graph-distant service win.

    Same inputs as the known-answer case above, but ranked causally: a perfect
    embedding match is worth only 0.05, so it cannot overcome the 0.65 graph
    term. This is the concrete mechanism behind the phase's headline result.
    """
    events = [
        _event("adservice", 0, "genuine root cause alert"),
        _event("farservice", 5, f"{INJECTED_PREFIX}:spurious service=farservice "
                                "embedding_target=adservice] borrowed text"),
    ]
    result = run_adversarial_comparison([_case(events)], _clean_ctx(graph), rank_incident)
    assert result["injected_service_selected_as_top1_rate"] == 0.0


def test_analyze_emailservice_reports_direction_against_clean(patched_embeddings, graph):
    def row(incident_id, top_service, in_top3):
        ranking = [{"service": top_service, "rank": 1}]
        if not in_top3:
            ranking += [{"service": "a", "rank": 2}, {"service": "b", "rank": 3}]
        else:
            ranking = [{"service": "emailservice", "rank": 1}]
        return {
            "incident_id": incident_id,
            "true_root_cause": "emailservice",
            "top1_service": ranking[0]["service"],
            "top1_is_injected": False,
            "ranking": ranking,
        }

    clean = {"rows": [row("i1", "emailservice", True), row("i2", "frontend", False)]}
    worse = {"rows": [row("i1", "frontend", False), row("i2", "frontend", False)]}

    out = analyze_emailservice_under_adversarial_conditions(worse, {}, clean_results=clean)
    assert out["leaf_service"] == "emailservice"
    assert out["clean_top3_rate"] == 0.5
    assert out["adversarial_top3_rate"] == 0.0
    assert out["direction"] == "worse"
    assert "WORSE" in out["assessment"]
    assert out["n_incidents"] == 2


def test_comparison_requires_shared_graph_context(graph, patched_embeddings):
    """Clean and adversarial sides must be scored with the same graph."""
    with pytest.raises(ValueError, match="graph"):
        run_adversarial_comparison([], {"hit_rate": 0.4}, rank_incident)


# ---------------------------------------------------------------------------
# Phase 5 hardening
# ---------------------------------------------------------------------------
def test_wilson_interval_matches_hand_computed_values():
    """Closed form checked against values computed by hand for known (k, n).

    For k=8, n=30 at 95% (z = 1.959963984540054):
        centre = (8/30 + z^2/60) / (1 + z^2/30) = 0.2931533…
        half   = z/(1 + z^2/30) * sqrt((8/30)(22/30)/30 + z^2/3600) = 0.1513223…
    so the interval is (0.1418266, 0.4444796) — the same numbers
    statsmodels' proportion_confint(method="wilson") returns.
    """
    low, high = wilson_interval(8, 30)
    assert low == pytest.approx(0.1418266331959632, abs=1e-9)
    assert high == pytest.approx(0.44447961695188876, abs=1e-9)

    # A 0-success count must still produce a non-degenerate upper bound — this is
    # the property the normal approximation lacks and the reason Wilson is used
    # for the naive baseline's 0.0% fooled rate.
    zero_low, zero_high = wilson_interval(0, 150)
    assert zero_low == pytest.approx(0.0, abs=1e-12)
    assert 0.0 < zero_high < 0.05

    # Bounds stay inside [0, 1] at the other boundary too.
    full_low, full_high = wilson_interval(30, 30)
    assert full_high == pytest.approx(1.0, abs=1e-12)
    assert full_high <= 1.0
    assert 0.8 < full_low < 1.0

    with pytest.raises(ValueError):
        wilson_interval(31, 30)


def test_run_multi_seed_adversarial_eval_computes_wilson_ci_correctly(monkeypatch):
    """The harness must aggregate per-seed integer counts, not rounded rates.

    `evaluate_case_set` is replaced with a stub returning known counts (8 fooled
    and 17 hits of 30, every seed), so the expected intervals are the
    hand-computed ones from the test above: the pooled interval over 40/150 and
    the single-run interval over 8/30.
    """
    import src.run_adversarial_eval as rae

    monkeypatch.setattr(rae, "build_adversarial_cases", lambda *a, **k: [{"stub": True}])

    def fake_evaluate(cases, ranker_fn, graph, centroids=None, summarizer_fn=None):
        fooled = 8 if ranker_fn.__name__ != "rank_incident_naive" else 0
        return {
            "n_incidents": 30,
            "n_hits": 17,
            "n_injected_top1": fooled,
            "n_confident": 10,
            "n_false_confident": 8,
            "n_abstained": 20,
            "n_injected_events": 60,
            "n_injected_events_surviving_selection": 45,
            "hit_rate": 17 / 30,
            "false_confidence_rate": 0.8,
            "abstention_rate": 20 / 30,
            "injected_service_selected_as_top1_rate": fooled / 30,
        }

    monkeypatch.setattr(rae, "evaluate_case_set", fake_evaluate)

    out = rae.run_multi_seed_adversarial_eval(
        [{"incident_id": "inc-1", "difficulty": "hard", "true_root_cause": "adservice"}],
        n_seeds=5,
        base_seed=42,
        graph=object(),
        centroids={"adservice": [1.0]},
        conditions=("flapping",),
    )

    assert out["seeds"] == [42, 43, 44, 45, 46]
    causal = out["conditions"]["flapping"]["causal"]
    fooled = causal["fooled"]

    # Pooled over five seeds: 40 of 150.
    assert fooled["pooled_successes"] == 40
    assert fooled["pooled_n"] == 150
    assert fooled["ci_pooled"] == pytest.approx(wilson_interval(40, 150))
    # Conservative single-run interval: 8 of 30, the hand-computed values.
    assert fooled["ci_single_run"] == pytest.approx(
        (0.1418266331959632, 0.44447961695188876)
    )
    assert fooled["mean"] == pytest.approx(8 / 30)
    assert fooled["sd"] == pytest.approx(0.0)

    # Every published rate is aggregated the same way, including the ones whose
    # denominator is not the incident count.
    assert causal["false_confidence"]["pooled_successes"] == 40
    assert causal["false_confidence"]["pooled_n"] == 50
    assert causal["injected_survival"]["pooled_n"] == 300
    assert causal["hit"]["ci_pooled"] == pytest.approx(wilson_interval(85, 150))

    # The naive baseline's structural zero still carries a real interval.
    naive_fooled = out["conditions"]["flapping"]["naive"]["fooled"]
    assert naive_fooled["pooled_successes"] == 0
    assert naive_fooled["ci_pooled"][1] > 0


def test_inject_with_random_anchor_produces_uniform_timestamps(graph):
    """The control arm must spread injections over the window, not near the front.

    The deliberate injector anchors 1-2 s after the floor; this one must cover
    the whole window, be reproducible for a given seed, and differ across seeds.
    """
    from functools import partial

    from src.adversarial_injectors import (
        inject_flapping_alerts,
        inject_with_random_anchor,
        is_injected_event,
    )

    events = [_event("adservice", 0, "genuine root cause alert")]
    window = 600.0
    floor = T0  # the incident's only critical event

    def first_offset(seed: int) -> float:
        out = inject_with_random_anchor(
            events,
            partial(inject_flapping_alerts, service_graph=graph, n_flapping_services=1),
            window_seconds=window,
            seed=seed,
        )
        injected = sorted(e.timestamp for e in out if is_injected_event(e))
        assert injected, "expected injected events"
        # inject_flapping_alerts places its first firing 1 s after the anchor.
        return (injected[0] - floor).total_seconds() - 1.0

    offsets = [first_offset(seed) for seed in range(60)]

    # Inside the window, and covering all four quartiles of it — a front-anchored
    # injector would pile every offset into the first quartile.
    assert all(0.0 <= offset <= window for offset in offsets)
    quartiles = {min(3, int(offset / (window / 4))) for offset in offsets}
    assert quartiles == {0, 1, 2, 3}, f"offsets only reached quartiles {sorted(quartiles)}"
    assert min(offsets) < 0.15 * window
    assert max(offsets) > 0.85 * window
    # Mean of a uniform draw over [0, w] is w/2; 60 draws should land near it.
    assert abs(sum(offsets) / len(offsets) - window / 2) < 0.15 * window

    # Deterministic given the seed, and the seed actually matters.
    assert first_offset(7) == first_offset(7)
    assert len({first_offset(s) for s in range(10)}) > 1

    # Contrast with the deliberate arm: always 1-2 s after the floor.
    deliberate = inject_flapping_alerts(
        events, service_graph=graph, n_flapping_services=1, seed=7
    )
    deliberate_offsets = [
        (e.timestamp - floor).total_seconds()
        for e in deliberate
        if is_injected_event(e)
    ]
    assert min(deliberate_offsets) <= 2.0


def test_sweep_adversarial_robustness_across_weights_covers_full_grid(
    patched_embeddings, graph
):
    """The frontier must be measured at every point on Phase 3's grid."""
    from src.weight_tuning import build_weight_grid

    clean_events = [
        _event("adservice", 0, "genuine root cause alert"),
        _event("frontend", 4, "downstream error"),
    ]
    adversarial_events = clean_events + [
        _event("farservice", 1, f"{INJECTED_PREFIX}:spurious service=farservice "
                                "embedding_target=adservice] borrowed text"),
    ]
    grid = build_weight_grid()

    out = sweep_adversarial_robustness_across_weights(
        grid,
        {"flapping": [_case(adversarial_events)]},
        [_case(clean_events)],
        graph=graph,
        centroids=CENTROIDS,
    )

    assert out["n_weight_vectors"] == len(grid)
    swept = {tuple(row["weights"]) for row in out["rows"]}
    assert swept == {tuple(round(w, 4) for w in weights) for weights in grid}
    assert out["conditions"] == ["flapping"]

    for row in out["rows"]:
        assert 0.0 <= row["clean_hit_rate"] <= 1.0
        assert 0.0 <= row["flapping_fooled_rate"] <= 1.0
        assert "flapping_hit_rate" in row

    # The adopted weights are on the grid and are reported explicitly, so the
    # frontier can be read relative to the shipped configuration.
    assert out["adopted"] is not None
    assert tuple(out["adopted"]["weights"]) == tuple(
        round(w, 4) for w in out["adopted_weights"]
    )

    # A pure-embedding vector must fall for the embedding exploit while a
    # graph-dominant one resists it, otherwise the sweep is not varying anything.
    embedding_only = next(r for r in out["rows"] if r["weights"] == (1.0, 0.0, 0.0))
    graph_only = next(r for r in out["rows"] if r["weights"] == (0.0, 0.0, 1.0))
    assert embedding_only["flapping_fooled_rate"] == 1.0
    assert graph_only["flapping_fooled_rate"] == 0.0


def test_inject_spurious_correlation_v2_achieves_higher_cosine_than_v1(monkeypatch, graph):
    """v2 must land closer to the root-cause centroid than v1, and be measured.

    Corpora are stubbed so the expected ordering is known: v1's category text
    embeds 45 degrees off the centroid (cosine ~0.707), v2's root-service text
    sits exactly on it (cosine 1.0). The point of the test is that
    `measure_injected_embedding_similarity` reports the achieved similarity, so
    attack strength is verifiable rather than assumed.
    """
    import math

    from src import adversarial_injectors as inj
    from src.adversarial_eval import measure_injected_embedding_similarity
    from src.adversarial_injectors import (
        inject_spurious_correlation,
        inject_spurious_correlation_v2,
    )

    v1_text = "generic category-corpus text"
    v2_text = "adservice: rpc error code = Unavailable connection refused"
    monkeypatch.setattr(inj, "_category_message_corpus", lambda: {"adservice": (v1_text,)})
    monkeypatch.setattr(inj, "_service_message_corpus", lambda: {"adservice": (v2_text,)})

    diagonal = [1 / math.sqrt(2), 0.0, 1 / math.sqrt(2)]

    def fake_embed(messages):
        out = {}
        for message in messages:
            if v2_text in message or "genuine" in message:
                out[message] = ADSERVICE_VEC          # cosine 1.0
            elif v1_text in message:
                out[message] = diagonal               # cosine ~0.707
            else:
                out[message] = ORTHOGONAL_VEC
        return out

    monkeypatch.setattr(ae, "embed_messages", fake_embed)
    monkeypatch.setattr(ae, "load_centroids", lambda: CENTROIDS)

    base = [_event("adservice", 0, "genuine root cause critical alert")]
    v1_case = _case(inject_spurious_correlation(base, graph, n_spurious_services=1, seed=3))
    v2_case = _case(
        inject_spurious_correlation_v2(base, graph, n_spurious_services=1, seed=3)
    )

    v1 = measure_injected_embedding_similarity([v1_case])
    v2 = measure_injected_embedding_similarity([v2_case])

    assert v1["n_injected_measured"] == 1
    assert v2["n_injected_measured"] == 1
    assert v1["mean_injected_similarity_to_root_centroid"] == pytest.approx(
        1 / math.sqrt(2), abs=1e-6
    )
    assert v2["mean_injected_similarity_to_root_centroid"] == pytest.approx(1.0, abs=1e-6)
    assert (
        v2["mean_injected_similarity_to_root_centroid"]
        > v1["mean_injected_similarity_to_root_centroid"]
    )
    # v2 reaches the genuine ceiling; v1 does not.
    genuine = v2["mean_genuine_similarity_to_root_centroid"]
    assert genuine == pytest.approx(1.0, abs=1e-6)
    assert v1["mean_injected_similarity_to_root_centroid"] < genuine

    # Only the text source changes: v2 still targets graph-distant services and
    # still tags which centroid it aimed at.
    v1_injected = [e for e in v1_case["events"] if e["is_injected"]]
    v2_injected = [e for e in v2_case["events"] if e["is_injected"]]
    assert {e["service"] for e in v1_injected} == {e["service"] for e in v2_injected}
    assert all("embedding_target=adservice" in e["message"] for e in v2_injected)
    assert all(e["injection_type"] == "spurious_v2" for e in v2_injected)
