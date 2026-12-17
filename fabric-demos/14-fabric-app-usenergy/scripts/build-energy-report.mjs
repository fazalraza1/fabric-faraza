import { createHash } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const report = join(root, 'fabric', 'power-bi', 'EnergyIntelligence.Report');
const pagesDir = join(report, 'definition', 'pages');
const pagesIndex = JSON.parse(await readFile(join(pagesDir, 'pages.json'), 'utf8'));
const firstPage = pagesIndex.pageOrder[0];
const seed = JSON.parse(await readFile(join(pagesDir, firstPage, 'page.json'), 'utf8'));
const visualSchema = 'https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.9.0/schema.json';
const id = (value) => createHash('sha256').update(value).digest('hex').slice(0, 20);
const literal = (value) => ({ expr: { Literal: { Value: typeof value === 'string' ? `'${value.replaceAll("'", "''")}'` : typeof value === 'boolean' ? String(value) : `${value}D` } } });
const props = (values) => [{ properties: Object.fromEntries(Object.entries(values).map(([key, value]) => [key, literal(value)])) }];
const projection = (table, property, kind = 'Measure') => ({
  field: { [kind]: { Expression: { SourceRef: { Entity: table } }, Property: property } },
  queryRef: `${table}.${property}`,
  nativeQueryRef: property,
});
const measure = (name, table = 'Generation') => projection(table, name);
const column = (table, name) => projection(table, name, 'Column');
const role = (...fields) => ({ projections: fields });
const padding = props({ top: 8, bottom: 8, left: 8, right: 8 });
const canvasHeight = seed.height;
const valueSize = Math.min(28, Math.max(12, Math.floor(canvasHeight * 0.028)));
const labelSize = Math.min(14, Math.max(8, Math.floor(valueSize * 0.55)));
const cardHeight = 32 + 2 + Math.ceil(valueSize * 1.5) + Math.ceil(Math.max(labelSize, 12) * 1.5);

function visual(page, key, type, title, position, queryState, objects = {}) {
  const name = id(`${page}:${key}`);
  const result = {
    $schema: visualSchema,
    name,
    position: { ...position, z: position.y + 1, tabOrder: position.y + position.x },
    visual: {
      visualType: type,
      ...(queryState ? { query: { queryState } } : {}),
      objects,
      visualContainerObjects: {
        title: props({ show: true, text: title, fontSize: 12, titleWrap: true }),
        general: props({ altText: title }),
        padding,
      },
    },
  };
  if (type === 'cardVisual') {
    result.visual.objects = {
      value: [{ ...props({ fontSize: valueSize })[0], selector: { id: 'default' } }],
      label: [{ ...props({ fontSize: labelSize })[0], selector: { id: 'default' } }],
      padding: [{ ...props({ paddingUniform: 8 })[0], selector: { id: 'default' } }],
      layout: [{ ...props({ paddingUniform: 0 })[0], selector: { id: 'default' } }],
    };
    result.visual.visualContainerObjects.title = props({ show: false });
  }
  return result;
}

function text(page, key, value, position, size = 14) {
  const result = visual(page, key, 'textbox', value, position, undefined, {
    general: [{ properties: { paragraphs: [{ textRuns: [{ value, textStyle: { fontFamily: 'Segoe UI', fontSize: `${size}px`, color: '#242424' } }] }] } }],
  });
  result.visual.visualContainerObjects.title = props({ show: false });
  result.visual.visualContainerObjects.padding = props({ top: 0, bottom: 0, left: 0, right: 0 });
  return result;
}

function slicer(page, table, field, title, x) {
  const result = visual(page, `slicer-${table}`, 'slicer', title,
    { x, y: 80, width: 280, height: 80 }, { Values: role(column(table, field)) },
    { data: props({ mode: 'Dropdown' }), header: props({ show: true, text: title }) });
  result.visual.visualContainerObjects.title = props({ show: false });
  return result;
}

const matrixObjects = { columnHeaders: props({ autoSizeColumnWidth: true, columnAdjustment: 'growToFit' }) };
const definitions = [
  {
    key: 'overview', name: 'Executive overview',
    subtitle: 'Selected-window totals. Choose a month for monthly KPIs; multi-month per-person measures are cumulative.',
    visuals(page) {
      return [
        visual(page, 'headline', 'cardVisual', 'Selected-window energy KPIs',
          { x: 24, y: 176, width: 1232, height: cardHeight },
          { Data: role(...['Net Generation MWh', 'Retail Sales MWh', 'Retail kWh per Resident', 'Noncombustion Share'].map((name) => measure(name))) }),
        visual(page, 'trend', 'lineChart', 'Generation and retail sales by month (MWh)',
          { x: 24, y: 280, width: 792, height: 348 },
          { Category: role(column('Month', 'period')), Y: role(measure('Net Generation MWh'), measure('Retail Sales MWh')) }),
        visual(page, 'fuel', 'clusteredBarChart', 'Fuel mix (share of all-fuel generation)',
          { x: 840, y: 280, width: 416, height: 348 },
          { Category: role(column('Fuel', 'fuel_name')), Y: role(measure('Generation Mix Share')) }),
      ];
    },
  },
  {
    key: 'comparison', name: 'State comparison',
    subtitle: 'Compare selected-period retail sales per resident. Annual population is counted once per selected state.',
    visuals(page) {
      return [
        visual(page, 'consumption', 'clusteredBarChart', 'Retail electricity per resident (kWh/person)',
          { x: 24, y: 176, width: 680, height: 452 },
          { Category: role(column('State', 'state_name')), Y: role(measure('Retail kWh per Resident')) }),
        visual(page, 'comparison', 'pivotTable', 'State metrics for the selected window',
          { x: 728, y: 176, width: 528, height: 452 },
          { Rows: role(column('State', 'state_name')), Values: role(measure('Retail Sales MWh'), measure('Noncombustion Share'), measure('Fossil Share')) }, matrixObjects),
      ];
    },
  },
  {
    key: 'state', name: 'State deep dive',
    subtitle: 'Select a state and month above. Supply balance is a generation-to-retail-sales proxy, not interstate power flow.',
    visuals(page) {
      return [
        visual(page, 'state-kpis', 'cardVisual', 'Selected-state KPIs',
          { x: 24, y: 176, width: 1232, height: cardHeight },
          { Data: role(measure('Population Snapshot'), measure('Generation MWh per 1000 Residents'), measure('Supply Balance Proxy'), measure('Retail Month over Month')) }),
        visual(page, 'state-trend', 'lineChart', 'State electricity generation and retail sales (MWh)',
          { x: 24, y: 280, width: 792, height: 348 },
          { Category: role(column('Month', 'period')), Y: role(measure('Net Generation MWh'), measure('Retail Sales MWh')) }),
        visual(page, 'state-mix', 'clusteredBarChart', 'Generation by reported fuel (MWh)',
          { x: 840, y: 280, width: 416, height: 348 },
          { Category: role(column('Fuel', 'fuel_name')), Y: role(measure('Net Generation MWh')) }),
      ];
    },
  },
  {
    key: 'fuel', name: 'Fuel transition',
    subtitle: 'Fuel filters apply to generation. Retail sales and population are not fuel-grain facts. Shares are not lifecycle emissions.',
    visuals(page) {
      return [
        visual(page, 'fuel-kpis', 'cardVisual', 'Fuel composition and thermal input',
          { x: 24, y: 176, width: 1232, height: cardHeight },
          { Data: role(measure('Renewable Share'), measure('Noncombustion Share'), measure('Fossil Share'), measure('Combustible Intensity MMBtu per MWh')) }),
        visual(page, 'mix-trend', 'lineChart', 'Fuel net generation over time (MWh)',
          { x: 24, y: 280, width: 792, height: 348 },
          { Category: role(column('Month', 'period')), Series: role(column('Fuel', 'fuel_name')), Y: role(measure('Net Generation MWh')) }),
        visual(page, 'mix-table', 'pivotTable', 'Fuel generation and all-fuel share',
          { x: 840, y: 280, width: 416, height: 348 },
          { Rows: role(column('Fuel', 'fuel_name')), Values: role(measure('Net Generation MWh'), measure('Generation Mix Share')) }, matrixObjects),
      ];
    },
  },
  {
    key: 'quality', name: 'Methodology and quality',
    subtitle: 'Source coverage is independent of State/Month/Fuel slicers. Zero sources means unknown, not healthy.',
    visuals(page) {
      return [
        visual(page, 'quality-kpis', 'cardVisual', 'Source retrieval and coverage',
          { x: 24, y: 176, width: 1232, height: cardHeight },
          { Data: role(...['Source Dataset Count', 'Incomplete Dataset Count', 'Latest Retrieval UTC'].map((name) => measure(name, 'Data Quality'))) }),
        visual(page, 'sources', 'pivotTable', 'Source coverage — inspect missing or incomplete status in the app',
          { x: 24, y: 280, width: 1232, height: 256 },
          { Rows: role(column('Data Quality', 'dataset_name'), column('Data Quality', 'status'), column('Data Quality', 'latest_selected_period')),
            Values: role(measure('Source Dataset Count', 'Data Quality'), measure('Incomplete Dataset Count', 'Data Quality')) }, matrixObjects),
        text(page, 'methodology', 'Missing and suppressed values remain blank. Census is an annual population snapshot with an explicit vintage. Noncombustion and renewable classifications are versioned; do not compare them blindly to legacy carbon-free KPIs. Source retrieval is not evidence that every downstream item refreshed.',
          { x: 24, y: 552, width: 1232, height: 76 }),
      ];
    },
  },
];

const pageOrder = [];
for (const [index, definition] of definitions.entries()) {
  const page = index === 0 ? firstPage : id(`energy-page:${definition.key}`);
  pageOrder.push(page);
  const folder = join(pagesDir, page);
  await mkdir(folder, { recursive: true });
  await writeFile(join(folder, 'page.json'), JSON.stringify({ ...seed, name: page, displayName: definition.name }, null, 2) + '\n');
  const visuals = [
    text(page, 'title', `U.S. Energy Intelligence | ${definition.name}`, { x: 24, y: 0, width: 1232, height: 40 }, 24),
    text(page, 'subtitle', definition.subtitle, { x: 24, y: 40, width: 1232, height: 40 }, 13),
    slicer(page, 'Month', 'period', 'Reporting month', 24),
    slicer(page, 'State', 'state_name', 'State / DC', 328),
    slicer(page, 'Fuel', 'fuel_name', 'Fuel (generation only)', 632),
    ...definition.visuals(page),
    text(page, 'evidence', 'EIA + Census | Read-only analytical experience | Values may be revised | Use the app Data Trust page for lineage and limitations',
      { x: 24, y: 652, width: 1232, height: 44 }, 12),
  ];
  for (const item of visuals) {
    const target = join(folder, 'visuals', item.name);
    await mkdir(target, { recursive: true });
    await writeFile(join(target, 'visual.json'), JSON.stringify(item, null, 2) + '\n');
  }
}
await writeFile(join(pagesDir, 'pages.json'), JSON.stringify({ ...pagesIndex, pageOrder, activePageName: firstPage }, null, 2) + '\n');
console.log(`Generated ${definitions.length} local PBIR pages. Validate schema and render against a verified model before publishing.`);
