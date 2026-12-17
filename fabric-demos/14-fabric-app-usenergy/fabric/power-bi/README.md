# Energy Intelligence Power BI project

The local PBIP/PBIR report contains five data-bound pages: executive overview, state
comparison, state deep dive, fuel transition, and methodology/quality. Its relative
model reference points to the unbound TMDL authoring template in `../semantic-model`.
It is **not a published report or a completed tenant/render validation**.

The current report has page tabs and slicers, not authored drillthrough buttons or a
geographic map. A state-name bar comparison avoids inventing coordinates. App filter
state is not synchronized to the secure-embed report.

## Local regeneration

From the Demo 14 root:

```powershell
node .\scripts\build-energy-report.mjs
powerbi-report-author validate .\fabric\power-bi\EnergyIntelligence.Report
```

The generator is for this checked-in report only; it rewrites generated pages and visuals.
Preserve manual report edits before regenerating. Schema validation is not DAX execution or
visual verification. Use supported Power BI authoring tooling to validate the bound model
and capture/review every page before calling the report complete. No compatible Desktop
preview host or verified published Energy Intelligence semantic model was available during
local implementation.

## Bind, validate, and publish — approval required

1. Follow `../semantic-model/README.md` to bind and validate the star schema and model.
2. Resolve the real target workspace and model; never manufacture GUIDs or use an unrelated model.
3. Use supported Direct Lake PBIP/Git workflows or rebind the report with a verified remote
   semantic-model connection. Do not copy a source SQL endpoint ID into a model-ID field.
4. Validate and render every page. Check blank/suppressed values, cross-filtering,
   population aggregation, source freshness, and the multi-month denominator policy.
5. Obtain explicit deployment and permission-change approval before publishing or sharing.
6. Publish the report, test consumer permissions and licensing, and copy **File > Embed report >
   Website or portal** secure embed URL to `VITE_ENERGY_POWERBI_EMBED_URL`.

The initial overview shows selected-window totals, not a fictional latest-month default.
Choose a single reporting month for monthly KPIs. Multi-month per-person metrics are
selected-period energy divided by one annual population snapshot.

## Executive service dashboard

A Power BI dashboard is a service artifact separate from a report. After approval and
publication, create **Energy Intelligence Executive** in Power BI and pin:

| Tile | Source page | Interpretation |
|---|---|---|
| Generation and retail sales | Executive overview | Selected reporting window, MWh |
| Retail electricity per resident | State comparison | Selected-period kWh/person |
| Fuel composition | Fuel transition | Versioned classifications; not emissions |
| Source retrieval / incomplete sources | Methodology and quality | Source coverage only |

Set and document the intended month before pinning. Check pinned-tile refresh behavior and
report links as a consumer. Record the authenticated dashboard URL in
`VITE_ENERGY_POWERBI_DASHBOARD_URL`. No dashboard is created by the local generator and no
publish-to-web URL is accepted by the app.

Secure embedding requires an HTTPS host, independent Power BI authorization, and applicable
viewer licenses/capacity. Additional browser sign-in may be necessary. URL filters are not
security controls.

## References

- [Secure report embedding](https://learn.microsoft.com/en-us/power-bi/collaborate-share/service-embed-secure)
- [Direct Lake project editing](https://learn.microsoft.com/en-us/fabric/fundamentals/direct-lake-power-bi-project)
- [Power BI dashboards](https://learn.microsoft.com/en-us/power-bi/create-reports/service-dashboards)
