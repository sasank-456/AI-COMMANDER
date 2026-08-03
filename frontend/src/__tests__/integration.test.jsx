import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from '../App.jsx';
import { setRoute } from './helpers.jsx';
import frames from './fixtures/real_frames.json';

/**
 * End-to-end render against REAL captured backend frames.
 *
 * fixtures/real_frames.json was captured from a live websocket_server.py run of
 * re3-ob_emailservice_f4_3 — not hand-written. The component-level suites prove
 * each panel renders a fixture correctly in isolation; this one proves the whole
 * dashboard keeps rendering real data as frames keep arriving, which is the
 * failure mode isolated tests cannot see (a panel that paints once on the first
 * message and then silently stops updating).
 *
 * Since the redesign the panels live on different pages, so these tests now also
 * prove the thing that replaced the single screen: that ONE socket feeds every
 * page, and navigating does not reset the incident. `goTo` drives the real
 * sidebar links rather than pushing history directly, so the navigation itself
 * is under test too.
 */

const DEMO = {
  incident_id: frames.start.incident_id,
  injected_services: ['adservice', 'redis'],
  weights: { embedding: 0.05, timestamp: 0.3, graph: 0.65 },
  large_model: 'llama3.2:3b',
  live_triggers: ['low_confidence', 'unreliable_embedding_dominant', 'embedding_signal_absent'],
  summarizer: frames.start.summarizer,
  selection: { true_root_cause: frames.start.true_root_cause },
  graph: {
    n_nodes: 12,
    n_edges: 16,
    nodes: [
      'emailservice', 'redis', 'adservice', 'frontend', 'cartservice', 'checkoutservice',
      'currencyservice', 'paymentservice', 'productcatalogservice', 'recommendationservice',
      'shippingservice', 'loadgenerator',
    ],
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
    this.readyState = 1;
    this.sent = [];
    StubSocket.last = this;
  }
  send(payload) {
    this.sent.push(JSON.parse(payload));
  }
  close() {
    this.readyState = 3;
  }
  deliver(message) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
}
StubSocket.OPEN = 1;

beforeEach(() => {
  StubSocket.last = null;
  setRoute('/');
  vi.stubGlobal('WebSocket', StubSocket);
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve({ json: () => Promise.resolve(DEMO) }))
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function mountAndOpen() {
  const view = render(<App />);
  await waitFor(() => expect(StubSocket.last).not.toBeNull());
  const socket = StubSocket.last;
  act(() => socket.onopen?.());
  act(() => socket.deliver(frames.start));
  return { view, socket };
}

/** Navigate by clicking the real sidebar link, the way a viewer would. */
async function goTo(name) {
  const nav = screen.getByRole('navigation', { name: /investigation sections/i });
  fireEvent.click(within(nav).getByRole('link', { name: new RegExp(name, 'i') }));
  await waitFor(() => expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument());
}

describe('dashboard against real captured frames', () => {
  it('answers the incident on the overview before any navigation', async () => {
    const { socket } = await mountAndOpen();
    act(() => socket.deliver(frames.last));

    const lastTop = frames.last.causal_ranking[0].service; // 'redis', injected
    // The conclusion, the verdict, and the ground-truth rank are all above the
    // fold on the landing page — that is the whole point of the redesign.
    await waitFor(() => expect(screen.getAllByText(lastTop).length).toBeGreaterThan(0));
    expect(screen.getByText('REJECTED')).toBeInTheDocument();
    expect(screen.getAllByText(/rank #3/i).length).toBeGreaterThan(0);
    expect(screen.getByText(/Deliberately-constructed worst case/i)).toBeInTheDocument();
  });

  it('keeps one socket across navigation and keeps updating past the first frame', async () => {
    const { container, ...rest } = { ...(await mountAndOpen()).view, ...{} };
    const socket = StubSocket.last;

    act(() => socket.deliver(frames.first));
    const firstTop = frames.first.causal_ranking[0].service;

    await goTo('Causal Analysis');
    await waitFor(() => expect(screen.getAllByText(firstTop).length).toBeGreaterThan(0));

    // Navigating must NOT reopen the socket — a second connection would restart
    // the incident from alert 1 and silently invalidate everything on screen.
    expect(StubSocket.last).toBe(socket);

    // ---- final frame: the panel content must CHANGE ----
    act(() => socket.deliver(frames.last));
    const lastTop = frames.last.causal_ranking[0].service;
    await waitFor(() => expect(screen.getAllByText(lastTop).length).toBeGreaterThan(0));

    // Proof the panel re-rendered rather than freezing on the first message:
    // the RANK-1 SLOT changed hands. Asserting the old service is absent
    // entirely would be wrong — it is still a legitimate lower-ranked candidate.
    const causalList = document.querySelector('.ranked__list');
    const rankOne = within(causalList.querySelector('.ranked__row'));
    expect(rankOne.getByText(lastTop)).toBeInTheDocument();
    expect(rankOne.queryByText(firstTop)).not.toBeInTheDocument();

    // ConfidenceIndicator: the real margin, and the real gate verdict.
    const margin = frames.last.confidence.confidence.toFixed(4);
    expect(within(document.querySelector('.confidence')).getByText(margin)).toBeInTheDocument();
    expect(
      screen.getByText(frames.last.confidence.low_confidence ? 'LOW CONFIDENCE' : 'committed')
    ).toBeInTheDocument();
  });

  it('shows both rankers side by side on the baselines page', async () => {
    const { socket } = await mountAndOpen();
    act(() => socket.deliver(frames.last));
    await goTo('Baselines');

    expect(screen.getAllByText(/Causal ranker/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Naive baseline/i).length).toBeGreaterThan(0);

    const naiveTop = frames.last.naive_ranking[0].service;
    expect(screen.getAllByText(naiveTop).length).toBeGreaterThan(0);
    // Naive is independently computed, not a copy of causal.
    expect(naiveTop).not.toBe(frames.last.causal_ranking[0].service);
    // Its unconsulted signals are labelled, never rendered as 0.000.
    expect(screen.getAllByText('not consulted').length).toBeGreaterThanOrEqual(2);
  });

  it('renders the real measured topology on the graph page', async () => {
    const { socket } = await mountAndOpen();
    act(() => socket.deliver(frames.last));
    await goTo('Service Graph');

    expect(screen.getByText(/12 services, 16 edges/)).toBeInTheDocument();
  });

  it('opens a service detail panel when a graph node is clicked', async () => {
    const { socket } = await mountAndOpen();
    act(() => socket.deliver(frames.last));
    await goTo('Service Graph');

    // Empty state first — the panel must not pretend to have a selection.
    expect(screen.getByText(/Select any node in the graph/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /emailservice — open service detail/i }));

    await waitFor(() =>
      expect(document.querySelector('.detail').dataset.state).toBe('ready')
    );
    expect(screen.getByText('GROUND TRUTH')).toBeInTheDocument();
  });

  it('keeps the summary panel explicitly unavailable rather than blank', async () => {
    const { view, socket } = await mountAndOpen();
    act(() => socket.deliver(frames.last));
    await goTo('Escalation');

    if (!frames.last.summary.available) {
      expect(screen.getByTestId('summary-unavailable')).toBeInTheDocument();
      expect(view.container.textContent).not.toMatch(/loading|spinner/i);
    }
  });

  it('drives the confidence indicator through its real state transitions', async () => {
    const { socket } = await mountAndOpen();
    await goTo('Causal Analysis');

    act(() => socket.deliver(frames.first));
    const before = document.querySelector('.confidence').dataset.state;

    act(() => socket.deliver(frames.escalating));
    await waitFor(() =>
      expect(document.querySelector('.confidence').dataset.state).toBe('in-progress')
    );
    expect(before).not.toBe('in-progress');

    act(() => socket.deliver(frames.escalation_complete));
    await waitFor(() =>
      expect(document.querySelector('.confidence').dataset.state).toBe('resolved')
    );
  });

  it('shows the real measured escalation latency, not a fabricated one', async () => {
    const { socket } = await mountAndOpen();
    await goTo('Escalation');
    act(() => socket.deliver(frames.escalating));

    // Trigger is named, and it is a live one.
    const trigger = frames.escalating.escalation.trigger_reason;
    expect(screen.getAllByText(new RegExp(trigger)).length).toBeGreaterThan(0);

    act(() => socket.deliver(frames.escalation_complete));
    const ms = frames.escalation_complete.escalation.escalation_latency_ms;
    await waitFor(() =>
      expect(screen.getByText(new RegExp(`measured latency \\(${Math.round(ms)} ms\\)`, 'i')))
        .toBeInTheDocument()
    );
    // The timer reads the real value, to one decimal.
    expect(screen.getByTestId('escalation-timer').textContent)
      .toContain((ms / 1000).toFixed(1));
  });

  it('never leaks a dead escalation indicator into any page', async () => {
    const { view, socket } = await mountAndOpen();
    for (const f of [frames.first, frames.escalating, frames.last, frames.escalation_complete]) {
      act(() => socket.deliver(f));
    }
    const dead = ['graph_position_contradiction', 'single_signal_dominance', 'flapping_signature_detected'];

    for (const page of ['Overview', 'Causal Analysis', 'Service Graph', 'Baselines', 'Escalation']) {
      await goTo(page);
      for (const indicator of dead) {
        expect(view.container.textContent).not.toContain(indicator);
      }
    }
  });

  it('sends real control messages over the socket from the persistent shell', async () => {
    const { socket } = await mountAndOpen();
    act(() => socket.deliver(frames.first));

    fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(socket.sent).toContainEqual({ action: 'pause' }));

    fireEvent.click(screen.getByRole('button', { name: '10x' }));
    await waitFor(() => expect(socket.sent).toContainEqual({ action: 'speed', value: 10 }));
    // Compressed playback must say so, and must scope the claim to alert arrival.
    await waitFor(() => expect(screen.getByTestId('speed-warning')).toBeInTheDocument());

    // The controls are in the shell, so they still work from another page.
    await goTo('Alert Stream');
    fireEvent.click(screen.getByRole('button', { name: 'Reset' }));
    await waitFor(() => expect(socket.sent).toContainEqual({ action: 'reset' }));
  });

  it('reports the injected alert holding rank 1 while the gate stays committed', async () => {
    // This is the demo's whole argument, asserted against real captured data
    // rather than a hand-written fixture: the fast path is confidently wrong.
    const { socket } = await mountAndOpen();
    act(() => socket.deliver(frames.last));

    expect(frames.last.truth.causal_top1_is_injected).toBe(true);
    expect(frames.last.confidence.low_confidence).toBe(false);

    expect(screen.getAllByText(/INJECTED/).length).toBeGreaterThan(0);
    expect(screen.getByText('REJECTED')).toBeInTheDocument();

    await goTo('Causal Analysis');
    expect(screen.getByText('committed')).toBeInTheDocument();
  });
});
