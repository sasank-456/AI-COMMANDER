import React, { useMemo } from 'react';
import { Badge, Card, CardBody, CardFooter, CardHeader, Skeleton } from './primitives/index.jsx';

/**
 * The dependency graph, at its real size.
 *
 * Phase 0 measured 12 nodes and 16 edges from 5.3M trace spans. No cosmetic
 * nodes are added: a busier picture would misrepresent the topology every graph
 * score in this project is computed over, and the 12-node size is itself
 * load-bearing evidence — it is why the graph-position-contradiction escalation
 * indicator never fires (nothing is ever more than a few hops from anything).
 *
 * Three node states are distinguished, because conflating them is exactly how a
 * demo would mislead: genuinely alerting, INJECTED (synthetic, added by Phase
 * 5's attack), and the ground-truth root cause.
 */
const WIDTH = 520;
const HEIGHT = 360;

export default function ServiceGraph({
  graph,
  alertingServices = [],
  injectedServices = [],
  trueRootCause = null,
  topCandidate = null,
  selectedService = null,
  onSelectService = null,
}) {
  const positions = useMemo(() => {
    const nodes = graph?.nodes ?? [];
    const radius = Math.min(WIDTH, HEIGHT) / 2 - 60;
    const cx = WIDTH / 2;
    const cy = HEIGHT / 2;
    return Object.fromEntries(
      nodes.map((name, index) => {
        const angle = (2 * Math.PI * index) / Math.max(1, nodes.length) - Math.PI / 2;
        return [name, { x: cx + radius * Math.cos(angle), y: cy + radius * Math.sin(angle) }];
      })
    );
  }, [graph]);

  if (!graph) {
    return (
      <Card className="graph graph--idle" data-state="idle">
        <CardHeader title="Service dependency graph" />
        <CardBody>
          <p className="graph__meta text-[12px] text-muted-foreground">Loading topology…</p>
          <Skeleton
            variant="line"
            width="100%"
            style={{ height: HEIGHT * 0.62, borderRadius: 'var(--r-md)', marginTop: 'var(--sp-3)' }}
          />
        </CardBody>
      </Card>
    );
  }

  const alerting = new Set(alertingServices);
  const injected = new Set(injectedServices);

  /* Node fill is the legend, so it is derived once here and used for both the
     dot and its label. Priority matters: an injected node that is also alerting
     must read as injected, because that is the fact the demo turns on. */
  const nodeClass = (name) => {
    if (injected.has(name)) {
      return 'node node--injected [&>circle]:fill-injected [&>text]:fill-injected';
    }
    if (name === trueRootCause) {
      return 'node node--truth [&>circle]:fill-truth [&>text]:fill-truth';
    }
    if (alerting.has(name)) {
      return 'node node--alerting [&>circle]:fill-alerting [&>text]:fill-[color:var(--color-muted-foreground)]';
    }
    return 'node node--quiet [&>circle]:fill-[color:var(--color-border-strong)] [&>text]:fill-[color:var(--color-subtle)]';
  };

  return (
    <Card className="graph" data-state="ready">
      <CardHeader
        title="Service dependency graph"
        aside={<Badge tone="neutral">{graph.n_nodes} nodes · {graph.n_edges} edges</Badge>}
      />
      <CardBody>
        <p className="graph__meta text-[12px] leading-relaxed text-muted-foreground">
          {graph.n_nodes} services, {graph.n_edges} edges — the real measured topology from
          Phase 0 (5.3M trace spans). Nothing here is added for visual effect.
        </p>
        <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
             className="graph__svg mt-3 w-full [&_text]:font-mono [&_text]:text-[9px]"
             role="img"
             aria-label={`Service dependency graph: ${graph.n_nodes} services, ${graph.n_edges} edges`}>
          <defs>
            <marker id="arrow" viewBox="0 0 10 10" refX="22" refY="5" markerWidth="6"
                    markerHeight="6" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" className="graph__arrowhead fill-[color:var(--color-border-strong)]" />
            </marker>
          </defs>
          {graph.edges.map((edge, index) => {
            const from = positions[edge.source];
            const to = positions[edge.target];
            if (!from || !to) return null;
            return (
              <line
                key={`${edge.source}-${edge.target}-${index}`}
                x1={from.x}
                y1={from.y}
                x2={to.x}
                y2={to.y}
                className={`graph__edge graph__edge--${edge.provenance} stroke-[color:var(--color-border-strong)]`}
                strokeWidth="1"
                strokeDasharray={edge.provenance === 'reference' ? '3 3' : undefined}
                markerEnd="url(#arrow)"
              />
            );
          })}
          {graph.nodes.map((name) => {
            const point = positions[name];
            const isSelected = name === selectedService;
            /* Nodes are real controls, not decorated dots: keyboard-reachable,
               with an accessible name and a pressed state. A node that opens a
               detail panel on click but cannot be tabbed to is exactly the
               "dead-looking clickable element" this redesign set out to remove. */
            return (
              <g
                key={name}
                className={[
                  nodeClass(name),
                  isSelected ? 'node--selected' : '',
                  onSelectService ? 'node--interactive cursor-pointer' : '',
                  'transition-opacity hover:opacity-80 focus-visible:outline-none',
                ].filter(Boolean).join(' ')}
                transform={`translate(${point.x},${point.y})`}
                onClick={onSelectService ? () => onSelectService(name) : undefined}
                onKeyDown={
                  onSelectService
                    ? (event) => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault();
                          onSelectService(name);
                        }
                      }
                    : undefined
                }
                role={onSelectService ? 'button' : undefined}
                tabIndex={onSelectService ? 0 : undefined}
                aria-pressed={onSelectService ? isSelected : undefined}
                aria-label={onSelectService ? `${name} — open service detail` : undefined}
              >
                {isSelected && (
                  <circle
                    r={22}
                    className="node__selected-ring fill-none stroke-foreground"
                    strokeWidth="1"
                    strokeDasharray="2 3"
                  />
                )}
                {/* Invisible, generous hit target: an 11px dot is a hard click. */}
                {onSelectService && <circle r={20} className="node__hit fill-transparent" />}
                <circle r={name === topCandidate ? 15 : 11} />
                {injected.has(name) && (
                  <circle
                    r={20}
                    className="node__injected-ring fill-none stroke-injected"
                    strokeWidth="1"
                    opacity="0.5"
                  />
                )}
                <text y={-22} textAnchor="middle">{name}</text>
              </g>
            );
          })}
        </svg>
        <ul className="graph__legend mt-3 flex flex-wrap gap-x-4 gap-y-1.5 border-t border-border pt-3 text-[11px] text-muted-foreground">
          {[
            ['injected', 'bg-injected', 'Injected (synthetic — Phase 5 attack)'],
            ['truth', 'bg-truth', 'Ground-truth root cause'],
            ['alerting', 'bg-alerting', 'Genuinely alerting'],
            ['quiet', 'bg-[color:var(--color-border-strong)]', 'Not alerting'],
          ].map(([key, dot, label]) => (
            <li key={key} className="flex items-center gap-1.5">
              <span aria-hidden="true" className={`swatch swatch--${key} h-1.5 w-1.5 rounded-full ${dot}`} />
              {label}
            </li>
          ))}
        </ul>
      </CardBody>
      <CardFooter>
        Solid edges are trace-measured; dashed edges are documented reference edges with
        unmeasured call frequency (Phase 0 kept that distinction rather than smoothing it over).
      </CardFooter>
    </Card>
  );
}
