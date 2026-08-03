import React, { useEffect, useState } from 'react';
import { Badge, Callout, Card, CardBody, CardFooter, CardHeader, StatusDot } from './primitives/index.jsx';

/** Only these three triggers are load-bearing; the backend cannot emit others. */
const TRIGGER_COPY = {
  embedding_signal_absent: {
    label: 'embedding_signal_absent',
    detail:
      'The top candidate won on timestamp and graph alone, with the embedding term — the ' +
      'only signal that reads the alert TEXT — contributing under 5% of its score. ' +
      'Measured: catches 8/8 flapping-fooled and 10/11 spurious-fooled incidents while ' +
      'firing on 0/30 clean ones.',
  },
  low_confidence: {
    label: 'low_confidence',
    detail:
      "Phase 3's abstention gate: the rank-1/rank-2 margin is below threshold, so the " +
      'ranking is ambiguous.',
  },
  unreliable_embedding_dominant: {
    label: 'unreliable_embedding_dominant',
    detail:
      "Phase 1's override: the top candidate rests on an embedding match to an " +
      'overlap-prone category, which cannot clear the gate on its own.',
  },
};

/**
 * Live escalation state with a REAL, ticking latency counter.
 *
 * A spinner would be wrong here. Phase 6 measured escalation at a 6.6-7.9 s p50
 * on llama3.2:3b — long enough that a user needs to see time passing, not a
 * frozen indicator. The counter below ticks from the server's
 * `escalation_started_at` and is replaced by the server's MEASURED
 * `escalation_latency_ms` when the call returns. Neither number is invented,
 * and playback speed never scales them.
 */

/**
 * Did the larger model actually say anything?
 *
 * Kept as a guard even though the prompt-contract defect that used to make this
 * fire on EVERY escalation was fixed (generate_via_ollama now sends the JSON
 * contract explicitly for models with no Modelfile). A genuine parse failure is
 * still possible, and rendering one as a normal result would show a tidy empty
 * box reading as "the model reviewed this and had no concerns" — the exact
 * misreading the summary panel's unavailable state exists to prevent.
 */
function unparseable(analysis) {
  if (!analysis) return false;
  if (analysis._parse_error) return true;
  const values = Object.entries(analysis)
    .filter(([key]) => !key.startsWith('_'))
    .map(([, value]) => String(value ?? '').trim());
  return values.length > 0 && values.every((value) => value === '');
}

export default function EscalationPanel({ escalation, speed = 1 }) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  const startedAt = escalation?.escalation_started_at ?? null;
  const measuredMs = escalation?.escalation_latency_ms ?? null;
  const running = Boolean(startedAt) && measuredMs == null;

  useEffect(() => {
    if (!running) return undefined;
    const id = setInterval(() => setNow(Date.now() / 1000), 100);
    return () => clearInterval(id);
  }, [running]);

  if (!escalation?.triggered) {
    return (
      <Card className="escalation escalation--idle" data-state="idle">
        <CardHeader title="Escalation" aside={<StatusDot state="idle" />} />
        <CardBody>
          <p className="escalation__none text-[12.5px] leading-relaxed text-muted-foreground">
            No live trigger fired. The fast path is handling this incident alone.
          </p>
        </CardBody>
      </Card>
    );
  }

  const trigger = TRIGGER_COPY[escalation.trigger_reason] ?? {
    label: escalation.trigger_reason,
    detail: escalation.trigger_explanation,
  };
  const elapsedSeconds = running ? Math.max(0, now - startedAt) : (measuredMs ?? 0) / 1000;
  const snapshot = escalation.fast_path_snapshot;
  const analysis = escalation.escalation_result?.analysis;

  return (
    <Card
      className={`escalation escalation--${running ? 'running' : 'resolved'}`}
      data-state={running ? 'running' : 'resolved'}
      tone="escalate"
    >
      <CardHeader
        title="Escalation"
        aside={
          <>
            <StatusDot state={running ? 'pending' : 'live'} pulse={running} />
            <Badge tone="escalate">{running ? 'CONSULTING' : 'RETURNED'}</Badge>
          </>
        }
      />
      <CardBody>
        <p className="escalation__trigger text-[12.5px] text-muted-foreground">
          Trigger:{' '}
          <code className="rounded border border-escalate-line bg-escalate-bg px-1.5 py-0.5 text-[11.5px] text-escalate">
            {trigger.label}
          </code>
        </p>
        <p className="escalation__detail mt-2 text-[12px] leading-relaxed text-muted-foreground">
          {trigger.detail}
        </p>

        <div
          className="escalation__timer mt-4 flex items-baseline gap-3 border-y border-border py-3"
          data-testid="escalation-timer"
        >
          <span className="escalation__timer-value num text-[30px] font-semibold leading-none tracking-tight text-escalate">
            {elapsedSeconds.toFixed(1)}s
          </span>
          <span className="escalation__timer-label text-[11.5px] text-muted-foreground">
            {running
              ? `consulting ${escalation.large_model ?? 'the larger model'}…`
              : `measured latency (${Math.round(measuredMs)} ms)`}
          </span>
        </div>
        <p className="escalation__latency-note mt-2 text-[11px] leading-relaxed text-subtle">
          Real elapsed time, never scaled by playback speed
          {speed !== 1 ? ` (alert playback is at ${speed}x, this counter is not)` : ''}. Phase 6
          measured a 6.6–7.9 s p50 for this call.
        </p>

        {snapshot && (
          <div className="escalation__snapshot mt-4 rounded-md border border-border bg-muted/50 p-3">
            <h3 className="eyebrow">Fast path said, before escalation</h3>
            <div className="escalation__snapshot-head mt-2 flex flex-wrap items-center gap-2">
              <span
                className={`escalation__snapshot-service text-[15px] font-medium tracking-tight ${
                  snapshot.top1_is_injected ? 'text-injected' : 'text-foreground'
                }`}
              >
                {snapshot.top1_service}
              </span>
              {snapshot.top1_is_injected && <Badge tone="injected">INJECTED ALERT</Badge>}
            </div>
            <p className="escalation__snapshot-meta mt-2 text-[11.5px] leading-relaxed text-muted-foreground">
              score {snapshot.final_score?.toFixed(4)} · margin{' '}
              {snapshot.confidence?.confidence?.toFixed(4)} ·{' '}
              {snapshot.confidence?.low_confidence ? 'low confidence' : 'committed'}
              {snapshot.confidence && !snapshot.confidence.low_confidence && (
                <>
                  {' '}
                  — a margin this wide is exactly what Phase 3&apos;s gate would have waved
                  through.
                </>
              )}
            </p>
          </div>
        )}

        {!running && analysis && (
          <div className="escalation__result mt-4">
            <h3 className="eyebrow">Second opinion from {escalation.large_model}</h3>
            {unparseable(analysis) ? (
              <Callout tone="warn" dashed data-testid="escalation-unparseable" className="mt-2 space-y-2">
                <p>
                  <Badge tone="warn">Escalation output unusable</Badge>
                </p>
                <p>
                  {escalation.large_model} responded, but its output could not be parsed into the
                  expected fields
                  {analysis._parse_error ? ` (${analysis._parse_error})` : ''}. The empty fields
                  below are the model&apos;s actual response, not a rendering failure — they are
                  shown rather than hidden so the escalation path is not credited with an answer
                  it did not produce.
                </p>
                <pre className="mt-2 overflow-x-auto rounded border border-border bg-background p-2.5 text-[11px] leading-relaxed text-muted-foreground">
                  {JSON.stringify(analysis, null, 2)}
                </pre>
              </Callout>
            ) : (
              <pre className="mt-2 overflow-x-auto rounded-md border border-border bg-background p-3 text-[11px] leading-relaxed text-muted-foreground">
                {JSON.stringify(analysis, null, 2)}
              </pre>
            )}
          </div>
        )}
      </CardBody>

      {!running && analysis && (
        <CardFooter>
          <span className="escalation__unvalidated">
            <strong>Unvalidated.</strong> Phase 6 measured how often escalation correctly
            <em> fires</em> (10/11 on this set), not whether the larger model then produces
            the right answer. No phase evaluated escalated-analysis accuracy, so this is
            evidence to weigh, not a corrected verdict.
          </span>
        </CardFooter>
      )}
    </Card>
  );
}
