import React from 'react';
import { Badge, Card, CardBody, CardFooter, CardHeader, SkeletonPanel, StatusDot, Tooltip } from './primitives/index.jsx';

/**
 * Persistent, always-visible confidence state.
 *
 * This component carries the full weight of communicating uncertainty, and that
 * is a measured requirement rather than a stylistic choice. Phase 4 found the
 * summarizer hedges only 30% of the time when the ranker flags low confidence,
 * and hedge calibration is currently BLOCKED (adapter weights absent), so there
 * is no prose fallback to catch a confidently-wrong answer. Phase 5 then found
 * the final score cannot carry it either — injection produces a confident,
 * clearly-separated, wrong winner.
 *
 * Three states, never a single "confidence: X%" number:
 *   1. confident, not escalated
 *   2. escalated, analysis in progress   <- the loudest state by design: this is
 *      the moment the system itself does not yet know the answer
 *   3. escalated, result returned
 */
const COPY = {
  confident: {
    title: 'Committed — no escalation triggered',
    body:
      'No live escalation trigger fired. Note what this does and does not mean: ' +
      'the ranker is committing to this answer, not verifying it. Phase 5 measured a ' +
      '30.8% false-confidence rate on clean data, so a committed answer is wrong ' +
      'roughly one time in three even without adversarial pressure.',
    tone: 'alerting',
    dot: 'idle',
  },
  'in-progress': {
    title: 'ESCALATED — the system does not yet know the answer',
    body:
      'A live trigger fired and a larger model is being consulted. Until it returns, ' +
      'treat the ranking below as UNRESOLVED. This is the state where the fast path ' +
      'has already produced an answer that something about its structure says not to ' +
      'trust.',
    tone: 'escalate',
    dot: 'pending',
  },
  resolved: {
    title: 'Escalated — second opinion returned',
    body:
      'The larger model has responded. Its analysis is an unvalidated second opinion: ' +
      'no phase of this project measured whether escalated analysis produces the ' +
      'correct answer, only how often escalation correctly fires. Read it as evidence, ' +
      'not as a verdict.',
    tone: 'escalate',
    dot: 'live',
  },
};

export default function ConfidenceIndicator({ confidence, escalation }) {
  if (!confidence) {
    return (
      <Card className="confidence confidence--idle" data-state="idle">
        <CardHeader title="Confidence" aside={<StatusDot state="idle" />} />
        <CardBody className="flex flex-col gap-3">
          <p className="confidence__headline text-[13px] font-medium text-muted-foreground">
            Waiting for the first alert…
          </p>
          {/* Shaped like the resolved panel so nothing jumps when data lands. */}
          <SkeletonPanel lines={['85%', '60%']} value label="Waiting for the first alert" />
        </CardBody>
      </Card>
    );
  }

  const escalated = Boolean(escalation?.triggered);
  const resolved = escalated && escalation?.escalation_latency_ms != null;
  const state = !escalated ? 'confident' : resolved ? 'resolved' : 'in-progress';
  const copy = COPY[state];
  const low = confidence.low_confidence;

  return (
    <Card className={`confidence confidence--${state}`} data-state={state} tone={copy.tone}>
      <CardHeader
        title="Confidence"
        aside={<StatusDot state={copy.dot} pulse={state === 'in-progress'} label={state} />}
      />
      <CardBody>
        <p
          className={`confidence__headline text-[13px] font-medium leading-snug tracking-tight text-[color:var(--tone,var(--color-foreground))]`}
        >
          {copy.title}
        </p>
        <p className="confidence__body mt-2 text-[12px] leading-relaxed text-muted-foreground">
          {copy.body}
        </p>

        <dl className="confidence__facts mt-4 flex flex-col divide-y divide-border border-y border-border">
          <div className="flex items-center justify-between gap-3 py-2.5">
            <dt className="eyebrow">
              <Tooltip content="Score gap between rank 1 and rank 2. Phase 3's gate abstains below 0.05.">
                Rank-1 / rank-2 margin
              </Tooltip>
            </dt>
            <dd className="num text-[13px] text-foreground">{confidence.confidence?.toFixed(4)}</dd>
          </div>
          <div className="flex items-center justify-between gap-3 py-2.5">
            <dt className="eyebrow">Abstention gate</dt>
            <dd>
              <Badge tone={low ? 'warn' : 'neutral'}>
                {low ? 'LOW CONFIDENCE' : 'committed'}
              </Badge>
            </dd>
          </div>
        </dl>

        <p className="confidence__reason mt-3 text-[11.5px] leading-relaxed text-subtle">
          {confidence.reason}
        </p>
      </CardBody>
      <CardFooter>
        Hedge calibration is <strong>BLOCKED</strong> (Phase 4 adapter weights absent), so
        this indicator is the only channel communicating uncertainty — there is no
        summarizer hedging behind it.
      </CardFooter>
    </Card>
  );
}
