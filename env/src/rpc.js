'use strict';
// Newline-delimited JSON-RPC 2.0 over a pair of streams (stdin/stdout by default).
// stdout carries protocol messages only; diagnostics go to stderr.

const readline = require('readline');

class RpcError extends Error {
  constructor(code, message, data) {
    super(message);
    this.code = code;
    this.data = data;
  }
}

class RpcServer {
  constructor({ input = process.stdin, output = process.stdout } = {}) {
    this.input = input;
    this.output = output;
    this.methods = new Map();
  }

  register(name, handler) {
    if (this.methods.has(name)) throw new Error(`method already registered: ${name}`);
    this.methods.set(name, handler);
    return this;
  }

  notify(method, params) {
    this._write({ jsonrpc: '2.0', method, params: params === undefined ? null : params });
  }

  _write(message) {
    this.output.write(JSON.stringify(message) + '\n');
  }

  async handleLine(line) {
    let request;
    try {
      request = JSON.parse(line);
    } catch (_) {
      this._write({ jsonrpc: '2.0', id: null, error: { code: -32700, message: 'Parse error' } });
      return;
    }
    const { id, method, params } = request || {};
    const isCall = id !== undefined && id !== null;
    const handler = typeof method === 'string' ? this.methods.get(method) : undefined;
    if (!handler) {
      if (isCall) this._write({ jsonrpc: '2.0', id, error: { code: -32601, message: `Method not found: ${method}` } });
      return;
    }
    try {
      const result = await handler(params || {});
      if (isCall) this._write({ jsonrpc: '2.0', id, result: result === undefined ? null : result });
    } catch (e) {
      if (!isCall) return;
      const code = Number.isInteger(e && e.code) ? e.code : -32000;
      const error = { code, message: (e && e.message) || String(e) };
      if (e && e.data !== undefined) error.data = e.data;
      this._write({ jsonrpc: '2.0', id, error });
    }
  }

  start() {
    const rl = readline.createInterface({ input: this.input, crlfDelay: Infinity });
    rl.on('line', (line) => {
      if (line.trim()) this.handleLine(line);
    });
    return rl;
  }
}

module.exports = { RpcServer, RpcError };
