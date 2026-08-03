import { useCallback, useEffect, useRef, useState } from 'react';

/**
 * Streams one incident from the Phase 7 backend.
 *
 * The hook holds the last `update` frame plus the escalation state, which is
 * tracked separately because escalation completes asynchronously: the server
 * announces the start, alerts keep arriving, and the real measured latency
 * arrives later in an `escalation_complete` frame. Nothing here fabricates a
 * latency in the meantime — the counter shown during escalation is derived from
 * the server's `escalation_started_at` and replaced by the measured value when
 * it lands.
 */
export function useIncidentSocket(incidentId) {
  const [status, setStatus] = useState('connecting');
  const [update, setUpdate] = useState(null);
  const [escalation, setEscalation] = useState(null);
  const [startInfo, setStartInfo] = useState(null);
  const [history, setHistory] = useState([]);
  const [error, setError] = useState(null);
  const socketRef = useRef(null);

  useEffect(() => {
    if (!incidentId) return undefined;
    const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const backendUrl = import.meta.env.VITE_WS_BACKEND_URL || window.location.host;
    const socket = new WebSocket(
      `${protocol}://${backendUrl}/ws/incident/${incidentId}`
    );
    socketRef.current = socket;

    socket.onopen = () => setStatus('streaming');
    socket.onclose = () => setStatus('closed');
    socket.onerror = () => setError('WebSocket error — is the backend running?');
    socket.onmessage = (event) => {
      const message = JSON.parse(event.data);
      if (message.type === 'start') {
        setStartInfo(message);
        setHistory([]);
        setEscalation(null);
        setUpdate(null);
      } else if (message.type === 'update') {
        setUpdate(message);
        setHistory((prev) => [...prev, message]);
        if (message.escalation?.triggered) {
          // Merge rather than replace: a later frame must never clear a
          // measured latency that has already arrived.
          setEscalation((prev) => ({ ...message.escalation, ...(prev ?? {}) }));
        }
      } else if (message.type === 'escalation_complete') {
        setEscalation(message.escalation);
      } else if (message.type === 'complete') {
        setStatus('complete');
      } else if (message.type === 'error') {
        setError(message.message);
      }
    };

    return () => socket.close();
  }, [incidentId]);

  const send = useCallback((payload) => {
    const socket = socketRef.current;
    if (socket && socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify(payload));
    }
  }, []);

  return { status, update, escalation, startInfo, history, error, send };
}

export default useIncidentSocket;
