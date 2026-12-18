"""Offline stdlib checks; no Spark, TOM, DAX engine, credentials, or remote writes."""
from __future__ import annotations

import ast
import inspect
import json
import re
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_energy_notebooks as build
import ingest_energy_once as ingest


NOTEBOOKS = {
    "01_bronze_ingest.ipynb": build.BRONZE,
    "01a_bronze_from_azure_landing.ipynb": build.AZURE_BRONZE,
    "02_silver_normalize.ipynb": build.SILVER,
    "03_gold_energy_explorer.ipynb": build.GOLD,
    "04_gold_star_schema.ipynb": build.STAR,
}
FIPS = "01 02 04 05 06 08 09 10 11 12 13 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 36 37 38 39 40 41 42 44 45 46 47 48 49 50 51 53 54 55 56".split()


def source(nb):
    return "\n".join("".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code")


def functions_from_notebook(nb, names):
    """Execute only selected pure stdlib helpers, not any Spark/requests cell."""
    nodes = [node for node in ast.parse(source(nb)).body
             if isinstance(node, ast.FunctionDef) and node.name in names]
    namespace = {}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<notebook helpers>", "exec"), namespace)
    if not set(names).issubset(namespace):
        raise AssertionError("Missing embedded notebook helper.")
    return namespace


def census_payload(config=None):
    config = config or ingest.census_configuration()
    return [["NAME", config["variable"], "state"]] + [
        [f"Fixture state {fips}", str(1000 + index), fips] for index, fips in enumerate(FIPS)
    ]


class CensusConfigurationTests(unittest.TestCase):
    def test_baseline_default_preserved(self):
        config = ingest.census_configuration()
        self.assertEqual(config["url"], ingest.CENSUS_URL)
        self.assertEqual(config["variable"], ingest.CENSUS_VARIABLE)
        self.assertEqual(config["dataset_name"], "census_population_vintage_2021")
        self.assertEqual(config["estimate_year"], 2021)

    def test_explicit_vintage_estimate_and_dataset(self):
        # Configuration fixture, NOT a claim that this dataset exists.
        config = ingest.census_configuration("2024", "2023", "pep/population")
        self.assertEqual(config["variable"], "POP_2023")
        self.assertEqual(config["vintage"], "2024")
        self.assertEqual(config["url"], "https://api.census.gov/data/2024/pep/population")

    def test_bad_years_fail(self):
        for vintage, year in [
            ("21", None), ("2021/../../x", None), ("2021", "2022"),
            (str(date.today().year + 1), None), ("1999", None), ("2021", "nan"),
        ]:
            with self.subTest(vintage=vintage, year=year), self.assertRaises(ValueError):
                ingest.census_configuration(vintage, year)

    def test_bad_paths_fail(self):
        for dataset in ["https://evil.example/x", "../population", "/pep/population",
                        "pep//population", "pep/population?key=x", "pep\\population", "pep/2021"]:
            with self.subTest(dataset=dataset), self.assertRaises(ValueError):
                ingest.census_configuration(dataset=dataset)

    def test_metadata_must_verify_requested_population_year(self):
        config = ingest.census_configuration()
        good = {"variables": {"POP_2021": {
            "predicateType": "int", "label": "Population Estimate, July 1, 2021",
        }}}
        ingest.validate_census_metadata(config, good)
        for mutation in [
            {}, None, [], {"variables": None}, {"variables": {"POP_2021": None}},
            {"variables": {"POP_2021": {"predicateType": "int", "label": None}}},
            {"variables": {"POP_2021": {"predicateType": "int", "label": "Population 2020"}}},
            {"variables": {"POP_2021": {"predicateType": "float", "label": "Population 2021"}}},
            {"variables": {"POP_2021": {"predicateType": "int", "label": "Other 2021"}}},
        ]:
            with self.subTest(metadata=mutation), self.assertRaises(RuntimeError):
                ingest.validate_census_metadata(config, mutation)

    def test_census_exact_jurisdictions_and_positive_population(self):
        config = ingest.census_configuration()
        payload = census_payload()
        payload.append(["Puerto Rico fixture", "123", "72"])
        rows = ingest.validate_census_payload(config, payload)
        self.assertEqual(len(rows), 51)
        self.assertEqual({row["state"] for row in rows}, set(FIPS))
        invalids = []
        duplicate = census_payload()
        duplicate[-1] = duplicate[-2]
        invalids.append(duplicate)
        invalids.append(census_payload()[:-1])
        invalids.append([["NAME", "POP_2020", "state"], *census_payload()[1:]])
        invalids.append([["NAME", "POP_2021", "state", "state"], *census_payload()[1:]])
        for value in ["0", "-1", "nan", "1.5", None, "1,000", "１２３"]:
            bad = census_payload()
            bad[1][1] = value
            invalids.append(bad)
        malformed = census_payload()
        malformed[1].pop()
        invalids.append(malformed)
        for bad in invalids:
            with self.subTest(payload=bad[:2]), self.assertRaises(RuntimeError):
                ingest.validate_census_payload(config, bad)

    def test_loader_and_embedded_notebook_share_config_and_validation(self):
        names = ["census_configuration", "validate_census_metadata", "validate_census_payload"]
        namespace = functions_from_notebook(build.BRONZE, names)
        for name in names:
            self.assertIn(inspect.getsource(getattr(ingest, name)).strip(), source(build.BRONZE))
        for vintage, year in [("2021", None), ("2024", "2023")]:
            expected = ingest.census_configuration(vintage, year)
            actual = namespace["census_configuration"](vintage, year)
            self.assertEqual(actual, expected)
            self.assertEqual(namespace["validate_census_payload"](actual, census_payload(actual)),
                             ingest.validate_census_payload(expected, census_payload(expected)))
        with self.assertRaises(ValueError):
            namespace["census_configuration"]("2021", "2022")

    def test_loader_records_and_manifest_preserve_explicit_config(self):
        config = ingest.census_configuration("2024", "2023")
        metadata = {"variables": {"POP_2023": {
            "predicateType": "int", "label": "Population Estimate, July 1, 2023",
        }}}
        periods = ingest._month_sequence("2025-08", 8)
        operational = [{"period": period, "location": "AL", "fueltypeid": "NG", "generation": "1"}
                       for period in periods]
        retail = [{"period": period, "stateid": "AL", "sales": "2"} for period in periods]
        with patch.object(ingest, "_metadata_end_period", return_value="2025-08"), \
             patch.object(ingest, "_eia_pages", side_effect=[
                 ("https://api.eia.gov/v2/operational/data/", {"units": {}}, operational),
                 ("https://api.eia.gov/v2/retail/data/", {"units": {}}, retail),
             ]), patch.object(ingest, "_json_get", side_effect=[metadata, census_payload(config)]) as get:
            records, manifest = ingest._collect_records("fixture-key", "fixture-key", config)
        self.assertEqual(get.call_args_list[0].args[0], config["url"] + "/variables.json")
        self.assertEqual(manifest["census_config"], config)
        population = [r for r in records if r["dataset_name"] == config["dataset_name"]]
        self.assertEqual(len(population), 51)
        self.assertEqual(json.loads(population[0]["source_metadata_json"]), config)
        self.assertEqual(population[0]["source_url"], config["url"])
        self.assertNotIn("fixture-key", json.dumps(records))
        self.assertEqual({r["batch_id"] for r in records}, {manifest["batch_id"]})


class TransformationTests(unittest.TestCase):
    def test_live_eia_unit_scales_and_missing_units(self):
        helpers = [build.energy_unit_factor]
        for nb in (build.GOLD, build.STAR):
            helpers.append(functions_from_notebook(nb, ["energy_unit_factor"])["energy_unit_factor"])
        for factor in helpers:
            for unit, target, value, expected in [
                ("thousand megawatthours", "MWh", 2.5, 2500.0),
                ("million kilowatt hours", "MWh", 2.5, 2500.0),
                ("million MMBtu", "MMBtu", 0.02, 20000.0),
                ("MWh", "MWh", -5, -5.0),
                ("million Btu", "MMBtu", 7, 7.0),
            ]:
                self.assertEqual(value * factor(unit, target), expected)
            for unit, target in [(None, "MWh"), ("", "MWh"), ("MW", "MWh"),
                                 ("million MMBtu", "MWh"), ("MWh", "unknown")]:
                with self.assertRaises(ValueError):
                    factor(unit, target)

    def test_month_window_across_year_boundary(self):
        periods = ingest._month_sequence("2025-04", 8)
        self.assertEqual(periods[0], "2024-09")
        self.assertEqual(build.validate_period_window(periods), periods)
        namespace = functions_from_notebook(build.STAR, ["validate_period_window"])
        self.assertEqual(namespace["validate_period_window"](periods), periods)

    def test_bad_month_windows_fail(self):
        good = ingest._month_sequence("2025-08", 8)
        for periods in [good[:-1], [good[0]] + good[:-1],
                        ["2024-12"] + good[1:], good[:-1] + ["2025-13"],
                        good[:-1] + ["2025-8"]]:
            with self.subTest(periods=periods), self.assertRaises(ValueError):
                build.validate_period_window(periods)

    def test_reconciliation_retains_negative_pumped_storage(self):
        build.validate_reconciliation(95.0, [100.0, -5.0])
        namespace = functions_from_notebook(build.STAR, ["validate_reconciliation"])
        namespace["validate_reconciliation"](95.0, [100.0, -5.0])
        with self.assertRaises(ValueError):
            build.validate_reconciliation(95.0, [100.0, 5.0])

    def test_reconciliation_rounding_and_nonfinite_guards(self):
        build.validate_reconciliation(1000.0, [600.0, 399.5])
        for total, parts in [(100.0, []), (None, [1.0]), (100.0, [float("nan")]),
                             (100.0, [float("inf")]), (100.0, [90.0])]:
            with self.subTest(total=total, parts=parts), self.assertRaises(ValueError):
                build.validate_reconciliation(total, parts)

    def test_missing_fuel_values_preserve_reported_total_and_expose_coverage(self):
        helpers = [build.generation_quality, functions_from_notebook(
            build.STAR, ["validate_reconciliation", "generation_quality"])["generation_quality"]]
        for quality in helpers:
            result = quality(9367415.19, [9126769.61, None])
            self.assertEqual(result["expected_fuel_count"], 2)
            self.assertEqual(result["reported_fuel_count"], 1)
            self.assertAlmostEqual(result["reported_components_mwh"], 9126769.61)
            self.assertAlmostEqual(result["reconciliation_delta_mwh"], 240645.58)
            self.assertEqual(result["reconciliation_status"], "incomplete")
            empty = quality(100.0, [None, None])
            self.assertIsNone(empty["reported_components_mwh"])
            self.assertIsNone(empty["reconciliation_delta_mwh"])
            self.assertEqual(empty["reported_fuel_count"], 0)
            self.assertEqual(quality(95.0, [100.0, -5.0])["reconciliation_status"], "reconciled")
            for total, parts in [(100.0, [90.0, 0.0]), (None, [None]),
                                 (100.0, [float("nan"), None]), (100.0, [float("inf"), None])]:
                with self.subTest(total=total, parts=parts), self.assertRaises(ValueError):
                    quality(total, parts)

    def test_disjoint_fuel_policy_and_operational_carbon_flags(self):
        policy = {row[0]: row for row in build.FUEL_POLICY}
        self.assertEqual(len(policy), len(build.FUEL_POLICY))
        self.assertFalse({"ALL", "REN", "FOS", "COL", "PET", "DPV", "TSN", "SPV"} & policy.keys())
        self.assertTrue(policy.keys() <= build.KNOWN_FUEL_CODES)
        self.assertIn("COW", policy)
        self.assertEqual(policy["HPS"][3:], (False, False, False, False, True))
        for code in ("WWW", "WAS"):
            self.assertTrue(policy[code][3])  # renewable
            self.assertFalse(policy[code][4])  # not noncombustion
            self.assertTrue(policy[code][6])  # combustible
        self.assertFalse(policy["NUC"][3])
        self.assertTrue(policy["NUC"][4])

    def test_weighted_ratios_population_and_storage_fixture(self):
        # Independent arithmetic acceptance fixture, not a DAX engine evaluation.
        state_rows = [
            {"population": 100, "sales": 10, "generation": 20, "renewable": 10},
            {"population": 900, "sales": 90, "generation": 80, "renewable": 0},
        ]
        weighted_share = sum(r["renewable"] for r in state_rows) / sum(r["generation"] for r in state_rows)
        self.assertEqual(weighted_share, 0.1)
        self.assertNotEqual(weighted_share, (0.5 + 0.0) / 2)
        # Two months of sales / one population snapshot, not repeated monthly population.
        kwh_per_resident = (2 * sum(r["sales"] for r in state_rows) * 1000
                            / sum(r["population"] for r in state_rows))
        self.assertEqual(kwh_per_resident, 200)
        self.assertGreater(100 / (100 - 5), 1)  # net generation share need not cap at 100%


class AssetContractTests(unittest.TestCase):
    def test_generated_files_are_current_and_deterministic(self):
        for name, nb in NOTEBOOKS.items():
            path = build.NOTEBOOKS / name
            self.assertEqual(path.read_text(encoding="utf-8"), json.dumps(nb, indent=1) + "\n", name)
        first = build.analytical_assets()
        self.assertEqual(first, build.analytical_assets())
        for name, content in first.items():
            self.assertEqual((build.ROOT / name).read_text(encoding="utf-8"), content, name)

    def test_all_notebook_python_cells_compile_and_have_no_saved_outputs(self):
        for name, nb in NOTEBOOKS.items():
            self.assertEqual(nb["nbformat"], 4)
            for index, cell in enumerate(nb["cells"]):
                if cell["cell_type"] == "code":
                    compile("".join(cell["source"]), f"{name}:{index}", "exec")
                    self.assertIsNone(cell["execution_count"])
                    self.assertEqual(cell["outputs"], [])

    def test_star_is_additive_validate_only_by_default(self):
        text = source(build.STAR)
        self.assertIn("publish_star_schema = False", text)
        publication = text.index("if publish_star_schema:")
        for check in ["generation_quality(row", "require_finite(leaf", "left_anti",
                      "energy_unit_factor(unit, target)", "All inputs must describe the same Bronze ingestion batch",
                      "require_key(frame, STAR_GRAINS"]:
            self.assertLess(text.index(check), publication)
        self.assertNotIn('saveAsTable("gold.gold_', text)
        self.assertNotIn('CREATE SCHEMA', text[:publication])
        self.assertEqual(text.count(".saveAsTable("), 1)
        self.assertNotIn("F.abs(F.col(\"generation_mwh\"))", text)

    def test_baseline_five_gold_tables_preserved(self):
        tables = set(re.findall(r'"(gold\.gold_[a-z_]+)": \(', source(build.GOLD)))
        self.assertEqual(tables, {
            "gold.gold_state_month_energy", "gold.gold_state_month_electricity",
            "gold.gold_state_population", "gold.gold_national_month_summary",
            "gold.gold_data_freshness",
        })
        self.assertNotIn('F.lit("EIA v2 operational + retail-sales; Census PEP Vintage 2021")',
                         source(build.GOLD))

    def test_schema_contract_and_tmdl_column_mapping(self):
        assets = build.analytical_assets()
        contract = json.loads(assets["fabric/semantic-model/schema-contract.json"])
        self.assertEqual(len(contract["tables"]), 8)
        for physical, columns in build.MODEL_SCHEMA.items():
            name = build.SEMANTIC_TABLES[physical]
            tmdl = assets[f"fabric/semantic-model/definition/tables/{name}.tmdl"]
            mappings = re.findall(r"\tcolumn (\w+)\n\t\tdataType: (\w+)\n\t\tsourceColumn: (\w+)", tmdl)
            self.assertEqual(mappings, [(col, kind, col) for col, _, kind in columns])
            self.assertEqual(contract["tables"]["gold." + physical]["grain"], build.MODEL_GRAINS[physical])
            self.assertFalse("\tpartition" in tmdl)
        bindings = json.loads(assets["fabric/semantic-model/binding-plan.json"])
        for key in ["workspace_id", "lakehouse_id", "semantic_model_id"]:
            self.assertIsNone(bindings[key])

    def test_dax_table_column_references_exist(self):
        semantic_columns = {build.SEMANTIC_TABLES[physical]: {c[0] for c in columns}
                            for physical, columns in build.MODEL_SCHEMA.items()}
        all_measures = {**build.MEASURES, **build.QUALITY_MEASURES}
        for name, (dax, fmt) in all_measures.items():
            self.assertTrue(fmt, name)
            for table, column in re.findall(r"'([^']+)'\[(\w+)\]", dax):
                self.assertIn(column, semantic_columns[table], name)
            no_columns = re.sub(r"'[^']+'\[\w+\]", "", dax)
            for reference in re.findall(r"\[([^\]]+)\]", no_columns):
                self.assertIn(reference, all_measures, name)

    def test_quality_schema_matches_existing_gold_and_is_disconnected(self):
        tree = ast.parse(source(build.GOLD))
        schema = next(ast.literal_eval(node.value) for node in tree.body
                      if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "freshness_schema"
                              for target in node.targets))
        self.assertEqual(
            [tuple(field.strip().split()) for field in schema.split(",")],
            [(column, spark_type) for column, spark_type, _ in build.QUALITY_SCHEMA],
        )
        assets = build.analytical_assets()
        relationships = assets["fabric/semantic-model/definition/relationships.tmdl"]
        self.assertNotIn("Data Quality", relationships)
        binding = json.loads(assets["fabric/semantic-model/binding-plan.json"])["tables"]["Data Quality"]
        self.assertEqual((binding["schema"], binding["entity"]), ("gold", "gold_data_freshness"))
        self.assertTrue(binding["disconnected"])
        self.assertNotIn("gold_data_freshness", build.STAR_SCHEMA)
        quality = assets["fabric/semantic-model/definition/tables/Data Quality.tmdl"]
        for name in build.QUALITY_MEASURES:
            self.assertIn(f"\tmeasure '{name}' =", quality)
        self.assertIn("DISTINCTCOUNT('Data Quality'[dataset_name])",
                      build.QUALITY_MEASURES["Source Dataset Count"][0])
        self.assertIn('KEEPFILTERS(\'Data Quality\'[status] <> "complete")',
                      build.QUALITY_MEASURES["Incomplete Dataset Count"][0])
        self.assertEqual(build.QUALITY_MEASURES["Latest Retrieval UTC"][0],
                         "MAX('Data Quality'[retrieved_at_utc])")

    def test_single_direction_relationships_no_fact_fact_or_population_month(self):
        text = build.analytical_assets()["fabric/semantic-model/definition/relationships.tmdl"]
        self.assertEqual(text.count("relationship "), 8)
        self.assertEqual(text.count("crossFilteringBehavior: oneDirection"), 8)
        self.assertNotIn("bothDirections", text)
        self.assertEqual(re.findall(r"toColumn: '([^']+)'", text),
                         ["Month", "State", "Fuel", "Month", "State", "Month", "State", "State"])
        self.assertNotIn("Population_Month", text)

    def test_measures_have_ratio_population_and_month_guards(self):
        measures = build.MEASURES
        for name in ["Renewable Share", "Fossil Share", "Generation Mix Share"]:
            self.assertIn("DIVIDE", measures[name][0])
            self.assertNotIn("AVERAGE", measures[name][0])
        self.assertIn("REMOVEFILTERS('Fuel')", measures["All Fuel Net Generation MWh"][0])
        self.assertIn("'Generation Totals'[reported_generation_mwh]",
                      measures["All Fuel Net Generation MWh"][0])
        self.assertIn("ISCROSSFILTERED('Fuel')", measures["Net Generation MWh"][0])
        self.assertIn("[Fuel Generation Coverage] = 1", measures["Complete Fuel Generation MWh"][0])
        self.assertIn("[Complete Fuel Generation MWh]", measures["Generation Mix Share"][0])
        self.assertIn("HASONEVALUE('Population'[estimate_year])", measures["Population Snapshot"][0])
        self.assertIn("HASONEVALUE('Population'[vintage])", measures["Population Snapshot"][0])
        self.assertNotIn("Month", measures["Population Snapshot"][0])
        self.assertIn("EDATE(_month, -1)", measures["Retail Previous Month MWh"][0])
        self.assertIn("HASONEVALUE('Month'[month_start])", measures["Retail Month over Month"][0])
        self.assertIn("COUNTROWS(_window) = 3", measures["Retail Trailing 3 Month Average MWh"][0])
        for name in ["Combustible Input MMBtu", "Matched Combustible Generation MWh"]:
            self.assertIn("[Combustible Input Coverage] = 1", measures[name][0])
            self.assertIn("is_combustible", measures[name][0])
            self.assertIn("NOT ISBLANK('Generation'[consumption_mmbtu])", measures[name][0])
            self.assertIn("'Generation'[generation_mwh] > 0", measures[name][0])

    def test_pipeline_dag_and_exclusive_bronze_paths(self):
        assets = build.analytical_assets()
        plan = json.loads(assets["fabric/pipeline/pipeline-authoring-template.json"])
        self.assertIn("NOT_A_FABRIC", plan["status"])
        self.assertTrue(plan["choose_exactly_one_profile"])
        self.assertEqual(set(plan["profiles"].values()),
                         {"01_bronze_ingest.ipynb", "01a_bronze_from_azure_landing.ipynb"})
        visited = set()
        for activity in plan["activities"]:
            self.assertLessEqual(set(activity["depends_on"]), visited)
            self.assertNotIn(activity["name"], visited)
            visited.add(activity["name"])
            if activity["name"] != "Bronze":
                self.assertIn(activity["notebook"], NOTEBOOKS)
        self.assertEqual(plan["activities"][-1]["depends_on"], ["GoldServing"])
        self.assertEqual(plan["dependency_condition"], "Succeeded")
        self.assertFalse(plan["parameters"]["publish_star_schema"])
        self.assertNotIn("typeProperties", json.dumps(plan))


if __name__ == "__main__":
    unittest.main()
