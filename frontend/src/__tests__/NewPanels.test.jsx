import { describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import MetricStrip from '../components/MetricStrip.jsx';
import AlertFeed from '../components/AlertFeed.jsx';
import MarginTrend from '../components/MarginTrend.jsx';
import frames from './fixtures/real_frames.json';

/**
 * The three panels added in the black rebuild. All are driven by data the
 * backend was already streaming and the UI was discarding (`new_alert`,
 * `history`), so every assertion below runs against real captured frames.
 */

describe('MetricStrip', () => {
  it('projects the current frame without recomputing anything', () => {
    const { container } = render(
      <MetricStrip
        update={frames.last}
        escalation={frames.escalation_complete.escalation}
        startInfo={frames.start}
        trueRootCause={frames.start.true_root_cause}
      />
    );
    const strip = within(container.querySelector('.metrics'));

    // Values must equal the frame exactly — the strip is a projection, not a
    // second source of truth that could drift from the panels below.
    expect(strip.getByText(frames.last.causal_ranking[0].service)).toBeInTheDocument();
    expect(strip.getByText(frames.last.confidence.confidence.toFixed(4))).toBeInTheDocument();
    expect(
      strip.getByText(`${frames.last.n_alerts} / ${frames.start.n_alerts_total}`)
    ).toBeInTheDocument();
  });

  it('marks the top-candidate cell as injected when it is an injected alert', () => {
    const { container } = render(
      <MetricStrip update={frames.last} escalation={null} startInfo={frames.start}
                   trueRootCause={frames.start.true_root_cause} />
    );
    expect(frames.last.truth.causal_top1_is_injected).toBe(true);
    expect(container.querySelector('.metrics__cell--injected')).toBeTruthy();
    expect(screen.getByText(/INJECTED — synthetic Phase 5 alert/)).toBeInTheDocument();
  });

  it('calls out committing to an injected alert as the headline failure', () => {
    render(
      <MetricStrip update={frames.last} escalation={null} startInfo={frames.start}
                   trueRootCause={frames.start.true_root_cause} />
    );
    // Real captured state: committed AND wrong.
    expect(frames.last.confidence.low_confidence).toBe(false);
    expect(screen.getByText('COMMIT')).toBeInTheDocument();
    expect(screen.getByText('committed to an injected alert')).toBeInTheDocument();
  });

  it('renders placeholders rather than zeros before any frame arrives', () => {
    const { container } = render(
      <MetricStrip update={null} escalation={null} startInfo={null} trueRootCause={null} />
    );
    // A zero here would be a measurement claim. Em dashes are not.
    expect(container.textContent).not.toMatch(/0\.0000/);
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(3);
  });
});

describe('AlertFeed', () => {
  const alerts = [
    { service: 'emailservice', timestamp: '2024-11-18T04:26:20+00:00', message: 'error rate spike', severity: 'critical', is_injected: false },
    { service: 'redis', timestamp: '2024-11-18T04:26:41+00:00', message: 'connection pool exhausted', severity: 'critical', is_injected: true },
  ];

  it('renders the real alert stream with injected rows marked', () => {
    const { container } = render(<AlertFeed alerts={alerts} total={15} streaming />);
    expect(screen.getByText('emailservice')).toBeInTheDocument();
    expect(screen.getByText('redis')).toBeInTheDocument();
    expect(screen.getByText(/connection pool exhausted/)).toBeInTheDocument();
    expect(container.querySelectorAll('.feed__row--injected')).toHaveLength(1);
    expect(screen.getByText('1 injected')).toBeInTheDocument();
    expect(screen.getByText('2/15')).toBeInTheDocument();
  });

  it('shows wall-clock time parsed from the ISO timestamp', () => {
    render(<AlertFeed alerts={alerts} total={15} />);
    expect(screen.getByText('04:26:20')).toBeInTheDocument();
    expect(screen.getByText('04:26:41')).toBeInTheDocument();
  });

  it('has an explicit empty state', () => {
    render(<AlertFeed alerts={[]} total={15} />);
    expect(screen.getByText('Waiting for the first alert…')).toBeInTheDocument();
  });
});

describe('MarginTrend', () => {
  const history = [frames.first, frames.escalating, frames.last];

  it('plots one point per frame against the real 0.05 gate', () => {
    const { container } = render(<MarginTrend history={history} />);
    const path = container.querySelector('.trend__line');
    expect(path).toBeTruthy();
    // One L command per point after the initial M.
    expect((path.getAttribute('d').match(/L/g) || []).length).toBe(history.length - 1);
    expect(container.querySelector('.trend__gate')).toBeTruthy();
    expect(screen.getByText('0.05')).toBeInTheDocument();
    expect(screen.getByText(`${history.length} frames`)).toBeInTheDocument();
  });

  it('marks frames whose rank-1 was an injected alert', () => {
    const { container } = render(<MarginTrend history={history} />);
    const injectedFrames = history.filter((f) => f.truth.causal_top1_is_injected).length;
    expect(injectedFrames).toBeGreaterThan(0);
    expect(container.querySelectorAll('.trend__mark')).toHaveLength(injectedFrames);
  });

  it('refuses to draw a trend from a single point', () => {
    render(<MarginTrend history={[frames.last]} />);
    expect(screen.getByText(/needs at least two/i)).toBeInTheDocument();
  });

  it('reports the latest margin in the header', () => {
    const { container } = render(<MarginTrend history={history} />);
    const header = within(container.querySelector('.card__header'));
    expect(header.getByText(frames.last.confidence.confidence.toFixed(4))).toBeInTheDocument();
  });
});
