//-----------------------------------------------------------------------
// <copyright company="Microsoft Corporation">
//        Copyright (c) Microsoft Corporation.  All rights reserved.
//        Licensed under the MIT license. See LICENSE file in the project root for full license information.
// </copyright>
//-----------------------------------------------------------------------

import { fireEvent, render, screen } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import type { InteractionEvent } from '@microsoft/fabric-visuals-core';

vi.mock('@/components/useCrud', () => ({
  useCrud: () => ({ items: [] }),
}));

vi.mock('@microsoft/fabric-visuals/embeddable', () => ({
  useCssTheme: () => ({}),
  EmbeddableVegaVisual: ({ spec, onInteraction }: {
    spec: { description: string };
    onInteraction?: (events: InteractionEvent[]) => void;
  }) => (
    <div role="img" aria-label={spec.description}>
      <button type="button" onClick={() => onInteraction?.([{
        action: 'select',
        selections: [{ predicates: [{ type: 'set', name: 'region', values: ['Texas'] }] }],
      }])}>Select Texas</button>
      <button type="button" onClick={() => onInteraction?.([{ action: 'clear' }])}>
        Clear selection
      </button>
    </div>
  ),
}));

import App from '@/App';

describe('App', () => {
  it('renders without throwing', () => {
    expect(() => render(<App />)).not.toThrow();
  });

  it('mounts content into the document', () => {
    render(<App />);
    expect(document.body).not.toBeEmptyDOMElement();
  });

  it.each([
    ['Executive overview', 'Synthetic resilience risk by region'],
    ['Energy conditions', 'Synthetic monthly electricity demand trend'],
  ])('uses the CSP-safe chart renderer on %s', (page, description) => {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: page }));
    expect(screen.getByRole('img', { name: description })).toBeInTheDocument();
  });

  it('opens regional detail when a chart emits a region set predicate', () => {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'Select Texas' }));
    expect(screen.getByRole('heading', { name: 'Regional risk' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Texas' })).toBeVisible();
  });

  it('does not navigate on a cleared chart selection', () => {
    render(<App />);
    fireEvent.click(screen.getByRole('button', { name: 'Clear selection' }));
    expect(screen.getByRole('heading', { name: 'Executive overview' })).toBeVisible();
  });
});
