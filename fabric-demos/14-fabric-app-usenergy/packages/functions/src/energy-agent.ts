export type EnergyAgentResult =
  | { ok: true; text: string }
  | { ok: false; code: 'configuration' | 'input' | 'permission' | 'provider' | 'timeout'; message: string };

type JsonObject = Record<string, unknown>;

const endpointPath = /^\/v1\/mcp\/workspaces\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/dataagents\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/agent$/i;
const maxBodyBytes = 262_144;
const maxAnswerCharacters = 16_000;

function object(value: unknown): value is JsonObject {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

class AgentFailure extends Error {
  constructor(readonly code: 'permission' | 'provider', message: string) {
    super(message);
  }
}

export function validAgentEndpoint(endpoint: string): boolean {
  try {
    const url = new URL(endpoint);
    return url.origin === 'https://api.fabric.microsoft.com' && endpointPath.test(url.pathname) &&
      !url.search && !url.hash && !url.username && !url.password;
  } catch {
    return false;
  }
}

async function boundedBody(response: Response): Promise<string> {
  if (!response.body) return '';
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let bytes = 0;
  let text = '';
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      bytes += value.byteLength;
      if (bytes > maxBodyBytes) {
        await reader.cancel();
        throw new AgentFailure('provider', 'The data agent response exceeded the supported size.');
      }
      text += decoder.decode(value, { stream: true });
    }
    return text + decoder.decode();
  } finally {
    reader.releaseLock();
  }
}

function rpcResponse(text: string, contentType: string, id: number): JsonObject {
  const payloads = contentType.includes('text/event-stream')
    ? text.split(/\r?\n\r?\n/).map((event) => event.split(/\r?\n/)
      .filter((line) => line.startsWith('data:'))
      .map((line) => line.slice(5).trimStart()).join('\n')).filter(Boolean)
    : [text];
  for (const payload of payloads) {
    if (payload === '[DONE]') continue;
    let parsed: unknown;
    try { parsed = JSON.parse(payload); } catch {
      throw new AgentFailure('provider', 'The data agent returned an invalid protocol response.');
    }
    if (!object(parsed) || parsed.id !== id) continue;
    if (parsed.error || !object(parsed.result)) {
      throw new AgentFailure('provider', 'The data agent could not complete the request.');
    }
    return parsed.result;
  }
  throw new AgentFailure('provider', 'The data agent returned no matching protocol response.');
}

function questionTool(result: JsonObject): { name: string; argument: string } {
  if (!Array.isArray(result.tools)) throw new AgentFailure('provider', 'The data agent advertised no tools.');
  const candidates: { name: string; argument: string }[] = [];
  for (const tool of result.tools) {
    if (!object(tool) || typeof tool.name !== 'string' || !object(tool.inputSchema)) continue;
    const schema = tool.inputSchema;
    if (!object(schema.properties)) continue;
    for (const argument of ['question', 'query', 'userQuestion', 'user_query']) {
      const property = schema.properties[argument];
      if (!object(property) || property.type !== 'string') continue;
      const required = schema.required ?? [];
      if (!Array.isArray(required) || required.some((name) => name !== argument)) continue;
      candidates.push({ name: tool.name, argument });
    }
  }
  if (candidates.length !== 1) {
    throw new AgentFailure('provider', 'The data agent must advertise exactly one compatible question tool.');
  }
  return candidates[0];
}

/**
 * Server-only transport. Register a UDF only after caller authorization and generated types are ready.
 * The supplied token must come from ctx.Tokens.Fabric, never a browser request parameter.
 */
export async function askPublishedEnergyAgent(
  endpoint: string,
  token: string,
  question: string,
  request: typeof fetch = fetch,
): Promise<EnergyAgentResult> {
  if (!validAgentEndpoint(endpoint)) {
    return { ok: false, code: 'configuration', message: 'Configure the verified published Fabric data-agent MCP endpoint.' };
  }
  if (!question.trim() || question.length > 2500) {
    return { ok: false, code: 'input', message: 'Enter a question between 1 and 2,500 characters, including selection context.' };
  }
  if (!token.trim()) {
    return { ok: false, code: 'permission', message: 'The application Fabric connection is unavailable.' };
  }
  const signal = AbortSignal.timeout(230_000);
  let session: string | null = null;
  let protocol = '2025-03-26';
  async function post(method: string, params: JsonObject | undefined, id?: number): Promise<JsonObject> {
    const response = await request(endpoint, {
      method: 'POST',
      redirect: 'error',
      signal,
      headers: {
        Accept: 'application/json, text/event-stream',
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
        'MCP-Protocol-Version': protocol,
        ...(session ? { 'Mcp-Session-Id': session } : {}),
      },
      body: JSON.stringify({ jsonrpc: '2.0', ...(id === undefined ? {} : { id }), method, ...(params ? { params } : {}) }),
    });
    if (!response.ok) {
      await response.body?.cancel();
      throw new AgentFailure(
        response.status === 401 || response.status === 403 ? 'permission' : 'provider',
        response.status === 401 || response.status === 403
          ? 'The application identity cannot access this data agent or its sources.'
          : 'The data agent service could not complete the request.',
      );
    }
    session = response.headers.get('mcp-session-id') ?? session;
    const text = await boundedBody(response);
    if (id === undefined) return {};
    const contentType = response.headers.get('content-type')?.toLowerCase() ?? '';
    if (!contentType.includes('application/json') && !contentType.includes('text/event-stream')) {
      throw new AgentFailure('provider', 'The data agent returned an unsupported content type.');
    }
    return rpcResponse(text, contentType, id);
  }
  try {
    const initialized = await post('initialize', {
      protocolVersion: protocol,
      capabilities: {},
      clientInfo: { name: 'energy-intelligence', version: '1.0.0' },
    }, 1);
    if (initialized.protocolVersion !== protocol && initialized.protocolVersion !== '2025-06-18') {
      throw new AgentFailure('provider', 'The data agent selected an unsupported protocol version.');
    }
    protocol = initialized.protocolVersion;
    await post('notifications/initialized', undefined);
    const tool = questionTool(await post('tools/list', {}, 2));
    const result = await post('tools/call', { name: tool.name, arguments: { [tool.argument]: question.trim() } }, 3);
    if (result.isError === true || !Array.isArray(result.content)) {
      throw new AgentFailure('provider', 'The data agent could not answer this question.');
    }
    const text = result.content
      .filter((part): part is JsonObject & { text: string } => object(part) && part.type === 'text' && typeof part.text === 'string')
      .map((part) => part.text).join('\n').trim();
    if (!text) throw new AgentFailure('provider', 'The data agent returned no text answer.');
    if (text.length > maxAnswerCharacters) {
      throw new AgentFailure('provider', 'The data agent answer is too large. Ask for a narrower result.');
    }
    return { ok: true, text };
  } catch (error) {
    if (signal.aborted) return { ok: false, code: 'timeout', message: 'The data agent exceeded the supported request duration. Try a narrower question.' };
    if (error instanceof AgentFailure) return { ok: false, code: error.code, message: error.message };
    return { ok: false, code: 'provider', message: 'The data agent connection failed. Check service availability and configuration.' };
  }
}
