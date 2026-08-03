import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import SummaryPanel from '../components/SummaryPanel.jsx';

describe('SummaryPanel', () => {
  it('renders an explicit unavailable state when the adapter is absent', () => {
    render(
      <SummaryPanel
        summary={{
          available: false,
          content: null,
          unavailable_reason:
            'LoRA adapter not yet trained (Phase 4 gap) — no adapter_model.safetensors ' +
            'under incident_summarizer_lora/.',
        }}
      />
    );

    const panel = screen.getByTestId('summary-unavailable');
    expect(panel).toBeInTheDocument();
    expect(panel).toHaveAttribute('data-state', 'unavailable');
    expect(screen.getByText(/Summarization unavailable/i)).toBeInTheDocument();
    expect(screen.getByText(/Phase 4 gap/i)).toBeInTheDocument();
    expect(screen.getByText(/adapter_model\.safetensors/i)).toBeInTheDocument();
  });

  it('does not render placeholder prose that could pass for real output', () => {
    const { container } = render(
      <SummaryPanel
        summary={{ available: false, content: null, unavailable_reason: 'Adapter absent (Phase 4 gap)' }}
      />
    );

    // No summary field labels at all — an empty-but-populated-looking panel is
    // exactly the failure mode this state exists to prevent.
    expect(screen.queryByText(/Suggested next action/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Likely root cause/i)).not.toBeInTheDocument();
    expect(container.textContent.toLowerCase()).not.toContain('lorem');
    // And no spinner that would read as "still loading" forever.
    expect(container.querySelector('.spinner')).toBeNull();
  });

  it('renders the structured summary normally when it is available', () => {
    render(
      <SummaryPanel
        summary={{
          available: true,
          unavailable_reason: null,
          content: {
            what_happened: 'emailservice began returning connection errors.',
            likely_root_cause: 'emailservice',
            suggested_next_action: 'Check emailservice pod health.',
            confidence_framing: 'possible cause, unconfirmed — verify before acting',
          },
        }}
      />
    );

    expect(screen.getByText(/Suggested next action/i)).toBeInTheDocument();
    expect(screen.getByText(/Check emailservice pod health/i)).toBeInTheDocument();
    expect(screen.queryByTestId('summary-unavailable')).not.toBeInTheDocument();
  });
});
