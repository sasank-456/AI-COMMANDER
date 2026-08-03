import React from 'react';
import { Badge, Card, CardBody, CardFooter, CardHeader, SkeletonPanel, StatusDot } from './primitives/index.jsx';

const SUMMARY_FIELDS = [
  ['what_happened', 'What happened'],
  ['likely_root_cause', 'Likely root cause'],
  ['evidence', 'Evidence'],
  ['suggested_next_action', 'Suggested next action'],
  ['confidence_framing', 'Confidence framing'],
];

/**
 * The incident summary, or an explicit account of why there isn't one.
 *
 * Phase 4's LoRA adapter weights are absent, so on this machine there is
 * currently nothing to generate a summary with. The unavailable state below is
 * deliberately loud and specific: no empty box, no spinner that never resolves,
 * no placeholder prose that could be mistaken for model output, and no silent
 * substitution of a different model whose hedging behaviour was never measured.
 *
 * Note the asymmetry with every other panel: this one gets NO skeleton in its
 * unavailable state. A skeleton implies content is coming. Here it never is.
 */
export default function SummaryPanel({ summary }) {
  if (!summary) {
    return (
      <Card className="summary summary--idle" data-state="idle">
        <CardHeader title="Incident summary" aside={<StatusDot state="idle" />} />
        <CardBody className="flex flex-col gap-3">
          <p className="text-[12.5px] text-muted-foreground">Waiting for the first alert…</p>
          <SkeletonPanel lines={['100%', '80%']} label="Waiting for the first alert" />
        </CardBody>
      </Card>
    );
  }

  if (!summary.available) {
    return (
      <Card
        className="summary summary--unavailable"
        data-state="unavailable"
        data-testid="summary-unavailable"
        tone="warn"
      >
        <CardHeader
          title="Incident summary"
          aside={<Badge tone="warn">Summarization unavailable</Badge>}
        />
        <CardBody>
          <p className="summary__unavailable-reason rounded-md border border-warn-line bg-warn-bg px-3 py-2.5 text-[12.5px] leading-relaxed text-warn">
            {summary.unavailable_reason}
          </p>
          <p className="summary__unavailable-note mt-3 text-[11.5px] leading-relaxed text-muted-foreground">
            This panel is intentionally empty of generated text. Rendering placeholder prose
            here would be indistinguishable from a real summary to anyone watching, and the
            one thing this project has consistently refused to do is present an unmeasured
            component as a working one.
          </p>
        </CardBody>
      </Card>
    );
  }

  const content = summary.content ?? {};
  return (
    <Card className="summary summary--available" data-state="available" tone="truth">
      <CardHeader title="Incident summary" aside={<StatusDot state="live" />} />
      <CardBody>
        <dl className="summary__fields flex flex-col divide-y divide-border border-y border-border">
          {SUMMARY_FIELDS.filter(([key]) => content[key]).map(([key, label]) => (
            <div key={key} className="py-2.5">
              <dt className="eyebrow">{label}</dt>
              <dd className="mt-1 text-[12.5px] leading-relaxed text-foreground">
                {String(content[key])}
              </dd>
            </div>
          ))}
        </dl>
      </CardBody>
      <CardFooter>
        Hedge calibration for this summarizer is unmeasured under adversarial pressure —
        Phase 4 measured it hedging only 30% of the time when the ranker flags low
        confidence. Read the confidence indicator, not the prose, for uncertainty.
      </CardFooter>
    </Card>
  );
}
