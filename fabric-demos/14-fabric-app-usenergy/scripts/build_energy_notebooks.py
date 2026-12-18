"""Generate valid Fabric .ipynb artifacts for the U.S. energy medallion flow."""

from __future__ import annotations

import json
import inspect
from pathlib import Path

if __package__:
    from .ingest_energy_once import (
        census_configuration, validate_census_metadata, validate_census_payload,
    )
else:
    from ingest_energy_once import (
        census_configuration, validate_census_metadata, validate_census_payload,
    )


ROOT = Path(__file__).resolve().parents[1]
NOTEBOOKS = ROOT / "notebooks"

def energy_unit_factor(unit, target):
    """Convert only explicitly supported EIA row-level energy units."""
    import re

    factors = {
        "MWh": {
            "megawatthours": 1.0, "mwh": 1.0,
            "thousandmegawatthours": 1000.0, "millionkilowatthours": 1000.0,
        },
        "MMBtu": {
            "mmbtu": 1.0, "millionbtu": 1.0, "millionbritishthermalunits": 1.0,
            "millionmmbtu": 1000000.0,
        },
    }
    normalized = re.sub("[^a-z]", "", unit.lower()) if isinstance(unit, str) else None
    if target not in factors or normalized not in factors[target]:
        raise ValueError(f"Missing or unsupported energy unit {unit!r} for {target}.")
    return factors[target][normalized]


ENERGY_UNIT_HELPERS = inspect.getsource(energy_unit_factor) + '''

def normalize_energy_column(frame, value_column, unit_column, target, output_column=None):
    units = [row[unit_column] for row in frame.where(F.col(value_column).isNotNull())
             .select(unit_column).distinct().collect()]
    factors = [(unit, energy_unit_factor(unit, target)) for unit in units]
    if not factors:
        return frame.withColumn(output_column or value_column, F.lit(None).cast("double"))
    factor = F.create_map(*[literal for unit, scale in factors
                            for literal in (F.lit(unit), F.lit(scale))])[F.col(unit_column)]
    return frame.withColumn(output_column or value_column, F.col(value_column) * factor)
'''


def lines(text: str) -> list[str]:
    source = text.strip("\n").splitlines()
    return [line + "\n" for line in source[:-1]] + source[-1:]


def markdown(text: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": lines(text)}


def code(text: str, *, parameters: bool = False) -> dict:
    metadata = {"tags": ["parameters"]} if parameters else {}
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": metadata,
        "outputs": [],
        "source": lines(text),
    }


def notebook(cells: list[dict], *, code_markdowns=None) -> dict:
    if code_markdowns is not None:
        code_cells = sum(cell["cell_type"] == "code" for cell in cells)
        if code_cells != len(code_markdowns):
            raise ValueError(
                f"Expected {code_cells} code-cell explanations; received {len(code_markdowns)}."
            )
        documented_cells = []
        explanation_index = 0
        for cell in cells:
            if cell["cell_type"] == "code":
                documented_cells.append(markdown(code_markdowns[explanation_index]))
                explanation_index += 1
            documented_cells.append(cell)
        cells = documented_cells

    return {
        "cells": cells,
        "metadata": {
            "dependencies": {},
            "kernel_info": {"name": "synapse_pyspark"},
            "kernelspec": {
                "display_name": "Synapse PySpark",
                "language": "Python",
                "name": "synapse_pyspark",
            },
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


BRONZE = notebook(
    [
        markdown(
            """
# 01 — Bronze: EIA and Census ingestion

Lands real API responses for the latest **eight complete monthly periods common to both EIA
datasets**. The notebook fails honestly when its EIA key or Key Vault settings are absent.
It never creates sample rows.

**Sources**

* EIA v2 `electricity/electric-power-operational-data` — monthly state/fuel generation,
  consumption-for-electricity-generation, and Btu fields.
* EIA v2 `electricity/retail-sales` — monthly state retail sales MWh.
* Census Population Estimates API — Vintage 2021 state population estimate.

Bind this notebook to a schema-enabled Lakehouse before running. In production, pass the
parameters from a Fabric Variable Library or pipeline; do not place keys in notebook source.
"""
        ),
        code(
            """
environment = "dev"  # dev | test | prod
key_vault_url = ""  # e.g. https://<vault>.vault.azure.net/
eia_secret_name = "eia-api-key"
census_secret_name = "census-api-key"
eia_base_url = "https://api.eia.gov/v2"
census_vintage = "2021"  # Working baseline; no unverified automatic upgrade.
census_estimate_year = None  # Defaults to vintage; must exist in dataset metadata.
census_dataset = "pep/population"
expected_jurisdictions = 51
page_size = 5000
""",
            parameters=True,
        ),
        code(
            """
from datetime import datetime, timezone
import json
import time
import uuid
from urllib.parse import urlencode

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import notebookutils
from pyspark.sql import functions as F, types as T

if environment not in {"dev", "test", "prod"}:
    raise ValueError("environment must be dev, test, or prod")
if not key_vault_url:
    raise RuntimeError(
        "key_vault_url is required. Configure it through a Fabric Variable Library or pipeline parameter."
    )
try:
    eia_api_key = notebookutils.credentials.getSecret(key_vault_url, eia_secret_name)
except Exception as exc:
    raise RuntimeError(
        f"Unable to retrieve EIA key '{eia_secret_name}' from Key Vault. "
        "Grant the notebook identity secret access and verify runtime configuration."
    ) from exc
if not eia_api_key:
    raise RuntimeError("The configured EIA secret is empty.")
try:
    census_api_key = notebookutils.credentials.getSecret(key_vault_url, census_secret_name)
except Exception as exc:
    raise RuntimeError(
        f"Unable to retrieve Census key '{census_secret_name}' from Key Vault. "
        "Grant the notebook identity secret access and verify runtime configuration."
    ) from exc
if not census_api_key:
    raise RuntimeError("The configured Census API secret is empty.")

batch_id = str(uuid.uuid4())
retrieved_at = datetime.now(timezone.utc)
session = requests.Session()
session.mount(
    "https://",
    HTTPAdapter(max_retries=Retry(total=5, backoff_factor=1.0, status_forcelist=[429, 500, 502, 503, 504])),
)
spark.sql("CREATE SCHEMA IF NOT EXISTS bronze")
"""
        ),
        markdown(
            """
## Robust EIA paging and metadata-driven period selection

Every page is checked against EIA's reported `total`. The period probe requests real rows from
each route, then intersects valid `YYYY-MM` periods. A period cannot enter the processing window
unless it exists in **both** EIA sources.
"""
        ),
        code(
            """
def eia_get(route, params):
    url = f"{eia_base_url}/{route.strip('/')}/data/"
    response = session.get(url, params=params, timeout=90)
    response.raise_for_status()
    payload = response.json()
    if "error" in payload:
        raise RuntimeError(f"EIA returned an error for {route}: {payload['error']}")
    return url, payload


def eia_pages(route, data_fields, extra_params=None):
    offset = 0
    rows = []
    source_url = None
    response_metadata = None
    while True:
        params = [
            ("api_key", eia_api_key),
            ("frequency", "monthly"),
            ("offset", str(offset)),
            ("length", str(page_size)),
            ("sort[0][column]", "period"),
            ("sort[0][direction]", "asc"),
        ]
        params.extend((f"data[{index}]", field) for index, field in enumerate(data_fields))
        params.extend(extra_params or [])
        source_url, payload = eia_get(route, params)
        response = payload.get("response") or {}
        page = response.get("data") or []
        rows.extend(page)
        response_metadata = {key: value for key, value in response.items() if key != "data"}
        total = int(response.get("total") or 0)
        offset += len(page)
        if not page or offset >= total:
            break
        time.sleep(0.15)
    if response_metadata is None:
        raise RuntimeError(f"EIA route {route} returned no response metadata.")
    if len(rows) != int(response_metadata.get("total") or len(rows)):
        raise RuntimeError(f"Incomplete EIA pagination for {route}: {len(rows)} rows retrieved.")
    return source_url, response_metadata, rows


def metadata_end_period(route):
    url = f"{eia_base_url}/{route.strip('/')}/"
    response = session.get(url, params={"api_key": eia_api_key}, timeout=90)
    response.raise_for_status()
    payload = response.json()
    monthly_periods = []

    def visit(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if (
                    key == "endPeriod"
                    and isinstance(value, str)
                    and len(value) == 7
                    and value[4] == "-"
                ):
                    monthly_periods.append(value)
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(payload)
    if not monthly_periods:
        raise RuntimeError(f"EIA metadata for {route} has no monthly endPeriod.")
    return max(monthly_periods)


def month_sequence(end_period, count):
    year, month = (int(part) for part in end_period.split("-"))
    values = []
    for _ in range(count):
        values.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    return sorted(values)


operational_end = metadata_end_period("electricity/electric-power-operational-data")
retail_end = metadata_end_period("electricity/retail-sales")
common_end = min(operational_end, retail_end)
selected_periods = month_sequence(common_end, 8)
window_params = [("start", selected_periods[0]), ("end", selected_periods[-1])]
print(
    {
        "operational_end_period": operational_end,
        "retail_end_period": retail_end,
        "selected_common_periods": selected_periods,
    }
)
"""
        ),
        markdown(
            """
## Fetch and stage source rows

The operational query uses EIA's all-electric-power-sector facet (`99`) and keeps state and fuel
dimensions. Retail sales uses the all-sector record. Raw strings are retained so suppression
markers remain distinguishable from missing values in Silver.
"""
        ),
        code(
            """
operational_fields = [
    "generation",
    "total-consumption",
    "consumption-for-eg",
    "total-consumption-btu",
    "consumption-for-eg-btu",
]
op_url, op_metadata, operational_rows = eia_pages(
    "electricity/electric-power-operational-data",
    operational_fields,
    window_params + [("facets[sectorid][]", "99")],
)
retail_url, retail_metadata, retail_rows = eia_pages(
    "electricity/retail-sales",
    ["sales"],
    window_params + [("facets[sectorid][]", "ALL")],
)
for name, rows in {
    "operational": operational_rows,
    "retail_sales": retail_rows,
}.items():
    returned_periods = {str(row.get("period")) for row in rows}
    missing_periods = sorted(set(selected_periods) - returned_periods)
    if missing_periods:
        raise RuntimeError(
            f"{name} metadata advertised the selected window but returned no rows for {missing_periods}."
        )

metadata_response = session.get(census_population_url + "/variables.json", timeout=90)
metadata_response.raise_for_status()
validate_census_metadata(census_config, metadata_response.json())
census_params = {
    "get": f"NAME,{census_population_variable}",
    "for": "state:*",
    "key": census_api_key,
}
census_response = session.get(census_population_url, params=census_params, timeout=90)
census_response.raise_for_status()
census_payload = census_response.json()
census_rows = validate_census_payload(census_config, census_payload)
"""
        ),
        code(
            """
raw_schema = T.StructType(
    [
        T.StructField("dataset_name", T.StringType(), False),
        T.StructField("period", T.StringType(), True),
        T.StructField("state_code_raw", T.StringType(), True),
        T.StructField("state_name_raw", T.StringType(), True),
        T.StructField("state_fips_raw", T.StringType(), True),
        T.StructField("sector_code_raw", T.StringType(), True),
        T.StructField("fuel_code_raw", T.StringType(), True),
        T.StructField("fuel_name_raw", T.StringType(), True),
        T.StructField("generation_raw", T.StringType(), True),
        T.StructField("total_consumption_raw", T.StringType(), True),
        T.StructField("consumption_for_eg_raw", T.StringType(), True),
        T.StructField("total_consumption_btu_raw", T.StringType(), True),
        T.StructField("consumption_for_eg_btu_raw", T.StringType(), True),
        T.StructField("retail_sales_raw", T.StringType(), True),
        T.StructField("population_raw", T.StringType(), True),
        T.StructField("generation_units_raw", T.StringType(), True),
        T.StructField("consumption_for_eg_btu_units_raw", T.StringType(), True),
        T.StructField("retail_sales_units_raw", T.StringType(), True),
        T.StructField("source_url", T.StringType(), False),
        T.StructField("source_units_json", T.StringType(), True),
        T.StructField("source_metadata_json", T.StringType(), True),
        T.StructField("batch_id", T.StringType(), False),
        T.StructField("ingested_at_utc", T.TimestampType(), False),
        T.StructField("ingestion_date", T.DateType(), False),
    ]
)

def as_text(value):
    return None if value is None else str(value)

def op_record(row):
    return (
        "eia_electric_power_operational",
        as_text(row.get("period")),
        as_text(row.get("location") or row.get("stateid")),
        as_text(row.get("stateDescription")),
        None,
        as_text(row.get("sectorid")),
        as_text(row.get("fueltypeid")),
        as_text(row.get("fuelTypeDescription")),
        as_text(row.get("generation")),
        as_text(row.get("total-consumption")),
        as_text(row.get("consumption-for-eg")),
        as_text(row.get("total-consumption-btu")),
        as_text(row.get("consumption-for-eg-btu")),
        None,
        None,
        as_text(row.get("generation-units")),
        as_text(row.get("consumption-for-eg-btu-units")),
        None,
        op_url,
        json.dumps(op_metadata.get("units", {}), sort_keys=True),
        json.dumps(op_metadata, sort_keys=True),
        batch_id,
        retrieved_at,
        retrieved_at.date(),
    )

def retail_record(row):
    return (
        "eia_retail_sales", as_text(row.get("period")),
        as_text(row.get("stateid") or row.get("location")),
        as_text(row.get("stateDescription")), None, as_text(row.get("sectorid")),
        None, None, None, None, None, None, None, as_text(row.get("sales")), None,
        None, None, as_text(row.get("sales-units")),
        retail_url, json.dumps(retail_metadata.get("units", {}), sort_keys=True),
        json.dumps(retail_metadata, sort_keys=True), batch_id, retrieved_at, retrieved_at.date(),
    )

def census_record(row):
    return (
        census_config["dataset_name"], None, None, as_text(row.get("NAME")),
        as_text(row.get("state")), None, None, None, None, None, None, None, None,
        None, as_text(row.get(census_population_variable)),
        None, None, None,
        census_population_url, json.dumps({census_population_variable: "persons"}),
        json.dumps(census_config),
        batch_id, retrieved_at, retrieved_at.date(),
    )

raw_records = (
    [op_record(row) for row in operational_rows]
    + [retail_record(row) for row in retail_rows]
    + [census_record(row) for row in census_rows]
)
bronze_df = spark.createDataFrame(raw_records, raw_schema)

landing_path = f"Files/energy/bronze/{environment}/{retrieved_at:%Y/%m/%d}/{batch_id}"
notebookutils.fs.mkdirs(landing_path)
notebookutils.fs.put(
    f"{landing_path}/manifest.json",
    json.dumps(
        {
            "batch_id": batch_id,
            "retrieved_at_utc": retrieved_at.isoformat(),
            "selected_periods": selected_periods,
            "row_counts": {
                "operational": len(operational_rows),
                "retail_sales": len(retail_rows),
                "census_population": len(census_rows),
            },
        },
        indent=2,
    ),
    True,
)

(bronze_df.write.format("delta").mode("append").partitionBy("ingestion_date", "dataset_name")
 .saveAsTable("bronze.energy_source_raw"))
"""
        ),
        code(
            """
counts = {row["dataset_name"]: row["count"] for row in bronze_df.groupBy("dataset_name").count().collect()}
required = {
    "eia_electric_power_operational",
    "eia_retail_sales",
    census_config["dataset_name"],
}
if set(counts) != required or any(counts[name] == 0 for name in required):
    raise RuntimeError(f"Bronze validation failed; source counts: {counts}")
if set(bronze_df.where(F.col("period").isNotNull()).select("period").distinct().toPandas()["period"]) != set(selected_periods):
    raise RuntimeError("Bronze periods do not exactly match the selected common window.")
print({"batch_id": batch_id, "counts": counts, "selected_periods": selected_periods})
"""
        ),
    ]
)

# Embed the *same* stdlib functions, so the direct notebook needs no local module upload.
_census_helpers = "\n\n".join(inspect.getsource(fn) for fn in (
    census_configuration, validate_census_metadata, validate_census_payload,
))
BRONZE["cells"][2]["source"] = lines(
    _census_helpers
    + '\ncensus_config = census_configuration(census_vintage, census_estimate_year, census_dataset)\n'
    + 'census_population_url = census_config["url"]\n'
    + 'census_population_variable = census_config["variable"]\n'
    + "".join(BRONZE["cells"][2]["source"])
)

AZURE_BRONZE = notebook(
    [
        markdown(
            """
# 01A — Bronze from the Azure landing zone

Use this notebook after running the one-time local ingestion script and creating a Lakehouse
shortcut named `us-energy-raw` that points to the deployed Storage account's `raw` container.

The local script writes a validated, Bronze-ready NDJSON batch and updates
`energy/latest.json`. This notebook reads that manifest, validates the expected datasets and
eight-month window, then appends the batch to `bronze.energy_source_raw`.

Do not run both `01_bronze_ingest.ipynb` and this notebook for the same refresh. Choose one
Bronze ingestion path, then continue with notebooks 02 and 03.
"""
        ),
        code(
            """
environment = "dev"  # dev | test | prod
raw_shortcut_name = "us-energy-raw"
""",
            parameters=True,
        ),
        code(
            """
from datetime import datetime
import json

import notebookutils
from pyspark.sql import functions as F, types as T

if environment not in {"dev", "test", "prod"}:
    raise ValueError("environment must be dev, test, or prod")
if not raw_shortcut_name or "/" in raw_shortcut_name:
    raise ValueError("raw_shortcut_name must be the Lakehouse shortcut name only.")

spark.sql("CREATE SCHEMA IF NOT EXISTS bronze")
manifest_path = f"Files/{raw_shortcut_name}/energy/latest.json"
try:
    manifest = json.loads(notebookutils.fs.head(manifest_path, 1024 * 1024))
except Exception as exc:
    raise RuntimeError(
        f"Unable to read {manifest_path}. Verify the shortcut, Storage RBAC, and that the "
        "one-time local ingestion script completed successfully."
    ) from exc

required_manifest_fields = {
    "batch_id",
    "retrieved_at_utc",
    "selected_periods",
    "row_counts",
    "bronze_records_path",
}
missing_manifest_fields = required_manifest_fields - set(manifest)
if missing_manifest_fields:
    raise RuntimeError(f"Azure landing manifest is missing fields: {sorted(missing_manifest_fields)}")
if len(manifest["selected_periods"]) != 8:
    raise RuntimeError("Azure landing manifest must contain exactly eight selected periods.")

records_path = f"Files/{raw_shortcut_name}/{manifest['bronze_records_path']}"
bronze_df = spark.read.json(records_path)
required_columns = {
    "dataset_name",
    "period",
    "state_code_raw",
    "state_name_raw",
    "state_fips_raw",
    "sector_code_raw",
    "fuel_code_raw",
    "fuel_name_raw",
    "generation_raw",
    "total_consumption_raw",
    "consumption_for_eg_raw",
    "total_consumption_btu_raw",
    "consumption_for_eg_btu_raw",
    "retail_sales_raw",
    "population_raw",
    "generation_units_raw",
    "consumption_for_eg_btu_units_raw",
    "retail_sales_units_raw",
    "source_url",
    "source_units_json",
    "source_metadata_json",
    "batch_id",
    "ingested_at_utc",
    "ingestion_date",
}
missing_columns = required_columns - set(bronze_df.columns)
if missing_columns:
    raise RuntimeError(f"Azure Bronze records are missing columns: {sorted(missing_columns)}")

bronze_df = (
    bronze_df.select(*sorted(required_columns))
    .withColumn("ingested_at_utc", F.to_timestamp("ingested_at_utc"))
    .withColumn("ingestion_date", F.to_date("ingestion_date"))
)
if bronze_df.where(F.col("batch_id") != F.lit(manifest["batch_id"])).limit(1).count():
    raise RuntimeError("Azure Bronze records contain a batch ID different from the latest manifest.")
"""
        ),
        code(
            """
counts = {
    row["dataset_name"]: row["count"]
    for row in bronze_df.groupBy("dataset_name").count().collect()
}
required_datasets = {
    "eia_electric_power_operational",
    "eia_retail_sales",
    manifest.get("census_config", {}).get("dataset_name", "census_population_vintage_2021"),
}
if set(counts) != required_datasets or any(counts[name] == 0 for name in required_datasets):
    raise RuntimeError(f"Azure Bronze validation failed; source counts: {counts}")

selected_periods = {
    row["period"]
    for row in bronze_df.where(F.col("period").isNotNull()).select("period").distinct().collect()
}
if selected_periods != set(manifest["selected_periods"]):
    raise RuntimeError(
        "Azure Bronze periods do not exactly match the selected periods in the latest manifest."
    )

existing_batch = (
    spark.table("bronze.energy_source_raw")
    .where(F.col("batch_id") == F.lit(manifest["batch_id"]))
    .limit(1)
    .count()
    if spark.catalog.tableExists("bronze.energy_source_raw")
    else 0
)
if existing_batch:
    raise RuntimeError(
        f"Batch {manifest['batch_id']} is already present in bronze.energy_source_raw."
    )

(
    bronze_df.write.format("delta")
    .mode("append")
    .partitionBy("ingestion_date", "dataset_name")
    .saveAsTable("bronze.energy_source_raw")
)
print(
    {
        "batch_id": manifest["batch_id"],
        "counts": counts,
        "selected_periods": manifest["selected_periods"],
        "source": records_path,
    }
)
"""
        ),
    ]
)


SILVER = notebook(
    [
        markdown(
            """
# 02 — Silver: normalize and validate

Reads the latest successful Bronze batch, applies explicit schemas and canonical state/fuel
mappings, preserves suppressed and missing values as null plus a status, and materializes
validated Delta tables.

Natural keys:

* Operational: `(period, state_code, fuel_code)`
* Retail sales: `(period, state_code)`
* Population: `(state_code)`
"""
        ),
        code(
            """
environment = "dev"
expected_jurisdictions = 51
""",
            parameters=True,
        ),
        code(
            """
from pyspark.sql import functions as F, types as T, Window

if environment not in {"dev", "test", "prod"}:
    raise ValueError("environment must be dev, test, or prod")
spark.sql("CREATE SCHEMA IF NOT EXISTS silver")

raw = spark.table("bronze.energy_source_raw")
latest_batch = (
    raw.groupBy("batch_id")
    .agg(F.max("ingested_at_utc").alias("ingested_at_utc"))
    .orderBy(F.desc("ingested_at_utc"))
    .first()
)
if latest_batch is None:
    raise RuntimeError("Bronze is empty; run 01_bronze_ingest first.")
batch_id = latest_batch["batch_id"]
raw = raw.where(F.col("batch_id") == batch_id)
"""
        ),
        code(
            """
STATE_ROWS = [
    ("01","AL","Alabama"),("02","AK","Alaska"),("04","AZ","Arizona"),("05","AR","Arkansas"),
    ("06","CA","California"),("08","CO","Colorado"),("09","CT","Connecticut"),("10","DE","Delaware"),
    ("11","DC","District of Columbia"),("12","FL","Florida"),("13","GA","Georgia"),("15","HI","Hawaii"),
    ("16","ID","Idaho"),("17","IL","Illinois"),("18","IN","Indiana"),("19","IA","Iowa"),
    ("20","KS","Kansas"),("21","KY","Kentucky"),("22","LA","Louisiana"),("23","ME","Maine"),
    ("24","MD","Maryland"),("25","MA","Massachusetts"),("26","MI","Michigan"),("27","MN","Minnesota"),
    ("28","MS","Mississippi"),("29","MO","Missouri"),("30","MT","Montana"),("31","NE","Nebraska"),
    ("32","NV","Nevada"),("33","NH","New Hampshire"),("34","NJ","New Jersey"),("35","NM","New Mexico"),
    ("36","NY","New York"),("37","NC","North Carolina"),("38","ND","North Dakota"),("39","OH","Ohio"),
    ("40","OK","Oklahoma"),("41","OR","Oregon"),("42","PA","Pennsylvania"),("44","RI","Rhode Island"),
    ("45","SC","South Carolina"),("46","SD","South Dakota"),("47","TN","Tennessee"),("48","TX","Texas"),
    ("49","UT","Utah"),("50","VT","Vermont"),("51","VA","Virginia"),("53","WA","Washington"),
    ("54","WV","West Virginia"),("55","WI","Wisconsin"),("56","WY","Wyoming"),
]
state_schema = "census_state_fips string, state_code string, state_name string"
states = spark.createDataFrame(STATE_ROWS, state_schema)

FUEL_CATEGORY = {
    "SUN": "carbon_free", "WND": "carbon_free", "HYC": "carbon_free",
    "HPS": "carbon_free", "NUC": "carbon_free", "GEO": "carbon_free",
    "WWW": "carbon_free", "WAS": "carbon_free",
    "COL": "fossil", "NG": "fossil", "PEL": "fossil", "PC": "fossil",
    "OOG": "fossil", "SGC": "fossil",
}
fuel_category_expr = F.create_map(
    *[item for pair in FUEL_CATEGORY.items() for item in (F.lit(pair[0]), F.lit(pair[1]))]
)

suppressed = ["--", "NA", "N/A", "NM", "W", "S", "*"]

def numeric_status(column_name):
    raw_value = F.trim(F.col(column_name))
    return (
        F.when(F.col(column_name).isNull() | (raw_value == ""), F.lit("missing"))
        .when(F.upper(raw_value).isin(suppressed), F.lit("suppressed"))
        .otherwise(F.lit("reported"))
    )

def numeric_value(column_name):
    return (
        F.when(numeric_status(column_name) == "reported", F.regexp_replace(F.col(column_name), ",", "").cast("double"))
        .otherwise(F.lit(None).cast("double"))
    )
"""
        ),
        code(
            """
operational = (
    raw.where(F.col("dataset_name") == "eia_electric_power_operational")
    .withColumn("state_code", F.upper(F.trim("state_code_raw")))
    .withColumn("fuel_code", F.upper(F.trim("fuel_code_raw")))
    .withColumn("generation_mwh", numeric_value("generation_raw"))
    .withColumn("generation_status", numeric_status("generation_raw"))
    .withColumn("total_consumption", numeric_value("total_consumption_raw"))
    .withColumn("consumption_for_eg", numeric_value("consumption_for_eg_raw"))
    .withColumn("total_consumption_btu", numeric_value("total_consumption_btu_raw"))
    .withColumn("consumption_for_eg_btu", numeric_value("consumption_for_eg_btu_raw"))
    .join(F.broadcast(states), "state_code", "inner")
    .withColumn("fuel_category", F.coalesce(fuel_category_expr[F.col("fuel_code")], F.lit("other")))
    .select(
        "period", "state_code", "state_name", "fuel_code",
        F.coalesce(F.col("fuel_name_raw"), F.col("fuel_code")).alias("fuel_name"),
        "fuel_category", "generation_mwh", "generation_status", "total_consumption",
        "consumption_for_eg", "total_consumption_btu", "consumption_for_eg_btu",
        "generation_units_raw", "consumption_for_eg_btu_units_raw",
        "source_url", "source_units_json", "batch_id", "ingested_at_utc",
    )
)

retail = (
    raw.where(F.col("dataset_name") == "eia_retail_sales")
    .withColumn("state_code", F.upper(F.trim("state_code_raw")))
    .withColumn("retail_sales_mwh", numeric_value("retail_sales_raw"))
    .withColumn("retail_sales_status", numeric_status("retail_sales_raw"))
    .join(F.broadcast(states), "state_code", "inner")
    .select(
        "period", "state_code", "state_name", "retail_sales_mwh", "retail_sales_status",
        "retail_sales_units_raw",
        "source_url", "source_units_json", "batch_id", "ingested_at_utc",
    )
)

population = (
    raw.where(F.col("dataset_name").rlike("^census_population_vintage_20[0-9]{2}$"))
    .withColumnRenamed("state_fips_raw", "census_state_fips")
    .withColumn("population", numeric_value("population_raw").cast("long"))
    .join(F.broadcast(states), "census_state_fips", "inner")
    .select(
        "state_code", "state_name", "census_state_fips", "population",
        F.coalesce(
            F.get_json_object("source_metadata_json", "$.estimate_year").cast("int"),
            F.regexp_extract(F.get_json_object("source_metadata_json", "$.variable"), "POP_([0-9]{4})", 1).cast("int"),
        ).alias("estimate_year"),
        F.concat(F.lit("Vintage "), F.regexp_extract("dataset_name", "([0-9]{4})$", 1)).alias("vintage"),
        "source_url", "batch_id", "ingested_at_utc",
    )
)
"""
        ),
        code(
            """
def assert_unique(df, keys, name):
    # Check for duplicate natural keys; if found, show a sample and fail fast.
    duplicates = df.groupBy(*keys).count().where(F.col("count") > 1)
    if duplicates.limit(1).count():
        duplicates.show(20, truncate=False)
        raise RuntimeError(f"{name} contains duplicate keys: {keys}")

def assert_nonnegative(df, columns, name):
    \"\"\"Ensure all reported numeric values in the given columns are non-negative.\"\"\"
    condition = None
    for column in columns:
        status_column = f"{column}_status"
        check = F.col(column).isNotNull() & (F.col(column) < 0)
        if status_column in df.columns:
            check = check & (F.col(status_column) == F.lit("reported"))
        condition = check if condition is None else (condition | check)
    if condition is not None and df.where(condition).limit(1).count():
        df.where(condition).show(20, truncate=False)
        raise RuntimeError(f"{name} contains negative reported values.")

# Natural-key uniqueness checks.
assert_unique(operational, ["period", "state_code", "fuel_code"], "operational")
assert_unique(retail, ["period", "state_code"], "retail")
assert_unique(population, ["state_code"], "population")

# Net generation can legitimately be negative for sources such as pumped storage.
assert_nonnegative(
    operational,
    [
        "total_consumption",
        "consumption_for_eg",
        "total_consumption_btu",
        "consumption_for_eg_btu",
    ],
    "operational",
)
assert_nonnegative(retail, ["retail_sales_mwh"], "retail")
assert_nonnegative(population, ["population"], "population")

# Every EIA period must cover all 50 states plus the District of Columbia.
for name, df in {"operational": operational, "retail": retail}.items():
    coverage = df.groupBy("period").agg(F.countDistinct("state_code").alias("jurisdictions"))
    bad = coverage.where(F.col("jurisdictions") != expected_jurisdictions)
    if bad.limit(1).count():
        bad.show(truncate=False)
        raise RuntimeError(f"{name} does not cover all 50 states plus DC for every period.")

if population.select("state_code").distinct().count() != expected_jurisdictions:
    raise RuntimeError("Census population does not cover all 50 states plus DC.")
"""
        ),
        code(
            """
selected_periods = sorted(row["period"] for row in retail.select("period").distinct().collect())
replace_where = f"period >= '{selected_periods[0]}' AND period <= '{selected_periods[-1]}'"
for table_name in ["silver.state_month_fuel", "silver.state_month_retail_sales"]:
    if spark.catalog.tableExists(table_name):
        keep = ",".join(f"'{period}'" for period in selected_periods)
        spark.sql(f"DELETE FROM {table_name} WHERE period NOT IN ({keep})")
(
    operational.write.format("delta").mode("overwrite")
    .option("replaceWhere", replace_where)
    .partitionBy("period").saveAsTable("silver.state_month_fuel")
)
(
    retail.write.format("delta").mode("overwrite")
    .option("replaceWhere", replace_where)
    .partitionBy("period").saveAsTable("silver.state_month_retail_sales")
)
population.write.format("delta").mode("overwrite").saveAsTable("silver.state_population")

spark.sql("OPTIMIZE silver.state_month_fuel ZORDER BY (state_code, fuel_code)")
spark.sql("OPTIMIZE silver.state_month_retail_sales ZORDER BY (state_code)")
print(
    {
        "batch_id": batch_id,
        "operational_rows": operational.count(),
        "retail_rows": retail.count(),
        "population_rows": population.count(),
    }
)
"""
        ),
    ]
)


GOLD = notebook(
    [
        markdown(
            """
# 03 — Gold: State Energy Explorer serving tables

Builds SQL-endpoint-visible Delta tables. All ratios use null-safe division; no missing or
suppressed value becomes zero.

## Exact table grains

* `gold.gold_state_month_energy` — one row per period, state, and fuel.
* `gold.gold_state_month_electricity` — one row per period and state.
* `gold.gold_state_population` — one row per state/DC.
* `gold.gold_national_month_summary` — one row per period.
* `gold.gold_data_freshness` — one row per source dataset.

`supply_balance_proxy` is explicitly labeled a proxy because state generation divided by retail
sales is not a physical interchange-adjusted power balance.
"""
        ),
        code(
            """
environment = "dev"
expected_jurisdictions = 51
""",
            parameters=True,
        ),
        code(
            """
from pyspark.sql import functions as F, Window

if environment not in {"dev", "test", "prod"}:
    raise ValueError("environment must be dev, test, or prod")
spark.sql("CREATE SCHEMA IF NOT EXISTS gold")
spark.conf.set("spark.sql.parquet.vorder.default", "true")
spark.conf.set("spark.databricks.delta.optimizeWrite.enabled", "true")
spark.conf.set("spark.databricks.delta.optimizeWrite.binSize", "1g")

fuel = spark.table("silver.state_month_fuel")
retail = spark.table("silver.state_month_retail_sales")
population = spark.table("silver.state_population")
population_labels = population.select("vintage", "estimate_year").distinct().collect()
if len(population_labels) != 1 or population_labels[0]["estimate_year"] is None:
    raise RuntimeError("Require one explicitly identified Census population snapshot.")
population_label = f"Census PEP {population_labels[0]['vintage']}"

def ratio(numerator, denominator):
    return F.when(
        numerator.isNotNull() & denominator.isNotNull() & (denominator > 0),
        numerator / denominator,
    )

periods = sorted(
    set(row["period"] for row in fuel.select("period").distinct().collect())
    .intersection(row["period"] for row in retail.select("period").distinct().collect())
)
selected_periods = periods[-8:]
if len(selected_periods) != 8:
    raise RuntimeError(f"Gold requires 8 common periods; found {selected_periods}")
fuel = fuel.where(F.col("period").isin(selected_periods))
retail = retail.where(F.col("period").isin(selected_periods))
"""
        ),
        markdown(
            """
## Fuel-grain table schema and calculations

`consumption_for_eg_btu` is retained with its EIA source-unit metadata. The normalized
`consumption_for_eg_mmbtu` column is published only after the row-level EIA unit fields are
validated and converted to MWh and MMBtu. State totals use the reported EIA `ALL` row,
not the sum of overlapping aggregate and subtype fuel rows.
"""
        ),
        code(
            """
""" + ENERGY_UNIT_HELPERS + """
fuel = normalize_energy_column(fuel, "generation_mwh", "generation_units_raw", "MWh")
fuel = normalize_energy_column(
    fuel, "consumption_for_eg_btu", "consumption_for_eg_btu_units_raw", "MMBtu",
    "consumption_for_eg_mmbtu",
)
retail = normalize_energy_column(retail, "retail_sales_mwh", "retail_sales_units_raw", "MWh")

all_generation = fuel.where(F.col("fuel_code") == "ALL")
if all_generation.where(
    F.col("generation_mwh").isNull() | F.isnan("generation_mwh")
    | (F.abs("generation_mwh") == float("inf"))
    | F.col("generation_status").isNull() | (F.col("generation_status") != "reported")
).limit(1).count():
    raise RuntimeError("State generation requires finite reported EIA ALL totals.")
missing_all = (fuel.select("period", "state_code").distinct()
    .join(all_generation.select("period", "state_code"), ["period", "state_code"], "left_anti"))
if missing_all.limit(1).count():
    raise RuntimeError("Missing EIA ALL total for a selected state-month.")
state_totals = all_generation.select(
    "period", "state_code", F.col("generation_mwh").alias("state_generation_mwh")
)
gold_energy = (
    fuel.join(state_totals, ["period", "state_code"])
    .join(population.select("state_code", "population"), "state_code")
    .withColumn("generation_mix_pct", ratio(F.col("generation_mwh"), F.col("state_generation_mwh")) * 100)
    .withColumn(
        "fuel_intensity_mmbtu_per_mwh",
        ratio(F.col("consumption_for_eg_mmbtu"), F.col("generation_mwh")),
    )
    .withColumn(
        "generation_mwh_per_1000_residents",
        ratio(F.col("generation_mwh"), F.col("population")) * 1000,
    )
    .withColumnRenamed("generation_status", "value_status")
    .withColumn("source", F.lit(f"EIA v2 electric-power-operational-data; {population_label}"))
    .withColumn("generation_unit", F.lit("MWh"))
    .withColumn("consumption_unit", F.lit("MMBtu"))
    .select(
        "period", "state_code", "state_name", "fuel_code", "fuel_name", "fuel_category",
        "generation_mwh", "consumption_for_eg_btu", "consumption_for_eg_mmbtu",
        "generation_mix_pct", "fuel_intensity_mmbtu_per_mwh", "population",
        "generation_mwh_per_1000_residents", "value_status", "source",
        "generation_unit", "consumption_unit",
    )
)
"""
        ),
        code(
            """
generation_rollup = fuel.groupBy("period", "state_code", "state_name").agg(
    F.sum(F.when(F.col("fuel_category") == "carbon_free", F.col("generation_mwh"))).alias("carbon_free_mwh"),
    F.sum(F.when(F.col("fuel_category") == "fossil", F.col("generation_mwh"))).alias("fossil_mwh"),
    F.count("*").alias("fuel_rows"),
    F.sum(F.when(F.col("generation_status") == "reported", 1).otherwise(0)).alias("reported_fuel_rows"),
).join(state_totals, ["period", "state_code"]).withColumnRenamed("state_generation_mwh", "generation_mwh")

state_month = (
    generation_rollup.join(retail, ["period", "state_code", "state_name"], "full")
    .join(population.select("state_code", "population"), "state_code")
    .withColumn("generation_mwh_per_1000_residents", ratio(F.col("generation_mwh"), F.col("population")) * 1000)
    .withColumn("electricity_consumption_kwh_per_person", ratio(F.col("retail_sales_mwh") * 1000, F.col("population")))
    .withColumn("carbon_free_share_pct", ratio(F.col("carbon_free_mwh"), F.col("generation_mwh")) * 100)
    .withColumn("fossil_dependency_pct", ratio(F.col("fossil_mwh"), F.col("generation_mwh")) * 100)
    .withColumn("supply_balance_proxy", ratio(F.col("generation_mwh"), F.col("retail_sales_mwh")))
)

state_window = Window.partitionBy("state_code").orderBy("period")
period_window = Window.partitionBy("period")
state_month = (
    state_month
    .withColumn("previous_retail_sales_mwh", F.lag("retail_sales_mwh").over(state_window))
    .withColumn(
        "retail_sales_mom_pct",
        ratio(F.col("retail_sales_mwh") - F.col("previous_retail_sales_mwh"), F.col("previous_retail_sales_mwh")) * 100,
    )
    .withColumn("retail_sales_eight_month_high_mwh", F.max("retail_sales_mwh").over(Window.partitionBy("state_code")))
    .withColumn("retail_sales_eight_month_low_mwh", F.min("retail_sales_mwh").over(Window.partitionBy("state_code")))
    .withColumn("retail_sales_state_rank", F.dense_rank().over(period_window.orderBy(F.desc_nulls_last("retail_sales_mwh"))))
    .withColumn("retail_sales_national_median_mwh", F.percentile_approx("retail_sales_mwh", F.lit(0.5)).over(period_window))
    .withColumn(
        "completeness_pct",
        (
            F.col("reported_fuel_rows")
            + F.when(F.col("retail_sales_status") == "reported", 1).otherwise(0)
        ) / (F.col("fuel_rows") + 1) * 100,
    )
    .withColumn("source", F.lit(f"EIA v2 operational + retail-sales; {population_label}"))
    .select(
        "period", "state_code", "state_name", "population", "generation_mwh",
        "retail_sales_mwh", "generation_mwh_per_1000_residents",
        "electricity_consumption_kwh_per_person", "carbon_free_share_pct",
        "fossil_dependency_pct", "supply_balance_proxy", "retail_sales_mom_pct",
        "retail_sales_eight_month_high_mwh", "retail_sales_eight_month_low_mwh",
        "retail_sales_state_rank", "retail_sales_national_median_mwh",
        "completeness_pct", "source",
    )
)
"""
        ),
        code(
            """
national = (
    state_month.groupBy("period")
    .agg(
        F.sum("population").alias("population"),
        F.sum("generation_mwh").alias("generation_mwh"),
        F.sum("retail_sales_mwh").alias("retail_sales_mwh"),
        F.sum(F.col("generation_mwh") * F.col("carbon_free_share_pct") / 100).alias("carbon_free_mwh"),
        F.sum(F.col("generation_mwh") * F.col("fossil_dependency_pct") / 100).alias("fossil_mwh"),
        F.countDistinct("state_code").alias("reporting_jurisdictions"),
    )
    .withColumn("expected_jurisdictions", F.lit(expected_jurisdictions))
    .withColumn("electricity_consumption_kwh_per_person", ratio(F.col("retail_sales_mwh") * 1000, F.col("population")))
    .withColumn("carbon_free_share_pct", ratio(F.col("carbon_free_mwh"), F.col("generation_mwh")) * 100)
    .withColumn("fossil_dependency_pct", ratio(F.col("fossil_mwh"), F.col("generation_mwh")) * 100)
    .withColumn("supply_balance_proxy", ratio(F.col("generation_mwh"), F.col("retail_sales_mwh")))
    .withColumn("previous_retail_sales_mwh", F.lag("retail_sales_mwh").over(Window.orderBy("period")))
    .withColumn(
        "retail_sales_mom_pct",
        ratio(F.col("retail_sales_mwh") - F.col("previous_retail_sales_mwh"), F.col("previous_retail_sales_mwh")) * 100,
    )
    .withColumn("completeness_pct", F.col("reporting_jurisdictions") / F.col("expected_jurisdictions") * 100)
    .withColumn("source", F.lit(f"EIA v2 operational + retail-sales; {population_label}"))
    .select(
        "period", "population", "generation_mwh", "retail_sales_mwh",
        "electricity_consumption_kwh_per_person", "carbon_free_share_pct",
        "fossil_dependency_pct", "supply_balance_proxy", "retail_sales_mom_pct",
        "reporting_jurisdictions", "expected_jurisdictions", "completeness_pct", "source",
    )
)

gold_population = (
    population.select(
        "state_code", "state_name", "census_state_fips", "population", "estimate_year",
        "vintage", F.lit(f"{population_label} population API").alias("source"),
        F.col("ingested_at_utc").alias("retrieved_at_utc"),
    )
)
"""
        ),
        code(
            """
retrieval = fuel.agg(F.max("ingested_at_utc").alias("retrieved")).first()["retrieved"]
freshness_rows = []
for dataset_name, frame, source in [
    ("EIA operational", fuel, "EIA v2 electric-power-operational-data"),
    ("EIA retail sales", retail, "EIA v2 retail-sales"),
]:
    latest = frame.agg(F.max("period").alias("latest")).first()["latest"]
    actual = (
        frame.where(F.col("period") == selected_periods[-1])
        .select("state_code").distinct().count()
    )
    completeness = actual / expected_jurisdictions * 100
    freshness_rows.append(
        (
            dataset_name, source, latest, selected_periods[-1], selected_periods[0],
            retrieval, expected_jurisdictions, actual, completeness,
            "complete" if actual == expected_jurisdictions else "incomplete",
            None if actual == expected_jurisdictions else "Latest selected period has incomplete jurisdiction coverage.",
        )
    )
freshness_rows.append(
    (
        "Census population", population_label, None, selected_periods[-1],
        selected_periods[0], population.agg(F.max("ingested_at_utc")).first()[0],
        expected_jurisdictions, population.select("state_code").distinct().count(),
        population.select("state_code").distinct().count() / expected_jurisdictions * 100,
        "complete" if population.select("state_code").distinct().count() == expected_jurisdictions else "incomplete",
        "Annual population estimate applied to every monthly period.",
    )
)
freshness_schema = (
    "dataset_name string, source string, latest_available_period string, "
    "latest_selected_period string, earliest_selected_period string, retrieved_at_utc timestamp, "
    "expected_jurisdictions int, actual_jurisdictions int, completeness_pct double, "
    "status string, notes string"
)
freshness = spark.createDataFrame(freshness_rows, freshness_schema)
"""
        ),
        code(
            """
def assert_unique(df, keys, name):
    if df.groupBy(*keys).count().where(F.col("count") > 1).limit(1).count():
        raise RuntimeError(f"{name} has duplicate keys: {keys}")

assert_unique(gold_energy, ["period", "state_code", "fuel_code"], "gold_state_month_energy")
assert_unique(state_month, ["period", "state_code"], "gold_state_month_electricity")
assert_unique(gold_population, ["state_code"], "gold_state_population")
assert_unique(national, ["period"], "gold_national_month_summary")

for name, frame in {
    "gold_state_month_electricity": state_month,
    "gold_national_month_summary": national,
}.items():
    bad = frame.where(
        (F.col("generation_mwh") < 0)
        | (F.col("retail_sales_mwh") < 0)
        | (F.col("completeness_pct") < 0)
        | (F.col("completeness_pct") > 100)
    )
    if bad.limit(1).count():
        raise RuntimeError(f"{name} failed nonnegative/range validation.")
if state_month.groupBy("period").agg(F.countDistinct("state_code").alias("n")).where(F.col("n") != expected_jurisdictions).limit(1).count():
    raise RuntimeError("Gold state-month output does not contain all 51 jurisdictions.")
"""
        ),
        code(
            """
outputs = {
    "gold.gold_state_month_energy": (gold_energy, ["period"]),
    "gold.gold_state_month_electricity": (state_month, ["period"]),
    "gold.gold_state_population": (gold_population, []),
    "gold.gold_national_month_summary": (national, ["period"]),
    "gold.gold_data_freshness": (freshness, []),
}
for table_name, (frame, partitions) in outputs.items():
    writer = frame.write.format("delta").mode("overwrite").option("overwriteSchema", "true")
    if partitions:
        writer = writer.partitionBy(*partitions)
    writer.saveAsTable(table_name)

spark.sql("OPTIMIZE gold.gold_state_month_energy ZORDER BY (state_code, fuel_code)")
spark.sql("OPTIMIZE gold.gold_state_month_electricity ZORDER BY (state_code)")
spark.sql("OPTIMIZE gold.gold_national_month_summary")

for table_name in outputs:
    print(table_name, spark.table(table_name).count())
"""
        ),
    ]
)


BRONZE = notebook(
    BRONZE["cells"],
    code_markdowns=[
        """
## Step 1 — Configure ingestion parameters

Sets the deployment environment, Key Vault and secret names, API endpoints, jurisdiction
expectations, and EIA page size. Supply environment-specific values through a Fabric Variable
Library or pipeline rather than embedding credentials in the notebook.
""",
        """
## Step 2 — Initialize secure API access

Imports the required libraries, validates the environment, retrieves the EIA and Census API keys
from Azure Key Vault, and creates a retry-enabled HTTP session. It also assigns a unique batch ID,
captures the UTC retrieval time, and ensures the Bronze schema exists.
""",
        """
## Step 3 — Select the common EIA reporting window

Defines reusable EIA request and pagination helpers, reads each route's metadata, and selects the
latest eight monthly periods available from both operational and retail-sales datasets. Complete
pagination is enforced by comparing the rows received with EIA's reported total.
""",
        """
## Step 4 — Retrieve EIA and Census source data

Downloads operational generation, retail sales, and Census Vintage 2021 population records.
The cell verifies that every selected EIA period is present and that Census returns exactly the
50 states plus the District of Columbia after Puerto Rico is excluded.
""",
        """
## Step 5 — Build and persist the Bronze batch

Defines the explicit raw schema, maps each source response into a shared record contract, and
creates a Spark DataFrame without changing source values. It writes a batch manifest to Lakehouse
Files and appends the partitioned records to `bronze.energy_source_raw`.
""",
        """
## Step 6 — Validate the Bronze output

Confirms that all three required datasets contain rows and that the persisted EIA periods exactly
match the selected common window. The final summary prints the batch ID, per-source row counts,
and selected periods for operational traceability.
""",
    ],
)

AZURE_BRONZE = notebook(
    AZURE_BRONZE["cells"],
    code_markdowns=[
        """
## Step 1 — Configure the Azure landing shortcut

Sets the deployment environment and the Lakehouse shortcut that exposes the Storage account's
`raw` container. Change only the shortcut name if your Fabric item uses a different value.
""",
        """
## Step 2 — Load and validate the landed batch

Reads `energy/latest.json`, verifies the manifest contract and eight-period window, loads the
referenced NDJSON records, and checks the complete Bronze schema. Timestamp and date fields are
converted to Spark types, and every record must match the manifest batch ID.
""",
        """
## Step 3 — Validate and append to Bronze

Checks the required source datasets, selected periods, and duplicate-batch protection before
appending the landed records to `bronze.energy_source_raw`. The resulting summary identifies the
batch, source counts, periods, and Storage path used by the load.
""",
    ],
)

SILVER = notebook(
    SILVER["cells"],
    code_markdowns=[
        """
## Step 1 — Configure Silver validation

Sets the deployment environment and the expected jurisdiction count of 51, representing all
50 states plus the District of Columbia.
""",
        """
## Step 2 — Load the latest Bronze batch

Imports Spark helpers, validates the environment, creates the Silver schema, and identifies the
most recently ingested Bronze batch. All downstream transformations are restricted to that batch
so separate ingestion runs cannot be mixed.
""",
        """
## Step 3 — Define reference mappings and numeric parsing

Creates the authoritative state/FIPS lookup, classifies EIA fuel codes, and defines helpers that
distinguish reported numbers from suppressed or missing values. Suppression markers become null
measures with an explicit status instead of being converted to zero.
""",
        """
## Step 4 — Normalize operational, retail, and population data

Builds the three typed Silver DataFrames, standardizes state and fuel identifiers, parses numeric
measures, enriches state names, and selects the documented output columns. Census population is
bound to Vintage 2021 metadata.
""",
        """
## Step 5 — Enforce Silver data-quality rules

Checks natural-key uniqueness, rejects negative reported measures where negatives are invalid,
and verifies complete jurisdiction coverage. Net generation is intentionally excluded from the
nonnegative rule because pumped-storage generation can legitimately be negative.
""",
        """
## Step 6 — Publish optimized Silver tables

Overwrites only the selected EIA period range, removes obsolete periods, writes the three Delta
tables at their documented grains, and optimizes the state-based access paths. The printed counts
provide a final reconciliation for the processed batch.
""",
    ],
)

GOLD = notebook(
    GOLD["cells"],
    code_markdowns=[
        """
## Step 1 — Configure Gold processing

Sets the deployment environment and expected 51-jurisdiction coverage used by the Gold
transformations and validation rules.
""",
        """
## Step 2 — Load Silver sources and select periods

Creates the Gold schema, enables Delta write optimizations, loads the three Silver tables, and
defines null-safe ratio logic. Processing is restricted to the latest eight periods common to
both operational and retail-sales data.
""",
        """
## Step 3 — Build the fuel-level analytical table

Validates EIA row-level units before calculating generation mix, fuel intensity, and
population-normalized generation. The resulting `gold_energy` DataFrame preserves the
period-state-fuel grain and labels source units explicitly.
""",
        """
## Step 4 — Build state-month electricity metrics

Aggregates fuel records to state-month totals, joins retail sales and population, and calculates
carbon-free share, fossil dependency, per-person measures, month-over-month change, state rank,
eight-month ranges, and completeness.
""",
        """
## Step 5 — Build national and population outputs

Rolls state-month values into national monthly summaries with coverage metrics and creates the
state population serving table. Both outputs retain source and retrieval metadata needed by the
application and SQL endpoint consumers.
""",
        """
## Step 6 — Build data-freshness metadata

Calculates the latest available period, retrieval timestamp, jurisdiction coverage, completeness,
and status for each EIA and Census source. These rows power transparent freshness indicators in
the State Energy Explorer.
""",
        """
## Step 7 — Validate Gold table grains and ranges

Enforces the documented natural keys, checks nonnegative and percentage ranges, and confirms that
every state-month period contains all 51 jurisdictions before any serving table is published.
""",
        """
## Step 8 — Publish Gold serving tables

Writes all five Gold DataFrames as schema-overwriting Delta tables, partitions monthly outputs by
period, applies table optimization, and prints final row counts for reconciliation.
""",
    ],
)


# Disjoint operational buckets. Never sum ALL, REN, PET, coal subtypes, or
# estimated small-scale solar together with their parents. Reconcile to ALL.
FUEL_POLICY = [
    # code, name, group, renewable, noncombustion, fossil, combustible, storage
    ("COW", "All coal products", "fossil", False, False, True, True, False),
    ("PEL", "Petroleum liquids", "fossil", False, False, True, True, False),
    ("PC", "Petroleum coke", "fossil", False, False, True, True, False),
    ("NG", "Natural gas", "fossil", False, False, True, True, False),
    ("OOG", "Other gases", "fossil", False, False, True, True, False),
    ("NUC", "Nuclear", "nuclear", False, True, False, False, False),
    ("HYC", "Conventional hydroelectric", "renewable", True, True, False, False, False),
    ("HPS", "Pumped storage (net)", "storage", False, False, False, False, True),
    ("WND", "Wind", "renewable", True, True, False, False, False),
    ("SUN", "Utility-scale solar", "renewable", True, True, False, False, False),
    ("GEO", "Geothermal", "renewable", True, True, False, False, False),
    ("WWW", "Wood and wood wastes", "bioenergy", True, False, False, True, False),
    ("WAS", "Renewable waste products", "bioenergy", True, False, False, True, False),
    ("OTH", "Other (unclassified)", "other", False, False, False, False, False),
]
KNOWN_FUEL_CODES = set(
    "LIG SPV ALL RC WAS BIT STH COW OB2 OTH PET REN TPV TSN HPS DPV LFG MLG ORW "
    "WND WNT NUC WNS ANT WOC BIO SUB PC NGO PEL RFO SUN GEO OOG HYC WOO WWW AOR "
    "BIS MSB COL DFO FOS NG OBW".split()
)


def validate_period_window(periods, expected_count=8):
    """Require a complete, contiguous monthly window; no lexicographic pseudo-dates."""
    from datetime import datetime

    values = sorted(periods)
    if len(values) != expected_count or len(set(values)) != len(values):
        raise ValueError(f"Require exactly {expected_count} distinct monthly periods.")
    dates = [datetime.strptime(value, "%Y-%m") for value in values]
    if any(date.strftime("%Y-%m") != value for date, value in zip(dates, values)):
        raise ValueError("Periods must use canonical YYYY-MM.")
    indices = [date.year * 12 + date.month for date in dates]
    if any(b - a != 1 for a, b in zip(indices, indices[1:])):
        raise ValueError("Selected periods must be consecutive months.")
    return values


def validate_reconciliation(total, components, absolute_tolerance=1.0, relative_tolerance=0.001):
    """Require net bucket generation to match ALL within 1 MWh or 0.1%."""
    import math

    values = [total, *components]
    if not components or any(value is None or not math.isfinite(value) for value in values):
        raise ValueError("Generation reconciliation requires finite reported values.")
    if abs(total - sum(components)) > max(absolute_tolerance, abs(total) * relative_tolerance):
        raise ValueError("Disjoint operational buckets do not reconcile to EIA ALL.")


def generation_quality(total, components):
    """Keep unknown fuel values unknown; reconcile only fully reported components."""
    import math

    if total is None or not math.isfinite(total) or not components:
        raise ValueError("Require a finite reported ALL total and expected fuel buckets.")
    reported = [value for value in components if value is not None]
    if any(not math.isfinite(value) for value in reported):
        raise ValueError("Nonfinite generation is invalid, not missing.")
    complete = len(reported) == len(components)
    if complete:
        validate_reconciliation(total, components)
    known_sum = sum(reported) if reported else None
    return {
        "expected_fuel_count": len(components),
        "reported_fuel_count": len(reported),
        "reported_components_mwh": known_sum,
        "reconciliation_delta_mwh": total - known_sum if known_sum is not None else None,
        "reconciliation_status": "reconciled" if complete else "incomplete",
    }


# This explicit contract is also the source of the unbound TMDL column mappings.
# (column, Spark SQL type, TMDL type)
STAR_SCHEMA = {
    "dim_state": [
        ("state_code", "string", "string"), ("state_name", "string", "string"),
        ("census_state_fips", "string", "string"),
    ],
    "dim_month": [
        ("month_key", "int", "int64"), ("period", "string", "string"),
        ("month_start", "date", "dateTime"), ("year", "int", "int64"),
        ("month_number", "int", "int64"),
    ],
    "dim_fuel": [
        ("fuel_code", "string", "string"), ("fuel_name", "string", "string"),
        ("fuel_group", "string", "string"),
        *[(name, "boolean", "boolean") for name in (
            "is_renewable", "is_noncombustion", "is_fossil", "is_combustible", "is_storage",
        )],
        ("classification_version", "string", "string"),
    ],
    "fact_generation": [
        ("month_key", "int", "int64"), ("state_code", "string", "string"),
        ("fuel_code", "string", "string"), ("generation_mwh", "double", "double"),
        ("consumption_mmbtu", "double", "double"), ("generation_status", "string", "string"),
        ("source_units_json", "string", "string"),
        ("source_url", "string", "string"), ("batch_id", "string", "string"),
        ("ingested_at_utc", "timestamp", "dateTime"),
    ],
    "fact_generation_totals": [
        ("month_key", "int", "int64"), ("state_code", "string", "string"),
        ("reported_generation_mwh", "double", "double"),
        ("expected_fuel_count", "int", "int64"), ("reported_fuel_count", "int", "int64"),
        ("reported_components_mwh", "double", "double"),
        ("reconciliation_delta_mwh", "double", "double"),
        ("reconciliation_status", "string", "string"),
        ("source_units_json", "string", "string"), ("source_url", "string", "string"),
        ("batch_id", "string", "string"), ("ingested_at_utc", "timestamp", "dateTime"),
    ],
    "fact_retail_sales": [
        ("month_key", "int", "int64"), ("state_code", "string", "string"),
        ("retail_sales_mwh", "double", "double"), ("retail_sales_status", "string", "string"),
        ("source_units_json", "string", "string"),
        ("source_url", "string", "string"), ("batch_id", "string", "string"),
        ("ingested_at_utc", "timestamp", "dateTime"),
    ],
    "fact_population": [
        ("state_code", "string", "string"), ("estimate_year", "int", "int64"),
        ("vintage", "string", "string"), ("population", "bigint", "int64"),
        ("source_url", "string", "string"), ("batch_id", "string", "string"),
        ("ingested_at_utc", "timestamp", "dateTime"),
    ],
}
STAR_GRAINS = {
    "dim_state": ["state_code"], "dim_month": ["month_key"], "dim_fuel": ["fuel_code"],
    "fact_generation": ["month_key", "state_code", "fuel_code"],
    "fact_generation_totals": ["month_key", "state_code"],
    "fact_retail_sales": ["month_key", "state_code"],
    "fact_population": ["state_code", "estimate_year", "vintage"],
}

_star_helpers = "\n\n".join(inspect.getsource(fn) for fn in (
    validate_period_window, validate_reconciliation, generation_quality,
))
STAR = notebook([
    markdown("""
# 04 — Additive analytical star schema (local authoring asset; not deployed)

Run **after 02 and 03**, attached to the same schema-enabled Lakehouse.
Default `publish_star_schema = False` computes and checks without writing tables.
Only an explicitly approved run with `True` publishes seven **new** `gold.dim_*` /
`gold.fact_*` Delta tables. The five existing Gold serving tables are untouched.

Grains and semantic contracts: `../fabric/semantic-model/README.md`.
This model excludes overlapping EIA aggregates and estimated small-scale solar,
and preserves missing/suppressed or absent fuel values as null. Reported EIA ALL totals
are stored separately with fuel coverage and reconciliation diagnostics. Fully reported
components must still reconcile; incomplete fuel aggregates must return BLANK.
Pumped storage is signed net generation, not a primary renewable or noncombustion source.
Bioenergy is renewable combustion. Noncombustion is not a zero-emissions assertion
(for example, geothermal can release naturally occurring gases). No emissions are measured.
Any required quality failure occurs before the first Delta write.
"""),
    code("""
publish_star_schema = False
expected_jurisdictions = 51
""", parameters=True),
    code(
        "from pyspark.sql import functions as F\n"
        + _star_helpers
        + "\nFUEL_POLICY = " + repr(FUEL_POLICY)
        + "\nKNOWN_FUEL_CODES = " + repr(sorted(KNOWN_FUEL_CODES))
        + "\nSTAR_SCHEMA = " + repr(STAR_SCHEMA)
        + "\nSTAR_GRAINS = " + repr(STAR_GRAINS)
        + """

if not isinstance(publish_star_schema, bool) or expected_jurisdictions != 51:
    raise ValueError("publish_star_schema must be boolean; this contract requires 50 states + DC.")
fuel = spark.table("silver.state_month_fuel").cache()
retail = spark.table("silver.state_month_retail_sales").cache()
population = spark.table("silver.state_population").cache()

def fail_if_rows(frame, message):
    if frame.limit(1).count():
        raise RuntimeError(message)

def require_key(frame, keys, name):
    null_key = F.lit(False)
    for key in keys:
        null_key = null_key | F.col(key).isNull()
    fail_if_rows(frame.where(null_key), f"{name}: null natural key")
    fail_if_rows(frame.groupBy(*keys).count().where(F.col("count") != 1),
                 f"{name}: duplicate natural key")
    if not frame.limit(1).count():
        raise RuntimeError(f"{name}: empty required table")

def require_finite(frame, column, name, nonnegative=False, nullable=False):
    value = F.col(column)
    bad = F.isnan(value) | (F.abs(value) == float("inf"))
    if not nullable:
        bad = bad | value.isNull()
    if nonnegative:
        bad = bad | (value < 0)
    fail_if_rows(frame.where(bad), f"{name}: invalid {column}")

for frame, keys, name in [
    (fuel, ["period", "state_code", "fuel_code"], "fuel"),
    (retail, ["period", "state_code"], "retail"),
    (population, ["state_code"], "population snapshot"),
]:
    require_key(frame, keys, name)
    for field in ("source_url", "batch_id", "ingested_at_utc"):
        fail_if_rows(frame.where(F.col(field).isNull()), f"{name}: missing provenance {field}")

periods = validate_period_window([r["period"] for r in retail.select("period").distinct().collect()])
if set(periods) != {r["period"] for r in fuel.select("period").distinct().collect()}:
    raise RuntimeError("Fuel and retail periods differ; do not silently intersect windows.")
batch_ids = set()
for frame in (fuel, retail, population):
    batch_ids.update(r["batch_id"] for r in frame.select("batch_id").distinct().collect())
if len(batch_ids) != 1:
    raise RuntimeError("All inputs must describe the same Bronze ingestion batch.")
fail_if_rows(fuel.where(~F.col("fuel_code").isin(KNOWN_FUEL_CODES)), "Unknown EIA fuel code: review policy")
require_finite(population, "population", "population", nonnegative=True)
fail_if_rows(population.where((F.col("population") <= 0) | F.col("estimate_year").isNull()
                              | F.col("vintage").isNull()), "Invalid Census snapshot")
fail_if_rows(population.where(
    ~F.col("vintage").rlike("^Vintage 20[0-9]{2}$")
    | (F.col("estimate_year") < 2000)
    | (F.col("estimate_year") > F.regexp_extract("vintage", "([0-9]{4})$", 1).cast("int"))
    | (F.regexp_extract("vintage", "([0-9]{4})$", 1).cast("int") > F.year(F.current_date()))
), "Invalid Census estimate-year/vintage relationship")
if population.select("vintage", "estimate_year").distinct().count() != 1:
    raise RuntimeError("Require one population snapshot; no monthly population interpolation.")
dim_state = population.select("state_code", "state_name", "census_state_fips")
expected_fips = set("01 02 04 05 06 08 09 10 11 12 13 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 36 37 38 39 40 41 42 44 45 46 47 48 49 50 51 53 54 55 56".split())
if {r["census_state_fips"] for r in dim_state.collect()} != expected_fips or dim_state.count() != 51:
    raise RuntimeError("Population must cover exactly the 50 states and DC.")
require_key(dim_state, ["census_state_fips"], "state FIPS")
fail_if_rows(dim_state.where(F.col("state_name").isNull() | (F.trim("state_name") == "")),
             "State dimension requires names")
dim_month = (spark.createDataFrame([(p,) for p in periods], "period string")
    .withColumn("month_start", F.to_date(F.concat("period", F.lit("-01"))))
    .withColumn("month_key", F.regexp_replace("period", "-", "").cast("int"))
    .withColumn("year", F.year("month_start"))
    .withColumn("month_number", F.month("month_start")))
dim_fuel = spark.createDataFrame(FUEL_POLICY,
    "fuel_code string, fuel_name string, fuel_group string, is_renewable boolean, "
    "is_noncombustion boolean, is_fossil boolean, is_combustible boolean, is_storage boolean"
).withColumn("classification_version", F.lit("demo14-operational-v1"))
leaf = fuel.join(F.broadcast(dim_fuel.select("fuel_code")), "fuel_code", "inner").cache()
require_finite(leaf, "generation_mwh", "generation", nullable=True)
fail_if_rows(leaf.where(
    F.col("generation_status").isNull()
    | ~F.col("generation_status").isin("reported", "missing", "suppressed")
    | ((F.col("generation_status") == "reported") & F.col("generation_mwh").isNull())
    | ((F.col("generation_status") != "reported") & F.col("generation_mwh").isNotNull())
), "Generation value/status mismatch; invalid numbers are not missing data.")
require_finite(leaf, "consumption_for_eg_btu", "fuel input", nonnegative=True, nullable=True)
require_finite(retail, "retail_sales_mwh", "retail", nonnegative=True)
fail_if_rows(retail.where(F.col("retail_sales_status").isNull() | (F.col("retail_sales_status") != "reported")),
             "Suppressed/missing required retail sales")

""" + ENERGY_UNIT_HELPERS + """
leaf = normalize_energy_column(leaf, "generation_mwh", "generation_units_raw", "MWh")
leaf = normalize_energy_column(
    leaf, "consumption_for_eg_btu", "consumption_for_eg_btu_units_raw", "MMBtu",
    "consumption_mmbtu",
)
retail = normalize_energy_column(retail, "retail_sales_mwh", "retail_sales_units_raw", "MWh")
all_totals = fuel.where(F.col("fuel_code") == "ALL")
require_finite(all_totals, "generation_mwh", "ALL total")
fail_if_rows(all_totals.where(F.col("generation_status").isNull()
                             | (F.col("generation_status") != "reported")), "Unreported ALL total")
all_totals = normalize_energy_column(all_totals, "generation_mwh", "generation_units_raw", "MWh")
universe = dim_month.select("period").crossJoin(dim_state.select("state_code"))
for frame, name in [(retail, "retail"), (all_totals, "ALL")]:
    actual = frame.select("period", "state_code").distinct()
    fail_if_rows(universe.join(actual, ["period", "state_code"], "left_anti"), f"{name}: missing state-month")
    fail_if_rows(actual.join(universe, ["period", "state_code"], "left_anti"), f"{name}: orphan state-month")
fail_if_rows(leaf.select("period", "state_code").distinct()
             .join(universe, ["period", "state_code"], "left_anti"), "Fuel: orphan state-month")
provenance = ["source_url", "batch_id", "ingested_at_utc"]
grid = (all_totals.select("period", "state_code",
            *[F.col(field).alias("_total_" + field) for field in provenance])
        .crossJoin(dim_fuel.select("fuel_code")))
leaf = (grid.join(leaf, ["period", "state_code", "fuel_code"], "left")
        .withColumn("generation_status", F.coalesce("generation_status", F.lit("absent"))))
for field in provenance:
    leaf = leaf.withColumn(field, F.coalesce(F.col(field), F.col("_total_" + field)))
leaf = leaf.drop(*["_total_" + field for field in provenance]).cache()
reconciled = (leaf.groupBy("period", "state_code")
    .agg(F.collect_list(F.struct("fuel_code", "generation_mwh")).alias("components"))
    .join(all_totals.select("period", "state_code", F.col("generation_mwh").alias("total")),
          ["period", "state_code"]))
quality_rows = []
for row in reconciled.collect():
    try:
        quality = generation_quality(row["total"], [part["generation_mwh"] for part in row["components"]])
    except ValueError as exc:
        raise RuntimeError(f"Fuel reconciliation failed for {row['state_code']} {row['period']}: {exc}") from exc
    quality_rows.append({"period": row["period"], "state_code": row["state_code"], **quality})
fuel_quality = spark.createDataFrame(quality_rows,
    "period string, state_code string, expected_fuel_count int, reported_fuel_count int, "
    "reported_components_mwh double, reconciliation_delta_mwh double, reconciliation_status string")

def month_key(frame):
    return frame.withColumn("month_key", F.regexp_replace("period", "-", "").cast("int"))

fact_generation = month_key(leaf)
fact_generation_totals = month_key(
    all_totals.withColumnRenamed("generation_mwh", "reported_generation_mwh")
    .join(fuel_quality, ["period", "state_code"]))
fact_retail_sales = month_key(retail)
fact_population = population
outputs = {
    "dim_state": dim_state, "dim_month": dim_month, "dim_fuel": dim_fuel,
    "fact_generation": fact_generation, "fact_retail_sales": fact_retail_sales,
    "fact_generation_totals": fact_generation_totals,
    "fact_population": fact_population,
}
# Cast/select the public schema, materialize, and validate ALL outputs before publication.
for name, frame in list(outputs.items()):
    frame = frame.select(*[F.col(col).cast(kind).alias(col) for col, kind, _ in STAR_SCHEMA[name]]).cache()
    frame.count()
    require_key(frame, STAR_GRAINS[name], name)
    outputs[name] = frame
for name, dimensions in {
    "fact_generation": [("state_code", "dim_state"), ("month_key", "dim_month"), ("fuel_code", "dim_fuel")],
    "fact_generation_totals": [("state_code", "dim_state"), ("month_key", "dim_month")],
    "fact_retail_sales": [("state_code", "dim_state"), ("month_key", "dim_month")],
    "fact_population": [("state_code", "dim_state")],
}.items():
    for key, dimension in dimensions:
        fail_if_rows(outputs[name].join(outputs[dimension].select(key), key, "left_anti"),
                     f"{name}: orphan {key}")
print({"quality": "passed", "batch_id": next(iter(batch_ids)),
       "periods": periods, "rows": {name: frame.count() for name, frame in outputs.items()},
       "fuel_quality": [row.asDict() for row in fuel_quality.groupBy("reconciliation_status").count().collect()],
       "publication_requested": publish_star_schema})
"""
    ),
    markdown("""
## Explicit publication boundary

All required checks above must succeed first. Writes below are **not a multi-table transaction**.
Serialize refreshes; a runtime write failure can leave mixed tables. Do not refresh/rebind any
semantic model until every write has succeeded and batch IDs have been reconciled.
No existing `gold.gold_*` table is written here. No semantic model or pipeline is deployed.
"""),
    code("""
if publish_star_schema:
    spark.sql("CREATE SCHEMA IF NOT EXISTS gold")
    for name, frame in outputs.items():
        (frame.write.format("delta").mode("overwrite").option("overwriteSchema", "true")
         .saveAsTable(f"gold.{name}"))
    print("Published seven analytical Delta tables. Verify all fact batch_ids before model refresh.")
else:
    print("Validation only: no Delta tables were written.")
"""),
])


SEMANTIC_TABLES = {
    "dim_state": "State", "dim_month": "Month", "dim_fuel": "Fuel",
    "fact_generation": "Generation", "fact_retail_sales": "Retail Sales",
    "fact_generation_totals": "Generation Totals",
    "fact_population": "Population",
    "gold_data_freshness": "Data Quality",
}

# Verified against freshness_schema in GOLD, not a new Gold serving schema.
QUALITY_SCHEMA = [
    ("dataset_name", "string", "string"), ("source", "string", "string"),
    ("latest_available_period", "string", "string"),
    ("latest_selected_period", "string", "string"),
    ("earliest_selected_period", "string", "string"),
    ("retrieved_at_utc", "timestamp", "dateTime"),
    ("expected_jurisdictions", "int", "int64"),
    ("actual_jurisdictions", "int", "int64"),
    ("completeness_pct", "double", "double"),
    ("status", "string", "string"), ("notes", "string", "string"),
]
MODEL_SCHEMA = {**STAR_SCHEMA, "gold_data_freshness": QUALITY_SCHEMA}
MODEL_GRAINS = {**STAR_GRAINS, "gold_data_freshness": ["dataset_name"]}
QUALITY_MEASURES = {
    "Source Dataset Count": ("COALESCE(DISTINCTCOUNT('Data Quality'[dataset_name]), 0)", "#,##0"),
    "Incomplete Dataset Count": (
        "CALCULATE([Source Dataset Count], KEEPFILTERS('Data Quality'[status] <> \"complete\"))", "#,##0"),
    "Latest Retrieval UTC": ("MAX('Data Quality'[retrieved_at_utc])", 'yyyy-MM-dd HH:mm:ss "UTC"'),
}

# Ratios are computed from additive numerators, never averaged row-level percentages.
MEASURES = {
    "Net Generation MWh": (
        "IF(ISCROSSFILTERED('Fuel'), [Complete Fuel Generation MWh], [All Fuel Net Generation MWh])", "#,##0.00"),
    "Fuel Generation Coverage": (
        "DIVIDE(COALESCE(COUNT('Generation'[generation_mwh]), 0), COUNTROWS('Generation'))", "0.00%"),
    "Missing Fuel Value Count": (
        "COUNTROWS('Generation') - COUNT('Generation'[generation_mwh])", "#,##0"),
    "Complete Fuel Generation MWh": (
        "IF([Fuel Generation Coverage] = 1, SUM('Generation'[generation_mwh]))", "#,##0.00"),
    "Retail Sales MWh": ("SUM('Retail Sales'[retail_sales_mwh])", "#,##0.00"),
    "Population Snapshot": (
        "IF(HASONEVALUE('Population'[estimate_year]) && HASONEVALUE('Population'[vintage]), "
        "SUM('Population'[population]))", "#,##0"),
    "Retail kWh per Resident": ("DIVIDE([Retail Sales MWh] * 1000, [Population Snapshot])", "#,##0.00"),
    "Generation MWh per 1000 Residents": (
        "DIVIDE([Net Generation MWh] * 1000, [Population Snapshot])", "#,##0.00"),
    "Supply Balance Proxy": ("IF([Retail Sales MWh] > 0, DIVIDE([Net Generation MWh], [Retail Sales MWh]))", "0.000"),
    "Renewable MWh": (
        "CALCULATE([Net Generation MWh], KEEPFILTERS('Fuel'[is_renewable] = TRUE()))", "#,##0.00"),
    "Noncombustion MWh": (
        "CALCULATE([Net Generation MWh], KEEPFILTERS('Fuel'[is_noncombustion] = TRUE()))", "#,##0.00"),
    "Fossil MWh": (
        "CALCULATE([Net Generation MWh], KEEPFILTERS('Fuel'[is_fossil] = TRUE()))", "#,##0.00"),
    "Pumped Storage Net MWh": (
        "CALCULATE([Net Generation MWh], KEEPFILTERS('Fuel'[is_storage] = TRUE()))", "#,##0.00"),
    "All Fuel Net Generation MWh": (
        "CALCULATE(SUM('Generation Totals'[reported_generation_mwh]), REMOVEFILTERS('Fuel'))", "#,##0.00"),
    "Generation Mix Share": (
        "IF([All Fuel Net Generation MWh] > 0, DIVIDE([Complete Fuel Generation MWh], [All Fuel Net Generation MWh]))", "0.00%"),
    "Renewable Share": (
        "IF([All Fuel Net Generation MWh] > 0, DIVIDE([Renewable MWh], [All Fuel Net Generation MWh]))", "0.00%"),
    "Noncombustion Share": (
        "IF([All Fuel Net Generation MWh] > 0, DIVIDE([Noncombustion MWh], [All Fuel Net Generation MWh]))", "0.00%"),
    "Fossil Share": (
        "IF([All Fuel Net Generation MWh] > 0, DIVIDE([Fossil MWh], [All Fuel Net Generation MWh]))", "0.00%"),
    "Combustible Input MMBtu": (
        "IF([Combustible Input Coverage] = 1, "
        "CALCULATE(SUM('Generation'[consumption_mmbtu]), KEEPFILTERS('Fuel'[is_combustible] = TRUE()), "
        "KEEPFILTERS('Generation'[generation_mwh] > 0), KEEPFILTERS(NOT ISBLANK('Generation'[consumption_mmbtu]))))", "#,##0.00"),
    "Matched Combustible Generation MWh": (
        "IF([Combustible Input Coverage] = 1, "
        "CALCULATE([Complete Fuel Generation MWh], KEEPFILTERS('Fuel'[is_combustible] = TRUE()), "
        "KEEPFILTERS('Generation'[generation_mwh] > 0), KEEPFILTERS(NOT ISBLANK('Generation'[consumption_mmbtu]))))", "#,##0.00"),
    "Combustible Input Coverage": (
        "VAR _expected = CALCULATE(COUNTROWS('Generation'), KEEPFILTERS('Fuel'[is_combustible] = TRUE())) "
        "VAR _reported = CALCULATE(COUNTROWS('Generation'), KEEPFILTERS('Fuel'[is_combustible] = TRUE()), "
        "KEEPFILTERS(NOT ISBLANK('Generation'[generation_mwh])), "
        "KEEPFILTERS(NOT ISBLANK('Generation'[consumption_mmbtu]))) "
        "RETURN DIVIDE(COALESCE(_reported, 0), _expected)", "0.00%"),
    "Combustible Intensity MMBtu per MWh": (
        "DIVIDE([Combustible Input MMBtu], [Matched Combustible Generation MWh])", "0.000"),
    "Retail Previous Month MWh": (
        "VAR _month = SELECTEDVALUE('Month'[month_start]) "
        "RETURN IF(NOT ISBLANK(_month), CALCULATE([Retail Sales MWh], REMOVEFILTERS('Month'), "
        "'Month'[month_start] = EDATE(_month, -1)))", "#,##0.00"),
    "Retail Month over Month": (
        "VAR _previous = [Retail Previous Month MWh] "
        "RETURN IF(HASONEVALUE('Month'[month_start]) && _previous > 0, "
        "DIVIDE([Retail Sales MWh] - _previous, _previous))", "0.00%"),
    "Retail Trailing 3 Month Average MWh": (
        "VAR _month = SELECTEDVALUE('Month'[month_start]) "
        "VAR _window = FILTER(ALL('Month'), 'Month'[month_start] <= _month "
        "&& 'Month'[month_start] > EDATE(_month, -3)) "
        "RETURN IF(NOT ISBLANK(_month) && COUNTROWS(_window) = 3, "
        "DIVIDE(CALCULATE([Retail Sales MWh], REMOVEFILTERS('Month'), _window), 3))", "#,##0.00"),
}


def analytical_assets():
    """Return local-only, deliberately unbound authoring assets, not REST payloads."""
    assets = {}
    contract = {
        "status": "LOCAL_MODEL_SOURCE_CONTRACT_NOT_BOUND_OR_RUNTIME_VERIFIED",
        "tables": {
            f"gold.{name}": {
                "grain": MODEL_GRAINS[name],
                "source_kind": "existing_serving_table" if name == "gold_data_freshness" else "new_star_table",
                "columns": [{"name": column, "spark_type": spark_type, "tmdl_type": tmdl_type}
                            for column, spark_type, tmdl_type in columns],
            }
            for name, columns in MODEL_SCHEMA.items()
        },
    }
    assets["fabric/semantic-model/schema-contract.json"] = json.dumps(contract, indent=2) + "\n"
    root = "fabric/semantic-model/definition/"
    assets[root + "database.tmdl"] = "database Demo14EnergyTemplate\n\tcompatibilityLevel: 1604\n"
    assets[root + "model.tmdl"] = (
        "model Model\n\tculture: en-US\n\tdefaultPowerBIDataSourceVersion: powerBI_V3\n\tsourceQueryCulture: en-US\n"
        "\tdiscourageImplicitMeasures\n\n"
        + "\n".join(f"ref table '{name}'" for name in SEMANTIC_TABLES.values()) + "\n"
    )
    hidden = {
        "month_key", "state_code", "fuel_code", "census_state_fips",
        "generation_mwh", "reported_generation_mwh", "reported_components_mwh",
        "reconciliation_delta_mwh", "expected_fuel_count", "reported_fuel_count",
        "retail_sales_mwh", "consumption_mmbtu", "population",
        "batch_id", "source_url", "source_units_json", "ingested_at_utc",
    }
    for physical, name in SEMANTIC_TABLES.items():
        description = " Disconnected dataset-level snapshot; not a pipeline/Spark health signal." if name == "Data Quality" else ""
        text = f"/// gold.{physical}; grain: {', '.join(MODEL_GRAINS[physical])}. UNBOUND authoring template.{description}\ntable '{name}'\n"
        measures = MEASURES if name == "Generation" else QUALITY_MEASURES if name == "Data Quality" else {}
        for measure, (dax, fmt) in measures.items():
            text += f"\n\tmeasure '{measure}' = {dax}\n\t\tformatString: {fmt}\n"
        for column, _, tmdl_type in MODEL_SCHEMA[physical]:
            text += f"\n\tcolumn {column}\n\t\tdataType: {tmdl_type}\n\t\tsourceColumn: {column}\n\t\tsummarizeBy: none\n"
            if column in hidden or (name == "Data Quality" and column == "retrieved_at_utc"):
                text += "\t\tisHidden\n"
        assets[root + f"tables/{name}.tmdl"] = text
    relationships = []
    for fact, dimensions in {
        "Generation": [("month_key", "Month"), ("state_code", "State"), ("fuel_code", "Fuel")],
        "Generation Totals": [("month_key", "Month"), ("state_code", "State")],
        "Retail Sales": [("month_key", "Month"), ("state_code", "State")],
        "Population": [("state_code", "State")],
    }.items():
        for column, dimension in dimensions:
            name = f"{fact.replace(' ', '')}_{dimension}_{column}"
            relationships.append(
                f"relationship {name}\n\tfromColumn: '{fact}'.{column}\n"
                f"\ttoColumn: '{dimension}'.{column}\n\tfromCardinality: many\n"
                "\ttoCardinality: one\n\tcrossFilteringBehavior: oneDirection\n"
            )
    assets[root + "relationships.tmdl"] = "\n".join(relationships)
    bindings = {
        "status": "UNBOUND_AUTHORING_TEMPLATE_NOT_A_FABRIC_API_PAYLOAD",
        "intended_storage_mode": "DirectLake",
        "workspace_id": None, "lakehouse_id": None, "semantic_model_id": None,
        "tables": {name: {"schema": "gold", "entity": physical, "grain": MODEL_GRAINS[physical],
                          "disconnected": name == "Data Quality"}
                   for physical, name in SEMANTIC_TABLES.items()},
        "binding_gate": [
            "User approves verified deployment target and source schema.",
            "All seven Delta tables published and fact batch IDs reconciled.",
            "Missing fuel values remain null; incomplete fuel aggregates are BLANK with explicit coverage.",
            "Verify existing gold.gold_data_freshness schema and snapshot separately; it is not star-run health.",
            "Author real source expression/partitions using verified runtime contract.",
            "Deserialize with Microsoft TOM/TMDL; execute DAX acceptance queries before binding app.",
        ],
    }
    assets["fabric/semantic-model/binding-plan.json"] = json.dumps(bindings, indent=2) + "\n"
    plan = {
        "status": "AUTHORING_PLAN_NOT_A_FABRIC_PIPELINE_DEFINITION_OR_API_PAYLOAD",
        "description": "Recreate in Fabric UI and export its verified definition only after approval.",
        "profiles": {
            "direct_api": "01_bronze_ingest.ipynb",
            "azure_landing": "01a_bronze_from_azure_landing.ipynb",
        },
        "choose_exactly_one_profile": True,
        "activities": [
            {"name": "Bronze", "notebook": "${selected_profile}", "depends_on": []},
            {"name": "Silver", "notebook": "02_silver_normalize.ipynb", "depends_on": ["Bronze"]},
            {"name": "GoldServing", "notebook": "03_gold_energy_explorer.ipynb", "depends_on": ["Silver"]},
            {"name": "AnalyticalStar", "notebook": "04_gold_star_schema.ipynb", "depends_on": ["GoldServing"]},
        ],
        "dependency_condition": "Succeeded",
        "parameters": {
            "environment": "dev", "census_vintage": "2021",
            "census_estimate_year": None, "census_dataset": "pep/population",
            "publish_star_schema": False,
        },
        "constraints": [
            "No schedule, remote IDs, credentials, connection binding, or remote writes in this asset.",
            "Maximum one active run; no source mutation during Silver/Gold/star processing.",
            "Set timeout/retry/identity using the verified Fabric UI; do not blindly retry Bronze append.",
            "Do not refresh a semantic model unless every publication succeeds.",
        ],
    }
    assets["fabric/pipeline/pipeline-authoring-template.json"] = json.dumps(plan, indent=2) + "\n"
    return assets


def main() -> None:
    NOTEBOOKS.mkdir(parents=True, exist_ok=True)
    artifacts = {
        "01_bronze_ingest.ipynb": BRONZE,
        "01a_bronze_from_azure_landing.ipynb": AZURE_BRONZE,
        "02_silver_normalize.ipynb": SILVER,
        "03_gold_energy_explorer.ipynb": GOLD,
        "04_gold_star_schema.ipynb": STAR,
    }
    for name, payload in artifacts.items():
        path = NOTEBOOKS / name
        path.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
        print(path)
    for name, content in analytical_assets().items():
        path = ROOT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        print(path)


if __name__ == "__main__":
    main()
