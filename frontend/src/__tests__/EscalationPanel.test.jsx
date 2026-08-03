import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import EscalationPanel from '../components/EscalationPanel.jsx';

describe('EscalationPanel', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('ticks the latency counter over time rather than jumping instantly', () => {
    const startedAt = Date.now() / 1000;
    render(
      <EscalationPanel
        escalation={{
          triggered: true,
          trigger_reason: 'embedding_signal_absent',
          escalation_started_at: startedAt,
          escalation_latency_ms: null,
          escalation_result: null,
          large_model: 'llama3.2:3b',
        }}
      />
    );

    const timer = screen.getByTestId('escalation-timer');
    const readAt = () => parseFloat(timer.textContent);

    expect(readAt()).toBeLessThan(0.5);

    act(() => vi.advanceTimersByTime(2000));
    const afterTwo = readAt();
    expect(afterTwo).toBeGreaterThanOrEqual(1.8);

    act(() => vi.advanceTimersByTime(4000));
    const afterSix = readAt();
    expect(afterSix).toBeGreaterThan(afterTwo);
    // Phase 6 measured a 6.6-7.9s p50, so the counter must still be running
    // this far in — a spinner or a frozen value would be a misrepresentation.
    expect(afterSix).toBeGreaterThanOrEqual(5.8);
    expect(screen.getByText(/consulting llama3\.2:3b/i)).toBeInTheDocument();
  });

  it('shows the measured latency once the call returns, and stops ticking', () => {
    render(
      <EscalationPanel
        escalation={{
          triggered: true,
          trigger_reason: 'embedding_signal_absent',
          escalation_started_at: Date.now() / 1000 - 7,
          escalation_latency_ms: 7123.4,
          escalation_result: { analysis: { summary: 'second opinion text' } },
          large_model: 'llama3.2:3b',
          fast_path_snapshot: {
            top1_service: 'redis',
            top1_is_injected: true,
            final_score: 0.6421,
            confidence: { confidence: 0.31, low_confidence: false },
          },
        }}
      />
    );

    const timer = screen.getByTestId('escalation-timer');
    expect(timer.textContent).toMatch(/7\.1s/);
    expect(screen.getByText(/measured latency \(7123 ms\)/i)).toBeInTheDocument();

    const frozen = timer.textContent;
    act(() => vi.advanceTimersByTime(3000));
    expect(timer.textContent).toBe(frozen);

    // The fast path's wrong answer is shown alongside the second opinion.
    expect(screen.getByText('redis')).toBeInTheDocument();
    expect(screen.getByText(/INJECTED ALERT/i)).toBeInTheDocument();
    // And the second opinion is labelled unvalidated, never as a correction.
    expect(screen.getByText(/Unvalidated/i)).toBeInTheDocument();
  });

  it('only names triggers that are actually load-bearing', () => {
    const { container } = render(
      <EscalationPanel
        escalation={{
          triggered: true,
          trigger_reason: 'embedding_signal_absent',
          escalation_started_at: Date.now() / 1000,
          escalation_latency_ms: null,
          large_model: 'llama3.2:3b',
        }}
      />
    );

    expect(screen.getByText(/embedding_signal_absent/)).toBeInTheDocument();

    // The dead indicators must never appear as trigger IDENTIFIERS. Note the
    // panel's prose does legitimately contain the word "flapping" — it cites
    // the measurement "catches 8/8 flapping-fooled incidents" — so asserting on
    // the bare word would fail on a correct citation. What must never appear is
    // a dead indicator presented as a thing that fired.
    const text = container.textContent;
    for (const dead of [
      'structural_flapping_signature',
      'graph_position_contradiction',
      'single_signal_dominance',
    ]) {
      expect(text).not.toContain(dead);
    }
  });

  it('flags unusable escalation output instead of showing a tidy empty box', () => {
    // Observed live: llama3.2:3b returned exactly this — every field empty with
    // a parse error. Rendered plainly it would read as "reviewed, no concerns".
    render(
      <EscalationPanel
        escalation={{
          triggered: true,
          trigger_reason: 'embedding_signal_absent',
          escalation_started_at: Date.now() / 1000 - 21,
          escalation_latency_ms: 21250,
          large_model: 'llama3.2:3b',
          escalation_result: {
            analysis: {
              what_broke: '',
              blast_radius: '',
              suggested_next_action: '',
              confidence_framing: '',
              _parse_error: 'no JSON object in output',
            },
          },
        }}
      />
    );

    expect(screen.getByTestId('escalation-unparseable')).toBeInTheDocument();
    expect(screen.getByText(/Escalation output unusable/i)).toBeInTheDocument();
    // Appears twice by design: once in the explanation, once in the raw payload
    // dump beneath it. Both are wanted — the explanation for a viewer, the raw
    // JSON so nobody has to take the explanation on trust.
    expect(screen.getAllByText(/no JSON object in output/i).length).toBeGreaterThanOrEqual(1);
    // The measured latency is still reported — an unusable answer still cost
    // 21 seconds, and hiding that would understate the escalation path's price.
    expect(screen.getByText(/measured latency \(21250 ms\)/i)).toBeInTheDocument();
  });

  it('renders a genuine second opinion without the unusable banner', () => {
    render(
      <EscalationPanel
        escalation={{
          triggered: true,
          trigger_reason: 'embedding_signal_absent',
          escalation_started_at: Date.now() / 1000 - 7,
          escalation_latency_ms: 7000,
          large_model: 'llama3.2:3b',
          escalation_result: {
            analysis: { what_broke: 'emailservice stopped responding', blast_radius: 'checkout' },
          },
        }}
      />
    );

    expect(screen.queryByTestId('escalation-unparseable')).not.toBeInTheDocument();
    expect(screen.getByText(/emailservice stopped responding/)).toBeInTheDocument();
  });

  it('says plainly when no trigger has fired', () => {
    render(<EscalationPanel escalation={{ triggered: false, trigger_reason: null }} />);
    expect(screen.getByText(/No live trigger fired/i)).toBeInTheDocument();
  });
});
