import { describe, expect, it } from 'vitest';
import { contextualQuestion, integrationLink } from './energy-integrations';

describe('energy integration links', () => {
  it('only accepts secure Power BI report embedding, without credentials or public sharing', () => {
    const report = 'https://app.powerbi.com/reportEmbed?reportId=11111111-1111-1111-1111-111111111111';
    expect(integrationLink(report, 'report').url).toContain('autoAuth=true');
    for (const url of [
      'https://app.powerbi.com/view?r=public',
      report + '&access_token=secret',
      report + '&filter=Unexpected/Column',
      report.replace('app.powerbi.com', 'app.powerbi.com.evil.test'),
      report.replace('https:', 'http:'),
      report.replace('https://', 'https://user:secret@'),
    ]) expect(integrationLink(url, 'report').error).toBeTruthy();
  });

  it('distinguishes missing configuration from malformed links', () => {
    expect(integrationLink('', 'dashboard')).toEqual({ url: null, error: null });
    expect(integrationLink('not a url', 'dashboard').error).toBeTruthy();
    expect(integrationLink('https://app.powerbi.com/groups/me/dashboards/test', 'dashboard').url).toBeTruthy();
    expect(integrationLink('https://example.com/agent', 'agent').error).toBeTruthy();
  });

  it('accepts data-agent item links in both official portals without broadening dashboard access', () => {
    const path = '/groups/11111111-1111-1111-1111-111111111111/aiskills/22222222-2222-2222-2222-222222222222';
    for (const host of ['app.fabric.microsoft.com', 'app.powerbi.com']) {
      expect(integrationLink(`https://${host}${path}`, 'agent').error).toBeNull();
      expect(integrationLink(`https://${host}.evil.test${path}`, 'agent').error).toBeTruthy();
      expect(integrationLink(`https://user:secret@${host}${path}`, 'agent').error).toBeTruthy();
    }
    expect(integrationLink('https://app.fabric.microsoft.com/groups/me/dashboards/test', 'dashboard').error)
      .toBeTruthy();
  });

  it('labels current app selections as context rather than authorization', () => {
    expect(contextualQuestion('Explain this', { period: '2026-01', stateCode: 'TX', fuelCode: 'NG' }))
      .toContain('context, not authorization');
    expect(contextualQuestion(' Explain this ', { period: '', stateCode: '', fuelCode: '' })).toBe('Explain this');
  });
});
