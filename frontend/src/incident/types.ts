/**
 * The shape of what the backend actually sends.
 *
 * Transcribed from `build_update`, `_alert_payload`, `_ranking_payload`,
 * `_escalation_payload` and `demo_metadata` in src/websocket_server.py. This
 * file is documentation first and types second: the incident panels are JSX and
 * are not type-checked, so nothing here is enforced on them — but it is the one
 * place a reader can see the whole frame schema without reading the server.
 *
 * Keep it in step with the server. A field added here that the server does not
 * send is a lie in the most authoritative-looking place in the frontend.
 */

export interface Alert {
  alert_id: string;
  service: string;
  severity: string;
  signal_type: string;
  timestamp: string;
  message: string;
  is_injected: boolean;
}

/** The three weighted terms that make up a candidate's final score. */
export interface SignalTriple {
  embedding: number;
  timestamp: number;
  graph: number;
}

export interface RankedCandidate {
  rank: number;
  alert_id: string;
  service: string;
  final_score: number;
  /** `null` when the ranker never consulted this signal — see the naive baseline. */
  embedding_score: number | null;
  timestamp_score: number | null;
  graph_score: number | null;
  embedding_matched_category?: string | null;
  embedding_reliable?: boolean | null;
  component_contributions: SignalTriple;
  component_weights_used?: SignalTriple;
  dominant_signal_is_unreliable_embedding: boolean;
  is_injected: boolean;
}

export interface Confidence {
  top_candidate_id: string;
  /** The rank-1 / rank-2 margin. Phase 3's gate abstains below 0.05. */
  confidence: number;
  low_confidence: boolean;
  reason: string;
}

export interface Escalation {
  triggered: boolean;
  trigger_reason: string | null;
  trigger_explanation: string | null;
  escalation_started_at: number | null;
  /** Measured with perf_counter on the server; never scaled by playback speed. */
  escalation_latency_ms: number | null;
  escalation_result: { analysis?: Record<string, unknown> } | null;
  large_model: string;
  fast_path_snapshot?: {
    top1_service: string;
    top1_is_injected: boolean;
    final_score: number;
    confidence?: Confidence;
    trigger_reason?: string | null;
    n_alerts?: number;
  };
}

export interface IncidentSummary {
  available: boolean;
  unavailable_reason?: string;
  content?: Record<string, string>;
}

export interface Truth {
  true_root_cause: string | null;
  causal_top1: string;
  naive_top1: string;
  causal_top3_hit: boolean;
  naive_top3_hit: boolean;
  causal_top1_is_injected: boolean;
  naive_top1_is_injected: boolean;
}

/** One `update` frame. */
export interface IncidentUpdate {
  type: 'update';
  incident_id: string;
  elapsed_seconds: number;
  speed: number;
  n_alerts: number;
  new_alert: Alert | null;
  causal_ranking: RankedCandidate[];
  naive_ranking: RankedCandidate[];
  confidence: Confidence;
  escalation: Escalation;
  summary: IncidentSummary;
  truth: Truth;
}

export interface StartInfo {
  type: 'start';
  incident_id: string;
  n_alerts_total: number;
  true_root_cause?: string | null;
  summarizer?: IncidentSummary;
}

export interface ServiceGraphEdge {
  source: string;
  target: string;
  /** `trace` edges were measured; `reference` edges are documented only. */
  provenance: 'trace' | 'reference' | 'unknown' | string;
  weight?: number | null;
}

export interface ServiceGraphData {
  nodes: string[];
  edges: ServiceGraphEdge[];
  n_nodes: number;
  n_edges: number;
}

export type StreamStatus = 'connecting' | 'streaming' | 'complete' | 'closed' | 'error';

export interface ReplayControl {
  action: 'pause' | 'resume' | 'reset' | 'speed';
  value?: number;
}

/** Everything `useIncident()` exposes. */
export interface IncidentContextValue {
  meta: Record<string, unknown> | null;
  metaError: string | null;
  incidentId: string | null;
  selection: { true_root_cause?: string | null } | null;
  trueRootCause: string | null;
  injectedServices: string[];
  graph: ServiceGraphData | null;
  liveTriggers: string[];
  largeModel: string | null;
  summarizerAvailable: boolean;
  status: StreamStatus;
  update: IncidentUpdate | null;
  escalation: Escalation | null;
  startInfo: StartInfo | null;
  history: IncidentUpdate[];
  error: string | null;
  speed: number;
  paused: boolean;
  sendControl: (payload: ReplayControl) => void;
  streamedAlerts: Alert[];
  alertingServices: string[];
}
