"""Service dependency graph construction.

Builds a directed, weighted service dependency graph, preferring real
caller->callee edges inferred from trace spans and falling back to a
deterministic synthetic topology when trace evidence is too thin
(threshold: config.MIN_REAL_EDGES).
"""

import logging
import pickle
import random
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # headless: diagnostic PNG output only
import matplotlib.pyplot as plt
import networkx as nx

from src.config import (
    MIN_REAL_EDGES,
    OB_REFERENCE_EDGES,
    REFERENCE_EDGE_WEIGHT,
    SYNTHETIC_AVG_OUT_DEGREE,
    SYNTHETIC_WEIGHT_RANGE,
    DEFAULT_SEED,
)
from src.schema import IncidentEvent

logger = logging.getLogger(__name__)

# Trace-span messages produced by data_loader carry the caller in the
# message text as "caller=<service>"; the span's own service is the callee.
_CALLER_PATTERN = re.compile(r"caller=(?P<caller>[A-Za-z0-9._-]+)")


def infer_graph_from_traces(events: list[IncidentEvent]) -> nx.DiGraph:
    """Build a directed, weighted graph from trace_span events.

    Each trace_span event's `service` is the callee; the caller is parsed
    from the "caller=<service>" token in the message (written by
    data_loader.normalize_to_unified_schema). Edge weight = observed call
    frequency. Returns an empty graph if no parent-child evidence exists.
    """
    graph = nx.DiGraph()
    for event in events:
        if event.signal_type != "trace_span":
            continue
        match = _CALLER_PATTERN.search(event.message)
        if match is None:
            continue  # root span: no caller, contributes a node only
        caller = match.group("caller")
        callee = event.service
        if caller == callee:
            continue  # internal span, not a service dependency
        if graph.has_edge(caller, callee):
            graph[caller][callee]["weight"] += 1.0
        else:
            graph.add_edge(caller, callee, weight=1.0, provenance="trace")
    return graph


def infer_graph_from_trace_files(raw_dir: str) -> nx.DiGraph:
    """Full-evidence trace inference: aggregate every caller->callee pair
    across every case's complete traces.csv (no window slicing, no record
    caps). Memory-light: one file is aggregated at a time via pandas.

    This is preferred over infer_graph_from_traces for building the
    production graph because the event stream is deliberately subsampled
    (MAX_RECORDS_PER_CASE_PER_SOURCE) while the topology deserves all
    available evidence.
    """
    import pandas as pd

    from src.data_loader import discover_cases

    edge_counts: dict[tuple[str, str], float] = {}
    for case in discover_cases(raw_dir):
        path = case["case_dir"] / "traces.csv"
        if not path.is_file():
            logger.warning("%s missing traces.csv — skipped for graph inference.", path)
            continue
        df = pd.read_csv(
            path,
            usecols=["spanID", "serviceName", "parentSpanID"],
            dtype=str,
        )
        span_to_service = dict(zip(df["spanID"], df["serviceName"]))
        callers = df["parentSpanID"].map(span_to_service)
        pairs = pd.DataFrame({"caller": callers, "callee": df["serviceName"]}).dropna()
        pairs = pairs[pairs["caller"] != pairs["callee"]]
        for (caller, callee), count in pairs.value_counts().items():
            edge_counts[(caller, callee)] = edge_counts.get((caller, callee), 0.0) + float(count)

    graph = nx.DiGraph()
    for (caller, callee), weight in sorted(edge_counts.items()):
        graph.add_edge(caller, callee, weight=weight, provenance="trace")
    return graph


def augment_with_reference_edges(graph: nx.DiGraph) -> int:
    """Add documented Online Boutique reference edges missing from the
    trace-inferred graph (see config.OB_REFERENCE_EDGES for the source).

    Each added edge gets provenance="reference" and
    weight=REFERENCE_EDGE_WEIGHT (call frequency unmeasured — reference
    edges contribute topology, not traffic volume). Returns the number
    of edges added. Trace-inferred edges are never overwritten.
    """
    added = 0
    for caller, callee in OB_REFERENCE_EDGES:
        if not graph.has_edge(caller, callee):
            graph.add_edge(
                caller, callee, weight=REFERENCE_EDGE_WEIGHT, provenance="reference"
            )
            added += 1
    return added


def generate_synthetic_graph(
    service_names: list[str],
    seed: int = DEFAULT_SEED,
    avg_out_degree: float = SYNTHETIC_AVG_OUT_DEGREE,
) -> nx.DiGraph:
    """Deterministic synthetic service dependency topology.

    Layered DAG-style topology: services are shuffled (seeded), then each
    service gets edges to a seeded random sample of services later in the
    ordering, sized so the mean out-degree approximates avg_out_degree.
    Same seed + same inputs => identical graph, guaranteed by using a
    dedicated random.Random(seed) instance and sorted inputs.
    """
    rng = random.Random(seed)
    ordered = sorted(service_names)  # canonical order first, then seeded shuffle
    rng.shuffle(ordered)

    graph = nx.DiGraph()
    graph.add_nodes_from(ordered)

    for i, svc in enumerate(ordered):
        downstream = ordered[i + 1 :]
        if not downstream:
            continue
        # Draw out-degree around avg_out_degree, clamped to available targets.
        k = min(len(downstream), max(1, round(rng.gauss(avg_out_degree, 1.0))))
        targets = rng.sample(downstream, k)
        for target in targets:
            weight = round(rng.uniform(*SYNTHETIC_WEIGHT_RANGE), 2)
            graph.add_edge(svc, target, weight=weight, provenance="synthetic")

    # Guarantee no orphan nodes: any node with zero degree gets one
    # incoming edge from a seeded-random other node.
    for node in ordered:
        if graph.degree(node) == 0:
            source = rng.choice([s for s in ordered if s != node])
            weight = round(rng.uniform(*SYNTHETIC_WEIGHT_RANGE), 2)
            graph.add_edge(source, node, weight=weight, provenance="synthetic")

    return graph


def build_service_graph(
    events: list[IncidentEvent],
    seed: int = DEFAULT_SEED,
    raw_dir: str | None = None,
) -> tuple[nx.DiGraph, str]:
    """Infer from traces; fall back to synthetic below MIN_REAL_EDGES edges.

    If raw_dir is given, full-evidence file-based inference
    (infer_graph_from_trace_files) is used; otherwise inference runs over
    the provided (possibly subsampled) events. A trusted real graph is
    then augmented with documented reference edges for services the
    traces never cover (edge-level provenance records which is which).

    Returns (graph, provenance) with provenance in {"real", "synthetic"}.
    "real" means every inferred edge is measured from traces; reference
    augmentations are identifiable via edge attribute provenance="reference".
    """
    if raw_dir is not None:
        inferred = infer_graph_from_trace_files(raw_dir)
    else:
        inferred = infer_graph_from_traces(events)
    if inferred.number_of_edges() >= MIN_REAL_EDGES:
        added = augment_with_reference_edges(inferred)
        logger.info(
            "Using real trace-inferred graph: %d nodes, %d edges "
            "(%d reference edges added for untraced services)",
            inferred.number_of_nodes(),
            inferred.number_of_edges(),
            added,
        )
        return inferred, "real"

    logger.warning(
        "Trace-inferred graph has %d edges (< MIN_REAL_EDGES=%d); "
        "falling back to synthetic topology",
        inferred.number_of_edges(),
        MIN_REAL_EDGES,
    )
    # Service inventory = every service seen as an event source, plus any
    # service seen only as a caller inside trace-span messages.
    service_names = {e.service for e in events}
    for e in events:
        if e.signal_type == "trace_span":
            match = _CALLER_PATTERN.search(e.message)
            if match is not None:
                service_names.add(match.group("caller"))
    return generate_synthetic_graph(sorted(service_names), seed=seed), "synthetic"


def validate_graph(graph: nx.DiGraph) -> list[str]:
    """Return list of validation problems (empty list = valid)."""
    problems: list[str] = []

    orphans = [n for n in graph.nodes if graph.in_degree(n) == 0 and graph.out_degree(n) == 0]
    if orphans:
        problems.append(f"orphan nodes (zero in- and out-degree): {sorted(orphans)}")

    if graph.number_of_nodes() > 0 and not nx.is_weakly_connected(graph):
        components = sorted(
            (sorted(c) for c in nx.weakly_connected_components(graph)),
            key=len,
            reverse=True,
        )
        problems.append(
            f"graph is not weakly connected: {len(components)} components, "
            f"sizes {[len(c) for c in components]}"
        )

    for u, v, data in graph.edges(data=True):
        weight = data.get("weight")
        if not isinstance(weight, (int, float)) or isinstance(weight, bool) or weight <= 0:
            problems.append(f"edge ({u} -> {v}) has non-positive or missing weight: {weight!r}")

    return problems


def save_graph(graph: nx.DiGraph, path: str) -> None:
    """Serialize graph to gpickle at the given path."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        pickle.dump(graph, f, protocol=pickle.HIGHEST_PROTOCOL)


def load_graph(path: str) -> nx.DiGraph:
    """Load a graph serialized by save_graph."""
    with open(path, "rb") as f:
        return pickle.load(f)


def _main() -> None:
    """CLI entry: build graph from full trace evidence, validate, save, render."""
    from src.config import GRAPH_PNG, RAW_DIR, SERVICE_GRAPH_GPICKLE

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    graph, provenance = build_service_graph([], seed=DEFAULT_SEED, raw_dir=str(RAW_DIR))
    problems = validate_graph(graph)
    save_graph(graph, str(SERVICE_GRAPH_GPICKLE))
    visualize_graph(graph, str(GRAPH_PNG))
    by_provenance: dict[str, int] = {}
    for _, _, data in graph.edges(data=True):
        by_provenance[data.get("provenance", "unknown")] = (
            by_provenance.get(data.get("provenance", "unknown"), 0) + 1
        )
    print("=" * 70)
    print("build_service_graph summary")
    print("=" * 70)
    print(f"  provenance : {provenance}")
    print(f"  nodes      : {graph.number_of_nodes()} -> {sorted(graph.nodes)}")
    print(f"  edges      : {graph.number_of_edges()} (by provenance: {by_provenance})")
    for u, v, data in sorted(graph.edges(data=True)):
        print(f"    {u:>22} -> {v:<22} weight={data['weight']:<12g} [{data['provenance']}]")
    print(f"  validation : {'OK (no problems)' if not problems else problems}")
    print(f"  gpickle    : {SERVICE_GRAPH_GPICKLE}")
    print(f"  png        : {GRAPH_PNG}")


def visualize_graph(graph: nx.DiGraph, output_path: str) -> None:
    """Diagnostic spring-layout PNG. Node size reflects degree."""
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(12, 9))
    pos = nx.spring_layout(graph, seed=DEFAULT_SEED)
    degrees = dict(graph.degree())
    node_sizes = [300 + 120 * degrees[n] for n in graph.nodes]
    nx.draw_networkx_nodes(graph, pos, node_size=node_sizes, node_color="#4C9BE8", ax=ax)
    trace_edges = [
        (u, v) for u, v, d in graph.edges(data=True) if d.get("provenance") != "reference"
    ]
    ref_edges = [
        (u, v) for u, v, d in graph.edges(data=True) if d.get("provenance") == "reference"
    ]
    nx.draw_networkx_edges(
        graph, pos, edgelist=trace_edges, arrows=True, arrowsize=14, edge_color="#888888", ax=ax
    )
    nx.draw_networkx_edges(
        graph,
        pos,
        edgelist=ref_edges,
        arrows=True,
        arrowsize=14,
        edge_color="#CC7722",
        style="dashed",
        ax=ax,
    )
    nx.draw_networkx_labels(graph, pos, font_size=9, ax=ax)
    ax.set_title(
        f"Service dependency graph — {graph.number_of_nodes()} nodes, "
        f"{graph.number_of_edges()} edges"
    )
    ax.axis("off")
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    _main()
