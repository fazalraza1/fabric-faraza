# Energy refresh pipeline — authoring plan only, not deployed

`pipeline-authoring-template.json` is a **project-specific, locally checked authoring
plan**, **not** a Fabric DataPipeline definition, activity JSON schema, deployment
envelope, or executable orchestration script. Its field names express intent only.
Do not upload it as `pipeline-content.json`.

The official [REST documentation](https://learn.microsoft.com/en-us/fabric/data-factory/pipeline-rest-api)
documents the item definition part `pipeline-content.json` and Base64 envelope, but
does not establish the notebook activity JSON contract needed here.
Instead of inventing `typeProperties`, connection IDs, notebook/workspace GUIDs, or
service schemas, this asset records the ordering to reproduce in the
[Fabric Notebook activity UI](https://learn.microsoft.com/en-us/fabric/data-factory/notebook-activity)
after the user approves verified deployment:

```text
exactly one: 01_bronze_ingest OR 01a_bronze_from_azure_landing
  → Succeeded → 02_silver_normalize
  → Succeeded → 03_gold_energy_explorer (existing five serving tables)
  → Succeeded → 04_gold_star_schema (validate only by default)
```

Choose `direct_api` (Key Vault secret names/URL configured at runtime) or
`azure_landing` (existing shortcut/validated manifest from the loader); never both.
Pass Census config only to direct Bronze; the landing path uses its manifest.
Pass `environment` only to existing 01/01a/02/03 parameter cells;
`publish_star_schema` only to 04. Default false means a successful validation run
does **not** mean physical star tables exist.

Set identities, parameters, Lakehouse attachment, timeouts, failure notifications,
and bounded retries in the verified UI. No automatic Bronze append retry and no
overlapping runs: Bronze append is not generally idempotent (01a detects an existing
batch), and downstream notebooks read mutable Silver/latest-batch inputs.
No schedule or model refresh is provided. A star failure does not roll back existing
Gold serving publication; a Delta write failure is not cross-table atomic. Stop any
consumer refresh and inspect batch IDs before proceeding.

After approval, export a real UI-authored pipeline definition and review it against
the current service contract. That later artifact, not this authoring plan, can become
the deployable definition. No remote writes were made to create or check this asset.

Local checks: `python -m unittest discover -s scripts -p test_energy_assets.py -v`.
See [model/data contract and approval gates](../semantic-model/README.md).
