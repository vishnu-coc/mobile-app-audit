#!/usr/bin/env python3
"""Load and resilience testing against an allowed test host. Proves the app survives a crowd and a bot.

  load_test.py burst   POST /auth/register --name LOAD-01 --n 100 --concurrency 100 --json-file reg.json --unique email
      100 sign-ups at the same moment. Reports what breaks, the status spread, latency, and whether the server stayed up.
  load_test.py ramp    GET /feed --name LOAD-02 --steps 10,25,50,100,200 --as A
      Raises the crowd step by step and finds the point where errors climb or latency runs away: the capacity limit.
  load_test.py rate    POST /auth/login --name LOAD-03 --rps 50 --seconds 10 --json-file wrong.json
      One client sending fast. PASS if the server starts refusing (429 or a slow-down): one bot cannot flood it.
  load_test.py lockout POST /auth/login --name LOAD-05 --json-file wrong.json --max 25
      Bounded wrong-password burst. PASS if a lockout or throttle appears before --max, so a bot cannot try thousands.
  load_test.py double  POST /payments --name LOAD-04 --n 6 --json-file pay.json --as A
      The same payment sent several times at once. PASS only if exactly one succeeds: clicking pay twice charges once.

Only hosts in the config's test_hosts are contacted, never production_hosts. Every mode is capped. Point it at staging,
never production: a successful load test can slow or stop the server, which is the whole point. Values like
"$env:NAME" are read from the environment. --as A uses the token from an earlier api_probe login, or the configured env var.
"""
import argparse, json, re, statistics, sys, threading, time, urllib.error, urllib.request, os, uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import die, expand_env, find_run, host_allowed, load_config, now, redact, redact_obj, write_json

CAP = dict(concurrency=500, burst_n=5000, ramp_step=500, rps=200, seconds=30, rate_total=4000, lockout=100, double=50)
OPENER = urllib.request.build_opener(urllib.request.HTTPRedirectHandler)  # report redirects, do not chase them elsewhere


def send(method, url, headers, data, timeout):
    t0 = time.perf_counter()
    try:
        r = OPENER.open(urllib.request.Request(url, data=data, headers=headers, method=method), timeout=timeout)
        body = r.read(65536)
        code = r.status if hasattr(r, "status") else r.code
    except urllib.error.HTTPError as e:
        code, body = e.code, b""
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return dict(status=None, error=type(e).__name__, ms=(time.perf_counter() - t0) * 1000)
    return dict(status=code, ms=(time.perf_counter() - t0) * 1000, bytes=len(body))


def pct(ms, p):
    s = sorted(ms)
    return round(s[min(len(s) - 1, max(0, -(-len(s) * p // 100) - 1))], 1) if s else None


def summary(results):
    ms = [r["ms"] for r in results if r.get("status") is not None]
    codes = {}
    for r in results:
        k = str(r.get("status") or r.get("error", "no answer"))
        codes[k] = codes.get(k, 0) + 1
    ok = sum(1 for r in results if isinstance(r.get("status"), int) and 200 <= r["status"] < 300)
    errs = sum(1 for r in results if r.get("status") is None or (isinstance(r.get("status"), int) and r["status"] >= 500))
    return dict(requests=len(results), ok=ok, server_errors_or_timeouts=errs, status_spread=dict(sorted(codes.items())),
                latency_ms=dict(p50=pct(ms, 50), p90=pct(ms, 90), p99=pct(ms, 99), max=round(max(ms), 1) if ms else None))


def body_from(path):
    if not path:
        return None, None, {}
    raw = Path(path).read_text(encoding="utf-8")
    try:
        tmpl = json.loads(raw)
    except json.JSONDecodeError:
        return raw.encode(), redact(raw), {"content-type": "application/json"}  # a malformed body can be the point
    return tmpl, None, {"content-type": "application/json"}


def render(tmpl, n, unique):
    """Build one request body. unique makes the named field different every time, for N distinct sign-ups."""
    def sub(o, k=""):
        if isinstance(o, dict):
            return {kk: sub(vv, kk) for kk, vv in o.items()}
        if isinstance(o, list):
            return [sub(v, k) for v in o]
        if k == unique and isinstance(o, str):
            tag = f"{n}.{uuid.uuid4().hex[:8]}"
            return o.replace("@", f"+load{tag}@", 1) if "@" in o else f"{o}{tag}"
        return expand_env(o)
    return json.dumps(sub(tmpl)).encode()


def auth_header(actor, run, cfg, headers):
    if not actor:
        return
    acc = cfg.get("accounts", {}).get(actor) or die(f"no account {actor} in the config")
    tok_file = run / ".tokens.json"
    tok = (json.loads(tok_file.read_text()).get(actor) if tok_file.is_file() else None) or os.environ.get(acc.get("token_env") or "-")
    if not tok:
        die(f"no token for {actor}: run 'api_probe.py login {actor} ...' first, or set {acc.get('token_env')}")
    k, v = cfg.get("auth_header", "Authorization: Bearer {token}").split(":", 1)
    headers[k.strip()] = v.strip().format(token=tok)


def health(cfg, base, timeout):
    path = cfg.get("health_path")
    url = urljoin(base, path.lstrip("/")) if path else base
    ok, _ = host_allowed(url, cfg)
    if not ok:
        return None
    r = send("GET", url, {"user-agent": "mobile-app-audit"}, None, timeout)
    return isinstance(r.get("status"), int) and r["status"] < 500


def run_many(method, url, headers, make_body, total, concurrency, timeout, stop_when=None):
    """Fire `total` requests, at most `concurrency` at once. stop_when(result) ends the run early (for rate/lockout)."""
    results, lock, stop = [], threading.Lock(), threading.Event()
    counter = iter(range(total))

    def worker():
        for i in counter:
            if stop.is_set():
                return
            r = send(method, url, dict(headers), make_body(i), timeout)
            r["i"] = i
            with lock:
                results.append(r)
                if stop_when and stop_when(r):
                    stop.set()
    with ThreadPoolExecutor(min(concurrency, total)) as ex:
        for _ in range(min(concurrency, total)):
            ex.submit(worker)
    return sorted(results, key=lambda r: r["i"])


def throttled(results):
    """Signs that the server defended itself: a 429/503, or a clear slow-down as the burst goes on."""
    codes = {r.get("status") for r in results}
    if 429 in codes or 503 in codes:
        return "429/503 returned"
    ms = [r["ms"] for r in results if r.get("status") is not None]
    if len(ms) >= 10 and statistics.median(ms[-len(ms) // 4:]) > 3 * max(1, statistics.median(ms[:len(ms) // 4])):
        return "responses slowed sharply under load"
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["burst", "ramp", "rate", "lockout", "double"])
    ap.add_argument("method")
    ap.add_argument("path")
    ap.add_argument("--name", required=True)
    ap.add_argument("--as", dest="actor")
    ap.add_argument("--json-file")
    ap.add_argument("--unique", help="body field to make different each request, e.g. email (for sign-ups)")
    ap.add_argument("--n", type=int, default=0)
    ap.add_argument("--concurrency", type=int, default=50)
    ap.add_argument("--steps", default="10,25,50,100,200")
    ap.add_argument("--rps", type=int, default=30)
    ap.add_argument("--seconds", type=int, default=8)
    ap.add_argument("--max", type=int, default=25)
    ap.add_argument("--timeout", type=float, default=20)
    ap.add_argument("--run")
    a = ap.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9._\-]+", a.name):
        die("use letters, digits, dot, dash and underscore in --name")
    run, cfg = find_run(a.run), load_config(find_run(a.run))
    base = cfg.get("api_base", "").rstrip("/") + "/"
    url = a.path if "://" in a.path else urljoin(base, a.path.lstrip("/"))
    ok, why = host_allowed(url, cfg)
    if not ok:
        die(why + ". Load testing must run against staging, never production.")
    if redact(url, emails=False) != url:
        die("the URL seems to hold a credential; send it in the body with $env:NAME")
    headers = {"accept": "application/json", "user-agent": "mobile-app-audit"}
    for x in cfg.get("extra_headers", []):
        k, v = x.split(":", 1)
        headers[k.strip()] = expand_env(v.strip())
    auth_header(a.actor, run, cfg, headers)
    tmpl, shown, bh = body_from(a.json_file)
    headers.update(bh)
    m = a.method.upper()
    make = (lambda i: render(tmpl, i, a.unique)) if isinstance(tmpl, (dict, list)) else (lambda i: tmpl)
    before = health(cfg, base, a.timeout)
    t0 = time.perf_counter()
    out = dict(at=now(), mode=a.mode, request=dict(method=m, url=redact(url), actor=a.actor, body=redact_obj(tmpl) if isinstance(tmpl, (dict, list)) else shown),
               health_before=before)

    if a.mode in ("burst", "double"):
        n = a.n or (a.concurrency if a.mode == "burst" else 6)
        cap = CAP["burst_n"] if a.mode == "burst" else CAP["double"]
        n, c = min(n, cap), min(a.concurrency if a.mode == "burst" else n, CAP["concurrency"], a.n or CAP["concurrency"])
        c = min(n, CAP["concurrency"]) if a.mode == "double" else c
        res = run_many(m, url, headers, make, n, c, a.timeout)
        out.update(concurrency=c, **summary(res))
        if a.mode == "double":
            succ = out["ok"]
            out["verdict"] = "PASS" if succ == 1 else "FAIL"
            out["finding"] = (f"{succ} of {n} identical requests succeeded; only one should. Clicking pay twice would charge "
                              f"{succ} times." if succ != 1 else "Exactly one succeeded; the rest were refused or de-duplicated.")
        else:
            out["finding"] = (f"{out['ok']} of {n} requests succeeded with {c} arriving at once; "
                              f"99th percentile {out['latency_ms']['p99']} ms. Read the database for duplicate or half-written records.")
            out["metrics"] = [dict(name=f"{a.name}: successful of {n}", value=out["ok"], unit="requests", condition=f"{c} at once", samples=n, verdict="INFO"),
                              dict(name=f"{a.name}: 99th percentile latency", value=out["latency_ms"]["p99"], unit="ms", condition=f"{c} at once", samples=n, verdict="INFO")]

    elif a.mode == "ramp":
        steps = [min(int(s), CAP["ramp_step"]) for s in a.steps.split(",") if s.strip().isdigit()][:8]
        rows, knee = [], None
        for c in steps:
            res = run_many(m, url, headers, make, c, c, a.timeout)
            s = summary(res)
            row = dict(concurrency=c, ok=s["ok"], errors=s["server_errors_or_timeouts"], p99_ms=s["latency_ms"]["p99"], spread=s["status_spread"])
            rows.append(row)
            if knee is None and (s["server_errors_or_timeouts"] > 0.1 * c or (rows[0]["p99_ms"] and row["p99_ms"] and row["p99_ms"] > 4 * rows[0]["p99_ms"])):
                knee = c
            if not health(cfg, base, a.timeout):
                row["server_went_down"] = True
                knee = knee or c
                break
        out.update(steps=rows, capacity_limit=knee)
        out["finding"] = (f"Errors or runaway latency began around {knee} users at once." if knee else
                          f"Held up to {steps[-1]} users at once with no error spike.")

    elif a.mode in ("rate", "lockout"):
        if a.mode == "rate":
            total = min(a.rps * a.seconds, CAP["rate_total"])
            delay = 1.0 / min(a.rps, CAP["rps"])

            def paced(i):
                time.sleep(max(0, i * delay - (time.perf_counter() - t0)))
                return make(i)
            res = run_many(m, url, headers, paced, total, min(a.rps, CAP["rps"]), a.timeout, stop_when=lambda r: r.get("status") in (429, 503))
        else:
            total = min(a.max, CAP["lockout"])
            res = run_many(m, url, headers, make, total, 1, a.timeout, stop_when=lambda r: r.get("status") in (429, 423))
        sig = throttled(res)
        first = next((r["i"] + 1 for r in res if r.get("status") in (429, 503, 423)), None)
        out.update(**summary(res), defended=bool(sig), defence=sig, attempts_before_defence=first, sent=len(res))
        if a.mode == "rate":
            out["verdict"] = "PASS" if sig else "FAIL"
            out["finding"] = (f"The server started refusing after {first} requests ({sig}); one bot cannot flood it." if sig else
                              f"All {len(res)} fast requests were served with no limit. One bot could overwhelm the server.")
        else:
            out["verdict"] = "PASS" if sig else "FAIL"
            out["finding"] = (f"A lockout or throttle appeared after {first} wrong passwords ({sig}); a bot cannot try thousands." if sig else
                              f"{len(res)} wrong passwords in a row were all answered normally with no lockout or delay. "
                              "A bot could keep guessing overnight. (Only a bounded burst was sent; the attack itself was not run.)")

    out["seconds"] = round(time.perf_counter() - t0, 1)
    out["health_after"] = health(cfg, base, a.timeout)
    if before and out["health_after"] is False:
        out["server_crashed"] = True
        out["finding"] = "The server was up before and did not answer a health check afterwards: it fell over under this load. " + out.get("finding", "")
    f, nth = run / "evidence" / "load" / f"{a.name}.json", 2
    while f.exists():
        f, nth = run / "evidence" / "load" / f"{a.name}-{nth}.json", nth + 1
    write_json(f, out)
    print(f"{a.mode} {m} {redact(url)}  {out.get('seconds')}s")
    if "status_spread" in out:
        print("  statuses: " + ", ".join(f"{k}={v}" for k, v in out["status_spread"].items()) + f"   p99 {out['latency_ms']['p99']} ms")
    for row in out.get("steps", []):
        print(f"  {row['concurrency']:>4} at once: {row['ok']} ok, {row['errors']} errors, p99 {row['p99_ms']} ms" + ("  SERVER WENT DOWN" if row.get("server_went_down") else ""))
    if out.get("verdict"):
        print(f"  verdict: {out['verdict']}")
    print("  " + out.get("finding", ""))
    if out.get("server_crashed"):
        print("  WARNING: the server did not recover. Check it before testing more.")
    print(f.relative_to(run).as_posix())
    raise SystemExit(0 if out.get("verdict", "PASS") == "PASS" else 1)


if __name__ == "__main__":
    main()
