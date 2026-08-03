import React from 'react';
import { ChevronDown, ChevronUp } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Stat } from './primitives/index.jsx';

/**
 * The at-a-glance status row.
 *
 * Answers, in reading order, the four questions an on-call engineer asks first:
 * how far in are we, what does the system think broke, how sure is it, and is
 * anything objecting. Everything here is a projection of the current frame —
 * no aggregate is computed in the browser, so nothing can drift from the
 * panels below.
 *
 * The tone of each cell is derived from the data, not fixed: the top-candidate
 * cell turns red exactly when that candidate is an injected alert, which is the
 * fastest possible read on the demo's central failure.
 *
 * The delta line under each value follows the Efferd KPI pattern, with one
 * change that matters: a KPI dashboard compares against last week, and there is
 * no "last week" here. Each delta is measured against the thing that actually
 * decides the outcome — the abstention gate, the ground truth, the alert budget
 * — so an arrow on this row always points at a real threshold.
 */
const TONE_TEXT = {
  injected: 'text-injected',
  truth: 'text-truth',
  warn: 'text-warn',
  escalate: 'text-escalate',
};

/** Efferd's delta line: a direction arrow, the measured gap, then the caption. */
function Delta({ direction, tone, extra, hint }) {
  const Arrow = direction === 'down' ? ChevronDown : ChevronUp;
  const toneClass = tone ? TONE_TEXT[tone] : 'text-brand';
  return (
    <div className="mt-2.5 flex items-center gap-1.5 text-[11.5px] leading-snug">
      {direction && <Arrow className={cn('h-3 w-3 shrink-0', toneClass)} />}
      {extra && <span className={cn('num shrink-0', toneClass)}>{extra}</span>}
      <span className={cn('truncate', !extra && direction ? toneClass : 'text-muted-foreground')}>
        {hint}
      </span>
    </div>
  );
}

export default function MetricStrip({ update, escalation, startInfo, trueRootCause }) {
  const top = update?.causal_ranking?.[0];
  const conf = update?.confidence;
  const truth = update?.truth ?? {};
  const injected = Boolean(truth.causal_top1_is_injected);
  const isTruth = top?.service && top.service === trueRootCause;

  const escalated = Boolean(escalation?.triggered);
  const resolvedMs = escalation?.escalation_latency_ms;

  /* The abstention gate, matching CONFIDENCE_THRESHOLD in src/config.py. Shown
     as a distance rather than a bare number because "0.3199" means nothing on
     its own — "0.2699 above the gate" is the fact that decides the outcome. */
  const GATE = 0.05;
  const marginDelta = conf ? conf.confidence - GATE : null;

  const cells = [
    {
      label: 'Alerts seen',
      value: update ? `${update.n_alerts} / ${startInfo?.n_alerts_total ?? '?'}` : '—',
      hint: update
        ? `incident clock ${Number(update.elapsed_seconds ?? 0).toFixed(0)}s`
        : 'awaiting stream',
      tone: null,
    },
    {
      label: 'Top candidate',
      value: top?.service ?? '—',
      hint: injected
        ? 'INJECTED — synthetic Phase 5 alert'
        : isTruth
          ? 'matches ground truth'
          : top
            ? 'not the ground-truth root cause'
            : 'no candidates yet',
      tone: injected ? 'injected' : isTruth ? 'truth' : null,
      direction: top ? (injected ? 'down' : isTruth ? 'up' : undefined) : undefined,
    },
    {
      label: 'Rank-1/2 margin',
      value: conf ? conf.confidence.toFixed(4) : '—',
      hint: conf
        ? conf.low_confidence
          ? 'below 0.05 gate'
          : 'above 0.05 gate'
        : 'awaiting stream',
      tone: conf?.low_confidence ? 'warn' : null,
      direction: conf ? (conf.low_confidence ? 'down' : 'up') : undefined,
      extra:
        marginDelta !== null
          ? `${marginDelta >= 0 ? '+' : ''}${marginDelta.toFixed(4)} vs gate`
          : null,
    },
    {
      label: 'Abstention gate',
      value: conf ? (conf.low_confidence ? 'ABSTAIN' : 'COMMIT') : '—',
      hint:
        conf && !conf.low_confidence && injected
          ? 'committed to an injected alert'
          : 'Phase 3 margin gate',
      tone: conf && !conf.low_confidence && injected ? 'injected' : null,
      direction: conf && !conf.low_confidence && injected ? 'down' : undefined,
    },
    {
      label: 'Escalation',
      value: !escalated ? 'NONE' : resolvedMs != null ? `${(resolvedMs / 1000).toFixed(1)}s` : 'RUNNING',
      hint: escalated ? escalation.trigger_reason : 'no live trigger fired',
      tone: escalated ? 'escalate' : null,
    },
  ];

  return (
    <div
      className="metrics hair-grid grid-cols-2 md:grid-cols-3 xl:grid-cols-5"
      role="group"
      aria-label="Incident status summary"
    >
      {cells.map((c) => (
        <div
          key={c.label}
          className={cn(
            'metrics__cell relative px-5 py-4',
            c.tone && `metrics__cell--${c.tone} tone-${c.tone} tone-edge`
          )}
        >
          <Stat label={c.label} value={c.value} hint={undefined} large />
          <Delta direction={c.direction} tone={c.tone} extra={c.extra} hint={c.hint} />
        </div>
      ))}
    </div>
  );
}
