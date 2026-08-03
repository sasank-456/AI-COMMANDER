import React from 'react';
import { useSearchParams } from 'react-router-dom';
import RankedCandidates from '../components/RankedCandidates.jsx';
import ScoreComposition from '../components/ScoreComposition.jsx';
import MarginTrend from '../components/MarginTrend.jsx';
import ConfidenceIndicator from '../components/ConfidenceIndicator.jsx';
import { useIncident } from '../incident/IncidentContext.jsx';

/**
 * Why the system concluded what it concluded.
 *
 * Accepts `?service=` and passes it down as the focused row — this is the
 * destination of the Overview conclusion link, so arriving here from the answer
 * lands on that candidate rather than on a generic list the viewer then has to
 * search.
 *
 * The full candidate list gets the wide column; confidence, the score
 * composition and the margin trajectory stack beside it. All four read the same
 * frame, so nothing on this page can disagree with anything else on it.
 */
export default function CausalAnalysis() {
  const { update, escalation, trueRootCause, history } = useIncident();
  const [params, setParams] = useSearchParams();
  const focused = params.get('service');

  const setFocused = (service) => {
    const next = new URLSearchParams(params);
    if (service) next.set('service', service);
    else next.delete('service');
    setParams(next, { replace: true });
  };

  return (
    <div className="page page--causal p-4">
      <div className="grid overflow-hidden rounded-lg border border-border">
        <div className="hair-grid xl:grid-cols-[1.35fr_1fr]">
          <div className="grid__main">
            <RankedCandidates
              ranking={update?.causal_ranking}
              trueRootCause={trueRootCause}
              title="Causal ranker — full candidate list"
              focusedService={focused}
              onFocusService={setFocused}
              limit={12}
            />
          </div>
          <div className="grid__side hair-grid">
            <ConfidenceIndicator confidence={update?.confidence} escalation={escalation} />
            <ScoreComposition
              ranking={update?.causal_ranking ?? []}
              trueRootCause={trueRootCause}
              limit={6}
              height={200}
              caption="What the winning score is actually made of."
            />
            <MarginTrend history={history} />
          </div>
        </div>
      </div>
    </div>
  );
}
