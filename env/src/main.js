#!/usr/bin/env node
'use strict';
// Entry point of the MirrorCraft env process. The Python side spawns `node env/src/main.js`
// and talks newline-delimited JSON-RPC over stdin/stdout.

const util = require('util');

// stdout is reserved for protocol messages: route all console output to stderr so that
// library warnings can never corrupt the stream.
const toStderr = (...args) => process.stderr.write(util.format(...args) + '\n');
console.log = toStderr;
console.info = toStderr;
console.debug = toStderr;

const { RpcServer } = require('./rpc');
const { Body, DEFAULT_OPTIONS } = require('./body');
const pkg = require('../package.json');

function main() {
  const rpc = new RpcServer();
  const body = new Body({ onEvent: (name, data) => rpc.notify(`event.${name}`, data) });

  rpc.register('ping', async () => ({
    pong: true,
    name: pkg.name,
    version: pkg.version,
    node: process.version,
    mineflayer: body.available(),
  }));
  rpc.register('connect', (params) => body.connect(params));
  rpc.register('observe', (params) => body.observe(params || {}));
  rpc.register('inventory', () => body.inventory());
  rpc.register('skills', () => body.skills());
  rpc.register('options', () => DEFAULT_OPTIONS);
  rpc.register('act', (params) => body.act(params || {}));
  rpc.register('close', () => body.close());
  rpc.register('shutdown', async () => {
    await body.close();
    setImmediate(() => process.exit(0));
    return { ok: true };
  });

  const rl = rpc.start();
  rl.on('close', async () => {
    await body.close();
    process.exit(0);
  });
}

main();
