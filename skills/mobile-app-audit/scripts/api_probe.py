#!/usr/bin/env python3
"""Sends one API request to an allowed test host and stores redacted evidence.

  api_probe.py GET /me --name AUTH-14-no-token --expect 401
  api_probe.py GET /users/{id_of_B} --as A --name SEC-007-read-other --expect 403,404
  api_probe.py PATCH /me --as A --json-file body.json --name SEC-008 --expect 400,403
  api_probe.py GET /slots --as A --name PERF-03-slots --repeat 20        latency percentiles
  api_probe.py POST /auth/login --json-file bad.json --repeat 12 --until 429 --name SEC-011
  api_probe.py POST /bookings --as A --json-file b.json --parallel 5 --only-one 201 --name BOOK-05   race check
  api_probe.py login A --name login-A          signs test account A in as config "login" says; its token is kept for --as A
  api_probe.py headers https://staging.example.com/ --name SEC-018       security headers, TLS, http redirect

--as A uses the token from the last "login A", else the environment variable named in config accounts.A.token_env.
Only hosts in config test_hosts are contacted; redirects are reported, never followed. --repeat stops at 50, --parallel at 10.
"""
import argparse, json, re, socket, ssl, statistics, sys, time, urllib.error, urllib.request, os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import die, expand_env, find_run, host_allowed, load_config, now, redact, redact_obj, write_json


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


OPENER = urllib.request.build_opener(NoRedirect)
SEC_HEADERS = ["strict-transport-security", "content-security-policy", "x-content-type-options", "x-frame-options",
               "referrer-policy", "permissions-policy", "cache-control", "server", "x-powered-by",
               "access-control-allow-origin", "access-control-allow-credentials", "set-cookie"]


def send(method, url, headers, data, timeout):
    t0 = time.perf_counter()
    try:
        r = OPENER.open(urllib.request.Request(url, data=data, headers=headers, method=method), timeout=timeout)
    except urllib.error.HTTPError as e:
        r = e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return dict(status=None, error=str(getattr(e, "reason", e)), ms=round((time.perf_counter() - t0) * 1000), headers=[], body=b"")
    try:
        body = r.read(2_000_000)
    except (TimeoutError, OSError):
        body = b""
    return dict(status=r.status if hasattr(r, "status") else r.code, ms=round((time.perf_counter() - t0) * 1000),
                headers=[(k.lower(), v) for k, v in r.headers.items()], body=body)


def body_view(raw, limit):
    try:
        t = json.dumps(redact_obj(json.loads(raw)), ensure_ascii=False)
    except (ValueError, UnicodeDecodeError):
        t = redact(raw.decode("utf-8", "replace"))
    return t if len(t) <= limit else t[:limit] + f"... ({len(t)} characters)"


def fields(raw):
    """Every field path in the response, so over-exposed fields are easy to see."""
    out = set()

    def walk(o, p):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, f"{p}.{k}" if p else k)
        elif isinstance(o, list):
            for v in o[:5]:
                walk(v, p + "[]")
        else:
            out.add(f"{p}:{type(o).__name__}")
    try:
        walk(json.loads(raw), "")
    except ValueError:
        return []
    return sorted(out)


def cookie_view(v):
    name = v.split("=", 1)[0]
    return f"{name}=[REDACTED]; " + "; ".join(p.strip() for p in v.split(";")[1:])


def header_audit(url, cfg, timeout):
    ok, why = host_allowed(url, cfg)
    if not ok:
        die(why)
    u = urlsplit(url)
    r = dict(url=url)
    res = send("GET", url, {"user-agent": "mobile-app-audit"}, None, timeout)
    h = {}
    for k, v in res["headers"]:
        h.setdefault(k, []).append(cookie_view(v) if k == "set-cookie" else redact(v))
    r.update(status=res["status"], error=res.get("error"), present={k: h[k] for k in SEC_HEADERS if k in h},
             missing=[k for k in SEC_HEADERS[:6] if k not in h])
    if u.scheme == "https":
        port = u.port or 443
        try:
            with socket.create_connection((u.hostname, port), timeout) as s, \
                    ssl.create_default_context().wrap_socket(s, server_hostname=u.hostname) as t:
                c = t.getpeercert()
                days = (ssl.cert_time_to_seconds(c["notAfter"]) - datetime.now(timezone.utc).timestamp()) / 86400
                r["tls"] = dict(version=t.version(), valid=True, days_left=round(days), issuer=dict(x[0] for x in c["issuer"]).get("organizationName"))
        except (OSError, ssl.SSLError) as e:
            r["tls"] = dict(valid=False, error=str(e))
        plain = send("GET", f"http://{u.hostname}{u.path or '/'}", {"user-agent": "mobile-app-audit"}, None, timeout)
        loc = next((v for k, v in plain["headers"] if k == "location"), "")
        r["plain_http"] = dict(status=plain["status"], location=redact(loc), error=plain.get("error"),
                               safe=plain["status"] is None or (plain["status"] in (301, 302, 307, 308) and loc.startswith("https://")))
    return r


def tokens(run):
    t = run / ".tokens.json"  # private to this machine, removed when the final report is built
    return json.loads(t.read_text(encoding="utf-8")) if t.is_file() else {}


def login(a, run, cfg, base, f, rel):
    acc, lg = cfg.get("accounts", {}).get(a.path) or die(f"no account {a.path} in the config"), cfg.get("login") or die("the config has no login section")
    url = urljoin(base, lg["path"].lstrip("/"))
    ok, why = host_allowed(url, cfg)
    if not ok:
        die(why)
    env = lambda k: os.environ.get(acc.get(k) or "-") or die(f"set the environment variable {acc.get(k) or f'(accounts.{a.path}.{k})'}")
    body = {k: env(v[1:-1] + "_env") if re.fullmatch(r"\{\w+\}", str(v)) else v for k, v in lg["body"].items()}
    r = send("POST", url, {"content-type": "application/json", "accept": "application/json", **{k.strip(): expand_env(v.strip()) for k, v in (h.split(":", 1) for h in cfg.get("extra_headers", []))}},
             json.dumps(body).encode(), a.timeout)
    tok = None
    try:
        tok = json.loads(r["body"])
        for k in lg["token_field"].split("."):
            tok = tok[k]
    except (ValueError, KeyError, TypeError):
        tok = None
    write_json(f, dict(at=now(), request=dict(method="POST", url=redact(url), actor=a.path), status=r["status"], ms=r["ms"], token_received=bool(tok), response_fields=fields(r["body"]), response_body=body_view(r["body"], 3000)))
    print(f"login {a.path} -> {r['status']} in {r['ms']} ms, token {'kept for --as ' + a.path if tok else 'NOT found at ' + lg['token_field']}\n{rel}")
    if not tok:
        raise SystemExit(1)
    write_json(run / ".tokens.json", {**tokens(run), a.path: tok})
    os.chmod(run / ".tokens.json", 0o600)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("method")
    ap.add_argument("path", help="path under config api_base, or a full URL on an allowed host")
    ap.add_argument("--name", required=True)
    ap.add_argument("--as", dest="actor")
    ap.add_argument("--json-file", help="request body; values may be $env:NAME")
    ap.add_argument("--header", action="append", default=[], help="'Name: value', value may be $env:NAME")
    ap.add_argument("--expect", help="accepted status codes, comma separated")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--until", type=int, help="stop repeating at this status")
    ap.add_argument("--parallel", type=int, default=1)
    ap.add_argument("--only-one", type=int, help="exactly one of the calls may return this status")
    ap.add_argument("--timeout", type=float, default=20)
    ap.add_argument("--run")
    a = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9._\-]+", a.name):
        die("use letters, digits, dot, dash and underscore in --name")
    run = find_run(a.run)
    cfg = load_config(run)
    f, n = run / "evidence" / "api" / f"{a.name}.json", 2
    while f.exists():
        f, n = run / "evidence" / "api" / f"{a.name}-{n}.json", n + 1
    rel = f.relative_to(run).as_posix()
    if a.method.lower() == "headers":
        r = header_audit(a.path, cfg, a.timeout)
        write_json(f, dict(at=now(), **r))
        print(json.dumps(r, indent=1))
        return print(rel)
    base = cfg.get("api_base", "").rstrip("/") + "/"
    if a.method.lower() == "login":
        return login(a, run, cfg, base, f, rel)
    url = a.path if "://" in a.path else urljoin(base, a.path.lstrip("/"))
    ok, why = host_allowed(url, cfg)
    if not ok:
        die(why)
    if redact(url, emails=False) != url:
        die("the URL seems to hold a credential. Send it in a header or body with $env:NAME")
    hdr = {"accept": "application/json", "user-agent": "mobile-app-audit"}
    if a.actor:
        acc = cfg.get("accounts", {}).get(a.actor) or die(f"no account {a.actor} in the config")
        token = tokens(run).get(a.actor) or os.environ.get(acc.get("token_env") or "-")
        if not token:
            die(f"no token for {a.actor}: run 'api_probe.py login {a.actor} --name login-{a.actor}', or set {acc.get('token_env') or 'accounts.' + a.actor + '.token_env'}")
        scheme = cfg.get("auth_header", "Authorization: Bearer {token}")
        k, v = scheme.split(":", 1)
        hdr[k.strip()] = v.strip().format(token=token)
    for x in [*cfg.get("extra_headers", []), *a.header]:
        k, v = x.split(":", 1)
        hdr[k.strip()] = expand_env(v.strip())
    data = shown = None
    if a.json_file:
        raw = Path(a.json_file).read_text(encoding="utf-8")
        try:
            tmpl = json.loads(raw)
            sub = lambda o: {k: sub(v) for k, v in o.items()} if isinstance(o, dict) else [sub(v) for v in o] if isinstance(o, list) else expand_env(o)
            data, shown = json.dumps(sub(tmpl)).encode(), redact_obj(tmpl)
        except json.JSONDecodeError:
            data, shown = raw.encode(), redact(raw)  # deliberately malformed JSON is a valid negative test
        hdr["content-type"] = "application/json"
    m, res = a.method.upper(), []
    one = lambda _=0: send(m, url, hdr, data, a.timeout)
    if a.parallel > 1:
        with ThreadPoolExecutor(min(a.parallel, 10)) as ex:
            res = list(ex.map(one, range(min(a.parallel, 10))))
    else:
        for _ in range(max(1, min(a.repeat, 50))):
            res.append(one())
            if a.until and res[-1]["status"] == a.until:
                break
    st, ms, last = [r["status"] for r in res], sorted(r["ms"] for r in res), res[-1]
    pct = lambda p: ms[min(len(ms) - 1, max(0, -(-len(ms) * p // 100) - 1))]
    want = [int(x) for x in a.expect.split(",")] if a.expect else None
    met = None if want is None else all(s in want for s in st)
    if a.until:
        met = a.until in st
    if a.only_one:
        met = st.count(a.only_one) == 1
    out = dict(at=now(), request=dict(method=m, url=redact(url), actor=a.actor, headers=sorted(hdr), body=shown),
               statuses=st, ms=dict(median=round(statistics.median(ms)), p95=pct(95), max=ms[-1], samples=len(ms)), expected=want or a.until or (a.only_one and f"exactly one {a.only_one}"),
               met=met, error=redact(last.get("error", "")) or None, response_headers={k: (cookie_view(v) if k == "set-cookie" else redact(v)) for k, v in last["headers"]},
               response_fields=fields(last["body"]), response_bytes=len(last["body"]), response_body=body_view(last["body"], 6000),
               other_bodies=sorted({f"{r['status']}: {body_view(r['body'], 300)}" for r in res})[:5] if len(res) > 1 else None)
    write_json(f, out)
    print(f"{m} {redact(url)} as {a.actor or 'nobody'} -> {st if len(st) < 13 else f'{len(st)} calls, ' + str({s: st.count(s) for s in set(st)})} "
          f"median {out['ms']['median']} ms p95 {out['ms']['p95']} ms" + ("" if met is None else "  EXPECTED" if met else f"  UNEXPECTED, wanted {out['expected']}"))
    if out["error"]:
        print("error: " + out["error"])
    print(body_view(last["body"], 500))
    print(rel)
    raise SystemExit(0 if met in (None, True) else 1)


if __name__ == "__main__":
    main()
