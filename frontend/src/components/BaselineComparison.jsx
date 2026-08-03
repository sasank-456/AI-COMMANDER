import React from 'react';
import { Badge, Card, CardBody, CardHeader, SkeletonPanel } from './primitives/index.jsx';

/**
 * The three-beat story of the selected demo incident, side by side.
 *
 * Beat 1: the naive embedding-only baseline fails.
 * Beat 2: the causal fast path is fooled anyway — and here, confidently.
 * Beat 3: escalation fires on a measured trigger.
 *
 * The naive column is deliberately NOT described as "fooled by the injection".
 * Phase 5 measured its fooled rate at 0.0% (CI 0.0-2.5%) over 150 incident-runs:
 * it ranks on embedding similarity alone and never consults the timestamp or
 * graph signals the injection moves, so it is structurally immune. It fails for
 * a plainer reason — it is not a usable root-cause ranker (13.3% top-3 vs the
 * causal ranker's 56.7%). Saying otherwise would invent a failure mode.
 */
const BEAT_STATE = {
  ok: 'border-truth-line bg-truth-bg text-truth',
  fail: 'border-injected-line bg-injected-bg text-injected',
  running: 'border-escalate-line bg-escalate-bg text-escalate',
  idle: 'border-border-strong bg-muted text-subtle',
};

function Beat({ index, title, state, children }) {
  return (
    <li
      className={`beat beat--${state} relative flex gap-3.5 border-t border-border py-3.5 first:border-t-0 first:pt-0`}
      data-beat={index}
    >
      <div
        className={`beat__index num flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-[11px] font-semibold ${
          BEAT_STATE[state] ?? BEAT_STATE.idle
        }`}
      >
        {index}
      </div>
      <div className="beat__body min-w-0 flex-1">
        <h3 className="text-[13px] font-medium tracking-tight text-foreground">{title}</h3>
        {children}
      </div>
    </li>
  );
}

export default function BaselineComparison({ update, escalation, trueRootCause }) {
  if (!update) {
    return (
      <Card className="baseline baseline--idle" data-state="idle">
        <CardHeader title="Naive baseline vs. the full pipeline" />
        <CardBody className="flex flex-col gap-3">
          <p className="text-[12.5px] text-muted-foreground">Waiting for the first alert…</p>
          <SkeletonPanel lines={['90%', '70%', '80%']} label="Waiting for the first alert" />
        </CardBody>
      </Card>
    );
  }

  const naiveTop = update.naive_ranking?.[0];
  const causalTop = update.causal_ranking?.[0];
  const truth = update.truth ?? {};
  const escalated = Boolean(escalation?.triggered);
  const resolved = escalated && escalation?.escalation_latency_ms != null;

  return (
    <Card className="baseline" data-state="ready">
      <CardHeader title="Naive baseline vs. the full pipeline" />
      <CardBody>
        <ol className="baseline__beats flex flex-col [&_p:not(.beat__note)]:mt-1.5 [&_p:not(.beat__note)]:flex [&_p:not(.beat__note)]:flex-wrap [&_p:not(.beat__note)]:items-center [&_p:not(.beat__note)]:gap-x-1.5 [&_p:not(.beat__note)]:text-[12.5px] [&_p:not(.beat__note)]:text-muted-foreground [&_strong]:font-medium [&_strong]:text-foreground [&_code]:rounded [&_code]:border [&_code]:border-escalate-line [&_code]:bg-escalate-bg [&_code]:px-1.5 [&_code]:py-0.5 [&_code]:text-[11px] [&_code]:text-escalate">
          <Beat index={1} title="Naive baseline (embedding only)" state={truth.naive_top3_hit ? 'ok' : 'fail'}>
            <p>
              Ranks <strong>{naiveTop?.service}</strong> first.{' '}
              {truth.naive_top3_hit
                ? `The true root cause ${trueRootCause} is in its top-3.`
                : `The true root cause ${trueRootCause} is NOT in its top-3.`}
            </p>
            <p className="beat__note mt-1.5 text-[11.5px] leading-relaxed text-muted-foreground">
              Not fooled by the injection — it never reads timestamps or topology, so it is
              structurally immune (measured 0.0%, CI 0.0–2.5%). It fails on the simpler ground
              that embedding similarity alone is not a usable signal: 13.3% top-3 hit rate
              against the causal ranker&apos;s 56.7%.
            </p>
          </Beat>

          <Beat
            index={2}
            title="Causal fast path"
            state={truth.causal_top1_is_injected ? 'fail' : 'ok'}
          >
            <p>
              Ranks <strong>{causalTop?.service}</strong> first{' '}
              {truth.causal_top1_is_injected && <Badge tone="injected">INJECTED ALERT</Badge>}
            </p>
            <p className="beat__note mt-1.5 text-[11.5px] leading-relaxed text-muted-foreground">
              {update.confidence?.low_confidence
                ? 'The abstention gate flags low confidence.'
                : `The ranker COMMITS — margin ${update.confidence?.confidence?.toFixed(4)}, well ` +
                  "above threshold. This is the failure Phase 3's margin gate cannot see: " +
                  'injection widens the winning margin rather than narrowing it.'}
            </p>
          </Beat>

          <Beat
            index={3}
            title="Escalation"
            state={escalated ? (resolved ? 'ok' : 'running') : 'idle'}
          >
            {escalated ? (
              <>
                <p>
                  Fired on <code>{escalation.trigger_reason}</code>
                  {resolved
                    ? ` — returned in ${(escalation.escalation_latency_ms / 1000).toFixed(1)}s.`
                    : ' — larger model consulting now.'}
                </p>
                <p className="beat__note mt-1.5 text-[11.5px] leading-relaxed text-muted-foreground">
                  Escalation <strong>flags</strong> this incident (measured 10/11 capture on this
                  set). Whether the larger model then <strong>corrects</strong> it is unmeasured —
                  no phase evaluated escalated-analysis accuracy.
                </p>
              </>
            ) : (
              <p>No live trigger has fired yet.</p>
            )}
          </Beat>
        </ol>
      </CardBody>
    </Card>
  );
}
