//-----------------------------------------------------------------------
// <copyright company="Microsoft Corporation">
//        Copyright (c) Microsoft Corporation.  All rights reserved.
//        Licensed under the MIT license. See LICENSE file in the project root for full license information.
// </copyright>
//-----------------------------------------------------------------------

import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, it, expect, vi } from 'vitest';

import App from '@/App';
import type { EnergySnapshot } from '@/lib/energy-model';

const { loadSnapshot, registration } = vi.hoisted(() => ({
  loadSnapshot: vi.fn<() => Promise<EnergySnapshot>>(),
  registration: { configured: false },
}));

vi.mock('@microsoft/fabric-visuals/embeddable', () => ({
  useCssTheme: () => ({}),
  EmbeddableVegaVisual: ({ spec }: { spec: { description: string } }) => (
    <div role="img" aria-label={spec.description} />
  ),
}));

vi.mock('@/lib/energy-provider.registration', () => ({
  get energyProviderRegistration() {
    return registration.configured
      ? {
          connectorAlias: 'stateenergylakehouse',
          provider: { loadSnapshot },
        }
      : { connectorAlias: null, provider: null };
  },
}));

beforeEach(() => {
  registration.configured = false;
  loadSnapshot.mockReset();
});

const chartSnapshot: EnergySnapshot = {
  stateMonthEnergy: [],
  stateMonthElectricity: [{
    period: '2026-07',
    stateCode: 'AL',
    stateName: 'Alabama',
    population: 100,
    generationMwh: 20,
    retailSalesMwh: 10,
    generationMwhPer1000Residents: 200,
    electricityConsumptionKwhPerPerson: 100,
    carbonFreeSharePct: 50,
    fossilDependencyPct: 50,
    supplyBalanceProxy: 2,
    retailSalesMomPct: null,
    retailSalesEightMonthHighMwh: 10,
    retailSalesEightMonthLowMwh: 10,
    retailSalesStateRank: 1,
    retailSalesNationalMedianMwh: 10,
    completenessPct: 100,
    source: 'Test fixture',
  }],
  statePopulation: [],
  nationalMonthSummary: [{
    period: '2026-07',
    population: 100,
    generationMwh: 20,
    retailSalesMwh: 10,
    electricityConsumptionKwhPerPerson: 100,
    carbonFreeSharePct: 50,
    fossilDependencyPct: 50,
    supplyBalanceProxy: 2,
    retailSalesMomPct: null,
    reportingJurisdictions: 1,
    expectedJurisdictions: 1,
    completenessPct: 100,
    source: 'Test fixture',
  }],
  dataFreshness: [],
};

describe('App', () => {
  it('renders without throwing', () => {
    expect(() => render(<App />)).not.toThrow();
  });

  it('mounts content into the document', () => {
    render(<App />);
    expect(document.body).not.toBeEmptyDOMElement();
  });

  it('renders an honest setup state when connector metadata is absent', () => {
    render(<App />);
    expect(screen.getByText('Connect the curated Lakehouse before exploring')).toBeInTheDocument();
    expect(screen.getByText(/No sample values are shown/)).toBeInTheDocument();
    expect(screen.queryByText(/synthetic demo data/i)).not.toBeInTheDocument();
  });

  it.each([
    ['8-month trends', 'Eight-month national electricity retail sales trend'],
    ['State comparison', 'State electricity consumption per person'],
    ['Fuel detail', 'Generation mix by fuel'],
  ])('uses the CSP-safe renderer for %s', async (page, description) => {
    registration.configured = true;
    loadSnapshot.mockResolvedValue(chartSnapshot);
    render(<App />);
    await screen.findByText('A comparable view across every state and DC');

    fireEvent.click(screen.getByRole('button', { name: page }));

    expect(screen.getByRole('img', { name: description })).toBeInTheDocument();
  });
});
