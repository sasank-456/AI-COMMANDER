import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import VerdictBar, { contributionShare, rankOfService } from '../components/VerdictBar.jsx';
import frames from './fixtures/real_frames.json';

// The verdict bar is the first thing a reviewer reads, so its failure mode is
// worse than a broken panel: a wrong summary line misrepresents the whole
// result. These tests drive it against the REAL captured backend frame
// (fixtures/real_frames.json, from a live websocket_server.py run) rather than
// hand-written data, so the assertions below are what the demo actually shows.

const realFrame = frames.last;

const naiveShapedFrame = {
  // src/naive_baseline.py reports timestamp_score and graph_score as null
  // because it never consults them. The bar renders ranker output generically,
  // so it must survive that shape — this is the same class of bug that blanked
  // the whole dashboard once (see RankedCandidates.test.jsx).
  causal_ranking: [
    {
      rank: 1,
      alert_id: 'a1',
      service: 'cartservice',
      final_score: 0.5112,
      embedding_score: 0.5112,
      timestamp_score: null,
      graph_score: null,
      is_injected: false,
      component_weights_used: { embedding: 1.0, timestamp: 0.0, graph: 0.0 },
      component_contributions: { embedding: 0.5112, timestamp: 0.0, graph: 0.0 },
    },
  ],
  truth: { true_root_cause: 'emailservice', causal_top1_is_injected: false },
};

describe('VerdictBar helpers', () => {
  it('computes a signal share as a fraction of total absolute contribution', () => {
    const contributions = { embedding: 0.0219, timestamp: 0.2538, graph: 0.2364 };
    expect(contributionShare(contributions, 'embedding')).toBeCloseTo(0.0428, 3);
    expect(contributionShare(contributions, 'timestamp')).toBeCloseTo(0.4956, 3);
  });

  it('returns null rather than dividing by zero when nothing contributed', () => {
    expect(contributionShare({ embedding: 0, timestamp: 0, graph: 0 }, 'graph')).toBeNull();
    expect(contributionShare(null, 'graph')).toBeNull();
  });

  it('finds the rank of a service, and null when it is absent', () => {
    expect(rankOfService(realFrame.causal_ranking, 'emailservice')).toBe(3);
    expect(rankOfService(realFrame.causal_ranking, 'nonexistent')).toBeNull();
    expect(rankOfService(null, 'emailservice')).toBeNull();
  });
});

describe('VerdictBar', () => {
  it('renders an explicit idle state before anything is ranked', () => {
    render(<VerdictBar update={null} escalation={null} trueRootCause="emailservice" />);
    expect(screen.getByText(/nothing has been ranked yet/i)).toBeInTheDocument();
  });

  it('names the winner and flags it as injected on the real demo frame', () => {
    render(
      <VerdictBar
        update={realFrame}
        escalation={realFrame.escalation}
        trueRootCause="emailservice"
      />
    );
    expect(screen.getByText('redis')).toBeInTheDocument();
    expect(screen.getByText('injected')).toBeInTheDocument();
  });

  it('shows the true root cause and the rank it actually fell to', () => {
    render(
      <VerdictBar
        update={realFrame}
        escalation={realFrame.escalation}
        trueRootCause="emailservice"
      />
    );
    expect(screen.getByText('emailservice')).toBeInTheDocument();
    // Documented in docs/demo_incident_selection.md: the true root falls to #3.
    expect(screen.getByText('#3')).toBeInTheDocument();
  });

  it('surfaces the embedding share, the measured signature of a fooled ranking', () => {
    render(
      <VerdictBar
        update={realFrame}
        escalation={realFrame.escalation}
        trueRootCause="emailservice"
      />
    );
    expect(screen.getByText(/embedding 4\.3%/)).toBeInTheDocument();
    expect(screen.getByText(/won on timestamp and graph alone/i)).toBeInTheDocument();
  });

  it('names the signals that actually carried the winner, read from the data', () => {
    render(
      <VerdictBar
        update={realFrame}
        escalation={realFrame.escalation}
        trueRootCause="emailservice"
      />
    );
    // timestamp 49.6% and graph 46.2% clear the 15% floor; embedding at 4.3% does not.
    expect(screen.getByText('timestamp + graph')).toBeInTheDocument();
  });

  it('reports escalation with its real measured latency', () => {
    render(
      <VerdictBar
        update={realFrame}
        escalation={realFrame.escalation}
        trueRootCause="emailservice"
      />
    );
    expect(screen.getByText('ESCALATED')).toBeInTheDocument();
    expect(screen.getByText('4.2s')).toBeInTheDocument();
  });

  it('reports no trigger when routing did not escalate', () => {
    render(
      <VerdictBar update={realFrame} escalation={{ triggered: false }} trueRootCause="emailservice" />
    );
    expect(screen.getByText('no trigger')).toBeInTheDocument();
  });

  it('marks the outcome as injected so the colour vocabulary is driven by data', () => {
    const { container } = render(
      <VerdictBar
        update={realFrame}
        escalation={realFrame.escalation}
        trueRootCause="emailservice"
      />
    );
    expect(container.querySelector('.verdict').dataset.outcome).toBe('injected');
  });

  it('marks the outcome as truth when the top candidate IS the root cause', () => {
    const correct = {
      ...realFrame,
      causal_ranking: [
        { ...realFrame.causal_ranking[0], service: 'emailservice', is_injected: false },
        ...realFrame.causal_ranking.slice(1),
      ],
      truth: { ...realFrame.truth, causal_top1_is_injected: false },
    };
    const { container } = render(
      <VerdictBar update={correct} escalation={null} trueRootCause="emailservice" />
    );
    expect(container.querySelector('.verdict').dataset.outcome).toBe('truth');
    expect(screen.getByText('ranked #1')).toBeInTheDocument();
  });

  it('survives the naive-baseline shape, where two signals are never consulted', () => {
    expect(() =>
      render(<VerdictBar update={naiveShapedFrame} escalation={null} trueRootCause="emailservice" />)
    ).not.toThrow();
    expect(screen.getByText('cartservice')).toBeInTheDocument();
    // Embedding is 100% of the score here, so the "starved" warning must NOT fire.
    expect(screen.queryByText(/won on timestamp and graph alone/i)).not.toBeInTheDocument();
  });

  it('says the root cause is not ranked when it never appears', () => {
    const missing = {
      ...realFrame,
      causal_ranking: realFrame.causal_ranking.filter((r) => r.service !== 'emailservice'),
    };
    render(<VerdictBar update={missing} escalation={null} trueRootCause="emailservice" />);
    expect(screen.getByText('not ranked')).toBeInTheDocument();
  });
});
