import * as React from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, Layers, SplitSquareHorizontal, TriangleAlert, Waypoints } from 'lucide-react';
import AnswerCard from '@/components/AnswerCard.jsx';
import VerdictBar from '@/components/VerdictBar.jsx';
import MetricStrip from '@/components/MetricStrip.jsx';
import ScoreComposition from '@/components/ScoreComposition.jsx';
import MarginTrend from '@/components/MarginTrend.jsx';
import RankedCandidates from '@/components/RankedCandidates.jsx';
import AlertFeed from '@/components/AlertFeed.jsx';
import { useIncident } from '@/incident/use-incident';

/**
 * The front door, in the Efferd dense-grid layout.
 *
 * The page is one framed instrument: an outer rounded border, and every panel
 * inside it divided by a single hairline. Reading order is the argument —
 *
 *   1. the framing (this is a worst case, not a typical run)
 *   2. the five numbers that qualify everything below them
 *   3. the verdict line, then the conclusion in full
 *   4. why it concluded that (score composition) and how sure it stayed (margin)
 *   5. the candidates it ranked, and the raw alerts that produced them
 *   6. where to go next
 *
 * The audit that produced this composition — every panel the old single-screen
 * dashboard rendered, classified by whether it answers "what happened and can I
 * trust it" (PRIMARY, stays here) or "why / on what evidence" (SUPPORTING, gets
 * its own page) — still holds. What changed is that PRIMARY no longer means
 * three panels on an empty screen: the two charts and the two lists below the
 * answer are the evidence a reviewer asks for immediately, and the Efferd grid
 * has room for them without any of them competing with the conclusion.
 */

const NEXT_STEPS = [
  {
    to: '/causal',
    icon: Layers,
    title: 'Why it concluded that',
    body: 'Every candidate with its three-signal breakdown, and the margin over time.',
  },
  {
    to: '/graph',
    icon: Waypoints,
    title: 'Where it sits in the topology',
    body: '12 measured services, with injected and ground-truth nodes distinguished.',
  },
  {
    to: '/baselines',
    icon: SplitSquareHorizontal,
    title: 'What a weaker ranker said',
    body: 'The embedding-only baseline, and the three-beat comparison.',
  },
];

export function Dashboard() {
  const { update, escalation, startInfo, trueRootCause, history, streamedAlerts, status } =
    useIncident();

  return (
    <div className="page page--overview p-4">
      <div className="overflow-hidden rounded-lg border border-border">
        {/* 1. The framing. Not conditional on data: a viewer must read this
               before they read a single number. */}
        <div className="flex items-start gap-2.5 border-b border-border bg-injected-bg px-5 py-3.5 text-[11.5px] leading-relaxed text-injected">
          <TriangleAlert className="mt-px h-3.5 w-3.5 shrink-0" />
          <p className="notice notice--injected">
            <strong className="font-semibold">Deliberately-constructed worst case.</strong> This
            incident comes from Phase 5&apos;s spurious-correlation-v2 attack set, where injected
            alerts are timed and worded to maximise their score. Under natural (random) timing the
            same injections fool the ranker just 0.0–0.7% of the time, against 41.3% (CI
            33.8–49.3%) here. This is what an adversary or a flapping service can do on purpose —
            not what background noise does by accident.
          </p>
        </div>

        {/* 2. The numbers. */}
        <div className="border-b border-border">
          <MetricStrip
            update={update}
            escalation={escalation}
            startInfo={startInfo}
            trueRootCause={trueRootCause}
          />
        </div>

        {/* 3. The verdict, then the conclusion. */}
        <div className="border-b border-border">
          <VerdictBar update={update} escalation={escalation} trueRootCause={trueRootCause} />
        </div>

        <div className="border-b border-border">
          <AnswerCard update={update} trueRootCause={trueRootCause} escalation={escalation} />
        </div>

        {/* 4. The two charts — composition on the left, trajectory on the right,
               matching the reference's paired-chart row. */}
        <div className="hair-grid border-b border-border lg:grid-cols-2">
          <ScoreComposition
            ranking={update?.causal_ranking ?? []}
            trueRootCause={trueRootCause}
            limit={7}
          />
          <MarginTrend history={history} />
        </div>

        {/* 5. The ranked list and the raw stream that produced it. */}
        <div className="hair-grid border-b border-border xl:grid-cols-[1.6fr_1fr]">
          <RankedCandidates
            ranking={update?.causal_ranking}
            trueRootCause={trueRootCause}
            title="Ranked candidates"
            limit={5}
          />
          <AlertFeed
            alerts={streamedAlerts}
            total={startInfo?.n_alerts_total}
            streaming={status === 'streaming'}
          />
        </div>

        {/* 6. Where to go next. */}
        <section aria-label="Where to look next">
          <h2 className="section__title eyebrow px-5 pb-2 pt-4">Where to look next</h2>
          <ul className="next__list hair-grid sm:grid-cols-3">
            {NEXT_STEPS.map((step) => {
              const StepIcon = step.icon;
              return (
                <li key={step.to}>
                  <Link
                    to={step.to}
                    className="next__card group flex h-full items-start gap-3 px-5 py-4 transition-colors hover:bg-secondary/40"
                  >
                    <span className="next__icon mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded border border-border bg-muted text-muted-foreground transition-colors group-hover:text-foreground">
                      <StepIcon className="h-3.5 w-3.5" />
                    </span>
                    <span className="next__body min-w-0 flex-1">
                      <span className="next__title block text-[12.5px] font-medium text-foreground">
                        {step.title}
                      </span>
                      <span className="next__text mt-1 block text-[11.5px] leading-relaxed text-muted-foreground">
                        {step.body}
                      </span>
                    </span>
                    <ArrowRight
                      aria-hidden="true"
                      className="next__go mt-1 h-3.5 w-3.5 shrink-0 text-subtle transition-transform group-hover:translate-x-0.5 group-hover:text-foreground"
                    />
                  </Link>
                </li>
              );
            })}
          </ul>
        </section>
      </div>
    </div>
  );
}

export default Dashboard;
