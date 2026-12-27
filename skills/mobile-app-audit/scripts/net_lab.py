#!/usr/bin/env python3
"""A small proxy between the app and its test server that can misbehave on demand, and records every request.

  net_lab.py serve --to http://127.0.0.1:3000 [--listen 8090]     leave running in the background
  net_lab.py rule "GET /items" delay=4000          loading states          rule "*" kbps=50       slow network
  net_lab.py rule "GET /items" hang                server never answers    rule "/me" status=500  error state
  net_lab.py rule "GET /me" status=401 times=1     expired session: does the app refresh once and carry on?
  net_lab.py rule "GET /items" drop=price          missing field           rule "GET /me" null=avatar    empty field
  net_lab.py rule "POST /upload" cut               connection breaks in the middle
  net_lab.py clear                                 normal again
  net_lab.py mark                                  forget earlier requests
  net_lab.py log UI-20 [--bodies]                  save the requests since the last mark as evidence

Point the app at http://10.0.2.2:8090 (emulator), for example with its --dart-define or staging setting. Without changing the
app: move the server to another port and let the lab listen on the port the app expects. Works for every framework that uses HTTP.
Forwards only to hosts in the config's test_hosts. Listens on this computer only.
"""
import argparse, http.client, json, re, select, socket, socketserver, ssl, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import die, find_run, host_allowed, load_config, now, redact, redact_obj, write_json

RULES, LOG, LOCK = [], [], threading.Lock()
HOP = {"connection", "keep-alive", "proxy-connection", "transfer-encoding", "te", "trailer", "content-length", "host"}


def parse_rule(match, acts):
    m = re.fullmatch(r"(?:([A-Z]+)\s+)?(\*|/\S*)", match.strip())
    if not m:
        raise ValueError('the first part looks like "GET /items", "/items" or "*"')
    r = dict(method=m[1], path=m[2], times=None)
    for a in acts:
        k, _, v = a.partition("=")
        if k in ("hang", "cut") and not v:
            r[k] = True
        elif k in ("delay", "status", "kbps", "times") and v.isdigit() and int(v) > 0:
            r[k] = int(v)
        elif k in ("drop", "null") and v:
            r[k] = v
        else:
            raise ValueError(f"unknown action {a!r}")
    if len(r) == 3:
        raise ValueError("say what should happen, for example delay=4000")
    return r


def take_rule(method, path):
    with LOCK:
        for r in RULES:
            if (not r["method"] or r["method"] == method) and (r["path"] == "*" or re.search(re.escape(r["path"]) + r"(?=$|[/?])", path)):
                if r["times"] is not None:
                    if r["times"] == 0:
                        continue
                    r["times"] -= 1
                return dict(r)
    return {}


def change_fields(o, name, remove):
    """Removes or empties a field everywhere in a JSON answer."""
    if isinstance(o, list):
        return [change_fields(x, name, remove) for x in o]
    if isinstance(o, dict):
        return {k: (None if k == name else change_fields(v, name, remove)) for k, v in o.items() if not (remove and k == name)}
    return o


def view(raw, limit=3000):
    if not raw:
        return None
    try:
        return redact_obj(json.loads(raw)) if len(raw) <= limit else redact(json.dumps(redact_obj(json.loads(raw)))[:limit]) + "..."
    except ValueError:
        t = raw[:limit].decode("utf-8", "replace")
        return f"({len(raw)} bytes, not text)" if "\ufffd" in t[:200] else redact(t)


def handler(target):
    up = urlsplit(target)

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def control(self):
            q = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            with LOCK:
                if q["do"] == "rule":
                    RULES.insert(0, q["rule"])
                elif q["do"] == "clear":
                    RULES.clear()
                elif q["do"] == "mark":
                    LOG.clear()
                out = json.dumps(dict(rules=RULES, log=LOG if q["do"] == "log" else len(LOG), to=target)).encode()
            self.send_response(200)
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def tunnel(self):
            s = socket.create_connection((up.hostname, up.port or (443 if up.scheme == "https" else 80)), 20)
            if up.scheme == "https":
                s = ssl.create_default_context().wrap_socket(s, server_hostname=up.hostname)
            head = f"{self.command} {self.path} HTTP/1.1\r\nHost: {up.netloc}\r\n" + "".join(f"{k}: {v}\r\n" for k, v in self.headers.items() if k.lower() != "host")
            s.sendall(head.encode() + b"\r\n")
            self.connection.setblocking(True)
            while True:
                for a in select.select([s, self.connection], [], [], 600)[0] or [None]:
                    d = a.recv(65536) if a else b""
                    if not d:
                        self.close_connection = True
                        return s.close()
                    (self.connection if a is s else s).sendall(d)

        def work(self):
            if self.path == "/__lab":
                return self.control()
            t0, path = time.time(), self.path
            sent = self.rfile.read(int(self.headers.get("content-length") or 0)) if not self.headers.get("transfer-encoding") else self.chunks()
            r = take_rule(self.command, path)
            rec = dict(at=now(), method=self.command, path=redact(path), auth=bool(self.headers.get("authorization") or self.headers.get("cookie")),
                       sent_bytes=len(sent), rule={k: v for k, v in r.items() if v and k not in ("method", "path", "times")} or None, sent=view(sent))
            with LOCK:
                LOG.append(rec)
            if self.headers.get("upgrade"):
                rec.update(status=101)
                return self.tunnel()
            if r.get("hang"):
                rec.update(status="no answer")
                time.sleep(600)
                self.close_connection = True
                return
            time.sleep(r.get("delay", 0) / 1000)
            if "status" in r:
                code, heads, body = r["status"], [("content-type", "application/json")], b'{"error":"answered by the network lab"}'
            else:
                try:
                    c = (http.client.HTTPSConnection if up.scheme == "https" else http.client.HTTPConnection)(up.hostname, up.port, timeout=60)
                    h = {k: v for k, v in self.headers.items() if k.lower() not in HOP | {"accept-encoding"}}
                    c.request(self.command, up.path.rstrip("/") + path, sent or None, {**h, "Host": up.netloc, "Accept-Encoding": "identity"})
                    a = c.getresponse()
                    code, heads, body = a.status, [(k, v) for k, v in a.getheaders() if k.lower() not in HOP], a.read()
                except OSError as e:
                    code, heads, body = 502, [("content-type", "application/json")], json.dumps(dict(error=f"test server not reachable: {e}")).encode()
                if r.get("drop") or r.get("null"):
                    try:
                        body = json.dumps(change_fields(json.loads(body), r.get("drop") or r["null"], bool(r.get("drop")))).encode()
                    except ValueError:
                        pass
            rec.update(status=code, received_bytes=len(body), received=view(body))
            self.send_response(code)
            for k, v in heads:
                self.send_header(k, v)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                if r.get("cut"):
                    rec.update(status=f"{code}, cut")
                    self.wfile.write(body[:len(body) // 2])
                    self.close_connection = True
                elif r.get("kbps"):
                    step = max(256, r["kbps"] * 1000 // 8 // 5)
                    for i in range(0, len(body), step):
                        self.wfile.write(body[i:i + step])
                        self.wfile.flush()
                        time.sleep(0.2)
                else:
                    self.wfile.write(body)
            rec["ms"] = round((time.time() - t0) * 1000)

        def chunks(self):
            out = b""
            while n := int(self.rfile.readline().split(b";")[0], 16):
                out += self.rfile.read(n)
                self.rfile.readline()
            self.rfile.readline()
            return out

        def handle_one(self):
            try:
                self.work()
            except (ConnectionError, socket.timeout):
                self.close_connection = True

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = handle_one
    return H


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)  # the standard one looks up the host name, which takes half a minute on some Macs
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


def ask(port, **q):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        return json.loads(op.open(urllib.request.Request(f"http://127.0.0.1:{port}/__lab", json.dumps(q).encode(), method="POST"), timeout=10).read())
    except OSError:
        die(f"no network lab answers on port {port}. Start it with: net_lab.py serve --to URL")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["serve", "rule", "clear", "mark", "log"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--to")
    ap.add_argument("--listen", type=int, default=8090)
    ap.add_argument("--bodies", action="store_true")
    ap.add_argument("--run")
    a = ap.parse_args()
    if a.cmd == "serve":
        ok, why = host_allowed(a.to or "", load_config(find_run(a.run)))
        if not ok:
            die(why)
        try:
            srv = Server(("127.0.0.1", a.listen), handler(a.to))
            print(f"listening on 127.0.0.1:{a.listen} (emulator: 10.0.2.2:{a.listen}), forwarding to {a.to}", flush=True)
            srv.serve_forever()
        except KeyboardInterrupt:
            return
        except OSError as e:
            die(f"port {a.listen}: {e}")
    if a.cmd == "rule":
        try:
            r = parse_rule(a.args[0] if a.args else "", a.args[1:])
        except ValueError as e:
            die(str(e))
        ask(a.listen, do="rule", rule=r)
        print("active: " + " ".join(a.args))
    elif a.cmd in ("clear", "mark"):
        ask(a.listen, do=a.cmd)
        print("all answers are normal again" if a.cmd == "clear" else "recording from now")
    else:
        name = a.args[0] if a.args else ""
        if not re.fullmatch(r"[A-Za-z0-9._\-]+", name):
            die("log needs a name: letters, digits, dot, dash and underscore")
        run, log = find_run(a.run), ask(a.listen, do="log")["log"]
        if not a.bodies:
            log = [{k: v for k, v in r.items() if k not in ("sent", "received")} for r in log]
        f, n = run / "evidence" / "api" / f"{name}.net.json", 2
        while f.exists():
            f, n = f.with_name(f"{name}-{n}.net.json"), n + 1
        tot = sum(r.get("sent_bytes", 0) + r.get("received_bytes", 0) for r in log)
        write_json(f, dict(at=now(), requests=len(log), total_kb=round(tot / 1024, 1), log=log))
        for r in log[-40:]:
            print(f"{str(r.get('status', 'open')):>9} {str(r.get('ms', '')):>6} ms {'auth' if r['auth'] else '    '} {r['method']} {r['path']}" + (f"   rule {r['rule']}" if r["rule"] else ""))
        print(f"{len(log)} request(s), {tot / 1024:.1f} KB\n{f.relative_to(run).as_posix()}")


if __name__ == "__main__":
    main()
