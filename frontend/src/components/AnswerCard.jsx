import React from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, TriangleAlert } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Badge, Skeleton } from './primitives/index.jsx';
import {
  OUTCOME,
  OUTCOME_LABEL,
  OUTCOME_TONE,
  carryingSignals,
  contributionShare,
  deriveOutcome,
  isEmbeddingStarved,
  rankOfService,
} from '../incident/outcome.js';

/**
 * The Overview's single PRIMARY card: what the system concluded, and its verdict.
 *
 * Everything here answers one of three questions a first-time viewer asks, in
 * this order: what does it think broke, was that right, and how sure was it.
 * Anything answering a FOURTH question belongs on another page — that rule is
 * what stopped this card re-accreting the old dashboard.
 *
 * The conclusion block is a link into that candidate's context on Causal
 * Analysis, so the obvious follow-up ("why did it think that?") is one click
 * from the answer rather than a hunt through the nav.
 */
const VERDICT_COPY = {
  [OUTCOME.CONFIRMED]: {
    headline: 'The system got this right.',
    detail:
      'Its top candidate is the ground-truth root cause, and it committed rather than abstaining.',
  },
  [OUTCOME.REJECTED]: {
    headline: 'The system got this wrong — and was confident.',
    detail:
      'It committed to a candidate that is not the root cause. Phase 3’s abstention gate did not object, because injection widens the winning margin rather than narrowing it.',
  },
  [OUTCOME.ABSTAINED]: {
    headline: 'The system declined to answer.',
    detail:
      'The rank-1/rank-2 margin fell below the abstention gate, so this is an explicit "not sure" rather than a wrong answer.',
  },
  [OUTCOME.PENDING]: {
    headline: 'Waiting for the first alert.',
    detail: 'Nothing has been ranked yet.',
  },
};

const VERDICT_STYLE = {
  [OUTCOME.CONFIRMED]: 'border-truth-line bg-truth-bg text-truth',
  [OUTCOME.REJECTED]: 'border-injected-line bg-injected-bg text-injected',
  [OUTCOME.ABSTAINED]: 'border-warn-line bg-warn-bg text-warn',
  [OUTCOME.PENDING]: 'border-border-strong bg-muted text-muted-foreground',
};

const SIGNAL_CHIP = {
  embedding: 'border-embedding/30 bg-embedding/10 text-embedding',
  timestamp: 'border-timestamp/30 bg-timestamp/10 text-timestamp',
  graph: 'border-graph/30 bg-graph/10 text-graph',
};

export default function AnswerCard({ update, trueRootCause, escalation }) {
  const ranking = update?.causal_ranking ?? [];
  const top = ranking[0];
  const outcome = deriveOutcome(update, trueRootCause);
  const copy = VERDICT_COPY[outcome];

  if (!top) {
    return (
      <section
        className="answer answer--pending flex flex-col gap-3 bg-card px-5 py-5"
        data-outcome={OUTCOME.PENDING}
      >
        <div className="answer__main">
          <p className="answer__eyebrow eyebrow">Concluded root cause</p>
          <Skeleton variant="line" width="45%" style={{ height: 30, marginBottom: 12, marginTop: 12 }} />
          <Skeleton variant="text" width="70%" />
        </div>
      </section>
    );
  }

  const truthRank = rankOfService(ranking, trueRootCause);
  const injected = Boolean(update?.truth?.causal_top1_is_injected);
  const embeddingShare = contributionShare(top.component_contributions, 'embedding');
  const starved = isEmbeddingStarved(top.component_contributions);
  const carried = carryingSignals(top.component_contributions);
  const margin = update?.confidence?.confidence;

  return (
    <section
      className={cn(
        'answer flex flex-col bg-card',
        `answer--${outcome}`,
        `tone-${OUTCOME_TONE[outcome] ?? 'neutral'}`,
        'tone-edge'
      )}
      data-outcome={outcome}
    >
      <div className="grid gap-px bg-border lg:grid-cols-[1.35fr_1fr]">
        <div className="answer__main bg-card px-5 py-5">
          <p className="answer__eyebrow eyebrow">Concluded root cause</p>

          <Link
            to={`/causal?service=${encodeURIComponent(top.service)}`}
            className="answer__conclusion group mt-3 flex flex-wrap items-center gap-x-3 gap-y-2"
            aria-label={`${top.service} — open its full signal breakdown on Causal Analysis`}
          >
            <span
              className={cn(
                'answer__service text-[28px] font-semibold leading-none tracking-tight',
                injected ? 'text-injected' : outcome === OUTCOME.CONFIRMED ? 'text-truth' : 'text-foreground'
              )}
            >
              {top.service}
            </span>
            {injected && <Badge tone="injected">INJECTED ALERT</Badge>}
            <span className="answer__go flex items-center gap-1 text-[11.5px] text-subtle transition-colors group-hover:text-foreground">
              why this?
              <ArrowRight className="h-3 w-3 transition-transform group-hover:translate-x-0.5" />
            </span>
          </Link>

          <p className="answer__headline mt-4 text-[14px] font-medium tracking-tight text-foreground">
            {copy.headline}
          </p>
          <p className="answer__detail mt-1.5 max-w-[60ch] text-[12.5px] leading-relaxed text-muted-foreground">
            {copy.detail}
          </p>
        </div>

        <div className="answer__side flex flex-col gap-4 bg-card px-5 py-5">
          <div
            className={cn(
              'answer__verdict flex items-center justify-between rounded-md border px-3 py-2.5',
              `answer__verdict--${outcome}`,
              VERDICT_STYLE[outcome]
            )}
          >
            <span className="answer__verdict-label eyebrow text-current opacity-70">Verdict</span>
            <span className="answer__verdict-value text-[13px] font-semibold tracking-[0.08em]">
              {OUTCOME_LABEL[outcome]}
            </span>
          </div>

          <dl className="answer__facts flex flex-col gap-3">
            <div className="flex items-baseline justify-between gap-3">
              <dt className="eyebrow">Ground truth</dt>
              <dd>
                <Link
                  to={`/graph?service=${encodeURIComponent(trueRootCause ?? '')}`}
                  className="answer__truth-link flex items-center gap-2 hover:underline"
                >
                  <span className="num text-[12.5px] text-foreground">
                    {trueRootCause ?? 'unknown'}
                  </span>
                  {truthRank ? (
                    <Badge tone={truthRank === 1 ? 'truth' : 'warn'}>rank #{truthRank}</Badge>
                  ) : (
                    <Badge tone="warn">not ranked</Badge>
                  )}
                </Link>
              </dd>
            </div>

            <div className="flex items-baseline justify-between gap-3 border-t border-border pt-3">
              <dt className="eyebrow">Rank-1 / rank-2 margin</dt>
              <dd className="num flex items-center gap-2 text-[12.5px] text-foreground">
                {typeof margin === 'number' ? margin.toFixed(4) : '—'}
                <Badge tone={update?.confidence?.low_confidence ? 'warn' : 'neutral'}>
                  {update?.confidence?.low_confidence ? 'gate objected' : 'gate silent'}
                </Badge>
              </dd>
            </div>

            <div className="flex items-baseline justify-between gap-3 border-t border-border pt-3">
              <dt className="eyebrow">Won on</dt>
              <dd>
                <span className="answer__signals flex flex-wrap items-center justify-end gap-1">
                  {carried.length ? (
                    carried.map((s) => (
                      <span
                        key={s}
                        className={cn(
                          `chip chip--${s}`,
                          'rounded border px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-[0.08em]',
                          SIGNAL_CHIP[s]
                        )}
                      >
                        {s}
                      </span>
                    ))
                  ) : (
                    <span className="answer__muted text-[12px] text-subtle">no dominant signal</span>
                  )}
                </span>
              </dd>
            </div>
          </dl>
        </div>
      </div>

      {starved && (
        <Link
          to="/escalation"
          className="answer__flag group flex flex-wrap items-center gap-x-2.5 gap-y-1.5 border-t border-injected-line bg-injected-bg px-5 py-3 text-[11.5px] leading-relaxed text-injected"
          data-testid="answer-starved"
        >
          <TriangleAlert className="h-3.5 w-3.5 shrink-0" />
          <span className="min-w-0 flex-1">
            Embedding contributed just{' '}
            <strong className="num font-semibold">{(embeddingShare * 100).toFixed(1)}%</strong> of the
            winning score — it won on timestamp and graph alone. Phase 6 measured that pattern on{' '}
            <strong className="font-semibold">0 of 30</strong> clean incidents and{' '}
            <strong className="font-semibold">8 of 8</strong> flapping-fooled ones.
          </span>
          <span className="answer__flag-go flex shrink-0 items-center gap-1 opacity-80 transition-opacity group-hover:opacity-100">
            {escalation?.triggered ? 'see what escalation did' : 'about this trigger'}
            <ArrowRight className="h-3 w-3 transition-transform group-hover:translate-x-0.5" />
          </span>
        </Link>
      )}
    </section>
  );
}
