# Demo14 analytical foundation — local, unbound authoring assets

**The checked-in assets are portable, not an environment binding.** No item IDs, credentials, permissions, model binding,
refresh schedule, REST deployment envelope, or fabricated source connection is supplied.
The TMDL folder is an intentionally **incomplete, unbound authoring template**:
eight tables, typed source-column mappings, eight relationships, and explicit DAX measures.
It has **no partitions or data-source expression** and is not a ready-to-import PBIP
project. Do not send it directly to `createItem`/`updateDefinition`.

A bound Direct Lake deployment has been refreshed and verified in the approved pilot:
all 28 measures executed, all 5,712 state/month/fuel combinations were checked
(3,909 reported values and 1,803 null values), and 99 negative pumped-storage values
were preserved. Reported totals reconcile across the eight-month window, and population
is not multiplied by the number of months. These are pilot validation results, not
hard-coded source counts or a substitute for validating a new deployment.

## Reproduce and check locally

From the project directory, with existing Python (stdlib only):

```powershell
python scripts/build_energy_notebooks.py
python -m unittest discover -s scripts -p test_energy_assets.py -v
```

The generator is the source of truth for the five notebooks, TMDL, binding plan,
schema contract, and pipeline authoring plan. It does not execute notebooks, contact
Fabric, or write remotely. Existing notebook outputs were verified to match their
generator before modification. Tests verify reproducibility, Python cell syntax,
configuration validation, fuel reconciliation, schema/DAX-reference contracts, and
dependency ordering. They **do not** deserialize TMDL with Microsoft TOM, execute DAX,
run Spark/Delta, or prove service compatibility; no such tooling is installed by these assets.

## Physical schema for ontology/app authors

All seven tables are **new** schema-enabled Lakehouse Delta tables under `gold`;
the exact typed columns are also in `schema-contract.json`.

| Table | Grain/key | Other columns |
|---|---|---|
| `dim_state` | `state_code` string | `state_name`, `census_state_fips` strings (50 states + DC) |
| `dim_month` | `month_key` int, YYYYMM | `period` string YYYY-MM, `month_start` date, `year`, `month_number` ints |
| `dim_fuel` | `fuel_code` string | `fuel_name`, `fuel_group`, `classification_version` strings; `is_renewable`, `is_noncombustion`, `is_fossil`, `is_combustible`, `is_storage` booleans |
| `fact_generation` | `month_key`, `state_code`, `fuel_code` | `generation_mwh`, `consumption_mmbtu` doubles; `generation_status`, `source_units_json`, `source_url`, `batch_id` strings; `ingested_at_utc` timestamp |
| `fact_generation_totals` | `month_key`, `state_code` | Reported EIA ALL generation; expected/reported fuel counts; observed component sum, reconciliation delta/status; source provenance |
| `fact_retail_sales` | `month_key`, `state_code` | `retail_sales_mwh` double; `retail_sales_status`, `source_units_json`, `source_url`, `batch_id` strings; `ingested_at_utc` timestamp |
| `fact_population` | `state_code`, `estimate_year` int, `vintage` string | `population` long; `source_url`, `batch_id` strings; `ingested_at_utc` timestamp |

Dimension-to-fact relationships are one-to-many, single direction. State relates to
all four facts; Month to generation, reported generation totals, and retail; Fuel only to generation.
**No fact-to-fact relationship; no Month-to-Population relationship.** Do not join
population onto fuel rows and sum it. Physical fact keys remain hidden in the model;
State's `state_name` and Fuel's `fuel_name` are the browsing attributes.

The five existing serving tables remain separate and are not rewritten by notebook 04:
`gold_state_month_energy`, `gold_state_month_electricity`, `gold_state_population`,
`gold_national_month_summary`, `gold_data_freshness` (all under `gold`).
Their legacy `fuel_category` / carbon-free aggregates are **not** the classification
authority for this new model. In particular, legacy classification includes biomass
and pumped storage in carbon-free; notebook 04 deliberately does not.

## Sources, provenance, and fuel policy

* EIA operational data: sector 99 (all electric power sectors), monthly state/fuel
  generation in **MWh**, consumption for electricity generation in **MMBtu**.
* EIA retail sales: sector ALL, **MWh**; a demand proxy, not total electricity use.
* Census PEP: explicit annual population estimate snapshot, **persons**.
  Facts retain batch ID, public source URL (without API keys), retrieval timestamp,
  and EIA source-unit JSON. Census URL identifies vintage/dataset; estimate year
  and vintage are retained explicitly. Original variable/config is in Bronze metadata.

Silver retains source-scale numeric values and the raw row-level unit labels.
Both Gold notebooks normalize generation and retail sales to MWh, and fuel input
to MMBtu, using an explicit shared conversion policy. In particular,
`thousand megawatthours` and `million kilowatt hours` multiply by 1,000;
`million MMBtu` multiplies by 1,000,000. Already normalized MWh/MMBtu values
remain unchanged. Missing or incompatible units on a nonnull value fail closed;
optional all-null fuel input remains null. Do not normalize Silver independently
without changing both downstream consumers: that would double-scale the data.
The existing serving tables take state generation from EIA's reported `ALL`
row, rather than summing overlapping fuel totals/subtypes. The additive star
stores that total separately rather than reconstructing it from incomplete fuel rows.

Policy `demo14-operational-v1` chooses **one disjoint bucket level**:
`COW PEL PC NG OOG NUC HYC HPS WND SUN GEO WWW WAS OTH`.
`COW` includes all coal products: do not add `COL`, waste-coal, or coal subtypes.
Solar `SUN` is utility-scale: do not add estimated `DPV`, `TPV`, `TSN` or solar
subtypes. Exclude overlapping ALL/REN/AOR/FOS/PET/NGO and other subtypes from facts.
The full known-code inventory was checked against EIA's public facet endpoint;
unknown codes fail closed pending policy review.

* Renewable: HYC, WND, SUN, GEO, WWW, WAS.
* Noncombustion primary generation: NUC, HYC, WND, SUN, GEO.
* Fossil/combustible: COW, PEL, PC, NG, OOG; WWW/WAS are also combustible.
* HPS: **storage**, signed net MWh, not primary renewable or zero-carbon generation.
* OTH: unclassified, not silently fossil/renewable/noncombustion.

These are analytical classifications, not measured emissions or a guarantee
of zero greenhouse gases. **Noncombustion does not mean zero operational emissions**:
geothermal can release naturally occurring gases and hydro reservoirs can emit gases.
Biomass combustion is not assumed carbon-free. Net shares
can exceed 100% or be negative when storage net generation is negative; do not clamp.
The approved missing-data policy preserves missing and suppressed fuel generation
as null. Absent state/month/fuel combinations are explicit null rows with status
`absent`, not inferred zeroes. Their batch/source provenance comes from that
state/month's reported ALL row; no fuel-specific observation is invented.
`fact_generation_totals` records expected/reported fuel counts, the sum of known
components, and the difference from reported ALL as a diagnostic, never residual
generation. Entirely unknown components have a null observed sum and delta.
Only fully reported component sets must reconcile within
max(1 MWh, 0.1% of abs(ALL)); mismatches still fail before publication.
Incomplete sets are labeled `incomplete`, never `reconciled`.

Fuel-value coverage is zero percent when expected rows exist but none have a reported
value; it is blank when there are no expected rows. The zero describes observation
coverage, never imputed energy. The same distinction applies to combustible-input
coverage.

Reported ALL and retail values remain mandatory. Unsupported units, unknown codes,
duplicates, orphan keys, nonfinite values, value/status mismatches, invalid population,
mixed batches/snapshots, unequal/nonconsecutive windows, and incomplete 51-jurisdiction
coverage still fail before publication. Missing fuel-input Btu stays null.

## Data Quality — existing serving-table source, disconnected

The eighth model table, **`Data Quality`**, maps to existing
`gold.gold_data_freshness`; it adds **no physical table or serving-schema change**.
Its exact source types were checked against `freshness_schema` in the Gold generator:

| Columns | Spark → TMDL type |
|---|---|
| `dataset_name`, `source`, `latest_available_period`, `latest_selected_period`, `earliest_selected_period`, `status`, `notes` | string → string |
| `retrieved_at_utc` | timestamp → dateTime |
| `expected_jurisdictions`, `actual_jurisdictions` | int → int64 |
| `completeness_pct` | double → double |

Grain is one dataset row per overwritten Gold freshness snapshot. **No relationships**
to State, Month, Fuel, or the facts: these are dataset-level metadata, not
state-/month-filtered health measures. All three measures are hosted on `Data Quality`:

* **`Source Dataset Count`**: distinct dataset names in the current quality-table filter
  context; zero for no rows. Not a hard-coded expected-source count.
* **`Incomplete Dataset Count`**: those distinct datasets whose `status` is not
  `"complete"`, including blank/unrecognized status; preserves quality-table filters.
* **`Latest Retrieval UTC`**: maximum `retrieved_at_utc` in that context, formatted
  `yyyy-MM-dd HH:mm:ss "UTC"`; BLANK when there are no timestamps.

Use dataset/status slicers and a detail table showing the period, counts, completeness,
status, and notes. Common Month/State/Fuel slicers intentionally do **not** affect it.
No rows means **unknown/no snapshot**, not healthy: display the source count and blank
retrieval alongside incomplete count. Latest retrieval is the newest source timestamp,
not proof that every source is current; inspect rows to detect older sources.
Existing `completeness_pct` measures **jurisdiction coverage**, not value-level
completeness, reconciliation, source correctness, or pipeline success. Population is
an annual snapshot and its `latest_available_period` is intentionally null; its note
states that one annual estimate is applied to monthly periods.
Freshness is written by notebook 03, before notebook 04 checks/publication; it is
**not a star-publication or Spark runtime health signal**. A prior snapshot can remain
after a failed refresh. There is no fabricated freshness threshold or success flag.

Like the rest of the model, this is a source-mapped **unbound template**:
verify the existing physical table at the approved target and author real partitions
before deployment. The local tests verify mapping/types/DAX references, not engine execution.

## Census configuration (baseline preserved)

The loader supports:

```powershell
# Example only: same verified baseline, not a deployment command.
python scripts/ingest_energy_once.py --help
# Relevant options:
# --census-vintage 2021 --census-estimate-year 2021 --census-dataset pep/population
```

Equivalent environment defaults: `USENERGY_CENSUS_VINTAGE`,
`USENERGY_CENSUS_ESTIMATE_YEAR`, `USENERGY_CENSUS_DATASET`.
Direct notebook 01 exposes `census_vintage`, `census_estimate_year`,
`census_dataset`. Both paths use the **same embedded stdlib validation functions**.
Default stays `2021 / pep/population / POP_2021`, whose official variables metadata
was verified during authoring. No newer dataset or population value is claimed verified.

Each run verifies `variables.json` says the requested `POP_<estimate_year>` is
integer population for that year, validates exactly the 50 states and DC (excludes
Puerto Rico), and requires positive integer population. Vintage/year must be valid,
estimate year cannot exceed vintage, and dataset is a validated relative path.
Not every new vintage exists at the old endpoint. Datasets with a different variable
convention are intentionally unsupported until reviewed; never guess a replacement.
Bronze metadata and landing manifest retain full config. Silver reads estimate year
from metadata, falling back to the original `POP_<year>` variable for old batches.
Gold source labels now derive from the snapshot rather than a hard-coded 2021 label.

## Measure behavior

* With no Fuel filter, **Net Generation MWh** uses the separately reported ALL total.
  With a Fuel filter it uses **Complete Fuel Generation MWh**, returning BLANK
  unless every expected selected fuel value is reported. Generation mix uses this
  completeness-guarded numerator even without a Fuel filter.
* **Fuel Generation Coverage** is reported values / expected state-month-fuel rows;
  reported zeroes count as present. **Missing Fuel Value Count** counts nulls.
  These measures respond to State/Month/Fuel filters, unlike dataset freshness.
  They must accompany fuel charts and shares. Never interpret BLANK as zero.
* Ratios are ratios of sums, not averages of row percentages. Shares use net
  all-fuel generation under the current state/month filters; Fuel filters are removed
  only for the denominator. Nonpositive denominators return BLANK.
* Population is a **single annual snapshot**, once per selected state, invariant under
  month/fuel filters. Ambiguous year/vintage returns BLANK. Per-resident results over
  multiple selected months are cumulative for those months, not annualized estimates.
  The baseline population can be materially older than the EIA window; display vintage.
* Combustible intensity requires **Combustible Input Coverage** of 100%, then uses
  matched rows with positive generation and non-null nonnegative consumption,
  excluding nuclear, renewables without combustion, and HPS.
  It is neither whole-grid efficiency nor a whole-grid heat rate. Null consumption
  means unmatched/excluded, not zero; inspect coverage before interpreting intensity.
* Month is a **monthly dimension**, not a marked daily date table. Previous month/MoM
  require exactly one selected month. The first loaded month has no previous-month
  value. Trailing-three average requires three loaded consecutive months. No fabricated
  YoY/YTD is provided for an eight-month window.
* Supply balance is generation / retail-sales, **not measured interstate imports,
  exports, losses, or self-sufficiency**.

## Future approval and binding gate

1. User approves a verified workspace/Lakehouse target and all source schemas.
2. Attach notebooks to that schema-enabled Lakehouse; choose **one** Bronze path,
   then run 02 → 03 → 04 with star publication initially **False**.
3. Review quality output and policy reconciliation. Only after explicit publication
   approval rerun 04 with `publish_star_schema = True`.
4. Verify all six physical schemas, all fact `batch_id`s, and row counts. Writes are
   **not a multi-table transaction**. Serialize runs; a write failure can leave mixed
   snapshots. Stop refresh/consumption and repair/revalidate before proceeding.
5. Author real Direct Lake source expression/partitions using verified runtime
   schema/connection contracts (including schema-enabled Lakehouse support). There
   is intentionally no guessed partition expression or fabricated ID to replace.
6. Deserialize with supported Microsoft TOM/TMDL tooling, validate relationships,
   run DAX acceptance checks (weighted totals, filtered population, negative HPS,
   earliest month and multi-month selections), then approve deployment separately.
   Bind the app only after verified deployment, not from these local templates.

## Official references consulted

* [TMDL syntax, folder structure, relationships](https://learn.microsoft.com/en-us/analysis-services/tmdl/tmdl-overview)
* [Direct Lake overview](https://learn.microsoft.com/en-us/fabric/fundamentals/direct-lake-overview)
* [DIVIDE](https://learn.microsoft.com/en-us/dax/divide-function-dax)
* [REMOVEFILTERS](https://learn.microsoft.com/en-us/dax/removefilters-function-dax)
* [EIA operational API/fuel facets](https://api.eia.gov/v2/electricity/electric-power-operational-data/facet/fueltypeid/?api_key=DEMO_KEY)
* [EIA glossary](https://www.eia.gov/tools/glossary/)
* [Census Vintage 2021 population variables](https://api.census.gov/data/2021/pep/population/variables.json)
* [Fabric pipeline REST definition envelope](https://learn.microsoft.com/en-us/fabric/data-factory/pipeline-rest-api)
* [Notebook activity UI/parameters](https://learn.microsoft.com/en-us/fabric/data-factory/notebook-activity)
