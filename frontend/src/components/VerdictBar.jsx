import React from 'react';
import { cn } from '@/lib/utils';
import { SrOnly } from './primitives/index.jsx';

/**
 * The whole incident, in one line, above everything else.
 *
 * The panels below this bar are complete but not fast: a reviewer landing on the
 * dashboard has to read a metric strip, two ranked lists and a score breakdown
 * before the story assembles. This bar states the story directly — who won, who
 * actually broke, which signals carried the winner, and whether anything
 * objected — so the central finding is legible before any scrolling or
 * interaction. It is also the frame a screenshot captures.
 *
 * Every value is a projection of the CURRENT frame. Nothing is accumulated
 * across frames and nothing is recomputed from raw scores, so this bar can never
 * disagree with the panels underneath it — it reads the same
 * `component_contributions` the ranked list renders.
 *
 * The embedding-share fragment is not decoration. Phase 6 measured that a top-1
 * candidate owing almost nothing to the embedding term is the signature of a
 * fooled ranking (0/30 clean, 8/8 flapping-fooled), so it is the single most
 * diagnostic number on the page and it belongs in the first line a viewer reads.
 */

/** Weighted share of the winner's score contributed by one signal. */
export function contributionShare(contributions, signal) {
  if (!contributions) return null;
  const total =
    Math.abs(contributions.embedding ?? 0) +
    Math.abs(contributions.timestamp ?? 0) +
    Math.abs(contributions.graph ?? 0);
  if (!(total > 0)) return null;
  return (contributions[signal] ?? 0) / total;
}

/** 1-based rank of a service in the ranked list, or null when it never appears. */
export function rankOfService(ranking, service) {
  if (!ranking || !service) return null;
  const row = ranking.find((r) => r.service === service);
  return row ? row.rank : null;
}

const FRAG_TONE = {
  injected: 'text-injected',
  truth: 'text-truth',
  escalate: 'text-escalate',
  warn: 'text-warn',
};

function Fragment({ tone, label, children }) {
  return (
    <span
      className={cn(
        'verdict__frag flex min-w-0 flex-col gap-1',
        tone && `verdict__frag--${tone}`
      )}
    >
      <span className="verdict__frag-label eyebrow">{label}</span>
      <span
        className={cn(
          'verdict__frag-value flex items-center gap-1.5 truncate text-[14px] font-medium tracking-tight',
          tone ? FRAG_TONE[tone] : 'text-foreground'
        )}
      >
        {children}
      </span>
    </span>
  );
}

/** The small qualifier that trails a fragment value (`rank #3`, `4.3%`, `7.1s`). */
function Tag({ children }) {
  return (
    <em className="verdict__tag num rounded border border-border-strong bg-muted px-1.5 py-0.5 text-[10px] not-italic text-muted-foreground">
      {children}
    </em>
  );
}

export default function VerdictBar({ update, escalation, trueRootCause }) {
  const ranking = update?.causal_ranking ?? [];
  const top = ranking[0];

  if (!top) {
    return (
      <div
        className="verdict verdict--idle flex items-center gap-3 bg-card px-5 py-4"
        role="status"
        aria-live="polite"
      >
        <span className="verdict__frag-label eyebrow">Verdict</span>
        <span className="verdict__idle-text text-[12.5px] text-muted-foreground">
          waiting for the first alert — nothing has been ranked yet
        </span>
      </div>
    );
  }

  const truth = update?.truth ?? {};
  const injected = Boolean(truth.causal_top1_is_injected);
  const truthService = trueRootCause ?? truth.true_root_cause ?? null;
  const truthRank = rankOfService(ranking, truthService);
  const topIsTruth = Boolean(truthService) && top.service === truthService;

  const embeddingShare = contributionShare(top.component_contributions, 'embedding');
  /* Matches EMBEDDING_CONTRIBUTION_FLOOR in src/config.py — the measured
     threshold, not a display choice. */
  const starved = embeddingShare !== null && embeddingShare < 0.05;

  const escalated = Boolean(escalation?.triggered);
  const latencyMs = escalation?.escalation_latency_ms;

  /* The winner's two strongest signals, named from the data rather than assumed:
     this bar renders the naive baseline's shape too, where only embedding is
     consulted. */
  const carried = ['embedding', 'timestamp', 'graph']
    .map((signal) => ({ signal, share: contributionShare(top.component_contributions, signal) }))
    .filter((s) => s.share !== null && s.share >= 0.15)
    .sort((a, b) => b.share - a.share)
    .map((s) => s.signal);

  const outcomeTone = injected ? 'injected' : topIsTruth ? 'truth' : 'warn';

  return (
    <div
      className={cn(
        'verdict bg-card px-5 py-4',
        `verdict--${outcomeTone}`,
        `tone-${outcomeTone}`,
        'tone-edge'
      )}
      role="status"
      aria-live="polite"
      data-outcome={outcomeTone}
    >
      <SrOnly>
        Verdict: {top.service} ranked first
        {injected ? ', an injected synthetic alert' : ''}. True root cause {truthService ?? 'unknown'}
        {truthRank ? ` is at rank ${truthRank}` : ' is not in the ranking'}.
        {embeddingShare !== null
          ? ` Embedding contributed ${(embeddingShare * 100).toFixed(1)} percent of the winning score.`
          : ''}
        {escalated ? ' Escalated.' : ' Not escalated.'}
      </SrOnly>

      <span
        className="verdict__row grid grid-cols-2 gap-x-6 gap-y-4 lg:flex lg:items-center lg:gap-0"
        aria-hidden="true"
      >
        <Fragment tone={injected ? 'injected' : topIsTruth ? 'truth' : null} label="#1">
          {top.service}
          {injected && <Tag>injected</Tag>}
        </Fragment>

        <span className="verdict__sep hidden px-6 text-border-strong lg:inline">/</span>

        <Fragment tone="truth" label="true cause">
          {truthService ?? 'unknown'}
          {truthService && (
            <Tag>{topIsTruth ? 'ranked #1' : truthRank ? `#${truthRank}` : 'not ranked'}</Tag>
          )}
        </Fragment>

        <span className="verdict__sep hidden px-6 text-border-strong lg:inline">/</span>

        <Fragment tone={starved ? 'injected' : null} label="won on">
          {carried.length ? carried.join(' + ') : 'no dominant signal'}
          {embeddingShare !== null && <Tag>embedding {(embeddingShare * 100).toFixed(1)}%</Tag>}
        </Fragment>

        <span className="verdict__sep hidden px-6 text-border-strong lg:inline">/</span>

        <Fragment tone={escalated ? 'escalate' : null} label="routing">
          {escalated ? 'ESCALATED' : 'no trigger'}
          {escalated && latencyMs != null && <Tag>{(latencyMs / 1000).toFixed(1)}s</Tag>}
        </Fragment>
      </span>

      {starved && (
        <p className="verdict__note mt-3.5 border-t border-border pt-3 text-[11.5px] leading-relaxed text-muted-foreground">
          The winning candidate owes{' '}
          <strong className="num font-medium text-injected">
            {(embeddingShare * 100).toFixed(1)}%
          </strong>{' '}
          of its score to the embedding term — it won on timestamp and graph alone. Phase 6
          measured that pattern on 0 of 30 clean incidents and on 8 of 8 flapping-fooled ones.
        </p>
      )}
    </div>
  );
}
