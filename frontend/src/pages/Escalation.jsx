import React from 'react';
import EscalationPanel from '../components/EscalationPanel.jsx';
import SummaryPanel from '../components/SummaryPanel.jsx';
import { useIncident } from '../incident/IncidentContext.jsx';

/**
 * What happened when the system distrusted itself.
 *
 * Escalation and the summary share a page because they share a caveat: neither
 * is validated. Escalation is measured to FIRE correctly and never measured to
 * CORRECT anything, and the summarizer is absent entirely. Putting them together
 * means the unvalidated half of the pipeline is in one place rather than
 * scattered between two columns of otherwise-measured panels.
 */
export default function Escalation() {
  const { escalation, speed, update, liveTriggers } = useIncident();

  return (
    <div className="page page--escalation p-4">
      <div className="overflow-hidden rounded-lg border border-border">
        <div className="hair-grid border-b border-border lg:grid-cols-2">
          <EscalationPanel escalation={escalation} speed={speed} />
          <SummaryPanel summary={update?.summary} />
        </div>

        <section className="triggers px-5 py-4" aria-label="Live escalation triggers">
          <h2 className="section__title eyebrow">Triggers this build can fire</h2>
          <ul className="triggers__list mt-2.5 flex flex-wrap gap-2">
            {(liveTriggers ?? []).map((trigger) => (
              <li key={trigger} className="triggers__item">
                <code className="rounded border border-escalate-line bg-escalate-bg px-2 py-1 text-[11.5px] text-escalate">
                  {trigger}
                </code>
              </li>
            ))}
          </ul>
          <p className="triggers__note mt-3 max-w-[80ch] text-[11.5px] leading-relaxed text-muted-foreground">
            Two further indicators proposed in Phase 5 were measured as
            non-discriminating and cannot appear here at all — the backend asserts that
            only these three can reach a client, because a discredited indicator rendered
            on a dashboard reads as working machinery.
          </p>
        </section>
      </div>
    </div>
  );
}
