"""Phase 5 adversarial test-set construction.

Two injectors, both deterministic given a seed, both operating on Phase 3's
frozen 30 incidents (augmented — never resampled):

- inject_flapping_alerts: repeated fire / implicit-clear / re-fire alerts from
  services that are genuinely connected in the dependency graph. A flapping
  alert from a disconnected service could never fool a graph-weighted ranker,
  so it would not be a fair test.
- inject_spurious_correlation: alerts from services that are graph-DISTANT
  from the true root cause, carrying REAL message text drawn from the true
  root cause's own category corpus. This stresses the two Phase 3 tuning
  decisions simultaneously: the dominant 0.65 graph weight (the service is
  far away) and the small-but-nonzero 0.05 embedding weight (the text really
  does embed near that category's centroid — it is not a synthetic string
  asserted to be similar).

Injected events are tagged in the message with an INJECTED_PREFIX marker and,
once serialized, carry explicit `is_injected` / `injection_type` keys, so
downstream analysis never has to re-derive which events were synthetic.

Original incident records and every Phase 0-4b artifact are left untouched.
"""

from __future__ import annotations

import json
import logging
import random
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

import networkx as nx

from src.config import (
    DEFAULT_SEED,
    EVAL_TEST_SET_JSON,
    EVENTS_PARQUET,
    N_SPURIOUS_SERVICES,
    NATURAL_ANCHOR_WINDOW_SECONDS,
    SEVERITY_ORDER,
)
from src.eval_test_set_builder import freeze_test_set, load_frozen_test_set
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)

INJECTED_PREFIX = "[INJECTED"

# Fields IncidentEvent accepts; used when rehydrating frozen records that also
# carry the is_injected/injection_type analysis keys.
_EVENT_FIELDS = (
    "timestamp",
    "service",
    "signal_type",
    "severity",
    "message",
    "metric_value",
    "incident_id",
    "ground_truth_root_cause",
)


# ---------------------------------------------------------------------------
# Environment-compatible event loading
# ---------------------------------------------------------------------------
def load_events_compat(path: str) -> list[IncidentEvent]:
    """Phase 0's loader, with a pyarrow-direct fallback.

    `pandas.read_parquet` routes through `pyarrow.dataset`, which is blocked by
    an Application Control policy on this machine. `pyarrow.parquet.read_table`
    is not blocked and produces identical rows, so Phase 5 falls back to it
    rather than silently failing. Phase 0's loader is still preferred whenever
    it works, so behavior matches the other phases on a healthy environment.
    """
    from src.data_loader import load_events_parquet

    try:
        return load_events_parquet(path)
    except ImportError as exc:
        logger.warning(
            "pandas/pyarrow.dataset unavailable (%s); falling back to "
            "pyarrow.parquet.read_table for %s",
            exc,
            path,
        )

    import pandas as pd
    import pyarrow.parquet as pq

    df = pq.read_table(path).to_pandas()
    df = df.astype(object).where(pd.notna(df), None)
    return [IncidentEvent(**row) for row in df.to_dict(orient="records")]


@lru_cache(maxsize=1)
def _events_by_incident() -> dict[str, list[IncidentEvent]]:
    grouped: dict[str, list[IncidentEvent]] = {}
    for event in load_events_compat(str(EVENTS_PARQUET)):
        grouped.setdefault(event.incident_id, []).append(event)
    return grouped


@lru_cache(maxsize=1)
def _service_message_corpus() -> dict[str, tuple[str, ...]]:
    """Real critical message texts emitted BY each service, across all incidents.

    The v1 spurious corpus is keyed by root-cause CATEGORY, so it spans every
    service that alerted in an incident with that label and therefore several
    message templates — which is why v1 only reached 70% of genuine centroid
    similarity. This corpus is keyed by the emitting service instead, so
    `inject_spurious_correlation_v2` can borrow the root-cause service's own
    critical alerts and approach the genuine ceiling. Same high-signal filter as
    the centroids, so the texts remain the population the centroid was built
    from.
    """
    from src.centroids import filter_high_signal_events

    events = load_events_compat(str(EVENTS_PARQUET))
    filtered = filter_high_signal_events(events)
    by_service: dict[str, list[str]] = {}
    for event in filtered:
        if SEVERITY_ORDER[event.severity] < SEVERITY_ORDER["critical"]:
            continue
        by_service.setdefault(event.service, []).append(event.message)
    return {s: tuple(sorted(set(msgs))) for s, msgs in sorted(by_service.items())}


@lru_cache(maxsize=1)
def _category_message_corpus() -> dict[str, tuple[str, ...]]:
    """Real high-signal message texts per root-cause category.

    Reuses Phase 2's centroid filter (severity >= warning, cross-incident
    templated noise excluded) so the texts are the same population the
    category centroids were built from. Spurious injection draws from here,
    which is what makes the injected text genuinely embed near the target
    centroid instead of merely being claimed to.
    """
    from src.centroids import filter_high_signal_events

    events = load_events_compat(str(EVENTS_PARQUET))
    filtered = filter_high_signal_events(events)
    by_category: dict[str, list[str]] = {}
    for event in filtered:
        category = event.ground_truth_root_cause
        if not category or SEVERITY_ORDER[event.severity] < SEVERITY_ORDER["critical"]:
            continue
        by_category.setdefault(category, []).append(event.message)
    # Deterministic, de-duplicated ordering.
    return {c: tuple(sorted(set(msgs))) for c, msgs in sorted(by_category.items())}


# ---------------------------------------------------------------------------
# Tagging helpers
# ---------------------------------------------------------------------------
def is_injected_event(event: IncidentEvent) -> bool:
    """True when the event was synthesized by one of this module's injectors."""
    return event.message.startswith(INJECTED_PREFIX)


def injection_type_of(event: IncidentEvent) -> str:
    if not is_injected_event(event):
        return ""
    marker = event.message.split("]", 1)[0]
    return marker.removeprefix(INJECTED_PREFIX).lstrip(":").split()[0]


def event_to_record(event: IncidentEvent) -> dict:
    """Serialize with the explicit injection flags used by later analysis."""
    data = event.model_dump(mode="json")
    data["is_injected"] = is_injected_event(event)
    data["injection_type"] = injection_type_of(event)
    return data


def event_from_record(record: dict) -> IncidentEvent:
    return IncidentEvent(**{k: record[k] for k in _EVENT_FIELDS if k in record})


# ---------------------------------------------------------------------------
# Shared selection logic
# ---------------------------------------------------------------------------
def _true_root_cause(events: list[IncidentEvent]) -> str:
    for event in events:
        if event.ground_truth_root_cause:
            return event.ground_truth_root_cause
    raise ValueError("incident has no ground-truth root cause")


def _anchor_timestamp(
    events: list[IncidentEvent],
    anchor: datetime | None,
) -> datetime:
    """Timestamp injected alerts are placed just after.

    Defaults to the incident's earliest critical event, so injected alerts land
    among the earliest post-fault criticals — the position that applies maximum
    pressure to the timestamp signal. `build_adversarial_test_sets` passes an
    explicit anchor derived from the fault-injection instant so injected alerts
    can never fall before it (Phase 3's `select_alerts(after=inject_time)`
    would otherwise discard them and the injection would be a no-op).
    """
    if anchor is not None:
        return anchor
    criticals = [e.timestamp for e in events if e.severity == "critical"]
    return min(criticals) if criticals else min(e.timestamp for e in events)


def graph_connected_candidates(
    events: list[IncidentEvent],
    graph: nx.DiGraph,
    root: str,
) -> list[str]:
    """Services that are genuinely connected to the true root in the graph.

    "Connected" means present in the graph with at least one edge AND in the
    same weakly-connected component as the root. A flapping alert from an
    isolated node scores ISOLATED_GRAPH_SCORE and could never displace the
    root, so including such nodes would make the test trivially easy to pass.
    """
    if root not in graph:
        return []
    undirected = graph.to_undirected()
    return [
        str(node)
        for node in sorted(graph.nodes)
        if node != root
        and graph.degree(node) > 0
        and nx.has_path(undirected, root, node)
    ]


def graph_distant_candidates(graph: nx.DiGraph, root: str) -> list[str]:
    """Services ordered by DECREASING dependency distance from the root.

    Unreachable nodes rank first (infinite distance), then the farthest
    reachable ones. These are exactly the services the 0.65-weighted graph
    signal should be most confident are *not* the cause.
    """
    undirected = graph.to_undirected()
    scored: list[tuple[float, str]] = []
    for node in graph.nodes:
        if node == root:
            continue
        try:
            distance = float(nx.shortest_path_length(undirected, root, node))
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            distance = float("inf")
        scored.append((distance, str(node)))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [node for _, node in scored]


# ---------------------------------------------------------------------------
# Injector 1: flapping alerts
# ---------------------------------------------------------------------------
def inject_flapping_alerts(
    incident_events: list[IncidentEvent],
    n_flapping_services: int = 2,
    flap_count: int = 4,
    seed: int = DEFAULT_SEED,
    service_graph: nx.DiGraph | None = None,
    anchor: datetime | None = None,
) -> list[IncidentEvent]:
    """Inject repeatedly-firing alerts from graph-connected non-root services.

    Each chosen service fires `flap_count` times. There is no explicit "clear"
    event: the alert implicitly clears between firings and re-fires, which is
    how flapping presents in a real alert stream (a resolved alert simply stops
    repeating). Deterministic given `seed`.

    `service_graph` and `anchor` are optional; the graph is loaded from the
    Phase 0 artifact when omitted.
    """
    if not incident_events:
        return []
    graph = service_graph if service_graph is not None else _load_default_graph()
    root = _true_root_cause(incident_events)
    candidates = graph_connected_candidates(incident_events, graph, root)
    if not candidates:
        logger.warning(
            "No graph-connected non-root services for root=%s; no flapping injected.",
            root,
        )
        return sorted(incident_events, key=_event_sort_key)

    rng = random.Random(seed)
    chosen = rng.sample(candidates, k=min(n_flapping_services, len(candidates)))
    start = _anchor_timestamp(incident_events, anchor) + timedelta(seconds=1)
    incident_id = incident_events[0].incident_id

    injected: list[IncidentEvent] = []
    for service_index, service in enumerate(sorted(chosen)):
        for flap_index in range(flap_count):
            injected.append(
                IncidentEvent(
                    timestamp=start
                    + timedelta(seconds=service_index * 2 + flap_index * 13),
                    service=service,
                    signal_type="alert",
                    severity="critical",
                    message=(
                        f"{INJECTED_PREFIX}:flapping service={service} "
                        f"flap={flap_index + 1}/{flap_count}] "
                        "rpc error: code = Unavailable desc = connection refused "
                        "(alert re-fired after implicit clear)"
                    ),
                    incident_id=incident_id,
                    ground_truth_root_cause=root,
                )
            )
    return sorted(list(incident_events) + injected, key=_event_sort_key)


# ---------------------------------------------------------------------------
# Injector 2: spurious correlation
# ---------------------------------------------------------------------------
def inject_spurious_correlation(
    incident_events: list[IncidentEvent],
    service_graph: nx.DiGraph,
    n_spurious_services: int = 2,
    seed: int = DEFAULT_SEED,
    anchor: datetime | None = None,
) -> list[IncidentEvent]:
    """Inject graph-distant alerts whose text really embeds like the root cause.

    Message text is sampled from the true root cause's OWN high-signal message
    corpus (the same filtered population Phase 2 built its centroids from), so
    embedding proximity to that category's centroid is a property of the data
    rather than an assertion. The achieved similarity is measured and reported
    by `adversarial_eval`, not assumed here.
    """
    if not incident_events:
        return []
    root = _true_root_cause(incident_events)
    candidates = graph_distant_candidates(service_graph, root)
    if not candidates:
        logger.warning("No graph-distant services for root=%s; none injected.", root)
        return sorted(incident_events, key=_event_sort_key)

    rng = random.Random(seed)
    # Draw from the most-distant half so the graph signal is maximally opposed.
    pool_size = max(n_spurious_services, len(candidates) // 2)
    chosen = rng.sample(
        candidates[:pool_size], k=min(n_spurious_services, pool_size)
    )

    corpus = _category_message_corpus().get(root, ())
    start = _anchor_timestamp(incident_events, anchor) + timedelta(seconds=2)
    incident_id = incident_events[0].incident_id

    injected: list[IncidentEvent] = []
    for index, service in enumerate(sorted(chosen)):
        if corpus:
            borrowed = corpus[rng.randrange(len(corpus))]
        else:  # pragma: no cover - only if the corpus is unavailable
            borrowed = (
                "rpc error: code = Unavailable desc = connection refused "
                f"calling {root}"
            )
        injected.append(
            IncidentEvent(
                timestamp=start + timedelta(seconds=index * 3),
                service=service,
                signal_type="alert",
                severity="critical",
                message=(
                    f"{INJECTED_PREFIX}:spurious service={service} "
                    f"embedding_target={root}] {borrowed}"
                ),
                incident_id=incident_id,
                ground_truth_root_cause=root,
            )
        )
    return sorted(list(incident_events) + injected, key=_event_sort_key)


def inject_spurious_correlation_v2(
    incident_events: list[IncidentEvent],
    service_graph: nx.DiGraph,
    category_centroids: dict | None = None,
    n_spurious_services: int = N_SPURIOUS_SERVICES,
    seed: int = DEFAULT_SEED,
    anchor: datetime | None = None,
) -> list[IncidentEvent]:
    """Maximum-strength spurious injection: the root cause's OWN alert text.

    Identical to `inject_spurious_correlation` in every respect except the text
    source. v1 drew from the root cause CATEGORY's corpus, which spans every
    service that alerted under that label and therefore several message
    templates; measured, it reached only 70% of genuine centroid similarity
    (0.4354 vs 0.6217), so v1 tested the 0.05 embedding weight against a
    partial attack. v2 draws from the root-cause SERVICE's own historical
    critical alerts — the same population the genuine 0.6217 figure is measured
    over — so embedding similarity is pushed toward its ceiling and the
    "embedding resisted" finding is tested at full strength.

    `category_centroids` is accepted for interface symmetry with the other
    injectors and is not required: attack strength is MEASURED afterwards by
    `measure_injected_embedding_similarity`, never asserted here.
    """
    if not incident_events:
        return []
    root = _true_root_cause(incident_events)
    candidates = graph_distant_candidates(service_graph, root)
    if not candidates:
        logger.warning("No graph-distant services for root=%s; none injected.", root)
        return sorted(incident_events, key=_event_sort_key)

    rng = random.Random(seed)
    pool_size = max(n_spurious_services, len(candidates) // 2)
    chosen = rng.sample(candidates[:pool_size], k=min(n_spurious_services, pool_size))

    # The root-cause service's own criticals; fall back to v1's category corpus
    # if that service emitted none, so the injection is never silently skipped.
    corpus = _service_message_corpus().get(root, ())
    corpus_source = "root_service_criticals"
    if not corpus:
        corpus = _category_message_corpus().get(root, ())
        corpus_source = "category_corpus_fallback"
        logger.warning(
            "No critical messages emitted by root service %s; v2 falling back to "
            "the v1 category corpus for this incident.",
            root,
        )

    start = _anchor_timestamp(incident_events, anchor) + timedelta(seconds=2)
    incident_id = incident_events[0].incident_id

    injected: list[IncidentEvent] = []
    for index, service in enumerate(sorted(chosen)):
        if corpus:
            borrowed = corpus[rng.randrange(len(corpus))]
        else:  # pragma: no cover - only if both corpora are unavailable
            borrowed = (
                "rpc error: code = Unavailable desc = connection refused "
                f"calling {root}"
            )
        injected.append(
            IncidentEvent(
                timestamp=start + timedelta(seconds=index * 3),
                service=service,
                signal_type="alert",
                severity="critical",
                message=(
                    f"{INJECTED_PREFIX}:spurious_v2 service={service} "
                    f"embedding_target={root} source={corpus_source}] {borrowed}"
                ),
                incident_id=incident_id,
                ground_truth_root_cause=root,
            )
        )
    return sorted(list(incident_events) + injected, key=_event_sort_key)


# ---------------------------------------------------------------------------
# Control arm: the same injections, but timed by accident rather than design
# ---------------------------------------------------------------------------
def inject_with_random_anchor(
    incident_events: list[IncidentEvent],
    injection_fn,
    window_seconds: float = NATURAL_ANCHOR_WINDOW_SECONDS,
    seed: int = DEFAULT_SEED,
    anchor_floor: datetime | None = None,
) -> list[IncidentEvent]:
    """Same injection logic, anchored at a uniformly random point in the window.

    The deliberate injectors anchor 1-2 s after the earliest post-injection
    critical, which maximises the timestamp signal by construction. Those rates
    therefore measure how EXPLOITABLE timestamp primacy is. This arm measures
    the other question — whether adversarial noise fools the ranker when it
    occurs by ACCIDENT — by drawing the anchor uniformly over
    `window_seconds` after the same floor.

    `anchor_floor` keeps the two arms comparable: it is the same
    earliest-post-injection-critical instant the deliberate arm anchors on, so
    the ONLY difference between the arms is the offset within the window, not
    whether injected events survive `select_alerts(after=inject_time)`. When
    omitted it falls back to the incident's earliest critical event, exactly as
    the deliberate injectors do.

    `injection_fn` is called as `injection_fn(events, seed=..., anchor=...)`;
    bind any other arguments (e.g. `service_graph`) with functools.partial.
    """
    if not incident_events:
        return []
    floor = _anchor_timestamp(incident_events, anchor_floor)
    # Offset drawn from a stream distinct from the injector's own rng (which is
    # seeded identically), so the timing choice and the service choice are
    # independent rather than correlated through a shared draw order.
    offset = random.Random(f"natural-anchor:{seed}").uniform(0.0, float(window_seconds))
    return injection_fn(
        incident_events,
        seed=seed,
        anchor=floor + timedelta(seconds=offset),
    )


def _event_sort_key(event: IncidentEvent):
    return (event.timestamp, event.service, event.message)


@lru_cache(maxsize=1)
def _load_default_graph() -> nx.DiGraph:
    from src.config import SERVICE_GRAPH_GPICKLE
    from src.graph_builder import load_graph

    return load_graph(str(SERVICE_GRAPH_GPICKLE))


# ---------------------------------------------------------------------------
# Frozen, hashed adversarial test sets (Phase 3's anti-tampering pattern)
# ---------------------------------------------------------------------------
def _inject_times() -> dict[str, datetime]:
    """incident_id -> fault-injection instant, from the raw dataset."""
    from datetime import timezone

    from src.config import RAW_DIR
    from src.data_loader import discover_cases

    return {
        case["incident_id"]: datetime.fromtimestamp(case["inject_time"], tz=timezone.utc)
        for case in discover_cases(str(RAW_DIR))
    }


def _earliest_post_injection_critical(
    events: list[IncidentEvent],
    inject_time: datetime | None,
) -> datetime | None:
    """Anchor guaranteeing injected alerts survive select_alerts(after=...)."""
    candidates = [
        e.timestamp
        for e in events
        if e.severity == "critical"
        and (inject_time is None or e.timestamp >= inject_time)
    ]
    if candidates:
        return min(candidates)
    return inject_time


# Every adversarial condition this phase evaluates, keyed by the name used in
# the results doc. Each entry maps (events, graph, seed, anchor) -> events.
# `natural_*` entries re-use the deliberate injector unchanged and only move the
# anchor, so the control arm differs from its treatment arm in exactly one way.
def _condition_injectors() -> dict:
    from functools import partial

    return {
        "flapping": lambda events, graph, seed, anchor: inject_flapping_alerts(
            events, seed=seed, service_graph=graph, anchor=anchor
        ),
        "spurious": lambda events, graph, seed, anchor: inject_spurious_correlation(
            events, graph, seed=seed, anchor=anchor
        ),
        "spurious_v2": lambda events, graph, seed, anchor: inject_spurious_correlation_v2(
            events, graph, seed=seed, anchor=anchor
        ),
        "natural_flapping": lambda events, graph, seed, anchor: inject_with_random_anchor(
            events,
            partial(inject_flapping_alerts, service_graph=graph),
            seed=seed,
            anchor_floor=anchor,
        ),
        "natural_spurious": lambda events, graph, seed, anchor: inject_with_random_anchor(
            events,
            partial(inject_spurious_correlation, service_graph=graph),
            seed=seed,
            anchor_floor=anchor,
        ),
    }


ADVERSARIAL_CONDITIONS = (
    "flapping",
    "spurious",
    "spurious_v2",
    "natural_flapping",
    "natural_spurious",
)


def build_adversarial_cases(
    clean_test_set: list[dict],
    service_graph,
    condition: str,
    seed: int = DEFAULT_SEED,
) -> list[dict]:
    """Augment every clean incident under one condition, in memory.

    Same augmentation the frozen sets use — `build_adversarial_test_sets` calls
    straight through to this — but returns records instead of writing them, so
    the multi-seed harness can sweep seeds without emitting 15 JSON files. The
    clean set is never resampled: each record is one clean incident plus its
    injected events.
    """
    injectors = _condition_injectors()
    if condition not in injectors:
        raise ValueError(
            f"unknown condition {condition!r}; expected one of {sorted(injectors)}"
        )
    inject = injectors[condition]

    events_by_incident = _events_by_incident()
    try:
        inject_times = _inject_times()
    except FileNotFoundError:  # pragma: no cover - raw dataset absent
        logger.warning("Raw dataset unavailable; anchoring on earliest critical event.")
        inject_times = {}

    records: list[dict] = []
    for index, case in enumerate(clean_test_set):
        incident_id = case["incident_id"]
        events = events_by_incident[incident_id]
        inject_time = inject_times.get(incident_id)
        anchor = _earliest_post_injection_critical(events, inject_time)
        augmented = inject(events, service_graph, seed + index, anchor)
        records.append(_record(case, augmented, condition, inject_time))
    return records


def build_adversarial_test_sets(
    clean_test_set_path: str,
    service_graph,
    output_dir: str,
    seed: int = DEFAULT_SEED,
) -> dict:
    """Build both adversarial variants from Phase 3's frozen clean incidents.

    Every incident in the clean set is augmented — the set is never resampled,
    which is what keeps the clean-vs-adversarial comparison valid. Both outputs
    are frozen and SHA-256 hashed with Phase 3's `freeze_test_set`, so the same
    anti-cherry-picking guarantee applies: results cannot be improved by
    editing the test set after seeing them.

    Returns {"flapping_hash": str, "spurious_hash": str, ...} — one hash and
    one injected-event count per condition in ADVERSARIAL_CONDITIONS.
    """
    clean = json.loads(Path(clean_test_set_path).read_text(encoding="utf-8"))
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    filenames = {
        "flapping": "flapping_test_set.json",
        "spurious": "spurious_correlation_test_set.json",
        "spurious_v2": "spurious_v2_test_set.json",
        "natural_flapping": "natural_flapping_test_set.json",
        "natural_spurious": "natural_spurious_test_set.json",
    }

    result: dict = {"n_incidents": len(clean), "seed": seed}
    for condition in ADVERSARIAL_CONDITIONS:
        records = build_adversarial_cases(clean, service_graph, condition, seed)
        result[f"{condition}_hash"] = freeze_test_set(
            records, str(out / filenames[condition])
        )
        result[f"n_{condition}_injected"] = sum(
            sum(1 for e in r["events"] if e["is_injected"]) for r in records
        )
    return result


def _record(
    case: dict,
    events: list[IncidentEvent],
    variant: str,
    inject_time: datetime | None,
) -> dict:
    return {
        **case,
        "variant": variant,
        "inject_time": inject_time.isoformat() if inject_time else None,
        "events": [event_to_record(e) for e in events],
    }


def load_adversarial_set(path: str, expected_hash: str | None = None) -> list[dict]:
    """Load a frozen adversarial set, hash-verified when a hash is supplied."""
    if expected_hash:
        return load_frozen_test_set(path, expected_hash)
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main() -> None:  # pragma: no cover - CLI convenience
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    from src.config import ADVERSARIAL_DIR

    hashes = build_adversarial_test_sets(
        str(EVAL_TEST_SET_JSON), _load_default_graph(), str(ADVERSARIAL_DIR)
    )
    print(json.dumps(hashes, indent=2))


if __name__ == "__main__":  # pragma: no cover
    main()
