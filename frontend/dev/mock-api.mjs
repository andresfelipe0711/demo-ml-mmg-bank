#!/usr/bin/env node
// Tiny local mock of the console API (docs/api-contract.md v1), for testing the console's live mode
// without AWS. It runs the console's own in-page engine (the <script id="engine"> block of
// consola-demo.html) under Node, serves its REST endpoints, pushes WebSocket messages, and serves the
// frontend folder with a config.js pointing at itself.
//
//   node frontend/dev/mock-api.mjs [port]      then open http://localhost:8787/consola-demo.html
//
// Development only: no dependencies, no auth, synthetic data. Stop it (Ctrl+C) mid-demo to watch the
// console fall back to its in-page simulator.
import http from 'node:http';
import crypto from 'node:crypto';
import vm from 'node:vm';
import { readFileSync, existsSync } from 'node:fs';
import { dirname, join, extname, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';

const FRONT = join(dirname(fileURLToPath(import.meta.url)), '..');
const PORT = +(process.argv[2] || process.env.PORT || 8787);
const html = readFileSync(join(FRONT, 'consola-demo.html'), 'utf8');
const src = html.match(/<script id="engine">([\s\S]*?)<\/script>/)?.[1];
if (!src) throw new Error('engine script not found in consola-demo.html');
const ctx = vm.createContext({ setTimeout, clearTimeout, setInterval, clearInterval, console, Intl });
vm.runInContext(src, ctx);
const be = ctx.QuantiaEngine.createLocalBackend();

const sockets = new Set();
function frame(text) {
  const p = Buffer.from(text);
  const head = p.length < 126 ? Buffer.from([0x81, p.length])
    : p.length < 65536 ? Buffer.from([0x81, 126, p.length >> 8, p.length & 255])
    : Buffer.concat([Buffer.from([0x81, 127]), (() => { const b = Buffer.alloc(8); b.writeBigUInt64BE(BigInt(p.length)); return b; })()]);
  return Buffer.concat([head, p]);
}
be.on((m) => { const f = frame(JSON.stringify(m)); for (const s of sockets) s.write(f); });

const cors = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'GET,POST,PUT,DELETE,OPTIONS',
  'Access-Control-Allow-Headers': 'Content-Type',
};
const send = (res, code, body) => {
  res.writeHead(code, { ...cors, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
  res.end(body === undefined ? '' : JSON.stringify(body));
};
const readBody = (req) => new Promise((ok) => {
  let b = ''; req.on('data', (c) => { b += c; }); req.on('end', () => { try { ok(b ? JSON.parse(b) : {}); } catch { ok({}); } });
});
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.woff2': 'font/woff2', '.md': 'text/plain; charset=utf-8' };

const routes = [
  ['GET', /^\/v1\/health$/, () => be.health()],
  ['GET', /^\/v1\/transactions$/, (q) => be.listTransactions({ limit: +q.get('limit') || 100 })],
  ['GET', /^\/v1\/transactions\/([^/]+)\/explanation$/, (q, b, id) => be.explanation(id)],
  ['GET', /^\/v1\/transactions\/([^/]+)$/, (q, b, id) => be.getTransaction(id)],
  ['POST', /^\/v1\/decisions$/, (q, b) => be.decide(b)],
  ['GET', /^\/v1\/cases$/, (q) => be.cases({ status: q.get('status') || 'open', limit: +q.get('limit') || 100 })],
  ['POST', /^\/v1\/cases\/([^/]+)\/resolution$/, (q, b, id) => be.resolveCase(id, b)],
  ['GET', /^\/v1\/rules$/, () => be.rules()],
  ['POST', /^\/v1\/rules$/, (q, b) => be.createRule(b), 201],
  ['POST', /^\/v1\/rules\/test$/, (q, b) => be.testRule(b)],
  ['POST', /^\/v1\/rules\/suggestions$/, () => be.suggestion()],
  ['PUT', /^\/v1\/rules\/(\d+)$/, (q, b, id) => be.updateRule(+id, b)],
  ['DELETE', /^\/v1\/rules\/(\d+)$/, (q, b, id) => be.deleteRule(+id), 204],
  ['GET', /^\/v1\/policy$/, () => be.policy()],
  ['PUT', /^\/v1\/policy$/, (q, b) => be.updatePolicy(b)],
  ['GET', /^\/v1\/modules$/, () => be.modules()],
  ['PUT', /^\/v1\/modules$/, (q, b) => be.updateModules(b)],
  ['GET', /^\/v1\/kpis$/, (q) => be.kpis({ window: q.get('window') || 'today' })],
  ['GET', /^\/v1\/sim$/, () => be.simStatus()],
  ['POST', /^\/v1\/sim\/start$/, (q, b) => be.simStart(b)],
  ['POST', /^\/v1\/sim\/stop$/, () => be.simStop()],
  ['POST', /^\/v1\/sim\/inject$/, (q, b) => be.inject(b)],
];

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, `http://localhost:${PORT}`);
  if (req.method === 'OPTIONS') { res.writeHead(204, cors); res.end(); return; }
  if (url.pathname.startsWith('/v1/')) {
    for (const [method, re, fn, ok = 200] of routes) {
      const m = url.pathname.match(re);
      if (!m || method !== req.method) continue;
      try {
        const body = method === 'GET' || method === 'DELETE' ? {} : await readBody(req);
        const out = await fn(url.searchParams, body, m[1] && decodeURIComponent(m[1]));
        return ok === 204 ? send(res, 204) : send(res, ok, out);
      } catch (e) {
        const status = e.status || 500;
        return send(res, status, { error: { code: e.code || 'internal', message: e.message || 'Error interno' } });
      }
    }
    return send(res, 404, { error: { code: 'not_found', message: 'Ruta no encontrada' } });
  }
  if (url.pathname === '/config.js') {
    res.writeHead(200, { 'Content-Type': TYPES['.js'], 'Cache-Control': 'no-store' });
    res.end(`window.QUANTIA_CONFIG = { apiBase: "http://localhost:${PORT}/", wsUrl: "ws://localhost:${PORT}/ws" };\n`);
    return;
  }
  const file = normalize(join(FRONT, url.pathname === '/' ? 'consola-demo.html' : url.pathname));
  if (!file.startsWith(FRONT) || !existsSync(file) || file.includes(`${join(FRONT, 'dev')}`)) { res.writeHead(404); res.end(); return; }
  res.writeHead(200, { 'Content-Type': TYPES[extname(file)] || 'application/octet-stream', 'Cache-Control': 'no-store' });
  res.end(readFileSync(file));
});

server.on('upgrade', (req, socket) => {
  if (new URL(req.url, 'http://x').pathname !== '/ws') { socket.destroy(); return; }
  const accept = crypto.createHash('sha1').update(req.headers['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64');
  socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
  sockets.add(socket);
  // client frames (pings) are ignored; a close frame (opcode 8) ends the socket
  socket.on('data', (d) => { if ((d[0] & 0x0f) === 8) socket.end(); });
  socket.on('close', () => sockets.delete(socket));
  socket.on('error', () => sockets.delete(socket));
});

server.listen(PORT, () => console.log(`Quantia mock API on http://localhost:${PORT}/  (console: http://localhost:${PORT}/consola-demo.html)`));
