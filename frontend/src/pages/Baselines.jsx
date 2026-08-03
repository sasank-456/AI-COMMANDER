import React from 'react';
import BaselineComparison from '../components/BaselineComparison.jsx';
import RankedCandidates from '../components/RankedCandidates.jsx';
import { useIncident } from '../incident/IncidentContext.jsx';

/**
 * What a weaker ranker would have said.
 *
 * The two ranked lists sit side by side here rather than stacked in one column
 * of the old dashboard, which is the only arrangement where the comparison is
 * actually readable — the point is that the two disagree, and that is a
 * left-right observation, not a scroll-down one.
 */
export default function Baselines() {
  const { update, escalation, trueRootCause } = useIncident();

  return (
    <div className="page page--baselines p-4">
      <div className="overflow-hidden rounded-lg border border-border">
        <div className="border-b border-border">
          <BaselineComparison
            update={update}
            escalation={escalation}
            trueRootCause={trueRootCause}
          />
        </div>

        <div className="hair-grid lg:grid-cols-2">
          <RankedCandidates
            ranking={update?.causal_ranking}
            trueRootCause={trueRootCause}
            title="Causal ranker (0.05 / 0.30 / 0.65)"
          />
          <RankedCandidates
            ranking={update?.naive_ranking}
            trueRootCause={trueRootCause}
            title="Naive baseline (embedding only)"
          />
        </div>
      </div>
    </div>
  );
}
