#!/usr/bin/env node
// Runs a step file on one or more Android emulators through Playwright's Android driver.
//   node pw_android.mjs steps.json --run RUN_DIR --name AUTH-10 --device A=emulator-5554 [--device B=emulator-5556]
// Native and Flutter widgets are found by id (resource-id / Semantics.identifier), desc or text.
// WebViews and Chrome pages get full Playwright. Values like "$env:TEST_A_EMAIL" are read from the environment.
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';

const SECRET = /(password|passwd|secret|token|otp|passcode|authorization|cookie|api[_-]?key)/i;
const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
export const env = v => typeof v !== 'string' ? v : v.replace(/\$env:([A-Za-z_]\w*)/g, (_, n) => {
  if (process.env[n] === undefined) throw new Error(`environment variable ${n} is not set`);
  return process.env[n];
});

// Android matches the whole attribute and Playwright sends only the regex source, so flags such as "s" would be lost.
// {"id":"login_button"} | {"desc":"Sign in"} | {"text":"Sign in"} | {"label":"Sign in"} | "contains": true for a partial match
export function selectors(t, pkg) {
  if (typeof t === 'string') t = { label: t };
  const extra = {};
  for (const k of ['clazz', 'enabled', 'checked', 'selected', 'scrollable']) if (t[k] !== undefined) extra[k] = t[k];
  const rx = v => t.contains ? new RegExp(`[\\s\\S]*${esc(env(v))}[\\s\\S]*`) : env(v);
  if (t.id) return [{ res: t.id, ...extra }, { res: `${pkg}:id/${t.id}`, ...extra }];  // Flutter exposes the bare id
  if (t.desc) return [{ desc: rx(t.desc), ...extra }];
  if (t.text) return [{ text: rx(t.text), ...extra }];
  if (t.label) return [{ desc: rx(t.label), ...extra }, { text: rx(t.label), ...extra },
    { desc: new RegExp(`(?:[\\s\\S]*\\n)?${esc(env(t.label))}(?:\\n[\\s\\S]*)?`), ...extra }];     // Flutter merges child labels by line
  if (Object.keys(extra).length) return [extra];
  throw new Error('a target needs id, desc, text, label or clazz');
}

export async function find(device, target, pkg, timeout = 10000) {
  const list = selectors(target, pkg), end = Date.now() + timeout;
  let last;
  do {
    for (const s of list) {
      try { await device.wait(s, { timeout: Math.min(900, timeout) }); return s; } catch (e) { last = e; }
    }
  } while (Date.now() < end);
  if (last && /closed|disconnected|crash/i.test(last.message)) throw last;
  throw new Error(`not found within ${timeout} ms: ${JSON.stringify(target)}`);
}

// Plain finger movements. Playwright's own scroll does not move Flutter lists.
export async function drag(d, area, dir, ms = 500) {
  let box;
  if (area) try { box = (await d.info(area)).bounds; } catch { /* use the whole screen */ }
  if (!(box?.width > 100 && box?.height > 100)) {
    const m = [...String(await d.shell('wm size')).matchAll(/(\d+)x(\d+)/g)].at(-1) ?? [0, 1080, 2000];
    box = { x: 0, y: 0, width: +m[1], height: +m[2] };
  }
  const at = (fx, fy) => `${Math.round(box.x + box.width * fx)} ${Math.round(box.y + box.height * fy)}`;
  const [a, b] = { up: [at(.5, .75), at(.5, .3)], down: [at(.5, .3), at(.5, .75)], left: [at(.85, .5), at(.15, .5)], right: [at(.15, .5), at(.85, .5)] }[dir] ?? [];
  if (!a) throw new Error('a direction is up, down, left or right');
  await d.shell(`input swipe ${a} ${b} ${ms}`);
  await new Promise(r => setTimeout(r, 350));
}

export async function runStep(ctx, step) {
  const who = step.on || Object.keys(ctx.devices)[0], d = ctx.devices[who], { pkg } = ctx;
  if (!d) throw new Error(`step uses device "${who}", which was not given with --device`);
  const t = step.timeout ?? 20000;
  const kind = ['launch', 'tap', 'longTap', 'fill', 'type', 'press', 'swipe', 'scrollTo', 'expect', 'expectGone', 'shot', 'wait',
    'webview', 'readText'].find(k => k in step);
  switch (kind) {
    case 'launch': {
      if (step.launch === 'cold') await d.shell(`am force-stop ${pkg}`);
      await d.shell(`monkey -p ${pkg} -c android.intent.category.LAUNCHER 1`); return;
    }
    case 'tap': return d.tap(await find(d, step.tap, pkg, t));
    case 'longTap': return d.longTap(await find(d, step.longTap, pkg, t));
    case 'fill': {                                   // any script, emoji included
      const s = await find(d, step.fill, pkg, t); await d.tap(s); return d.fill(s, String(env(step.value ?? '')));
    }
    case 'type': return d.input.type(String(env(step.type)));   // into the focused field, key by key
    case 'press': return d.input.press(step.press);             // Back, Home, Enter ...
    case 'swipe': return drag(d, step.target && await find(d, step.target, pkg, t), step.swipe, step.ms ?? 300);   // the way the finger moves
    case 'scrollTo': {
      const area = step.in && await find(d, step.in, pkg, t);
      for (let i = 0; i < (step.max ?? 25); i++) {
        try { return void await find(d, step.scrollTo, pkg, 900); } catch { /* keep scrolling */ }
        await drag(d, area, { down: 'up', up: 'down', right: 'left', left: 'right' }[step.direction ?? 'down']);   // to see what is below, the finger moves up
      }
      throw new Error(`not found after scrolling: ${JSON.stringify(step.scrollTo)}`);
    }
    case 'expect': return void await find(d, step.expect, pkg, t);
    case 'expectGone': {
      const end = Date.now() + t;
      for (;;) {
        let seen = false; try { await find(d, step.expectGone, pkg, 700); seen = true; } catch { /* gone */ }
        if (!seen) return;
        if (Date.now() > end) throw new Error(`still visible after ${t} ms: ${JSON.stringify(step.expectGone)}`);
      }
    }
    case 'readText': {
      const i = await d.info(await find(d, step.readText, pkg, t));
      return { value: i.text || i.desc };
    }
    case 'shot': return { shot: await ctx.shot(who, step.shot) };
    case 'wait': return new Promise(r => setTimeout(r, Math.min(step.wait, 120000)));
    case 'webview': {                                // step.webview = [{fn:"fill",args:["#email","x"]},{fn:"click",args:["text=Pay"]}]
      const page = await (await d.webView({ pkg }, { timeout: t })).page();
      const allowed = ['click', 'fill', 'press', 'waitForSelector', 'textContent', 'waitForURL', 'title', 'url'];
      let last;
      for (const c of step.webview) {
        if (!allowed.includes(c.fn)) throw new Error(`webview fn must be one of ${allowed.join(', ')}`);
        last = await page[c.fn](...(c.args ?? []).map(env));
      }
      return { value: typeof last === 'string' ? last : undefined };
    }
    default: throw new Error(`unknown step: ${JSON.stringify(step)}`);
  }
}

export async function runSteps(ctx, steps) {
  const trace = { name: ctx.name, app: ctx.pkg, startedAt: new Date().toISOString(), devices: ctx.info ?? {}, ok: true, steps: [] };
  for (const [i, step] of steps.entries()) {
    const shown = JSON.parse(JSON.stringify(step));   // the trace keeps "$env:NAME", never the value behind it
    if ('value' in shown && SECRET.test(JSON.stringify(shown.fill)) && !String(shown.value).startsWith('$env:')) shown.value = '[REDACTED]';
    const rec = { n: i + 1, step: shown }, t0 = Date.now();
    try { Object.assign(rec, await runStep(ctx, step), { ok: true }); }
    catch (e) {
      Object.assign(rec, { ok: false, error: String(e.message).split('\n')[0] });
      try {                                           // often another window is in front, such as "App isn't responding" or a permission question
        rec.inFront = String(await ctx.devices[step.on || Object.keys(ctx.devices)[0]].shell('dumpsys window displays')).match(/(?:[\s\S]*)mCurrentFocus=Window\{\S+ \S+ (.+?)\}/)?.[1];
      } catch { /* device gone */ }
      for (const w of Object.keys(ctx.devices)) try { rec[`failShot${w}`] = await ctx.shot(w, `${ctx.name}-FAILED-step${i + 1}`); } catch { /* device gone */ }
    }
    rec.ms = Date.now() - t0;
    trace.steps.push(rec);
    if (!rec.ok) { trace.ok = false; break; }
  }
  trace.notRun = steps.length - trace.steps.length;
  return trace;
}

function loadPlaywright() {
  for (const base of [process.env.PLAYWRIGHT_HOME && path.join(process.env.PLAYWRIGHT_HOME, 'x.js'), process.cwd() + path.sep, import.meta.url]) {
    if (!base) continue;
    for (const n of ['playwright', 'playwright-core', '@playwright/test']) try { return createRequire(base)(n); } catch { /* next */ }
  }
  throw new Error('Playwright was not found. Run "npm i -D playwright" in the project, or set PLAYWRIGHT_HOME to a folder that has it');
}

function unique(dir, name, ext) { let f = path.join(dir, `${name}${ext}`); for (let n = 2; fs.existsSync(f); n++) f = path.join(dir, `${name}-${n}${ext}`); return f; }

async function main() {
  const argv = process.argv.slice(2), opt = { device: {} }; let file;
  while (argv.length) {
    const a = argv.shift();
    if (a === '--device') { const v = argv.shift(), [k, s] = v.includes('=') ? v.split('=') : ['A', v]; opt.device[k] = s; }
    else if (a.startsWith('--')) opt[a.slice(2)] = argv.shift(); else file = a;
  }
  if (!file || !opt.run || !opt.name) { console.error('usage: node pw_android.mjs steps.json --run RUN_DIR --name CASE [--device A=emulator-5554] [--allow-physical yes]'); process.exit(2); }
  if (!/^[A-Za-z0-9._-]+$/.test(opt.name)) throw new Error('use letters, digits, dot, dash and underscore in --name');
  const steps = JSON.parse(fs.readFileSync(file, 'utf8')), pkg = opt.app ?? JSON.parse(fs.readFileSync(path.join(opt.run, 'config.json'), 'utf8')).app_id;
  const { _android } = loadPlaywright(), found = await _android.devices();
  if (!Object.keys(opt.device).length) { if (found.length !== 1) throw new Error(`${found.length} devices online, choose with --device A=SERIAL`); opt.device.A = found[0].serial(); }
  const devices = {}, info = {};
  for (const [k, s] of Object.entries(opt.device)) {
    const d = found.find(x => x.serial() === s); if (!d) throw new Error(`${s} is not online`);
    const qemu = s.startsWith('emulator-') || String(await d.shell('getprop ro.kernel.qemu')).trim() === '1';
    if (!qemu && !opt['allow-physical']) throw new Error(`${s} is a physical phone; pass --allow-physical yes only with the owner's consent`);
    devices[k] = d; info[k] = `${d.model()} (${s}), Android ${String(await d.shell('getprop ro.build.version.release')).trim()}`;
  }
  const shots = path.join(opt.run, 'evidence', 'screens'); fs.mkdirSync(shots, { recursive: true });
  const ctx = { devices, info, pkg, name: opt.name, shot: async (w, n) => { const f = unique(shots, `${n}.${w}`, '.png'); await devices[w].screenshot({ path: f }); return path.relative(opt.run, f).split(path.sep).join('/'); } };
  const trace = await runSteps(ctx, steps);
  const f = unique(shots, `${opt.name}.trace`, '.json'); fs.writeFileSync(f, JSON.stringify(trace, null, 1));
  for (const s of trace.steps) console.log(`${s.ok ? 'ok  ' : 'FAIL'} ${s.n} ${String(s.ms).padStart(6)} ms  ${JSON.stringify(s.step).slice(0, 110)}${s.value ? ` -> ${JSON.stringify(s.value)}` : ''}${s.shot ? ` -> ${s.shot}` : ''}${s.error ? `\n     ${s.error}${s.inFront ? `\n     in front: ${s.inFront}` : ''}` : ''}`);
  console.log(`${trace.ok ? 'all steps ran' : `stopped, ${trace.notRun} step(s) not run`}; trace ${path.relative(opt.run, f).split(path.sep).join('/')}`);
  await Promise.all(Object.values(devices).map(d => d.close().catch(() => {})));
  process.exit(trace.ok ? 0 : 1);
}
if (process.argv[1] && import.meta.url === pathToFileURL(fs.realpathSync(process.argv[1])).href) {
  // Playwright reports a missing adb server or driver outside the promise chain
  process.on('uncaughtException', e => { console.error('ERROR: ' + (/5037/.test(e.message) ? 'the adb server is not running. Start it with: adb devices' : e.message)); process.exit(2); });
  main().catch(e => { console.error('ERROR: ' + e.message); process.exit(2); });
}
