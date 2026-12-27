#!/usr/bin/env node
// Measures a running Flutter app through the Dart VM service: the same live data that DevTools shows.
//   node flutter_perf.mjs info     --vm URI
//   node flutter_perf.mjs overlay  on|off --vm URI                             performance overlay, then: device.py shot NAME
//   node flutter_perf.mjs record   --vm URI --run RUN --name PERF-11 --serial emulator-5554 [--repeat 5] [--cpu] -- COMMAND ...
//   node flutter_perf.mjs rebuilds --vm URI --run RUN --name UI-16-chat -- COMMAND ...      debug build: which widgets rebuild
//   node flutter_perf.mjs leak     --vm URI --run RUN --name UI-17 --times 8 -- COMMAND ... memory after each open and close
//   node flutter_perf.mjs toggle   NAME on|off --vm URI                        repaintRainbow, invertOversizedImages, ...
//   node flutter_perf.mjs slow     5 --vm URI                                  animations 5 times slower; "slow 1" resets
//   node flutter_perf.mjs reset    --vm URI                                    switches every aid off
//   node flutter_perf.mjs compare  BEFORE.json AFTER.json --run RUN --name PERF-11-fix
// URI: the address "flutter run" prints, or the file given to its --vmservice-out-file.
// COMMAND performs the interaction, for example: python3 device.py scroll --times 12
import fs from 'node:fs';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { pathToFileURL } from 'node:url';
import { open, clean } from './flutter_http.mjs';

const EXT = 'ext.flutter.', sleep = ms => new Promise(r => setTimeout(r, ms));
export const TOGGLES = { showPerformanceOverlay: 'any', profileWidgetBuilds: 'any', profileUserWidgetBuilds: 'any', profileRenderObjectLayouts: 'any', profileRenderObjectPaints: 'any',
  repaintRainbow: 'debug', invertOversizedImages: 'debug', debugPaint: 'debug', debugDisableClipLayers: 'debug', debugDisableOpacityLayers: 'debug', debugDisablePhysicalShapeLayers: 'debug' };
const r1 = x => Math.round(x * 10) / 10;
export const pct = (sorted, p) => sorted.length ? sorted[Math.min(sorted.length - 1, Math.max(0, Math.ceil(sorted.length * p / 100) - 1))] : null;

export async function attach(uri) {
  const vm = await open(uri);
  for (const i of (await vm.call('getVM')).isolates) {
    const x = await vm.call('getIsolate', { isolateId: i.id }), rpcs = x.extensionRPCs ?? [];
    if (rpcs.includes(EXT + 'showPerformanceOverlay')) return { ...vm, id: i.id, rpcs, mode: rpcs.includes(EXT + 'repaintRainbow') ? 'debug' : 'profile' };  // only debug builds register repaintRainbow
  }
  vm.close();
  throw new Error('no Flutter isolate found. Wait until the first screen shows. Release builds cannot be measured this way');
}

export async function toggle(vm, name, on) {
  if (!(name in TOGGLES)) throw new Error(`unknown aid. Use one of: ${Object.keys(TOGGLES).join(', ')}`);
  if (!vm.rpcs.includes(EXT + name)) throw new Error(`${name} is not available in this ${vm.mode} build` + (TOGGLES[name] === 'debug' ? '; it needs a debug build' : ''));
  const r = await vm.call(EXT + name, { isolateId: vm.id, enabled: String(on) });
  if (String(r.enabled) !== String(on)) throw new Error(`the app did not accept ${name}=${on}`);
}

async function refreshRate(vm, given) {
  if (given) return Number(given);
  try {
    const v = (await vm.call('_flutter.listViews')).views[0].id, f = Number((await vm.call('_flutter.getDisplayRefreshRate', { viewId: v })).fps);
    if (f >= 24 && f <= 240) return Math.round(f);
  } catch { /* private call, not in every version */ }
  return 60;
}

export function run(cmd) {
  if (!cmd?.length) throw new Error('put the interaction after "--", for example: -- python3 device.py scroll --times 12');
  return new Promise((ok, no) => {
    const p = spawn(cmd[0], cmd.slice(1), { stdio: ['ignore', 'pipe', 'pipe'] }); let out = '';
    p.stdout.on('data', d => out += d); p.stderr.on('data', d => out += d);
    p.on('error', e => no(new Error(`could not start ${cmd[0]}: ${e.message}`)));
    p.on('close', c => c === 0 ? ok(out) : no(new Error(`the interaction failed (exit ${c}), so nothing was measured:\n${String(clean(out)).slice(-600)}`)));
  });
}

export function summarise(frames, hz) {
  const budget = 1000 / hz, ms = k => frames.map(f => f[k] / 1000), s = a => { const o = [...a].sort((x, y) => x - y); return { average: r1(a.reduce((x, y) => x + y, 0) / a.length), p50: r1(pct(o, 50)), p90: r1(pct(o, 90)), p99: r1(pct(o, 99)), worst: r1(o.at(-1)) }; };
  const ui = ms('build'), ra = ms('raster'), n = frames.length, uiSlow = ui.filter(x => x > budget).length, raSlow = ra.filter(x => x > budget).length;
  const janky = frames.filter((_, i) => ui[i] > budget || ra[i] > budget).length;
  const cause = !janky ? 'none' : uiSlow > raSlow * 1.5 ? 'UI thread: Dart work in build, layout or callbacks' : raSlow > uiSlow * 1.5 ? 'raster thread: the picture is expensive to draw (layers, clips, blur, shadows, big images)' : 'both threads: start with the UI thread';
  return { frames: n, budgetMs: r1(budget), janky, jankyPercent: r1(100 * janky / n), uiOverBudget: uiSlow, rasterOverBudget: raSlow, over700ms: frames.filter(f => f.elapsed > 700000).length, uiMs: s(ui), rasterMs: s(ra), mainCause: cause };
}

export function cpuTop(c, n = 15) {
  const tot = c.sampleCount || 1, rows = (c.functions ?? []).map(f => ({ name: [f.function?.owner?.name, f.function?.name].filter(Boolean).join('.'), where: (f.resolvedUrl ?? '').replace(/^file:.*?\/(?=(?:lib|\.pub-cache|hosted)\/)/, ''), raw: f.resolvedUrl ?? '', self: r1(100 * (f.exclusiveTicks ?? 0) / tot), total: r1(100 * (f.inclusiveTicks ?? 0) / tot) }));
  const app = w => /^(package:|file:)/.test(w) && !/^package:(flutter|vector_math|collection|sky_engine)\/|\/packages\/flutter\/lib\/|\/dart-sdk\/|\/pkg\/sky_engine\//.test(w);
  return { samples: c.sampleCount, periodMicros: c.samplePeriod, ownCodeAndPackages: rows.filter(r => app(r.raw) && r.total >= 1).sort((a, b) => b.total - a.total).slice(0, n).map(({ raw, ...r }) => r), mostSelfTime: rows.filter(r => r.self >= 1).sort((a, b) => b.self - a.self).slice(0, n).map(({ raw, ...r }) => r) };
}

export async function record(vm, { cmd, hz, repeat = 5, cpu = false, interact = run }) {
  const frames = []; let bucket = null;
  vm.onEvent(e => { if (bucket && e.extensionKind === 'Flutter.Frame') { const d = e.extensionData; bucket.push({ number: +d.number, start: +d.startTime, build: +d.build, raster: +d.raster, elapsed: +d.elapsed }); } });
  await vm.call('streamListen', { streamId: 'Extension' });
  if (cpu) await vm.call('clearCpuSamples', { isolateId: vm.id });
  const runs = [];
  for (let i = 0; i < repeat; i++) {
    await sleep(600); bucket = [];
    await interact(cmd);
    await sleep(1300);                             // frame timings arrive in batches
    if (!bucket.length) throw new Error('no frame was drawn. Did the interaction reach the app, and is the screen on?');
    runs.push(summarise(bucket, hz)); frames.push(...bucket); bucket = null;
  }
  let prof = null;
  if (cpu) try { prof = cpuTop(await vm.call('getCpuSamples', { isolateId: vm.id, timeOriginMicros: 0, timeExtentMicros: Number.MAX_SAFE_INTEGER })); } catch (e) { prof = { error: e.message }; }
  return { all: summarise(frames, hz), runs, cpu: prof, slowest: [...frames].sort((a, b) => Math.max(b.build, b.raster) - Math.max(a.build, a.raster)).slice(0, 8).map(f => ({ number: f.number, uiMs: r1(f.build / 1000), rasterMs: r1(f.raster / 1000) })) };
}

export async function rebuilds(vm, { cmd, interact = run }) {
  const NAME = EXT + 'inspector.trackRebuildDirtyWidgets', where = new Map(), count = new Map(); let counting = false, frames = 0;
  if (!vm.rpcs.includes(NAME)) throw new Error('rebuild tracking needs a debug build with widget creation tracking (the default of "flutter run")');
  vm.onEvent(e => {
    if (e.extensionKind !== 'Flutter.RebuiltWidgets') return;
    const d = e.extensionData;
    for (const [f, l] of Object.entries(d.locations ?? {})) l.ids.forEach((id, i) => where.set(id, { widget: l.names?.[i] ?? '?', at: `${f.replace(/^.*?\/(?=lib\/|test\/|integration_test\/)/, '').replace(/^file:\/\//, '')}:${l.lines[i]}` }));
    if (!counting) return;                          // switching it on rebuilds everything once; that is not the app's fault
    frames++; for (let i = 0; i + 1 < d.events.length; i += 2) count.set(d.events[i], (count.get(d.events[i]) ?? 0) + d.events[i + 1]);
  });
  await vm.call('streamListen', { streamId: 'Extension' });
  await vm.call(NAME, { isolateId: vm.id, enabled: 'true' });
  try { await sleep(1500); counting = true; await interact(cmd); await sleep(800); counting = false; }
  finally { await vm.call(NAME, { isolateId: vm.id, enabled: 'false' }); }
  return { framesWithRebuilds: frames, widgets: [...count].map(([id, n]) => ({ ...(where.get(id) ?? { widget: '?', at: `location ${id}` }), rebuilds: n, perFrame: r1(n / Math.max(1, frames)) })).sort((a, b) => b.rebuilds - a.rebuilds).slice(0, 40) };
}

export async function leak(vm, { cmd, times = 8, interact = run }) {
  const take = async () => { await vm.call('getAllocationProfile', { isolateId: vm.id, gc: 'true' }); await sleep(400); return vm.call('getAllocationProfile', { isolateId: vm.id, gc: 'true' }); };
  const key = m => `${m.class?.name} (${m.class?.library?.uri ?? '?'})`, heap = [], ext = []; let first, last;
  for (let i = 0; i <= times; i++) {
    if (i) await interact(cmd);
    await sleep(500); last = await take();
    if (i === 1) first = last;                      // the first round fills caches, so growth counts from after it
    heap.push(r1(last.memoryUsage.heapUsage / 1048576)); ext.push(r1((last.memoryUsage.externalUsage ?? 0) / 1048576));
  }
  const was = new Map(first.members.map(m => [key(m), m.instancesCurrent])), rounds = times - 1;
  const grew = last.members.map(m => ({ class: key(m), before: was.get(key(m)) ?? 0, after: m.instancesCurrent })).map(m => ({ ...m, perRound: r1((m.after - m.before) / rounds) })).filter(m => m.perRound >= 0.9 && /\((package|file):/.test(m.class))   // the Dart VM's own objects grow while code warms up
    .sort((a, b) => b.perRound - a.perRound);
  const app = grew.filter(m => !/package:flutter\//.test(m.class)), growth = r1(heap.at(-1) - heap[1]), ups = heap.slice(2).filter((h, i) => h > heap[i + 1]).length;
  const suspected = app.some(m => Math.abs(m.perRound - Math.round(m.perRound)) < 0.15) || (ups / rounds >= 0.8 && growth > Math.max(1, heap[1] * 0.05));
  return { rounds: times, heapMb: heap, externalMb: ext, growthMb: growth, suspected, appClassesGrowing: app.slice(0, 20), flutterClassesGrowing: grew.filter(m => /package:flutter\//.test(m.class)).slice(0, 10) };
}

export function compare(b, a) {
  const why = [];
  for (const k of ['kind', 'build', 'serial', 'refreshHz', 'interaction']) if (JSON.stringify(b[k]) !== JSON.stringify(a[k])) why.push(`${k} differs`);
  if (b.kind !== 'frames') why.push('only "record" files can be compared');
  if (b.build === 'debug') why.push('debug builds say nothing about speed');
  if (why.length) throw new Error('not comparable: ' + why.join('; '));
  // a change counts only if every run after it beats every run before it and the difference is at least 10 percent;
  // the slowest 1 percent says nothing when a run has few frames, because it is then a single frame
  const few = Math.min(...b.runs.map(r => r.frames), ...a.runs.map(r => r.frames)) < 200;
  const row = (name, unit, f) => { const x = b.runs.map(f), y = a.runs.map(f), lo = Math.min, hi = Math.max; return { name, unit, before: f(b.all), after: f(a.all), beforeRange: [lo(...x), hi(...x)], afterRange: [lo(...y), hi(...y)], result: few && /99th/.test(name) ? 'too few frames' : Math.abs(f(a.all) - f(b.all)) < 0.1 * Math.max(f(b.all), f(a.all)) ? 'no clear change' : hi(...y) < lo(...x) ? 'better' : lo(...y) > hi(...x) ? 'worse' : 'no clear change' }; };
  const rows = [row('Janky frames', '%', s => s.jankyPercent), row('UI thread, 90th percentile', 'ms', s => s.uiMs.p90), row('UI thread, 99th percentile', 'ms', s => s.uiMs.p99), row('Raster thread, 90th percentile', 'ms', s => s.rasterMs.p90), row('Raster thread, 99th percentile', 'ms', s => s.rasterMs.p99)];
  return { enoughRuns: b.runs.length >= 5 && a.runs.length >= 5, rows };
}

function save(o, name, ext, data) {
  if (!/^[A-Za-z0-9._-]+$/.test(name ?? '') || !fs.existsSync(path.join(o.run ?? '', 'ledger.json'))) throw new Error('give --run RUN_FOLDER and --name (letters, digits, dot, dash, underscore)');
  const dir = path.join(o.run, 'evidence', 'perf'); fs.mkdirSync(dir, { recursive: true });
  let f = path.join(dir, `${name}.${ext}.json`); for (let n = 2; fs.existsSync(f); n++) f = path.join(dir, `${name}-${n}.${ext}.json`);
  fs.writeFileSync(f, JSON.stringify({ at: new Date().toISOString(), ...data }, null, 1));
  console.log(path.relative(o.run, f).split(path.sep).join('/'));
}

async function main() {
  const all = process.argv.slice(2), cut = all.indexOf('--'), cmd = cut < 0 ? [] : all.slice(cut + 1), a = cut < 0 ? all : all.slice(0, cut), o = {}, pos = [];
  while (a.length) { const k = a.shift(); if (['--cpu', '--allow-debug'].includes(k)) o[k.slice(2)] = true; else if (k.startsWith('--')) o[k.slice(2)] = a.shift(); else pos.push(k); }
  const [what, x, y] = pos, onoff = v => { if (!['on', 'off'].includes(v)) throw new Error('say on or off'); return v === 'on'; };
  if (what === 'compare') {
    const rd = f => { const d = JSON.parse(fs.readFileSync(f, 'utf8')); return d; }, c = compare(rd(x), rd(y));
    for (const r of c.rows) console.log(`${r.name.padEnd(32)} ${r.before} -> ${r.after} ${r.unit}   ${r.result}   (runs ${r.beforeRange.join('-')} -> ${r.afterRange.join('-')})`);
    if (!c.enoughRuns) console.log('fewer than 5 runs on a side: too few to trust');
    const meta = rd(y); return save(o, o.name, 'compare', { kind: 'comparison', build: meta.build, emulator: meta.emulator, serial: meta.serial, before: path.basename(x), after: path.basename(y), ...c });
  }
  if (!o.vm || !['info', 'overlay', 'record', 'rebuilds', 'leak', 'toggle', 'slow', 'reset'].includes(what)) { console.error('usage: node flutter_perf.mjs info|overlay|record|rebuilds|leak|toggle|slow|reset|compare ... ; see the top of this file'); process.exit(2); }
  const vm = await attach(o.vm), interaction = clean(cmd.map(c => path.basename(c)).join(' '));
  try {
    if (what === 'info') console.log(JSON.stringify({ build: vm.mode, refreshHz: await refreshRate(vm, o.hz), aids: Object.keys(TOGGLES).filter(t => vm.rpcs.includes(EXT + t)) }, null, 1));
    else if (what === 'overlay') { await toggle(vm, 'showPerformanceOverlay', onoff(x)); console.log(`performance overlay ${x} (${vm.mode} build${vm.mode === 'debug' ? '; the bars are misleading in debug, judge speed in profile only' : ''})`); }
    else if (what === 'toggle') { await toggle(vm, x, onoff(y)); console.log(`${x} ${y}`); }
    else if (what === 'slow') { const v = Number(x); if (!(v >= 1 && v <= 20)) throw new Error('use a number from 1 to 20'); await vm.call(EXT + 'timeDilation', { isolateId: vm.id, timeDilation: String(v) }); console.log(`animations run ${v} times slower`); }
    else if (what === 'reset') {
      for (const t of Object.keys(TOGGLES)) if (vm.rpcs.includes(EXT + t)) await toggle(vm, t, false);
      await vm.call(EXT + 'timeDilation', { isolateId: vm.id, timeDilation: '1.0' }); console.log('all aids are off');
    } else if (what === 'record') {
      const serial = o.serial ?? process.env.AUDIT_SERIAL; if (!serial) throw new Error('give --serial, so the report knows which device was measured');
      if (vm.mode === 'debug' && !o['allow-debug']) throw new Error('this is a debug build, and its frame times are misleading. Start the app with "flutter run --profile". To look for causes only, add --allow-debug');
      const hz = await refreshRate(vm, o.hz), m = await record(vm, { cmd, hz, repeat: Math.min(10, Math.max(1, Number(o.repeat ?? 5))), cpu: o.cpu }), s = m.all, emulator = serial.startsWith('emulator-');
      const cond = `${emulator ? '' : 'phone '}${serial}, ${hz} Hz, ${o.name}`, M = (name, value, unit, limit) => ({ name, value, unit, condition: cond, samples: s.frames, target: `${limit} ${unit} or less`, verdict: emulator || vm.mode === 'debug' ? 'INFO' : value <= limit ? 'PASS' : 'FAIL' }), limit = Number(o['jank-limit'] ?? 1);
      console.log(`${vm.mode} build, ${hz} Hz, budget ${s.budgetMs} ms, ${s.frames} frames in ${m.runs.length} run(s)`);
      console.log(`janky ${s.janky} (${s.jankyPercent}%), per run ${m.runs.map(r => r.jankyPercent + '%').join(', ')}; frozen over 700 ms: ${s.over700ms}`);
      console.log(`UI thread      p50 ${s.uiMs.p50}  p90 ${s.uiMs.p90}  p99 ${s.uiMs.p99}  worst ${s.uiMs.worst} ms`);
      console.log(`raster thread  p50 ${s.rasterMs.p50}  p90 ${s.rasterMs.p90}  p99 ${s.rasterMs.p99}  worst ${s.rasterMs.worst} ms`);
      console.log(`main cause: ${s.mainCause}`);
      for (const f of (m.cpu?.ownCodeAndPackages ?? []).slice(0, 8)) console.log(`  CPU ${String(f.total).padStart(5)}% total ${String(f.self).padStart(5)}% self  ${f.name}  ${f.where}`);
      if (m.cpu?.error) console.log('CPU profile not available: ' + m.cpu.error);
      if (emulator) console.log('emulator: good for before/after comparison, no proof of speed on a phone');
      save(o, o.name, 'frames', { kind: 'frames', build: vm.mode, emulator, serial, refreshHz: hz, interaction, ...m, metrics: [M('Janky frames', s.jankyPercent, '%', limit), M('UI thread, 90th percentile', s.uiMs.p90, 'ms', s.budgetMs), M('UI thread, 99th percentile', s.uiMs.p99, 'ms', s.budgetMs), M('Raster thread, 90th percentile', s.rasterMs.p90, 'ms', s.budgetMs), M('Raster thread, 99th percentile', s.rasterMs.p99, 'ms', s.budgetMs)] });
    } else if (what === 'rebuilds') {
      const m = await rebuilds(vm, { cmd });
      console.log(`${m.framesWithRebuilds} frame(s) with rebuilds`);
      for (const w of m.widgets.slice(0, 20)) console.log(`${String(w.rebuilds).padStart(6)}x  ${String(w.perFrame).padStart(5)} per frame  ${w.widget}  ${w.at}`);
      save(o, o.name, 'rebuilds', { kind: 'rebuilds', build: vm.mode, interaction, ...m });
    } else {
      const times = Math.min(50, Math.max(4, Number(o.times ?? 8))), m = await leak(vm, { cmd, times });
      console.log(`Dart heap after each round, MB: ${m.heapMb.join(', ')}`);
      for (const c of m.appClassesGrowing.slice(0, 10)) console.log(`  +${c.perRound} per round  ${c.class}  ${c.before} -> ${c.after}`);
      console.log(m.suspected ? 'growth looks like a leak: check that these objects are disposed' : 'no steady growth found');
      save(o, o.name, 'leak', { kind: 'leak', build: vm.mode, interaction, ...m, metrics: [{ name: 'Dart heap growth', value: m.growthMb, unit: 'MB', condition: `${times} rounds, after garbage collection`, samples: times, target: '', verdict: 'INFO' }] });
    }
  } finally { vm.close(); }
}
if (process.argv[1] && import.meta.url === pathToFileURL(fs.realpathSync(process.argv[1])).href) main().then(() => process.exit(0), e => { console.error('ERROR: ' + e.message); process.exit(2); });
