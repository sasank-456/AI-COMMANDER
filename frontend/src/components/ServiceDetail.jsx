import React from 'react';
import { Link } from 'react-router-dom';
import Icon from './shell/Icon.jsx';
import { Badge, Button, Card, CardBody, CardFooter, CardHeader } from './primitives/index.jsx';
import { contributionShare, rankOfService } from '../incident/outcome.js';

/**
 * Detail for one node of the dependency graph.
 *
 * This is the payoff for making graph nodes clickable: a node is otherwise a
 * labelled dot, and the interesting question about any service in this incident
 * is what the ranker thought of it and why. So the panel joins the topology
 * (edges in and out, measured vs reference provenance) to the ranking (its rank,
 * its score, its three contributions) for whichever node is selected.
 *
 * Edge provenance is surfaced rather than smoothed over: 7 of the 16 edges are
 * documented reference edges with unmeasured call frequency, and a viewer
 * reading a node's dependencies deserves to know which of them were actually
 * observed in traces.
 */
const SIGNAL_CHIP = {
  embedding: 'border-embedding/30 bg-embedding/10 text-embedding',
  timestamp: 'border-timestamp/30 bg-timestamp/10 text-timestamp',
  graph: 'border-graph/30 bg-graph/10 text-graph',
};

const SIGNAL_FILL = {
  embedding: 'bg-embedding',
  timestamp: 'bg-timestamp',
  graph: 'bg-graph',
};

function edgesFor(graph, service) {
  const edges = graph?.edges ?? [];
  return {
    outgoing: edges.filter((e) => e.source === service),
    incoming: edges.filter((e) => e.target === service),
  };
}

export default function ServiceDetail({
  service,
  graph,
  update,
  trueRootCause,
  injectedServices = [],
  onClear,
}) {
  if (!service) {
    return (
      <Card className="detail detail--empty" data-state="empty">
        <CardHeader title="Service detail" />
        <CardBody>
          <p className="detail__empty-text text-[12.5px] leading-relaxed text-muted-foreground">
            Select any node in the graph to see how the ranker scored it and which
            services depend on it.
          </p>
          <p className="detail__empty-hint mt-3 flex items-start gap-2 rounded-md border border-dashed border-border-strong bg-muted/40 px-3 py-2.5 text-[11.5px] leading-relaxed text-subtle">
            <Icon name="graph" size={14} /> Nodes are clickable — the ground-truth root
            cause and the injected services are colour-coded in the legend.
          </p>
        </CardBody>
      </Card>
    );
  }

  const ranking = update?.causal_ranking ?? [];
  const row = ranking.find((r) => r.service === service);
  const rank = rankOfService(ranking, service);
  const { outgoing, incoming } = edgesFor(graph, service);
  const isTruth = service === trueRootCause;
  const isInjected = injectedServices.includes(service);
  const inGraph = (graph?.nodes ?? []).includes(service);

  return (
    <Card
      className="detail"
      data-state="ready"
      tone={isInjected ? 'injected' : isTruth ? 'truth' : undefined}
    >
      <CardHeader
        title="Service detail"
        aside={
          <Button size="sm" onClick={onClear} aria-label="Clear selection">
            clear
          </Button>
        }
      />
      <CardBody>
        <div className="detail__head flex flex-wrap items-center gap-2">
          <h3
            className={`detail__service text-[18px] font-semibold tracking-tight ${
              isInjected ? 'text-injected' : isTruth ? 'text-truth' : 'text-foreground'
            }`}
          >
            {service}
          </h3>
          {isTruth && <Badge tone="truth">GROUND TRUTH</Badge>}
          {isInjected && <Badge tone="injected">INJECTED</Badge>}
          {!inGraph && <Badge tone="warn">not in graph</Badge>}
        </div>

        {row ? (
          <>
            <dl className="detail__facts mt-4 grid grid-cols-2 gap-px overflow-hidden rounded-md border border-border bg-border">
              <div className="bg-card px-3 py-2.5">
                <dt className="eyebrow">Rank</dt>
                <dd className="num mt-1 text-[18px] font-semibold leading-none">#{rank}</dd>
              </div>
              <div className="bg-card px-3 py-2.5">
                <dt className="eyebrow">Final score</dt>
                <dd className="num mt-1 text-[18px] font-semibold leading-none">
                  {row.final_score.toFixed(4)}
                </dd>
              </div>
            </dl>

            <h4 className="detail__subhead eyebrow mt-4">Signal contributions</h4>
            <ul className="detail__signals mt-2 flex flex-col gap-2">
              {['embedding', 'timestamp', 'graph'].map((signal) => {
                const raw = row[`${signal}_score`];
                const contribution = row.component_contributions?.[signal];
                const share = contributionShare(row.component_contributions, signal);
                return (
                  <li key={signal} className="detail__signal flex items-center gap-2.5 text-[11.5px]">
                    <span
                      className={`chip chip--${signal} w-[74px] shrink-0 rounded border px-1.5 py-0.5 text-center text-[10px] font-medium uppercase tracking-[0.08em] ${SIGNAL_CHIP[signal]}`}
                    >
                      {signal}
                    </span>
                    {raw === null || raw === undefined ? (
                      <span className="detail__not-consulted text-subtle">not consulted</span>
                    ) : (
                      <>
                        <span className="num detail__signal-raw w-[44px] shrink-0 text-muted-foreground">
                          {raw.toFixed(3)}
                        </span>
                        <span
                          className="detail__signal-bar h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-secondary"
                          aria-hidden="true"
                        >
                          <span
                            className={`detail__signal-fill detail__signal-fill--${signal} block h-full ${SIGNAL_FILL[signal]}`}
                            style={{ width: `${Math.max(0, (share ?? 0) * 100)}%` }}
                          />
                        </span>
                        <span className="num detail__signal-share w-[34px] shrink-0 text-right text-foreground">
                          {share === null ? '—' : `${(share * 100).toFixed(0)}%`}
                        </span>
                      </>
                    )}
                  </li>
                );
              })}
            </ul>

            <Link
              to={`/causal?service=${encodeURIComponent(service)}`}
              className="detail__link mt-3 inline-flex items-center gap-1.5 text-[11.5px] text-muted-foreground transition-colors hover:text-foreground"
            >
              View in the full candidate list <Icon name="arrow" size={13} />
            </Link>
          </>
        ) : (
          <p className="detail__not-alerting mt-3 text-[12px] leading-relaxed text-subtle">
            This service is not among the ranked candidates for this incident — it is
            in the topology but never emitted a selected alert.
          </p>
        )}

        <h4 className="detail__subhead eyebrow mt-5">Dependencies</h4>
        <div className="detail__edges mt-2 grid grid-cols-2 gap-px overflow-hidden rounded-md border border-border bg-border">
          <div className="bg-card px-3 py-2.5">
            <p className="detail__edge-label text-[11px] text-subtle">Calls ({outgoing.length})</p>
            <ul className="detail__edge-list mt-1.5 flex flex-col gap-1 text-[11.5px] [&_a]:text-muted-foreground [&_a]:transition-colors hover:[&_a]:text-foreground">
              {outgoing.length ? (
                outgoing.map((e) => (
                  <li key={`out-${e.target}`}>
                    <Link to={`/graph?service=${encodeURIComponent(e.target)}`}>{e.target}</Link>
                    {e.provenance === 'reference' && (
                      <span className="detail__prov ml-1 rounded border border-border-strong bg-muted px-1 text-[9.5px] uppercase tracking-wider text-subtle" title="Documented reference edge — call frequency unmeasured">
                        ref
                      </span>
                    )}
                  </li>
                ))
              ) : (
                <li className="detail__none text-subtle">none</li>
              )}
            </ul>
          </div>
          <div className="bg-card px-3 py-2.5">
            <p className="detail__edge-label text-[11px] text-subtle">Called by ({incoming.length})</p>
            <ul className="detail__edge-list mt-1.5 flex flex-col gap-1 text-[11.5px] [&_a]:text-muted-foreground [&_a]:transition-colors hover:[&_a]:text-foreground">
              {incoming.length ? (
                incoming.map((e) => (
                  <li key={`in-${e.source}`}>
                    <Link to={`/graph?service=${encodeURIComponent(e.source)}`}>{e.source}</Link>
                    {e.provenance === 'reference' && (
                      <span className="detail__prov ml-1 rounded border border-border-strong bg-muted px-1 text-[9.5px] uppercase tracking-wider text-subtle" title="Documented reference edge — call frequency unmeasured">
                        ref
                      </span>
                    )}
                  </li>
                ))
              ) : (
                <li className="detail__none text-subtle">none</li>
              )}
            </ul>
          </div>
        </div>
      </CardBody>
      <CardFooter>
        Edges marked{' '}
        <span className="detail__prov rounded border border-border-strong bg-muted px-1 text-[9.5px] uppercase tracking-wider text-subtle">
          ref
        </span>{' '}
        are documented reference
        edges with unmeasured call frequency; the rest were measured from 5.3M trace spans.
      </CardFooter>
    </Card>
  );
}
