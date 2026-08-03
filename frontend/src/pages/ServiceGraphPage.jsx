import React from 'react';
import { useSearchParams } from 'react-router-dom';
import ServiceGraph from '../components/ServiceGraph.jsx';
import ServiceDetail from '../components/ServiceDetail.jsx';
import { useIncident } from '../incident/IncidentContext.jsx';

/**
 * The topology, with a node detail panel.
 *
 * `?service=` selects a node. Selecting is a URL change rather than local state
 * for two reasons: arriving from another page's link lands on the right node,
 * and the browser back button then walks the investigation backwards the way a
 * viewer expects.
 */
export default function ServiceGraphPage() {
  const { graph, alertingServices, injectedServices, trueRootCause, update } = useIncident();
  const [params, setParams] = useSearchParams();
  const selected = params.get('service');

  const select = (service) => {
    const next = new URLSearchParams(params);
    if (service && service !== selected) next.set('service', service);
    else next.delete('service');
    setParams(next, { replace: true });
  };

  return (
    <div className="page page--graph p-4">
      <div className="overflow-hidden rounded-lg border border-border">
        <div className="hair-grid xl:grid-cols-[1.3fr_1fr]">
          <div className="grid__main">
            <ServiceGraph
              graph={graph}
              alertingServices={alertingServices}
              injectedServices={injectedServices}
              trueRootCause={trueRootCause}
              topCandidate={update?.causal_ranking?.[0]?.service}
              selectedService={selected}
              onSelectService={select}
            />
          </div>
          <div className="grid__side">
            <ServiceDetail
              service={selected}
              graph={graph}
              update={update}
              trueRootCause={trueRootCause}
              injectedServices={injectedServices}
              onClear={() => select(null)}
            />
          </div>
        </div>
      </div>
    </div>
  );
}
