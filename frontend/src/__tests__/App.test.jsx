import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import App from '../App.jsx';
import { setRoute } from './helpers.jsx';

// A blank page is the one failure mode the component-level tests cannot catch:
// every panel can render correctly in isolation while App itself throws on mount
// and React unmounts the whole tree, leaving an empty #root. These tests mount
// the real App against a stubbed backend so that case fails loudly.

const DEMO = {
  incident_id: 're3-ob_emailservice_f4_3',
  injected_services: ['adservice', 'redis'],
  weights: { embedding: 0.05, timestamp: 0.3, graph: 0.65 },
  large_model: 'llama3.2:3b',
  live_triggers: ['low_confidence', 'unreliable_embedding_dominant', 'embedding_signal_absent'],
  summarizer: { available: false, unavailable_reason: 'LoRA adapter not yet trained (Phase 4 gap)' },
  selection: { true_root_cause: 'emailservice' },
  graph: {
    nodes: ['emailservice', 'redis', 'adservice', 'frontend'],
    edges: [
      { source: 'frontend', target: 'emailservice', provenance: 'trace' },
      { source: 'frontend', target: 'adservice', provenance: 'reference' },
    ],
  },
};

class StubSocket {
  static last = null;
  constructor(url) {
    this.url = url;
    this.readyState = 0;
    StubSocket.last = this;
  }
  send() {}
  close() {
    this.readyState = 3;
  }
}

beforeEach(() => {
  StubSocket.last = null;
  vi.stubGlobal('WebSocket', StubSocket);
  // App owns a HashRouter; every test starts on the Overview route unless it
  // says otherwise.
  setRoute('/');
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('App', () => {
  it('mounts and paints the shell before any alert arrives', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve({ json: () => Promise.resolve(DEMO) }))
    );

    const { container } = render(<App />);

    // The header renders immediately, from no data at all.
    expect(screen.getByText('AI Incident Commander')).toBeInTheDocument();
    // The worst-case framing is not conditional on data either — it must be on
    // screen before a viewer sees a single number.
    expect(screen.getByText(/Deliberately-constructed worst case/i)).toBeInTheDocument();

    // Once /api/demo resolves, the incident and ground truth appear.
    await waitFor(() =>
      expect(screen.getByText('re3-ob_emailservice_f4_3')).toBeInTheDocument()
    );
    // Appears more than once by design: the header names the ground truth, and
    // the graph labels the same node.
    expect(screen.getAllByText('emailservice').length).toBeGreaterThanOrEqual(1);

    // And the root is genuinely populated — this is the blank-page assertion.
    expect(container.querySelector('.app')).toBeTruthy();
    expect(container.textContent.length).toBeGreaterThan(200);
  });

  it('opens the socket only once the incident id is known', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve({ json: () => Promise.resolve(DEMO) }))
    );

    render(<App />);
    expect(StubSocket.last).toBeNull();

    await waitFor(() => expect(StubSocket.last).not.toBeNull());
    expect(StubSocket.last.url).toContain('/ws/incident/re3-ob_emailservice_f4_3');
  });

  it('names the three live triggers and no dead ones on the escalation page', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve({ json: () => Promise.resolve(DEMO) }))
    );
    // The trigger list moved off the global footer onto its own page in the
    // redesign; the guarantee it encodes (no dead indicator is ever rendered)
    // did not move, so the assertion follows it rather than being dropped.
    setRoute('/escalation');

    const { container } = render(<App />);
    await waitFor(() => expect(screen.getByText('embedding_signal_absent')).toBeInTheDocument());

    for (const dead of ['graph_position_contradiction', 'single_signal_dominance']) {
      expect(container.textContent).not.toContain(dead);
    }
  });

  it('tells the user how to start the backend when /api/demo is unreachable', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('Failed to fetch')))
    );

    render(<App />);

    // A dead backend must produce instructions, never a blank page.
    await waitFor(() =>
      expect(screen.getByText(/Could not reach the backend/i)).toBeInTheDocument()
    );
    expect(screen.getByText('python src/websocket_server.py')).toBeInTheDocument();
    expect(StubSocket.last).toBeNull();
  });

  it('survives a demo payload with no graph and no selection', async () => {
    // The server returns selection: null when demo_selection.json is missing.
    // Optional chaining should carry this, but an unguarded .length in any child
    // would blank the entire page — so assert the shell still stands.
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          json: () => Promise.resolve({ ...DEMO, graph: null, selection: null }),
        })
      )
    );

    const { container } = render(<App />);
    await waitFor(() =>
      expect(screen.getByText('re3-ob_emailservice_f4_3')).toBeInTheDocument()
    );
    expect(container.querySelector('.app')).toBeTruthy();
  });
});
