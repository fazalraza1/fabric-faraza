import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { ArrowUpRight, BookOpenCheck, MessageCircle, Network, ShieldCheck } from 'lucide-react';

import type { EnergySnapshot, ExplorerPage } from '@/lib/energy-model';
import {
  energyAgentProvider,
  energyIntegrations,
  type EnergyAgentProvider,
  type EnergySelection,
  type IntegrationLink,
} from '@/lib/energy-integrations';

const lessons = [
  ['Acquire', 'Retrieve EIA and Census data securely. Choose either direct Fabric ingestion or the local ADLS landing route.'],
  ['Curate', 'Run Bronze, Silver, and Gold in order. Verify eight common months and 51 jurisdictions before publishing.'],
  ['Model', 'Create the additive star schema, bind the Direct Lake model, and reconcile DAX against Gold results.'],
  ['Visualize', 'Author the Power BI report and pin executive tiles to a service dashboard. Validate consumer access.'],
  ['Contextualize', 'Bind the reviewed energy ontology to verified sources. Metrics stay owned by the semantic model.'],
  ['Ask', 'Configure and evaluate the Fabric Data Agent before enabling its application-identity function bridge.'],
  ['Operate', 'Schedule the pipeline, test failure paths, review permissions, and rehearse the presenter walkthrough.'],
] as const;

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <article className="rounded-2xl border border-border bg-card p-500">
      <h3 className="mb-300 font-heading text-500 font-semibold">{title}</h3>
      {children}
    </article>
  );
}

function Heading({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="mb-500">
      <p className="mb-200 text-200 font-semibold uppercase tracking-widest text-primary">Energy intelligence</p>
      <h2 className="font-heading text-600 font-bold">{title}</h2>
      <p className="mt-200 max-w-3xl text-300 leading-500 text-muted-foreground">{children}</p>
    </div>
  );
}

function ItemLink({ link, children }: { link: IntegrationLink; children: ReactNode }) {
  if (link.error) return <p role="alert" className="text-300 text-destructive">{link.error}</p>;
  if (!link.url) return null;
  return (
    <a className="inline-flex items-center gap-200 rounded-lg border border-border px-300 py-200 text-300 font-semibold hover:bg-accent"
      href={link.url} target="_blank" rel="noopener noreferrer">
      {children}<ArrowUpRight className="icon-size-200" aria-hidden="true" />
    </a>
  );
}

export function PowerBIExperience() {
  const [frameState, setFrameState] = useState<'loading' | 'loaded' | 'timeout'>('loading');
  const [attempt, setAttempt] = useState(0);
  const report = energyIntegrations.report;
  const secureHost = globalThis.location?.protocol === 'https:';
  useEffect(() => {
    if (!report.url || !secureHost || frameState !== 'loading') return;
    const timer = setTimeout(() => setFrameState('timeout'), 30_000);
    return () => clearTimeout(timer);
  }, [report.url, secureHost, frameState, attempt]);
  return (
    <section>
      <Heading title="Power BI analytics">
        A shared semantic model powers interactive reports and the executive dashboard.
        Power BI independently checks each viewer&apos;s permissions and license.
      </Heading>
      <div className="mb-400 flex flex-wrap gap-300">
        <ItemLink link={report}>Open secure report</ItemLink>
        <ItemLink link={energyIntegrations.dashboard}>Open executive dashboard</ItemLink>
      </div>
      {!report.url ? (
        <Panel title="Connect a published Power BI report">
          {report.error && <p role="alert" className="mb-300 text-destructive">{report.error}</p>}
          <p className="text-300 text-muted-foreground">
            No report is configured. Publish and verify the Energy Intelligence report, then configure its
            Website or portal secure embed URL. No public publish-to-web content is used.
          </p>
        </Panel>
      ) : !secureHost ? (
        <Panel title="Secure embedding requires HTTPS">
          <p className="text-300 text-muted-foreground">
            Open the report using the link above during local HTTP development. Test the embedded experience
            on the approved HTTPS app deployment; signing into this app does not grant Power BI access.
          </p>
        </Panel>
      ) : (
        <Panel title="Interactive energy report">
          <p role="status" className="mb-300 text-300 text-muted-foreground">
            {frameState === 'loading' ? 'Opening the Power BI frame…' :
              frameState === 'timeout' ? 'The frame has not responded. Open the report separately to check access, pop-up settings, and licensing.' :
                'Frame loaded. Complete Power BI sign-in if prompted; frame loading does not verify that report data is available.'}
          </p>
          {frameState === 'timeout' && (
            <button type="button" className="mb-300 rounded-lg border border-border px-300 py-200 hover:bg-accent"
              onClick={() => { setFrameState('loading'); setAttempt((value) => value + 1); }}>Retry report</button>
          )}
          <iframe key={attempt} title="Energy Intelligence Power BI report" src={report.url}
            className="energy-report-frame w-full rounded-lg border border-border"
            allowFullScreen referrerPolicy="strict-origin-when-cross-origin"
            onLoad={() => setFrameState('loaded')} onError={() => setFrameState('timeout')} />
        </Panel>
      )}
      <p className="mt-400 text-200 text-muted-foreground">
        Report slicers are independent of the app filters in this secure-embed release.
        Report permissions and RLS—not URLs or filters—control access. Browser policies may require another sign-in.
      </p>
    </section>
  );
}

const concepts = [
  ['State', 'State code', 'Has electricity observations, fuel-generation observations, and population estimates.'],
  ['Reporting month', 'YYYY-MM', 'Aligns observations to the complete monthly reporting window.'],
  ['Fuel', 'EIA fuel code', 'Classifies the reported fuel; not a power plant or an emissions inventory.'],
  ['Electricity observation', 'State + month', 'Generation, retail sales, coverage, and consumption proxies.'],
  ['Fuel-generation observation', 'State + month + fuel', 'Generation, mix, reported status, and thermal input.'],
  ['Population estimate', 'State + estimate year + vintage', 'Annual reference applied to monthly comparisons; never added across months.'],
  ['Source dataset', 'Source name', 'Provenance, retrieval time, completeness, and reporting period.'],
] as const;

export function BusinessContext({
  snapshot, selection, onExplore,
}: {
  snapshot: EnergySnapshot | null;
  selection: EnergySelection;
  onExplore: (page: ExplorerPage) => void;
}) {
  const population = snapshot?.statePopulation.find((row) => row.stateCode === selection.stateCode);
  const observation = snapshot?.stateMonthElectricity.find(
    (row) => row.stateCode === selection.stateCode && row.period === selection.period,
  );
  return (
    <section>
      <Heading title="Business context & relationships">
        Explore the reviewed ontology design alongside available Gold observations.
        This is a source-mapping view, not a live ontology traversal or a deployed-ontology status indicator.
      </Heading>
      <div className="mb-400 flex items-center gap-300 rounded-xl border border-primary/30 bg-accent p-400 text-300">
        <Network className="icon-size-400 shrink-0" aria-hidden="true" />
        <p>State → observation → reporting month · Fuel → generation observation · State → population estimate</p>
      </div>
      <div className="grid gap-400 lg:grid-cols-2">
        <Panel title="Selected source-backed context">
          {observation ? (
            <dl className="space-y-300 text-300">
              <div><dt className="text-muted-foreground">State / reporting month</dt><dd>{observation.stateName} · {observation.period}</dd></div>
              <div><dt className="text-muted-foreground">Source</dt><dd>{observation.source}</dd></div>
              <div><dt className="text-muted-foreground">Population reference</dt>
                <dd>{population ? `${population.population.toLocaleString()} residents · estimate ${population.estimateYear} · vintage ${population.vintage}` : 'Population metadata unavailable'}</dd></div>
            </dl>
          ) : <p className="text-300 text-muted-foreground">No loaded observation matches the selection. Business definitions below are reviewed metadata, not query results.</p>}
          <div className="mt-400 flex flex-wrap gap-200">
            <button type="button" className="rounded-lg border border-border px-300 py-200 hover:bg-accent" onClick={() => onExplore('state')}>Explore selected state</button>
            <button type="button" className="rounded-lg border border-border px-300 py-200 hover:bg-accent" onClick={() => onExplore('fuel')}>Explore fuel mix</button>
          </div>
        </Panel>
        <Panel title="Meaning before inference">
          <ul className="space-y-300 text-300 text-muted-foreground">
            <li>Retail sales is the electricity-consumption proxy, not a full end-use energy inventory.</li>
            <li>Generation ÷ retail sales does not establish interstate imports or exports.</li>
            <li>Fuel categories do not quantify lifecycle greenhouse-gas emissions.</li>
            <li>Trusted DAX measures remain owned by the semantic model; ontology adds context and source mappings.</li>
          </ul>
        </Panel>
      </div>
      <div className="mt-400 overflow-auto rounded-2xl border border-border bg-card">
        <table className="w-full text-left text-300">
          <caption className="p-400 text-left font-semibold">Reviewed entity design — Fabric IQ ontology preview</caption>
          <thead className="bg-muted"><tr>{['Entity', 'Identity / grain', 'Business relationship'].map((label) => <th key={label} scope="col" className="p-300">{label}</th>)}</tr></thead>
          <tbody>{concepts.map(([name, key, meaning]) => (
            <tr key={name} className="border-t border-border"><th scope="row" className="p-300 font-medium">{name}</th><td className="p-300">{key}</td><td className="p-300 text-muted-foreground">{meaning}</td></tr>
          ))}</tbody>
        </table>
      </div>
    </section>
  );
}

export function AskEnergy({
  selection, provider = energyAgentProvider,
}: { selection: EnergySelection; provider?: EnergyAgentProvider | null }) {
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const generation = useRef(0);
  useEffect(() => () => { generation.current += 1; }, []);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!provider || pending.current || !question.trim()) return;
    const current = generation.current;
    pending.current = true;
    setBusy(true);
    setError(null);
    setAnswer(null);
    try {
      const result = await provider.ask(question.trim(), selection);
      if (generation.current === current) {
        if (!result.text.trim()) setError('The agent returned no answer. Try a more specific question.');
        else setAnswer(result.text);
      }
    } catch {
      if (generation.current === current) setError('The agent could not answer. Check function configuration, invocation permissions, source access, and timeout status.');
    } finally {
      pending.current = false;
      if (generation.current === current) setBusy(false);
    }
  }
  return (
    <section>
      <Heading title="Ask Energy">
        Ask read-only questions about governed energy data. Answers must be checked against the reporting period,
        units, source evidence, and known limitations.
      </Heading>
      <div className="mb-400 flex flex-wrap gap-200">
        <ItemLink link={energyIntegrations.agent}>Open published Fabric Data Agent</ItemLink>
      </div>
      {!provider && (
        <div role="status" className="mb-400 rounded-xl border border-warning bg-card p-400 text-300">
          In-app chat is not connected. The server-side transport is provided, but function type generation,
          a verified published agent endpoint, and an invocation-authorization review are required before enabling it.
          No question is sent while chat is disconnected.
        </div>
      )}
      <Panel title="Ask a grounded question">
        <p className="mb-300 text-200 text-muted-foreground">
          Selection context: {selection.stateCode || 'no state'} · {selection.period || 'no month'} · {selection.fuelCode || 'no fuel'}.
          These selections are context, not security filters.
        </p>
        <div className="mb-400 flex flex-wrap gap-200">
          {['Which states have the highest electricity consumption per person in the latest complete month?',
            'Explain why generation above retail sales does not prove electricity exports.',
            'Which datasets are incomplete?'].map((suggestion) => (
            <button type="button" key={suggestion} className="rounded-lg border border-border px-300 py-200 text-left text-200 hover:bg-accent disabled:opacity-50"
              disabled={busy} onClick={() => setQuestion(suggestion)}>{suggestion}</button>
          ))}
        </div>
        <form onSubmit={submit}>
          <label htmlFor="energy-question" className="mb-200 block text-300 font-semibold">Your question</label>
          <textarea id="energy-question" className="input min-h-32 w-full" value={question} maxLength={2000}
            onChange={(event) => setQuestion(event.target.value)} disabled={busy} />
          <button type="submit" disabled={!provider || busy || !question.trim()}
            className="mt-300 inline-flex items-center gap-200 rounded-lg bg-primary px-400 py-300 font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50">
            <MessageCircle className="icon-size-300" aria-hidden="true" />{busy ? 'Asking…' : 'Ask Energy'}
          </button>
        </form>
        {busy && <p role="status" className="mt-300 text-300">The agent is querying governed sources. This may take several minutes; do not resubmit.</p>}
        {error && <p role="alert" className="mt-300 text-300 text-destructive">{error}</p>}
        {answer && <div role="status" className="mt-400 whitespace-pre-wrap rounded-xl bg-muted p-400 text-300">{answer}</div>}
      </Panel>
      <p className="mt-400 flex items-start gap-200 text-200 text-muted-foreground">
        <ShieldCheck className="icon-size-300 shrink-0" aria-hidden="true" />
        The proposed function bridge uses the app identity, not automatic per-user Power BI RLS.
        Only authorized demo audiences may use it after access is reviewed. Conversations are not saved.
      </p>
    </section>
  );
}

export function LearningCenter({ onNavigate }: { onNavigate: (page: ExplorerPage) => void }) {
  return (
    <section>
      <Heading title="From public data to trusted answers">
        Seven connected labs explain how the application, analytical model, reports, ontology, and agent fit together.
        These are learning steps, not indicators of completed deployment.
      </Heading>
      <div className="mb-500 rounded-2xl border border-primary/30 bg-accent p-500">
        <BookOpenCheck className="mb-300 icon-size-500 text-primary" aria-hidden="true" />
        <h3 className="font-heading text-500 font-semibold">Follow the evidence</h3>
        <p className="mt-200 text-300">Explore a state → compare the Power BI report → inspect business context → ask a question → verify data trust.</p>
        <div className="mt-400 flex flex-wrap gap-200">
          {([['state', 'Start with a state'], ['powerbi', 'Power BI'], ['context', 'Business context'], ['ask', 'Ask Energy'], ['methodology', 'Data trust']] as const).map(([page, label]) => (
            <button key={page} type="button" className="rounded-lg border border-border bg-card px-300 py-200 text-300 hover:bg-accent"
              onClick={() => onNavigate(page)}>{label}</button>
          ))}
        </div>
      </div>
      <ol className="grid gap-400 md:grid-cols-2">
        {lessons.map(([title, detail], index) => (
          <li key={title} className="rounded-2xl border border-border bg-card p-500">
            <p className="text-200 font-semibold uppercase tracking-widest text-primary">Lab 0{index + 1}</p>
            <h3 className="mt-200 font-heading text-500 font-semibold">{title}</h3>
            <p className="mt-200 text-300 leading-500 text-muted-foreground">{detail}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}
