import { describe, expect, it } from 'vitest';
import { screen } from '@testing-library/react';
import { renderWithRouter as render } from './helpers.jsx';
import RankedCandidates from '../components/RankedCandidates.jsx';

// The naive baseline reports timestamp_score and graph_score as null on purpose
// (src/naive_baseline.py: "Timestamps and graph structure are never consulted").
// This component is rendered against BOTH rankers, so it has to survive that —
// an unguarded .toFixed() on those nulls throws during render, React unmounts
// the whole tree, and the entire dashboard goes blank.

const causalRow = {
  rank: 1,
  alert_id: 'a1',
  service: 'redis',
  final_score: 0.6421,
  embedding_score: 0.4757,
  timestamp_score: 0.8123,
  graph_score: 0.364,
  is_injected: true,
  component_weights_used: { embedding: 0.05, timestamp: 0.3, graph: 0.65 },
  component_contributions: { embedding: 0.0238, timestamp: 0.2437, graph: 0.2366 },
};

const naiveRow = {
  rank: 1,
  alert_id: 'a2',
  service: 'cartservice',
  final_score: 0.5112,
  embedding_score: 0.5112,
  timestamp_score: null,
  graph_score: null,
  is_injected: false,
  component_weights_used: { embedding: 1.0, timestamp: 0.0, graph: 0.0 },
  component_contributions: { embedding: 0.5112, timestamp: 0.0, graph: 0.0 },
};

describe('RankedCandidates', () => {
  it('renders a naive-baseline row with null timestamp and graph scores', () => {
    // The regression test for the blank page.
    expect(() =>
      render(<RankedCandidates ranking={[naiveRow]} title="Naive baseline (embedding only)" />)
    ).not.toThrow();

    expect(screen.getByText('cartservice')).toBeInTheDocument();
    expect(screen.getByText('0.5112')).toBeInTheDocument();
  });

  it('says a signal was not consulted rather than printing a fake 0.000', () => {
    const { container } = render(<RankedCandidates ranking={[naiveRow]} />);

    // "not consulted" twice — timestamp and graph.
    expect(screen.getAllByText('not consulted')).toHaveLength(2);
    // A raw 0.000 would claim a measured zero where nothing was measured.
    expect(container.textContent).not.toContain('timestamp 0.000');
    expect(container.textContent).not.toContain('graph 0.000');
  });

  it('states each ranker\'s real weights instead of a hardcoded triple', () => {
    const naive = render(<RankedCandidates ranking={[naiveRow]} />);
    expect(naive.container.textContent).toContain('1 / 0 / 0');
    // The causal weights must not be claimed on the embedding-only panel.
    expect(naive.container.textContent).not.toContain('0.05 / 0.3 / 0.65');
    naive.unmount();

    const causal = render(<RankedCandidates ranking={[causalRow]} />);
    expect(causal.container.textContent).toContain('0.05 / 0.3 / 0.65');
  });

  it('shows full breakdowns for a causal row and flags a starved embedding', () => {
    render(<RankedCandidates ranking={[causalRow]} trueRootCause="emailservice" />);

    expect(screen.getByText(/embedding 0\.476 → 0\.0238/)).toBeInTheDocument();
    expect(screen.getByText(/timestamp 0\.812 → 0\.2437/)).toBeInTheDocument();
    expect(screen.getByText(/graph 0\.364 → 0\.2366/)).toBeInTheDocument();
    expect(screen.getByText('INJECTED')).toBeInTheDocument();

    // 0.0238 / (0.0238+0.2437+0.2366) = 4.7% — below the 5% floor the backend
    // escalates on, so the fooled-ranking flag must appear.
    expect(screen.getByText(/won\s+on timestamp and graph alone/)).toBeInTheDocument();
  });

  it('does not flag the naive baseline as a fooled ranking', () => {
    // Its embedding share is 100% by construction; the flag would be nonsense.
    const { container } = render(<RankedCandidates ranking={[naiveRow]} />);
    expect(container.textContent).not.toContain('fooled ranking');
  });

  it('renders the empty state before any alert arrives', () => {
    render(<RankedCandidates ranking={[]} title="Causal ranker" />);
    expect(screen.getByText('No candidates yet.')).toBeInTheDocument();
  });
});
