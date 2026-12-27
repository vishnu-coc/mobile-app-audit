// Reads HTTP traffic from a mock Dart VM service and checks that secrets are removed.
import assert from 'node:assert'; import http from 'node:http'; import crypto from 'node:crypto';
import * as F from '../skills/mobile-app-audit/scripts/flutter_http.mjs';
// minimal WebSocket server that answers like the Dart VM service
const enc = o => [...Buffer.from(typeof o === 'string' ? o : JSON.stringify(o))], t = Date.now() * 1000;
const reqs = [{ id: '1', method: 'POST', uri: 'https://api.t/login?token=abc123456789', startTime: t, endTime: t + 90000, request: { headers: { 'Content-Type': ['json'] } }, response: { statusCode: 200, endTime: t + 120000 }, requestBody: enc({ email: 'anna@example.com', password: 'hunter2222' }), responseBody: enc({ accessToken: 'zzz-yyy-xxx', user: { id: 1 } }) },
  { id: '2', method: 'GET', uri: 'https://api.t/me', startTime: t + 200000, request: { headers: { Authorization: ['Bearer abc'] } }, response: { statusCode: 200, endTime: t + 230000 } }, { id: '3', method: 'GET', uri: 'https://api.t/me', startTime: t + 300000, request: { error: 'SocketException: failed' } }];
const srv = http.createServer().on('upgrade', (q, s) => { assert.equal(q.url, '/AbC=/ws'); s.write('HTTP/1.1 101 x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + crypto.createHash('sha1').update(q.headers['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest('base64') + '\r\n\r\n');
  s.on('error', () => {}); s.on('data', b => { while (b.length > 6) { if ((b[0] & 15) === 8) return s.end(); let n = b[1] & 127, o = 2; if (n === 126) { n = b.readUInt16BE(2); o = 4; } const k = b.subarray(o, o + 4), d = Buffer.from(b.subarray(o + 4, o + 4 + n)).map((x, i) => x ^ k[i % 4]); b = b.subarray(o + 4 + n); const m = JSON.parse(d.toString());
    const res = { getVM: () => ({ isolates: [{ id: 'i1' }, { id: 'i2' }] }), getIsolate: () => ({ extensionRPCs: m.params.isolateId === 'i1' ? ['ext.dart.io.getHttpProfile'] : [] }), 'ext.dart.io.getHttpProfile': () => ({ requests: reqs }), 'ext.dart.io.getHttpProfileRequest': () => reqs.find(x => x.id === m.params.id) }[m.method]?.() ?? { type: 'Success' };
    const j = Buffer.from(JSON.stringify({ jsonrpc: '2.0', id: m.id, result: res })), h = j.length < 126 ? Buffer.from([129, j.length]) : Buffer.from([129, 126, j.length >> 8, j.length & 255]); s.write(Buffer.concat([h, j])); } }); });
await new Promise(ok => srv.listen(0, ok));
const vm = await F.connect(`http://127.0.0.1:${srv.address().port}/AbC=/`), list = await F.read(vm, true);
console.log(JSON.stringify(list, null, 0)); assert(!/hunter2|zzz-yyy|abc123|anna@/.test(JSON.stringify(list))); assert.equal(list[0].ms, 120); assert.equal(list[2].status, null); assert(list[1].authHeader); assert.equal(F.duplicates(list).length, 1);
console.log('flutter network reader: ok'); process.exit(0);
