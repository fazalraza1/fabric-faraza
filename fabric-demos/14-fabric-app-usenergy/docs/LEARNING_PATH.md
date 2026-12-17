# Energy Intelligence learning path

This sequence separates local authoring from changes in your Fabric tenant.
Obtain approval for the target workspace, deployment, and any access changes before remote work.
Do not treat passing local tests as proof that a live model, report, ontology, or agent works.

| Lab | Work | Evidence of completion |
|---|---|---|
| 1. Baseline | Follow the [README](../README.md), configure the existing Lakehouse connector, and sign in | Authenticated native analytics show real Gold data; unauthorized users remain gated |
| 2. Medallion data | Choose one Bronze ingestion path, then run Silver and Gold notebooks | Fifty states plus DC, consistent reporting periods, explicit missing values and retrieval metadata |
| 3. Analytical model | Review [semantic-model contracts](../fabric/semantic-model/README.md) and the additive star notebook | Approve publication, run Spark, bind Direct Lake, execute and reconcile DAX with Gold values |
| 4. Power BI | Open the [report project](../fabric/power-bi/README.md) | Render all five pages; after approval publish, pin dashboard tiles, and test a consumer account |
| 5. Business context | Explore the app's business-context page; review current Fabric IQ documentation | Author and bind a real ontology separately; the local context view is not a live graph |
| 6. Ask Energy | Review the [server integration gates](../packages/functions/README.md) | Author agent instructions and benchmarks, verify permissions, generate a typed function, and test grounded answers before enabling chat |
| 7. Unified experience | Configure verified report/dashboard links and revisit shared app selections | Check HTTPS embedding, independent report filters, source-error recovery, and access boundaries |

## Boundaries

- The native app still reads the existing Gold Lakehouse connector, not the new semantic model.
- The TMDL project is unbound, and the pipeline file is an authoring template.
- Ontology definitions and data-agent source instructions/benchmarks remain follow-up work.
- Ask Energy has no registered live provider. Never replace a missing source with invented values.
- Report access, app access, and application-identity agent access must be checked independently.
- Keep secrets out of frontend settings and source control. Preserve protected assets and Microsoft sign-in.

See the [presenter narrative](../NARRATIVE.md) and [demo script](../DEMO_SCRIPT.md).
