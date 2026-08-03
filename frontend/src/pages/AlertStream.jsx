import React from 'react';
import AlertFeed from '../components/AlertFeed.jsx';
import { useIncident } from '../incident/IncidentContext.jsx';

/**
 * The raw input, at full height.
 *
 * On the old single screen this panel was a short scroller wedged under the
 * graph, which made the one thing it is for — reading the actual alert text and
 * spotting the injected ones — the hardest thing to do. Given its own page it
 * gets the vertical space to be read rather than glanced at.
 */
export default function AlertStream() {
  const { streamedAlerts, startInfo, status } = useIncident();

  return (
    <div className="page page--alerts p-4">
      <div className="overflow-hidden rounded-lg border border-border">
        <AlertFeed
          alerts={streamedAlerts}
          total={startInfo?.n_alerts_total}
          streaming={status === 'streaming'}
          tall
        />
      </div>
    </div>
  );
}
