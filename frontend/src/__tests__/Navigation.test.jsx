import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from '../App.jsx';
import AnswerCard from '../components/AnswerCard.jsx';
import { renderWithRouter, setRoute } from './helpers.jsx';
import frames from './fixtures/real_frames.json';
import { NAV_ITEMS } from '../components/shell/navigation.js';
import { OUTCOME, deriveOutcome } from '../incident/outcome.js';

/**
 * The redesign's structural guarantees.
 *
 * The old dashboard was one screen, so "can a viewer find X" was never a
 * question a test could ask. Now that the investigation is six pages, three
 * things have to hold or the structure is worse than what it replaced: every
 * page is reachable, the current page is unambiguous, and links that claim to
 * carry context actually carry it.
 */

const DEMO = {
  incident_id: frames.start.incident_id,
  injected_services: ['adservice', 'redis'],
  live_triggers: ['low_confidence', 'unreliable_embedding_dominant', 'embedding_signal_absent'],
  summarizer: frames.start.summarizer,
  selection: { true_root_cause: frames.start.true_root_cause },
  graph: {
    n_nodes: 12,
    n_edges: 16,
    nodes: ['emailservice', 'redis', 'adservice', 'frontend'],
    edges: [
      { source: 'frontend', target: 'emailservice', provenance: 'trace' },
      { source: 'frontend', target: 'adservice', provenance: 'reference' },
    ],
  },
};

class StubSocket {
  static last = null;
  constructor(url) { this.url = url; this.readyState = 1; this.sent = []; StubSocket.last = this; }
  send(p) { this.sent.push(JSON.parse(p)); }
  close() { this.readyState = 3; }
  deliver(m) { this.onmessage?.({ data: JSON.stringify(m) }); }
}
StubSocket.OPEN = 1;

beforeEach(() => {
  StubSocket.last = null;
  setRoute('/');
  vi.stubGlobal('WebSocket', StubSocket);
  vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ json: () => Promise.resolve(DEMO) })));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function mount() {
  const view = render(<App />);
  await waitFor(() => expect(StubSocket.last).not.toBeNull());
  const socket = StubSocket.last;
  act(() => socket.onopen?.());
  act(() => socket.deliver(frames.start));
  act(() => socket.deliver(frames.last));
  return { view, socket };
}

describe('navigation shell', () => {
  it('offers every section in the investigation', async () => {
    await mount();
    const nav = screen.getByRole('navigation', { name: /investigation sections/i });
    for (const item of NAV_ITEMS) {
      expect(within(nav).getByRole('link', { name: new RegExp(item.label, 'i') })).toBeInTheDocument();
    }
  });

  it('marks exactly one nav item active, and it is the current page', async () => {
    await mount();
    const nav = screen.getByRole('navigation', { name: /investigation sections/i });

    const activeOnLanding = nav.querySelectorAll('.navitem--active');
    expect(activeOnLanding).toHaveLength(1);
    expect(activeOnLanding[0].textContent).toMatch(/Overview/i);

    fireEvent.click(within(nav).getByRole('link', { name: /Service Graph/i }));
    await waitFor(() => {
      const active = nav.querySelectorAll('.navitem--active');
      expect(active).toHaveLength(1);
      expect(active[0].textContent).toMatch(/Service Graph/i);
    });
  });

  it('titles each page and says what question it answers', async () => {
    await mount();
    // Both matter: the title alone tells a first-time viewer nothing about
    // whether this page is the one they need.
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Overview');
    expect(screen.getByText(NAV_ITEMS[0].blurb)).toBeInTheDocument();
  });

  it('redirects an unknown route back to the overview instead of blanking', async () => {
    setRoute('/does-not-exist');
    await mount();
    await waitFor(() =>
      expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Overview')
    );
  });

  it('keeps the incident identity visible on every page', async () => {
    await mount();
    const nav = screen.getByRole('navigation', { name: /investigation sections/i });
    for (const label of ['Causal Analysis', 'Alert Stream', 'Escalation']) {
      fireEvent.click(within(nav).getByRole('link', { name: new RegExp(label, 'i') }));
      await waitFor(() =>
        expect(screen.getByText(frames.start.incident_id)).toBeInTheDocument()
      );
    }
  });
});

describe('deep contextual navigation', () => {
  it('carries the concluded service from the answer card into causal analysis', async () => {
    await mount();
    const top = frames.last.causal_ranking[0].service;

    // The link is contextual, not generic: it names the service in its target.
    const link = screen.getByRole('link', { name: new RegExp(`${top}.*Causal Analysis`, 'i') });
    expect(link.getAttribute('href')).toContain(`service=${top}`);

    fireEvent.click(link);
    await waitFor(() =>
      expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Causal Analysis')
    );
    // And the destination focuses that row rather than dumping a generic list.
    await waitFor(() =>
      expect(document.querySelector('.ranked__row--focused')).toHaveTextContent(top)
    );
  });

  it('carries the ground-truth service into the service graph', async () => {
    await mount();
    const truth = frames.start.true_root_cause;
    const link = screen
      .getAllByRole('link')
      .find((a) => a.getAttribute('href')?.includes(`/graph?service=${truth}`));
    expect(link).toBeDefined();

    fireEvent.click(link);
    await waitFor(() =>
      expect(document.querySelector('.detail').dataset.state).toBe('ready')
    );
    expect(within(document.querySelector('.detail')).getByText(truth)).toBeInTheDocument();
  });

  it('selects a graph node into the URL so back/forward walk the investigation', async () => {
    setRoute('/graph');
    await mount();

    fireEvent.click(screen.getByRole('button', { name: /adservice — open service detail/i }));
    await waitFor(() => expect(window.location.hash).toContain('service=adservice'));
  });
});

describe('AnswerCard', () => {
  const render_ = (update, truth = 'emailservice') =>
    renderWithRouter(<AnswerCard update={update} trueRootCause={truth} escalation={null} />);

  it('reports REJECTED when the system committed to the wrong service', () => {
    render_(frames.last);
    expect(deriveOutcome(frames.last, 'emailservice')).toBe(OUTCOME.REJECTED);
    expect(screen.getByText('REJECTED')).toBeInTheDocument();
    expect(screen.getByText(/got this wrong — and was confident/i)).toBeInTheDocument();
  });

  it('reports CONFIRMED when the top candidate is the root cause', () => {
    const correct = {
      ...frames.last,
      causal_ranking: [
        { ...frames.last.causal_ranking[0], service: 'emailservice', is_injected: false },
        ...frames.last.causal_ranking.slice(1),
      ],
      truth: { ...frames.last.truth, causal_top1_is_injected: false },
    };
    render_(correct);
    expect(screen.getByText('CONFIRMED')).toBeInTheDocument();
  });

  it('reports ABSTAINED — an explicit refusal, not a wrong answer', () => {
    const abstained = {
      ...frames.last,
      confidence: { ...frames.last.confidence, low_confidence: true },
    };
    render_(abstained);
    expect(screen.getByText('ABSTAINED')).toBeInTheDocument();
    expect(screen.getByText(/declined to answer/i)).toBeInTheDocument();
  });

  it('surfaces the starved-embedding signature with its measured provenance', () => {
    render_(frames.last);
    const flag = screen.getByTestId('answer-starved');
    expect(flag).toHaveTextContent('4.3%');
    expect(flag).toHaveTextContent(/0 of 30/);
    expect(flag).toHaveTextContent(/8 of 8/);
  });

  it('degrades to a skeleton rather than throwing before the first frame', () => {
    expect(() => render_(null)).not.toThrow();
    expect(document.querySelector('.answer--pending')).toBeInTheDocument();
  });
});
