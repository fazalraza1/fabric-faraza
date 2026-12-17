# Energy agent server integration

The functions capability is installed locally. `src/energy-agent.ts` is a server-only,
unit-tested MCP transport. It is **not a registered UDF or deployed chat endpoint**.
The scaffold's `helloWorld` registration and generated `types.ts` are untouched; neither
is used by Ask Energy. Do not mistake a passing registration validator for completed chat.

## Why registration is gated

The current environment has Node 26, outside the installed runtime's supported engine
range, and no Azure Functions Core Tools. The workspace's supported function type generation
requires an approved development session with backend coordinates. A full `rayfin dev`
can provision/apply backend settings; no such action was authorized.

Never hand-edit generated `types.ts`, cast the Functions client, or call a made-up
route to bypass missing function generation. The app's provider remains null until these
gates are resolved.

## Completing the integration after approval

1. Use supported Node 24 and Azure Functions Core Tools.
2. Verify the target workspace/app, published data agent, and current SDK documentation.
3. Review who may invoke the function and which source data the **app identity** can access.
   The installed runtime uses the app item owner's identity for external connections.
   Caller sign-in does not automatically reproduce the caller's Power BI RLS.
4. Approve the development backend before starting root `npm run dev`. Let the supported
   watcher generate types under `packages/functions`; do not run the legacy
   `rayfin functions init` scaffold in parallel.
5. Replace the starter with a typed `askEnergy` UDF. Its context must explicitly declare
   `RayfinContext<UniversalAppSchema, AudienceType.Fabric>`. Obtain the token from
   `ctx.Tokens.Fabric` server-side and pass it to `askPublishedEnergyAgent`.
6. Bind the verified endpoint in server-owned configuration. Never take the endpoint, token,
   or authorization decision from a browser parameter.
7. Enforce the reviewed invocation policy before calling the transport. Do not enable a
   broadly accessible owner-identity proxy to restricted semantic-model data.
8. Wait for the watcher to refresh `AppFunctionsSchema`. Run `npm run validate:functions`.
9. Implement the frontend `EnergyAgentProvider` using the generated
   `client.functions.askEnergy.invoke` signature and `contextualQuestion`. Keep expected
   `{ ok: false }` outcomes visible; register the provider only after an authorized invocation
   and denied-caller test pass.
10. Confirm the installed SDK supports the per-call timeout before setting it. Current
    version-matched documentation caps host invocations at 250 seconds; the transport uses
    230 seconds. Do not use the older ten-minute client workaround or claim real-time streaming.
11. Run the benchmark cases and deployed standalone/embedded authentication checks after
    separately approving deployment. Do not persist questions/answers without designing storage,
    retention, access, and consent.

## Transport behavior

- Exact published Fabric MCP endpoint shape; HTTPS and trusted API origin only.
- No redirects carrying tokens to another origin.
- Initialize, initialized acknowledgement, tool discovery, then one awaited tool call.
- Optional session headers, negotiated supported protocol, JSON and SSE response parsing.
- Bounded question (2,500 characters), response body (256 KiB), answer (16,000 characters),
  and outbound duration.
- Explicit safe configuration/input/permission/provider/timeout results.
- No prompt, token, provider-body, or exception-content logging.

The helper intentionally does not implement a background queue or fake start-and-poll operation.
It returns plain text; the app renders it as text, not untrusted HTML.

```powershell
npm run functions:build
node --test .\packages\functions\test\energy-agent.test.mjs
```

These are mocked transport checks. They do not prove that the service accepts the endpoint,
application identity, tool contract, or current tenant configuration.
