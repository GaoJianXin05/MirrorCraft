'use strict';

const test = require('node:test');
const assert = require('node:assert');
const { PassThrough } = require('stream');
const { RpcServer, RpcError } = require('../src/rpc');
const { Body } = require('../src/body');

function harness() {
  const input = new PassThrough();
  const output = new PassThrough();
  const server = new RpcServer({ input, output });
  const lines = [];
  let buffer = '';
  output.on('data', (chunk) => {
    buffer += chunk.toString();
    let i;
    while ((i = buffer.indexOf('\n')) >= 0) {
      lines.push(JSON.parse(buffer.slice(0, i)));
      buffer = buffer.slice(i + 1);
    }
  });
  return { server, lines };
}

test('successful call returns result with matching id', async () => {
  const { server, lines } = harness();
  server.register('add', async ({ a, b }) => a + b);
  await server.handleLine(JSON.stringify({ jsonrpc: '2.0', id: 7, method: 'add', params: { a: 2, b: 3 } }));
  await new Promise(setImmediate);
  assert.deepStrictEqual(lines, [{ jsonrpc: '2.0', id: 7, result: 5 }]);
});

test('unknown method and parse errors follow JSON-RPC codes', async () => {
  const { server, lines } = harness();
  await server.handleLine(JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'nope' }));
  await server.handleLine('{not json');
  await new Promise(setImmediate);
  assert.strictEqual(lines[0].error.code, -32601);
  assert.strictEqual(lines[1].error.code, -32700);
});

test('handler errors keep their code and data', async () => {
  const { server, lines } = harness();
  server.register('boom', async () => { throw new RpcError(-32010, 'bad', { why: 'x' }); });
  await server.handleLine(JSON.stringify({ jsonrpc: '2.0', id: 'a', method: 'boom' }));
  await new Promise(setImmediate);
  assert.deepStrictEqual(lines[0].error, { code: -32010, message: 'bad', data: { why: 'x' } });
});

test('notifications get no response', async () => {
  const { server, lines } = harness();
  server.register('fire', async () => 1);
  await server.handleLine(JSON.stringify({ jsonrpc: '2.0', method: 'fire' }));
  await new Promise(setImmediate);
  assert.strictEqual(lines.length, 0);
});

test('body refuses to observe before connecting', () => {
  const body = new Body();
  assert.throws(() => body.observe(), (e) => e.code === -32010);
});
