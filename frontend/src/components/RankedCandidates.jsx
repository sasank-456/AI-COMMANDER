import React from 'react';
import { Link } from 'react-router-dom';
import { Waypoints } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Badge, Card, CardBody, CardFooter, CardHeader, Skeleton } from './primitives/index.jsx';

/**
 * The ranked candidates, each with its full component breakdown.
 *
 * Never a bare score. Phase 5 established that the final score alone cannot
 * convey trustworthiness — injection produces a high, clearly-separated,
 * wrong winner — so the three weighted contributions are always visible, and
 * the embedding share is called out because a near-zero one is the measured
 * signature of a fooled ranking.
 */

/**
 * Raw signal scores are `null` for signals the ranker never consulted — the
 * naive baseline sets timestamp_score and graph_score to None precisely because
 * it does not look at them (src/naive_baseline.py). Rendering those as "0.000"
 * would claim a measured zero where no measurement was taken, so they are shown
 * as "not consulted" instead.
 */
const SIGNAL_DOT = {
  embedding: 'bg-embedding',
  timestamp: 'bg-timestamp',
  graph: 'bg-graph',
};

const SIGNAL_BAR = {
  embedding: 'bg-embedding',
  timestamp: 'bg-timestamp',
  graph: 'bg-graph',
};

/*
 * The score text is deliberately left as ONE run of adjacent text nodes rather
 * than split into styled spans per number. Splitting it reads the same on
 * screen but makes `embedding 0.476 → 0.0238` unfindable as a single string —
 * both to the test suite and to anyone using find-in-page on a live incident.
 */
function signalCell(label, rawScore, contribution) {
  if (rawScore === null || rawScore === undefined) {
    return (
      <span className="num flex items-center gap-1.5 text-[11px] text-subtle">
        <span
          aria-hidden="true"
          className={cn('h-1.5 w-1.5 shrink-0 rounded-full opacity-40', SIGNAL_DOT[label])}
        />
        {label} <em className="not-italic">not consulted</em>
      </span>
    );
  }
  return (
    <span className="num flex items-center gap-1.5 text-[11px] text-muted-foreground">
      <span
        aria-hidden="true"
        className={cn('h-1.5 w-1.5 shrink-0 rounded-full', SIGNAL_DOT[label])}
      />
      {label} {rawScore.toFixed(3)} → {contribution.toFixed(4)}
    </span>
  );
}

function weightsLabel(weights) {
  if (!weights) return null;
  return `${weights.embedding} / ${weights.timestamp} / ${weights.graph}`;
}

function contributionBar(contributions, finalScore) {
  const total = Math.abs(contributions.embedding) + Math.abs(contributions.timestamp) +
    Math.abs(contributions.graph);
  const pct = (value) => (total > 0 ? (Math.abs(value) / total) * 100 : 0);
  return (
    <div
      className="bar mt-2.5 flex h-1.5 w-full overflow-hidden rounded-full bg-secondary"
      title={`final score ${finalScore.toFixed(4)}`}
      role="img"
      aria-label={
        `Signal contributions: embedding ${pct(contributions.embedding).toFixed(0)}%, ` +
        `timestamp ${pct(contributions.timestamp).toFixed(0)}%, ` +
        `graph ${pct(contributions.graph).toFixed(0)}%`
      }
    >
      {['embedding', 'timestamp', 'graph'].map((signal) => (
        <span
          key={signal}
          className={cn(`bar__seg bar__seg--${signal}`, 'h-full', SIGNAL_BAR[signal])}
          style={{ width: `${pct(contributions[signal])}%` }}
        />
      ))}
    </div>
  );
}

/** Placeholder rows shaped like real ones, so nothing shifts when data lands. */
function RankedSkeleton() {
  return (
    <ul className="ranked__list mt-3 flex flex-col" aria-hidden="true">
      {[0, 1, 2].map((i) => (
        <li key={i} className="ranked__row border-t border-border py-3 first:border-t-0">
          <div className="ranked__head flex items-center gap-2.5">
            <Skeleton variant="text" width="18px" />
            <Skeleton variant="line" width={`${38 - i * 6}%`} />
            <span className="ranked__score ml-auto">
              <Skeleton variant="text" width="46px" />
            </span>
          </div>
          <Skeleton variant="text" width="100%" style={{ height: 6, marginTop: 10 }} />
        </li>
      ))}
    </ul>
  );
}

/**
 * @param {{
 *   ranking?: import('../incident/types').RankedCandidate[],
 *   trueRootCause?: string | null,
 *   title?: string,
 *   focusedService?: string | null,
 *   onFocusService?: ((service: string) => void) | null,
 *   limit?: number,
 * }} props
 */
export default function RankedCandidates({
  ranking = [],
  trueRootCause,
  title = 'Causal ranker',
  focusedService = null,
  onFocusService = null,
  limit = 6,
}) {
  if (!ranking.length) {
    return (
      <Card className="ranked ranked--idle" data-state="idle">
        <CardHeader title={title} />
        <CardBody>
          <p className="text-[12px] text-subtle">No candidates yet.</p>
          <RankedSkeleton />
        </CardBody>
      </Card>
    );
  }

  return (
    <Card className="ranked" data-state="ready">
      <CardHeader
        title={title}
        aside={<Badge tone="neutral">{ranking.length} candidates</Badge>}
      />
      <CardBody className="pb-2">
        <ol className="ranked__list flex flex-col">
          {ranking.slice(0, limit).map((row) => {
            const total =
              Math.abs(row.component_contributions.embedding) +
              Math.abs(row.component_contributions.timestamp) +
              Math.abs(row.component_contributions.graph);
            const embeddingShare = total > 0 ? row.component_contributions.embedding / total : 0;
            const starved = embeddingShare < 0.05;
            const focused = focusedService && row.service === focusedService;
            return (
              <li
                key={row.alert_id}
                id={`candidate-${row.service}`}
                className={cn(
                  'ranked__row relative border-t border-border py-3 pl-3 pr-1 transition-colors first:border-t-0',
                  row.is_injected && 'ranked__row--injected tone-injected tone-edge',
                  row.service === trueRootCause && 'ranked__row--truth tone-truth tone-edge',
                  focused && 'ranked__row--focused bg-secondary/70',
                  onFocusService && 'ranked__row--interactive cursor-pointer hover:bg-secondary/40'
                )}
                /* Selecting a row is a real affordance when the parent page
                   supports focus; on read-only pages the row stays inert rather
                   than pretending to be clickable. */
                onClick={onFocusService ? () => onFocusService(row.service) : undefined}
                onKeyDown={
                  onFocusService
                    ? (event) => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault();
                          onFocusService(row.service);
                        }
                      }
                    : undefined
                }
                role={onFocusService ? 'button' : undefined}
                tabIndex={onFocusService ? 0 : undefined}
                aria-pressed={onFocusService ? Boolean(focused) : undefined}
              >
                <div className="ranked__head flex flex-wrap items-center gap-x-2 gap-y-1.5">
                  <span className="ranked__rank num w-6 shrink-0 text-[11px] text-subtle">
                    #{row.rank}
                  </span>
                  <span
                    className={cn(
                      'ranked__service truncate text-[13px] font-medium tracking-tight',
                      row.is_injected
                        ? 'text-injected'
                        : row.service === trueRootCause
                          ? 'text-truth'
                          : 'text-foreground'
                    )}
                  >
                    {row.service}
                  </span>
                  {row.is_injected && <Badge tone="injected">INJECTED</Badge>}
                  {row.service === trueRootCause && <Badge tone="truth">TRUE ROOT CAUSE</Badge>}
                  <span className="ranked__score num ml-auto text-[12.5px] text-foreground">
                    {row.final_score.toFixed(4)}
                  </span>
                  <Link
                    to={`/graph?service=${encodeURIComponent(row.service)}`}
                    className="ranked__jump flex h-6 w-6 shrink-0 items-center justify-center rounded text-subtle transition-colors hover:bg-secondary hover:text-foreground"
                    onClick={(event) => event.stopPropagation()}
                    aria-label={`Show ${row.service} in the service graph`}
                    title="Show in service graph"
                  >
                    <Waypoints className="h-3 w-3" />
                  </Link>
                </div>
                {contributionBar(row.component_contributions, row.final_score)}
                <div className="ranked__components mt-2 flex flex-wrap gap-x-4 gap-y-1">
                  {signalCell('embedding', row.embedding_score, row.component_contributions.embedding)}
                  {signalCell('timestamp', row.timestamp_score, row.component_contributions.timestamp)}
                  {signalCell('graph', row.graph_score, row.component_contributions.graph)}
                </div>
                {row.rank === 1 && starved && (
                  <p className="ranked__flag mt-2.5 rounded border border-injected-line bg-injected-bg px-2.5 py-1.5 text-[11px] leading-relaxed text-injected">
                    Embedding contributed {(embeddingShare * 100).toFixed(1)}% of this score — it won
                    on timestamp and graph alone. That is the measured signature of a fooled ranking.
                  </p>
                )}
              </li>
            );
          })}
        </ol>
      </CardBody>
      <CardFooter>
        <span className="ranked__legend flex flex-wrap items-center gap-x-2 gap-y-1">
          Bar segments:
          <span className="key key--embedding flex items-center gap-1 text-embedding">
            <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-embedding" />
            embedding
          </span>
          <span className="key key--timestamp flex items-center gap-1 text-timestamp">
            <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-timestamp" />
            timestamp
          </span>
          <span className="key key--graph flex items-center gap-1 text-graph">
            <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-graph" />
            graph
          </span>
          <span>
            — weighted contributions
            {/* Read from the data, never hardcoded: this component renders both the
                causal ranker (0.05/0.30/0.65) and the naive baseline (1/0/0), and a
                fixed legend would misstate the weights on one of them. */}
            {weightsLabel(ranking[0]?.component_weights_used)
              ? ` at ${weightsLabel(ranking[0].component_weights_used)}.`
              : '.'}
          </span>
        </span>
      </CardFooter>
    </Card>
  );
}
