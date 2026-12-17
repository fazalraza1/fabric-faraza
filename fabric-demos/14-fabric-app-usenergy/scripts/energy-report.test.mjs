import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const report = join(root, 'fabric', 'power-bi', 'EnergyIntelligence.Report');
const json = async (path) => JSON.parse(await readFile(path, 'utf8'));

test('every report field resolves to a declared local model object', async () => {
  const binding = await json(join(report, 'definition.pbir'));
  const model = resolve(report, binding.datasetReference.byPath.path);
  const tables = new Map();
  for (const file of await readdir(join(model, 'definition', 'tables'))) {
    if (!file.endsWith('.tmdl')) continue;
    const text = await readFile(join(model, 'definition', 'tables', file), 'utf8');
    const table = /^table (?:'((?:[^']|'')+)'|([^\r\n]+))/m.exec(text);
    assert.ok(table, `Missing table declaration in ${file}`);
    const objects = new Set([...text.matchAll(/^\s+(?:measure|column) (?:'((?:[^']|'')+)'|([^\s=]+))/gm)]
      .map((match) => (match[1] ?? match[2]).replaceAll("''", "'")));
    tables.set((table[1] ?? table[2]).replaceAll("''", "'").trim(), objects);
  }
  const pageIndex = await json(join(report, 'definition', 'pages', 'pages.json'));
  const missing = [];
  for (const page of pageIndex.pageOrder) {
    const folder = join(report, 'definition', 'pages', page, 'visuals');
    for (const visual of await readdir(folder)) {
      const definition = await json(join(folder, visual, 'visual.json'));
      for (const role of Object.values(definition.visual.query?.queryState ?? {})) {
        for (const projection of role.projections ?? []) {
          const field = projection.field.Measure ?? projection.field.Column;
          if (!field) continue;
          const table = field.Expression.SourceRef.Entity;
          if (!tables.get(table)?.has(field.Property)) missing.push(`${table}.${field.Property}`);
        }
      }
    }
  }
  assert.deepEqual(missing, [], 'Report references must stay consistent with the TMDL contract');
});

test('every analytical page has source-bound visuals inside its canvas', async () => {
  const pages = await json(join(report, 'definition', 'pages', 'pages.json'));
  assert.ok(pages.pageOrder.length >= 5);
  for (const id of pages.pageOrder) {
    const folder = join(report, 'definition', 'pages', id);
    const page = await json(join(folder, 'page.json'));
    let analytical = 0;
    for (const visual of await readdir(join(folder, 'visuals'))) {
      const item = await json(join(folder, 'visuals', visual, 'visual.json'));
      const { x, y, width, height } = item.position;
      assert.ok(x >= 0 && y >= 0 && x + width <= page.width && y + height <= page.height, `${page.displayName}: out-of-bounds visual`);
      if (item.visual.query && item.visual.visualType !== 'slicer') analytical += 1;
    }
    assert.ok(analytical >= 2, `${page.displayName} must not be an empty scaffold`);
  }
});
