import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { EnergySnapshot, StateMonthElectricity } from '@/lib/energy-model';
import App from './App';

const fixture = vi.hoisted(() => ({ loadSnapshot: vi.fn() }));
vi.mock('@/lib/energy-provider.registration', () => ({
  energyProviderRegistration: {
    connectorAlias: 'verified-test-connector',
    provider: { loadSnapshot: fixture.loadSnapshot },
  },
}));

function row(stateCode: string, stateName: string, period: string): StateMonthElectricity {
  return {
    stateCode, stateName, period, population: 1000, generationMwh: 50, retailSalesMwh: 40,
    generationMwhPer1000Residents: 50, electricityConsumptionKwhPerPerson: 40,
    carbonFreeSharePct: 20, fossilDependencyPct: 80, supplyBalanceProxy: 1.25,
    retailSalesMomPct: null, retailSalesEightMonthHighMwh: 40, retailSalesEightMonthLowMwh: 40,
    retailSalesStateRank: 1, retailSalesNationalMedianMwh: 40, completenessPct: 100, source: 'Test fixture',
  };
}

const snapshot: EnergySnapshot = {
  stateMonthEnergy: [],
  stateMonthElectricity: ['2026-01', '2026-02'].flatMap((period) => [
    row('CA', 'California', period), row('TX', 'Texas', period),
  ]),
  statePopulation: [],
  nationalMonthSummary: ['2026-01', '2026-02'].map((period) => ({
    period, population: 2000, generationMwh: 100, retailSalesMwh: 80,
    electricityConsumptionKwhPerPerson: 40, carbonFreeSharePct: 20, fossilDependencyPct: 80,
    supplyBalanceProxy: 1.25, retailSalesMomPct: null, reportingJurisdictions: 2,
    expectedJurisdictions: 2, completenessPct: 100, source: 'Test fixture',
  })),
  dataFreshness: [],
};

describe('shared app selections', () => {
  it('preserves month and state when navigating through business context and back', async () => {
    fixture.loadSnapshot.mockResolvedValue(snapshot);
    render(<App />);
    const month = await screen.findByRole('combobox', { name: 'Month' });
    expect(month).toHaveValue('2026-02');
    fireEvent.change(month, { target: { value: '2026-01' } });
    fireEvent.click(screen.getByRole('button', { name: 'State detail' }));
    fireEvent.change(screen.getByRole('combobox', { name: 'State' }), { target: { value: 'TX' } });
    fireEvent.click(screen.getByRole('button', { name: 'Business context' }));
    expect(screen.getByText('Texas · 2026-01')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Explore selected state' }));
    expect(screen.getByRole('combobox', { name: 'Month' })).toHaveValue('2026-01');
    expect(screen.getByRole('combobox', { name: 'State' })).toHaveValue('TX');
  });

  it('keeps new learning experiences available when source loading fails without claiming data is connected', async () => {
    fixture.loadSnapshot.mockRejectedValue(new Error('private upstream details'));
    render(<App />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Gold tables could not be read');
    expect(screen.queryByText('private upstream details')).toBeNull();
    expect(screen.queryByText('GOLD DATA CONNECTED')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Learning center' }));
    expect(screen.getByRole('heading', { name: 'From public data to trusted answers' })).toBeVisible();
    expect(screen.queryByText('Connect the curated Lakehouse before exploring')).toBeNull();
  });
});
