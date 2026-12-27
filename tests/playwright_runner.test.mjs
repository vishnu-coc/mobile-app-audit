// Runs step files against a mock device that matches like Android does.
import assert from 'node:assert'; 
import { runSteps, selectors } from '../skills/mobile-app-audit/scripts/pw_android.mjs';
// a device with Android's full-match rule and Playwright's "regex source only" behaviour
const esc = s => s.replace(/[|\\{}()[\]^$+*?.]/g, '\\$&'), full = (p, v) => new RegExp(`^(?:${p instanceof RegExp ? p.source : esc(p)})$`).test(v ?? '');
const dev = nodes => { const log = []; const hit = s => nodes.find(n => Object.entries(s).every(([k, v]) => typeof v === 'boolean' ? !!n[k] === v : full(v, n[k])));
  const need = s => { const n = hit(s); if (!n) throw new Error('Timed out waiting for selector'); return n; };
  return { log, wait: async s => { need(s); }, tap: async s => { need(s); log.push('tap'); }, fill: async (s, v) => { need(s).text = v; log.push('fill ' + v); }, info: async s => need(s), shell: async c => { log.push(c); if (c.startsWith('input swipe')) nodes.push({ desc: 'Row 40' }); return Buffer.from(c === 'wm size' ? 'Physical size: 1080x2400\nOverride size: 720x1600' : ''); }, input: { type: async v => log.push('type ' + v), press: async k => log.push(k) } }; };
const A = dev([{ res: 'email_field', text: '' }, { res: 'com.x:id/native_ok', desc: 'OK' }, { desc: 'Sign in' }, { desc: 'Anna\nOnline (now)\nTap to chat' }, { scrollable: true }]), B = dev([{ desc: 'Hello नमस्ते 👋' }]);
process.env.TEST_A_PASSWORD = 's3cret-value';
const ctx = d => ({ devices: d, pkg: 'com.x', name: 'T', shot: async (w, n) => `evidence/screens/${n}.${w}.png` });
let r = await runSteps(ctx({ A, B }), [{ launch: 'cold' }, { fill: { id: 'email_field' }, value: '$env:TEST_A_PASSWORD' }, { tap: { id: 'native_ok' } }, { tap: 'Sign in' }, { expect: { label: 'Online (now)' } }, { expect: { desc: 'chat', contains: true } },
  { on: 'B', expect: { desc: 'नमस्ते', contains: true } }, { readText: 'Hello नमस्ते 👋', on: 'B' }, { scrollTo: 'Row 40' }, { expectGone: 'Spinner', timeout: 800 }, { press: 'Back' }, { shot: 'home' }]);
assert.equal(r.ok, true, JSON.stringify(r.steps.at(-1))); assert(!JSON.stringify(r).includes('s3cret')); assert(A.log.includes('fill s3cret-value')); assert(A.log.includes('input swipe 360 1200 360 480 500'), 'the finger moves up on the real screen size');
r = await runSteps(ctx({ A }), [{ expect: { text: 'Never here' }, timeout: 300 }, { tap: 'Sign in' }]); assert.equal(r.ok, false); assert.equal(r.notRun, 1); assert(r.steps[0].failShotA);
r = await runSteps(ctx({ A }), [{ expect: 'Sign', timeout: 300 }]); assert.equal(r.ok, false, 'a partial label must not pass');
r = await runSteps(ctx({ A }), [{ expectGone: 'Sign in', timeout: 300 }]); assert.equal(r.ok, false);
r = await runSteps(ctx({ A }), [{ on: 'B', tap: 'x' }]); assert.equal(r.ok, false); r = await runSteps(ctx({ A }), [{ tpa: 'x' }]); assert.equal(r.ok, false);
console.log('playwright runner: ok');
process.exit(0);
