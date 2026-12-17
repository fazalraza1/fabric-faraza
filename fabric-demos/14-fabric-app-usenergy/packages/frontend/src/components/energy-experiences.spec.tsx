import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { act } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { energyIntegrations } from '@/lib/energy-integrations';
import { AskEnergy, BusinessContext, LearningCenter, PowerBIExperience } from './energy-experiences';

const selection = { period: '2026-01', stateCode: 'TX', fuelCode: 'NG' };

describe('energy experiences', () => {
  it('keeps chat disabled before the generated and authorized integration is registered', () => {
    render(<AskEnergy selection={selection} provider={null} />);
    expect(screen.getByRole('button', { name: 'Ask Energy' })).toBeDisabled();
    expect(screen.getByText(/No question is sent/)).toBeInTheDocument();
  });

  it('passes explicit selections to a provider and renders its answer as text', async () => {
    const ask = vi.fn().mockResolvedValue({ text: '<script>not executable</script>' });
    render(<AskEnergy selection={selection} provider={{ ask }} />);
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'Explain the proxy' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask Energy' }));
    await waitFor(() => expect(ask).toHaveBeenCalledWith('Explain the proxy', selection));
    expect(await screen.findByText('<script>not executable</script>')).toBeInTheDocument();
    expect(document.querySelector('script')).toBeNull();
  });

  it('surfaces provider errors without exposing exception content', async () => {
    render(<AskEnergy selection={selection} provider={{ ask: vi.fn().mockRejectedValue(new Error('secret')) }} />);
    fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'Question' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ask Energy' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('could not answer');
    expect(screen.queryByText('secret')).not.toBeInTheDocument();
  });

  it('shows reviewed context honestly when source data is not loaded', () => {
    const onExplore = vi.fn();
    render(<BusinessContext snapshot={null} selection={selection} onExplore={onExplore} />);
    expect(screen.getByText(/not a live ontology traversal/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Explore selected state' }));
    expect(onExplore).toHaveBeenCalledWith('state');
  });

  it('shows configuration rather than inventing a report', () => {
    render(<PowerBIExperience />);
    expect(screen.getByText('Connect a published Power BI report')).toBeInTheDocument();
    expect(document.querySelector('iframe')).toBeNull();
  });

  it('bounds frame loading and does not equate a loaded frame with verified report data', () => {
    const previous = energyIntegrations.report;
    vi.useFakeTimers();
    vi.stubGlobal('location', { protocol: 'https:' });
    energyIntegrations.report = {
      url: 'https://app.powerbi.com/reportEmbed?reportId=11111111-1111-1111-1111-111111111111',
      error: null,
    };
    try {
      render(<PowerBIExperience />);
      act(() => { vi.advanceTimersByTime(30_001); });
      expect(screen.getByRole('status')).toHaveTextContent('has not responded');
      fireEvent.click(screen.getByRole('button', { name: 'Retry report' }));
      fireEvent.load(screen.getByTitle('Energy Intelligence Power BI report'));
      expect(screen.getByRole('status')).toHaveTextContent('does not verify that report data is available');
    } finally {
      energyIntegrations.report = previous;
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }
  });

  it('connects the guided learning journey to application navigation', () => {
    const navigate = vi.fn();
    render(<LearningCenter onNavigate={navigate} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start with a state' }));
    expect(navigate).toHaveBeenCalledWith('state');
    expect(screen.getByRole('heading', { name: 'Contextualize' })).toBeInTheDocument();
  });
});
