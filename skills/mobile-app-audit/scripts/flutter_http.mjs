#!/usr/bin/env node
// Shows the HTTP requests a running Flutter app makes, read from the Dart VM service (debug or profile build).
// Flutter ignores the Android proxy settings, so this is the simplest way to tie a tap to its API call.
//   node flutter_http.mjs mark  --vm URI                      start a new window (clears earlier requests)
//   node flutter_http.mjs read  --vm URI --run RUN --name AUTH-10 [--bodies]
// URI is printed by "flutter run" / "flutter attach" ("A Dart VM Service on ... is available at: http://127.0.0.1:PORT/TOKEN=/").
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const KEY = /(password|passwd|secret|token|otp|passcode|authorization|cookie|api[_-]?key|credential)/i;
export function clean(v, k = '') {
  if (Array.isArray(v)) return v.map(x => clean(x, k));
  if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([a, b]) => [a, clean(b, a)]));
  if (v === null || v === '' || typeof v === 'boolean') return v;
  if (KEY.test(k) && !(typeof v === 'number' && !/otp|pass/i.test(k))) return '[REDACTED]';
  return typeof v !== 'string' ? v : v.replace(/eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}/g, '[REDACTED JWT]').replace(/\b(Bearer|Basic)\s+\S{8,}/gi, '$1 [REDACTED]')
    .replace(/\bsk[-_][\w-]{16,}/g, '[REDACTED]').replace(/\b([\w.%+-])[\w.%+-]*@([\w.-]+\.[a-z]{2,})\b/gi, '$1***@$2');
}
export const cleanUrl = u => { try { const x = new URL(u); if (x.username || x.password) { x.username = ''; x.password = ''; } for (const k of [...x.searchParams.keys()]) if (KEY.test(k) || /^(key|code|sig|signature)$/i.test(k)) x.searchParams.set(k, 'REDACTED'); return clean(x.toString()); } catch { return clean(String(u)); } };
export function body(bytes, max = 4000) {
  if (!bytes?.length) return null;
  const s = Buffer.from(bytes).toString('utf8');
  try { const j = JSON.stringify(clean(JSON.parse(s))); return j.length > max ? `${j.slice(0, max)}... (${j.length} characters)` : JSON.parse(j); }
  catch {
    if (/\uFFFD/.test(s.slice(0, 200))) return `(binary, ${bytes.length} bytes)`;
    return clean(s.replace(new RegExp(`(${KEY.source}[^=&]*)=[^&]*`, 'gi'), '$1=[REDACTED]')).slice(0, max);
  }
}
export const wsUri = u => { const x = new URL(u); x.protocol = x.protocol === 'https:' || x.protocol === 'wss:' ? 'wss:' : 'ws:'; if (!/\/ws\/?$/.test(x.pathname)) x.pathname = x.pathname.replace(/\/*$/, '/ws'); return x.toString(); };

// --vm takes the address itself or the file written by "flutter run --vmservice-out-file"
export const vmUri = v => fs.existsSync(v) ? fs.readFileSync(v, 'utf8').trim() : v;

export async function open(uri) {
  const ws = new WebSocket(wsUri(vmUri(uri))), wait = new Map(), listeners = []; let n = 0;
  await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = () => no(new Error('cannot reach the Dart VM service. Is the debug or profile app still running, and the URI current?')); });
  ws.onmessage = m => { const r = JSON.parse(m.data), w = wait.get(r.id); if (r.method === 'streamNotify') return listeners.forEach(f => f(r.params.event)); if (!w) return; wait.delete(r.id); r.error ? w.no(new Error(`${r.error.message} ${r.error.data?.details ?? ''}`)) : w.ok(r.result); };
  ws.onclose = () => { for (const w of wait.values()) w.no(new Error('the VM service closed the connection')); };
  const call = (method, params = {}) => new Promise((ok, no) => { const id = String(++n); wait.set(id, { ok, no }); ws.send(JSON.stringify({ jsonrpc: '2.0', id, method, params })); });
  return { call, onEvent: f => listeners.push(f), close: () => ws.close() };
}

export async function connect(uri) {
  const { call, close } = await open(uri), isolates = [];
  for (const i of (await call('getVM')).isolates) { const x = await call('getIsolate', { isolateId: i.id }); if ((x.extensionRPCs ?? []).includes('ext.dart.io.getHttpProfile')) isolates.push(i.id); }
  if (!isolates.length) throw new Error('no isolate offers HTTP profiling. The app may not use dart:io for its requests (for example cronet_http), or it is a release build');
  return { call, isolates, close };
}

export async function read(vm, bodies) {
  const out = [];
  for (const isolateId of vm.isolates) for (const q of (await vm.call('ext.dart.io.getHttpProfile', { isolateId })).requests) {
    const r = bodies ? await vm.call('ext.dart.io.getHttpProfileRequest', { isolateId, id: String(q.id) }) : q;
    const end = r.response?.endTime ?? r.endTime;
    out.push({ at: new Date(r.startTime / 1000).toISOString(), method: r.method, url: cleanUrl(r.uri), status: r.response?.statusCode ?? null,
      ms: end ? Math.round((end - r.startTime) / 1000) : null, authHeader: Object.keys(r.request?.headers ?? {}).some(h => h.toLowerCase() === 'authorization'),
      error: clean(r.request?.error ?? r.response?.error) ?? undefined, ...(bodies ? { sent: body(r.requestBody), received: body(r.responseBody) } : {}) });
  }
  return out.sort((a, b) => a.at.localeCompare(b.at));
}

export const duplicates = list => { const d = new Map(); for (const r of list) { const k = `${r.method} ${r.url}`; d.set(k, [...(d.get(k) ?? []), Date.parse(r.at)]); } return [...d].filter(([, t]) => t.some((x, i) => i && x - t[i - 1] < 1000)).map(([k, t]) => `${k} (${t.length}x)`); };

async function main() {
  const a = process.argv.slice(2), cmd = a.shift(), o = {};
  while (a.length) { const k = a.shift(); if (k === '--bodies') o.bodies = true; else o[k.slice(2)] = a.shift(); }
  if (!['mark', 'read'].includes(cmd) || !o.vm || (cmd === 'read' && !(o.run && o.name))) { console.error('usage: node flutter_http.mjs mark|read --vm URI [--run RUN --name CASE --bodies]'); process.exit(2); }
  const vm = await connect(o.vm);
  if (cmd === 'mark') {
    for (const isolateId of vm.isolates) { await vm.call('ext.dart.io.httpEnableTimelineLogging', { isolateId, enabled: true }); await vm.call('ext.dart.io.clearHttpProfile', { isolateId }); }
    console.log(`recording requests of ${vm.isolates.length} isolate(s)`);
  } else {
    const list = await read(vm, o.bodies), dir = path.join(o.run, 'evidence', 'api'); fs.mkdirSync(dir, { recursive: true });
    let f = path.join(dir, `${o.name}.http.json`); for (let n = 2; fs.existsSync(f); n++) f = path.join(dir, `${o.name}-${n}.http.json`);
    fs.writeFileSync(f, JSON.stringify({ readAt: new Date().toISOString(), requests: list }, null, 1));
    for (const r of list) console.log(`${r.status ?? 'ERR'} ${String(r.ms ?? '?').padStart(6)} ms ${r.authHeader ? 'auth' : '    '} ${r.method} ${r.url}${r.error ? `  ${r.error}` : ''}`);
    const d = duplicates(list); if (d.length) console.log('repeated within one second: ' + d.join('; '));
    console.log(`${list.length} request(s); ${path.relative(o.run, f).split(path.sep).join('/')}`);
  }
  vm.close();
}
if (process.argv[1] && import.meta.url === pathToFileURL(fs.realpathSync(process.argv[1])).href) main().then(() => process.exit(0), e => { console.error('ERROR: ' + e.message); process.exit(2); });
