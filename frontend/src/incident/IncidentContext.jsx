import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import useIncidentSocket from '../hooks/useIncidentSocket.js';

/**
 * One incident stream, shared by every page.
 *
 * This exists because the dashboard became multi-page. The WebSocket has to be
 * owned ABOVE the router: if each page opened its own, navigating would drop the
 * connection and restart the incident from alert 1, and the replay controls in
 * the shell would be controlling a socket that no longer existed. The stream is
 * the investigation — pages are just views onto it.
 *
 * Nothing here derives, filters, or recomputes ranking data. Pages read the same
 * frames the backend sent, so no view can disagree with another.
 */
const IncidentContext = createContext(null);

export function IncidentProvider({ children }) {
  const [meta, setMeta] = useState(null);
  const [metaError, setMetaError] = useState(null);
  const [speed, setSpeed] = useState(1);
  const [paused, setPaused] = useState(false);

  useEffect(() => {
    const backendUrl = import.meta.env.VITE_WS_BACKEND_URL;
    const fetchUrl = backendUrl ? `${window.location.protocol}//${backendUrl}/api/demo` : '/api/demo';
    
    fetch(fetchUrl)
      .then((response) => {
        if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
        return response.json();
      })
      .then(setMeta)
      .catch((err) => setMetaError(String(err)));
  }, []);

  const incidentId = meta?.incident_id ?? null;
  const { status, update, escalation, startInfo, history, error, send } =
    useIncidentSocket(incidentId);

  /* Playback state is mirrored locally so the controls stay responsive between
     frames; the server remains the authority on what is actually streamed. */
  const sendControl = useCallback(
    (payload) => {
      if (payload.action === 'speed') setSpeed(payload.value);
      if (payload.action === 'pause') setPaused(true);
      if (payload.action === 'resume') setPaused(false);
      send(payload);
    },
    [send]
  );

  /* The raw alert stream. The backend sends `new_alert` on every frame; this is
     where those get collected for the Alert Stream page. */
  const streamedAlerts = useMemo(
    () => (history ?? []).map((frame) => frame.new_alert).filter(Boolean),
    [history]
  );

  const alertingServices = useMemo(
    () => (update?.causal_ranking ?? []).map((row) => row.service),
    [update]
  );

  const value = useMemo(
    () => ({
      meta,
      metaError,
      incidentId,
      selection: meta?.selection ?? null,
      trueRootCause: meta?.selection?.true_root_cause ?? null,
      injectedServices: meta?.injected_services ?? [],
      graph: meta?.graph ?? null,
      liveTriggers: meta?.live_triggers ?? [],
      largeModel: meta?.large_model ?? null,
      summarizerAvailable: Boolean(meta?.summarizer?.available),
      status,
      update,
      escalation,
      startInfo,
      history,
      error,
      speed,
      paused,
      sendControl,
      streamedAlerts,
      alertingServices,
    }),
    [
      meta, metaError, incidentId, status, update, escalation, startInfo,
      history, error, speed, paused, sendControl, streamedAlerts, alertingServices,
    ]
  );

  return <IncidentContext.Provider value={value}>{children}</IncidentContext.Provider>;
}

export function useIncident() {
  const value = useContext(IncidentContext);
  if (!value) {
    throw new Error('useIncident must be used inside an <IncidentProvider>');
  }
  return value;
}

export default IncidentContext;
