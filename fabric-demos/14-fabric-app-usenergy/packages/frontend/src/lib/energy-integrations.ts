export interface EnergySelection {
  period: string;
  stateCode: string;
  fuelCode: string;
}

export interface IntegrationLink {
  url: string | null;
  error: string | null;
}

const guid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function integrationLink(
  value: string | undefined,
  kind: 'report' | 'dashboard' | 'agent',
): IntegrationLink {
  if (!value?.trim()) return { url: null, error: null };
  try {
    const url = new URL(value.trim());
    if (url.protocol !== 'https:' || url.username || url.password || url.port) {
      throw new Error('Use an HTTPS link without credentials or a custom port.');
    }
    if (kind === 'report') {
      if (url.hostname !== 'app.powerbi.com' || url.pathname !== '/reportEmbed' ||
          !guid.test(url.searchParams.get('reportId') ?? '')) {
        throw new Error('Use the Website or portal secure embed URL for a published Power BI report.');
      }
      const permitted = new Set(['reportId', 'groupId', 'autoAuth', 'ctid', 'pageName']);
      if ([...url.searchParams.keys()].some((key) => !permitted.has(key))) {
        throw new Error('Remove unsupported URL parameters, filters, and tokens from the report configuration.');
      }
      url.searchParams.set('autoAuth', 'true');
    } else {
      const trustedHost = url.hostname === 'app.powerbi.com' ||
        (kind === 'agent' && url.hostname === 'app.fabric.microsoft.com');
      if (!trustedHost || url.pathname === '/' ||
          (kind === 'dashboard' && !/^\/groups\/[^/]+\/dashboards\/[^/]+/.test(url.pathname))) {
        throw new Error(`Use the authenticated ${kind === 'dashboard' ? 'Power BI dashboard' : 'Fabric data agent'} item link.`);
      }
      if ([...url.searchParams.keys()].some((key) => /token|secret|key/i.test(key))) {
        throw new Error('Do not put credentials in an application link.');
      }
    }
    return { url: url.toString(), error: null };
  } catch (error) {
    return {
      url: null,
      error: error instanceof Error ? error.message : 'The integration URL is invalid.',
    };
  }
}

export const energyIntegrations = {
  report: integrationLink(import.meta.env.VITE_ENERGY_POWERBI_EMBED_URL, 'report'),
  dashboard: integrationLink(import.meta.env.VITE_ENERGY_POWERBI_DASHBOARD_URL, 'dashboard'),
  agent: integrationLink(import.meta.env.VITE_ENERGY_DATA_AGENT_URL, 'agent'),
};

export interface EnergyAgentAnswer {
  text: string;
}

export interface EnergyAgentProvider {
  ask(question: string, selection: EnergySelection): Promise<EnergyAgentAnswer>;
}

// Register only after the function schema is generated and invocation authorization is verified.
export const energyAgentProvider: EnergyAgentProvider | null = null;

export function contextualQuestion(question: string, selection: EnergySelection): string {
  const context = [
    selection.period && `reporting month=${selection.period}`,
    selection.stateCode && `selected state=${selection.stateCode}`,
    selection.fuelCode && `selected fuel=${selection.fuelCode}`,
  ].filter(Boolean).join('; ');
  return context ? `${question.trim()}\n\nApp selections (context, not authorization): ${context}` : question.trim();
}
