import { test } from 'node:test';
import assert from 'node:assert/strict';
import { askPublishedEnergyAgent } from '../dist/energy-agent.js';

const endpoint = 'https://api.fabric.microsoft.com/v1/mcp/workspaces/11111111-1111-1111-1111-111111111111/dataagents/22222222-2222-2222-2222-222222222222/agent';
const rpc = (id, result, headers = {}) => new Response(JSON.stringify({ jsonrpc: '2.0', id, result }), {
  headers: { 'content-type': 'application/json', ...headers },
});
const tool = { name: 'ask_verified_agent', inputSchema: { properties: { question: { type: 'string' } }, required: ['question'] } };

test('discovers the tool, forwards optional session, and accepts a plain notification acknowledgement', async () => {
  const calls = [];
  const responses = [
    rpc(1, { protocolVersion: '2025-03-26' }, { 'mcp-session-id': 'session-test' }),
    new Response('Accepted', { status: 202 }),
    rpc(2, { tools: [tool] }),
    new Response('event: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n' +
      'event: message\ndata: {"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"Verified test answer"}]}}\n\n',
    { headers: { 'content-type': 'text/event-stream' } }),
  ];
  const result = await askPublishedEnergyAgent(endpoint, 'test-token', 'Explain the proxy', async (url, init) => {
    calls.push({ url, ...init, payload: JSON.parse(init.body) });
    return responses.shift();
  });
  assert.deepEqual(result, { ok: true, text: 'Verified test answer' });
  assert.deepEqual(calls.map((call) => call.payload.method), ['initialize', 'notifications/initialized', 'tools/list', 'tools/call']);
  assert.equal(calls[1].headers['Mcp-Session-Id'], 'session-test');
  assert.equal(calls[3].payload.params.name, tool.name);
  assert.equal(calls[3].redirect, 'error');
});

test('supports endpoints that do not return a session id', async () => {
  const responses = [
    rpc(1, { protocolVersion: '2025-06-18' }), new Response(null, { status: 204 }),
    rpc(2, { tools: [tool] }), rpc(3, { content: [{ type: 'text', text: 'Answer' }] }),
  ];
  const result = await askPublishedEnergyAgent(endpoint, 'test-token', 'Question', async () => responses.shift());
  assert.equal(result.ok, true);
});

test('rejects invalid endpoints and oversized questions before any network call', async () => {
  const request = async () => { throw new Error('Must not call'); };
  for (const url of ['https://example.com/agent', endpoint + '?token=secret', endpoint.replace('https:', 'http:')]) {
    assert.equal((await askPublishedEnergyAgent(url, 'test', 'Question', request)).code, 'configuration');
  }
  assert.equal((await askPublishedEnergyAgent(endpoint, 'test', 'x'.repeat(2501), request)).code, 'input');
});

test('permission failures and provider exceptions are sanitized', async () => {
  const denied = await askPublishedEnergyAgent(endpoint, 'test-token', 'Question',
    async () => new Response('private provider details', { status: 403 }));
  assert.equal(denied.code, 'permission');
  assert.doesNotMatch(JSON.stringify(denied), /private provider details|test-token/);
  const failed = await askPublishedEnergyAgent(endpoint, 'test-token', 'Question',
    async () => { throw new Error('private token'); });
  assert.equal(failed.code, 'provider');
  assert.doesNotMatch(JSON.stringify(failed), /private token/);
});

test('rejects ambiguous tools and tool errors rather than inventing answers', async () => {
  for (const tools of [[tool, { ...tool, name: 'another' }], []]) {
    const responses = [rpc(1, { protocolVersion: '2025-03-26' }), new Response(null, { status: 204 }), rpc(2, { tools })];
    assert.equal((await askPublishedEnergyAgent(endpoint, 'test', 'Question', async () => responses.shift())).code, 'provider');
  }
  const responses = [
    rpc(1, { protocolVersion: '2025-03-26' }), new Response(null, { status: 204 }), rpc(2, { tools: [tool] }),
    rpc(3, { isError: true, content: [{ type: 'text', text: 'private error' }] }),
  ];
  const result = await askPublishedEnergyAgent(endpoint, 'test', 'Question', async () => responses.shift());
  assert.equal(result.code, 'provider');
  assert.doesNotMatch(JSON.stringify(result), /private error/);
});

test('bounds response bodies and refuses mismatched JSON-RPC ids', async () => {
  const oversized = await askPublishedEnergyAgent(endpoint, 'test', 'Question',
    async () => new Response('x'.repeat(262145), { headers: { 'content-type': 'application/json' } }));
  assert.equal(oversized.code, 'provider');
  assert.match(oversized.message, /size/);
  const mismatched = await askPublishedEnergyAgent(endpoint, 'test', 'Question',
    async () => rpc(42, { protocolVersion: '2025-03-26' }));
  assert.equal(mismatched.code, 'provider');
});

test('returns a complete bounded answer or an explicit error, never a silently truncated answer', async () => {
  for (const size of [0, 16000, 16001]) {
    const responses = [
      rpc(1, { protocolVersion: '2025-03-26' }), new Response(null, { status: 204 }),
      rpc(2, { tools: [tool] }), rpc(3, { content: [{ type: 'text', text: 'a'.repeat(size) }] }),
    ];
    const result = await askPublishedEnergyAgent(endpoint, 'test', 'Question', async () => responses.shift());
    assert.equal(result.ok, size === 16000);
    if (result.ok) assert.equal(result.text.length, size);
    else assert.equal(result.code, 'provider');
  }
});
