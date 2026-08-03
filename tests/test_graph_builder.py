"""Tests for service dependency graph construction."""

from datetime import datetime

import networkx as nx

from src.config import MIN_REAL_EDGES, OB_REFERENCE_EDGES, REFERENCE_EDGE_WEIGHT
from src.graph_builder import (
    augment_with_reference_edges,
    build_service_graph,
    generate_synthetic_graph,
    infer_graph_from_trace_files,
    infer_graph_from_traces,
    validate_graph,
)
from src.schema import IncidentEvent


def _trace_event(caller: str, callee: str, ts=None) -> IncidentEvent:
    return IncidentEvent(
        timestamp=ts or datetime(2026, 7, 4, 12, 0, 0),
        service=callee,
        signal_type="trace_span",
        severity="info",
        message=f"span checkout op=GET caller={caller} duration_us=1200",
        incident_id="test-incident-1",
    )


def test_generate_synthetic_graph_deterministic_given_same_seed():
    services = [f"svc-{i}" for i in range(12)]
    g1 = generate_synthetic_graph(services, seed=42)
    g2 = generate_synthetic_graph(services, seed=42)
    assert sorted(g1.nodes) == sorted(g2.nodes)
    assert sorted(g1.edges(data="weight")) == sorted(g2.edges(data="weight"))

    g3 = generate_synthetic_graph(services, seed=43)
    # Different seed should (with near-certainty for 12 nodes) differ.
    assert sorted(g1.edges(data="weight")) != sorted(g3.edges(data="weight"))


def test_validate_graph_flags_orphan_nodes():
    graph = nx.DiGraph()
    graph.add_edge("a", "b", weight=1.0)
    graph.add_node("loner")
    problems = validate_graph(graph)
    assert any("orphan" in p and "loner" in p for p in problems)


def test_validate_graph_passes_on_known_good_graph():
    graph = nx.DiGraph()
    graph.add_edge("frontend", "cart", weight=5.0)
    graph.add_edge("frontend", "checkout", weight=3.0)
    graph.add_edge("checkout", "payment", weight=2.0)
    assert validate_graph(graph) == []


def test_validate_graph_flags_non_positive_weight():
    graph = nx.DiGraph()
    graph.add_edge("a", "b", weight=0.0)
    problems = validate_graph(graph)
    assert any("non-positive" in p for p in problems)


def test_validate_graph_flags_disconnected_components():
    graph = nx.DiGraph()
    graph.add_edge("a", "b", weight=1.0)
    graph.add_edge("c", "d", weight=1.0)
    problems = validate_graph(graph)
    assert any("weakly connected" in p for p in problems)


def test_infer_graph_from_traces_counts_call_frequency():
    events = [
        _trace_event("frontend", "cart"),
        _trace_event("frontend", "cart"),
        _trace_event("cart", "redis"),
    ]
    graph = infer_graph_from_traces(events)
    assert graph["frontend"]["cart"]["weight"] == 2.0
    assert graph["cart"]["redis"]["weight"] == 1.0


def test_build_service_graph_returns_correct_provenance_label():
    # Enough distinct real edges -> "real"
    real_events = [
        _trace_event(f"svc-{i}", f"svc-{i + 1}") for i in range(MIN_REAL_EDGES + 2)
    ]
    graph, provenance = build_service_graph(real_events, seed=42)
    assert provenance == "real"
    assert graph.number_of_edges() >= MIN_REAL_EDGES

    # Too few real edges -> "synthetic" fallback over observed services
    sparse_events = [
        _trace_event("frontend", "cart"),
        IncidentEvent(
            timestamp=datetime(2026, 7, 4, 12, 0, 0),
            service="payment",
            signal_type="log",
            severity="critical",
            message="OOM killed",
            incident_id="test-incident-2",
        ),
    ]
    graph, provenance = build_service_graph(sparse_events, seed=42)
    assert provenance == "synthetic"
    assert set(graph.nodes) == {"frontend", "cart", "payment"}


def test_infer_graph_from_trace_files_uses_full_evidence(mini_raw_dir):
    graph = infer_graph_from_trace_files(str(mini_raw_dir))
    # Mini fixture: 2 adservice child spans under frontend root spans.
    assert graph["frontend"]["adservice"]["weight"] == 2.0
    assert graph["frontend"]["adservice"]["provenance"] == "trace"


def test_augment_with_reference_edges_adds_missing_only():
    graph = nx.DiGraph()
    # Pre-existing trace edge that also appears in the reference set.
    caller, callee = OB_REFERENCE_EDGES[0]
    graph.add_edge(caller, callee, weight=123.0, provenance="trace")
    added = augment_with_reference_edges(graph)
    assert added == len(OB_REFERENCE_EDGES) - 1
    # Trace edge untouched.
    assert graph[caller][callee]["weight"] == 123.0
    assert graph[caller][callee]["provenance"] == "trace"
    # Added edges carry reference provenance and the documented weight.
    for u, v in OB_REFERENCE_EDGES[1:]:
        assert graph[u][v]["provenance"] == "reference"
        assert graph[u][v]["weight"] == REFERENCE_EDGE_WEIGHT
