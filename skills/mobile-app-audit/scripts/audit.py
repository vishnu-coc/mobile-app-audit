#!/usr/bin/env python3
"""The audit ledger: the single record of what was run, what happened and what proves it.

  audit.py init --config audit.config.json      start a run
  audit.py apply batch.json        ('-' = stdin) record results, bugs, checks (see references/ledger.md)
  audit.py next [-n 10]                         what to test next, most important first
  audit.py status [--json]                      counts, decision, what blocks release
  audit.py show ID                              one case, bug or check in full
  audit.py diff OLD_RUN [NEW_RUN]               what a new version fixed and what it broke
  audit.py gaps                                 what is still open, and how to close each case
  audit.py coverage lcov.info                   line coverage in total and for the weakest files
  audit.py validate                             honesty check; must pass before the report
"""
import argparse, contextlib, hashlib, json, re, sys
from datetime import datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import COMPILED, die, find_run, load_config, lock, now, redact, redact_obj, write_json

HERE = Path(__file__).resolve().parent.parent
STATUSES = ["PASS", "FAIL", "PARTIAL", "BLOCKED", "NOT_TESTED", "NA"]
OUT = {"NA", "EXCLUDED"}  # not part of this app, or taken out of scope by its owner
SEVS = ["critical", "high", "medium", "low", "informational"]
RANK = {s: i for i, s in enumerate(SEVS)}
LAYERS = {"ui", "api", "db", "media", "log", "perf", "load", "review"}  # perf: profile build; load: a load_test.py run; review: a senior_review.py scan
CATEGORIES = ["Authentication", "Onboarding", "Profile", "Matching", "Chat", "Audio/video calls", "Booking",
              "Subscriptions", "Notifications", "Frontend UI/UX", "Backend APIs", "Database", "Security",
              "Performance", "Stability", "Code quality", "Automated test coverage"]
BUG_STATES = ["OPEN", "FIXED_UNVERIFIED", "VERIFIED_FIXED", "NOT_REPRODUCED", "ACCEPTED_RISK"]
OPEN_STATES = {"OPEN", "FIXED_UNVERIFIED", "ACCEPTED_RISK"}

# id: (requirement, scorecard category, default severity if it fails, methods that can justify a PASS)
A, C, S = "active_test", "config_inspection", "scan"
SEC = {
    "SEC-001": ("Hide API keys", "Secrets management", "critical", [S]),
    "SEC-002": ("Purge Git secrets", "Secrets management", "critical", [S]),
    "SEC-003": ("Use public database keys correctly", "Database security", "critical", [A, C]),
    "SEC-004": ("Enable row-level security", "Database security", "critical", [A]),
    "SEC-005": ("Encrypt sensitive data", "Database security", "high", [A, C]),
    "SEC-006": ("Enforce server-side authentication", "Authentication", "critical", [A]),
    "SEC-007": ("Lock record access (IDOR)", "Authorization", "critical", [A]),
    "SEC-008": ("Block field tampering", "Authorization", "critical", [A]),
    "SEC-009": ("Secure session cookies and mobile tokens", "Session management", "high", [A]),
    "SEC-010": ("Hash passwords", "Authentication", "critical", [C]),
    "SEC-011": ("Rate limit login", "API protection", "high", [A]),
    "SEC-012": ("Add bot protection", "API protection", "medium", [A, C]),
    "SEC-013": ("Parameterize queries", "Input validation", "critical", [A]),
    "SEC-014": ("Validate all input", "Input validation", "high", [A]),
    "SEC-015": ("Escape user content", "Input validation", "high", [A]),
    "SEC-016": ("Restrict file uploads", "File upload security", "high", [A]),
    "SEC-017": ("Trim API responses", "API protection", "high", [A]),
    "SEC-018": ("Add security headers", "Infrastructure security", "medium", [A]),
    "SEC-019": ("Force HTTPS", "Network security", "high", [A]),
    "SEC-020": ("Scan dependencies", "Dependency security", "high", [S]),
}
SEC_CATEGORIES = ["Secrets management", "Database security", "Authentication", "Authorization", "Session management",
                  "API protection", "Input validation", "File upload security", "Network security",
                  "Infrastructure security", "Dependency security"]


class Bad(Exception):
    pass


def load_catalog(path):
    mods, cases, cur = [], [], None
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"\[([A-Z0-9]+)\]\s*([^|]+)\|([^|]+)\|\s*(core|optional)$", line)
        if m:
            cur = m.group(1)
            mods.append(dict(key=cur, name=m.group(2).strip(), category=m.group(3).strip(), kind=m.group(4)))
            if mods[-1]["category"] not in CATEGORIES:
                die(f"{path}:{n}: unknown category {mods[-1]['category']!r}")
            continue
        p = [x.strip() for x in line.split("|")]
        if len(p) != 5 or not cur or p[1] not in SEVS[:4] or not set(p[2].split(",")) <= LAYERS or p[3] not in "12":
            die(f"{path}:{n}: malformed case line")
        cases.append(new_case(p[0], cur, p[1], p[2].split(","), int(p[3]), p[4]))
    return mods, cases


def new_case(cid, module, priority, layers, actors, title):
    return dict(id=cid, module=module, priority=priority, needs=layers, actors=actors, title=title,
                status="NOT_TESTED", history=[])


def howto():
    out = {}
    for line in (HERE / "assets" / "howto.psv").read_text(encoding="utf-8").splitlines():
        p = [x.strip() for x in line.split("|", 2)]
        if len(p) == 3 and not line.startswith("#"):
            out[p[0]] = dict(needs=p[1], how=p[2])
    return out


# ---------- validation of incoming records ----------
def need(op, *keys):
    miss = [k for k in keys if op.get(k) in (None, "", [])]
    if miss:
        raise Bad("missing " + ", ".join(miss))


def evidence(run, L, items):
    out = []
    for it in items or []:
        it = {"path": it} if isinstance(it, str) else dict(it)
        p = Path(it.get("path", ""))
        p = p if p.is_absolute() else run / p
        with contextlib.suppress(ValueError):
            p = p.resolve()
        if not p.is_file():
            raise Bad(f"evidence file does not exist: {it.get('path')}")
        try:
            rel = p.relative_to(run).as_posix()
        except ValueError:
            raise Bad(f"evidence must be inside the run folder: {it.get('path')}")
        if p.stat().st_size == 0:
            raise Bad(f"evidence file is empty: {rel}")
        if p.stat().st_mtime + 2 < L["started_ts"]:
            raise Bad(f"evidence is older than this run, capture it again: {rel}")
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
            head = p.read_bytes()[:12]
            if not (head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8") or head[:4] == b"RIFF"):
                raise Bad(f"not a valid image, the capture probably failed: {rel}")
        out.append(dict(path=rel, sha256=hashlib.sha256(p.read_bytes()).hexdigest(), bytes=p.stat().st_size,
                        caption=redact(it.get("caption", "")), excerpt=redact(it.get("excerpt", ""))[:1500]))
    return out


def txt(v):
    return redact(v) if isinstance(v, str) else [redact(x) for x in v] if isinstance(v, list) else v


def get(L, coll, i):
    for x in L[coll]:
        if x["id"] == i:
            return x
    raise Bad(f"unknown id {i}")


def op_env(run, L, op):
    L["environment"].update({k: txt(v) for k, v in op.items() if k != "op"})


def op_access(run, L, op):
    """What could really be reached: api, db, backend_source (bool), devices, physical_devices (int), notes."""
    for k in ("api", "db", "backend_source"):
        if k in op and not isinstance(op[k], bool):
            raise Bad(f"{k} must be true or false")
    L["access"].update({k: txt(v) for k, v in op.items() if k != "op"})


def op_inventory(run, L, op):
    need(op, "module", "feature", "source")
    L["inventory"].append({k: txt(op.get(k, "")) for k in ("module", "feature", "screens", "endpoints", "source")})


def op_module_na(run, L, op):
    need(op, "module", "reason")
    if not any(m["key"] == op["module"] for m in L["modules"]):
        raise Bad(f"unknown module {op['module']}")
    if len(op["reason"]) < 15:
        raise Bad("give the reason: what was searched, and that nothing was found")
    for c in L["cases"]:
        if c["module"] == op["module"]:
            if any(h["status"] in ("PASS", "FAIL", "PARTIAL") for h in c["history"]):
                raise Bad(f"{c['id']} was already executed, so the module is not N/A")
            c["status"] = "NA"
            c["history"].append(dict(at=now(), status="NA", reason=txt(op["reason"])))


def op_exclude(run, L, op):
    """The owner decided not to test something. It leaves the counts, and the report says so in one line."""
    need(op, "reason", "decided_by")
    ids = op.get("cases") or [c["id"] for c in L["cases"] if c["module"] == op.get("module")]
    if not ids:
        raise Bad("give cases (a list) or a module")
    for i in ids:
        c = get(L, "cases", i)
        if c["status"] == "FAIL":
            raise Bad(f"{i} failed. A failed case cannot be taken out of scope")
        c["status"] = "EXCLUDED"
        c["history"].append(dict(at=now(), status="EXCLUDED", reason=txt(op["reason"]), decided_by=txt(op["decided_by"])))


def op_case(run, L, op):
    need(op, "id", "module", "priority", "layers", "title")
    if any(c["id"] == op["id"] for c in L["cases"]):
        raise Bad(f"{op['id']} already exists")
    if not re.match(r"^[A-Z0-9]+-\d+$", op["id"]):
        raise Bad("id must look like ABC-01")
    if op["priority"] not in SEVS[:4] or not set(op["layers"]) <= LAYERS:
        raise Bad("bad priority or layers")
    if not any(m["key"] == op["module"] for m in L["modules"]):
        if op.get("category") not in CATEGORIES:
            raise Bad("new module: also give module_name and a category from " + ", ".join(CATEGORIES))
        L["modules"].append(dict(key=op["module"], name=op.get("module_name", op["module"]),
                                 category=op["category"], kind="optional"))
    L["cases"].append(new_case(op["id"], op["module"], op["priority"], list(op["layers"]),
                               int(op.get("actors", 1)), txt(op["title"])))


def perf_proof(run, evs):
    """Reads the measuring tools' own files: which build and which kind of device do they come from?"""
    found = []
    for e in evs:
        if e["path"].startswith("evidence/perf/") and e["path"].endswith(".json"):
            with contextlib.suppress(ValueError):
                d = json.loads((run / e["path"]).read_text(encoding="utf-8"))
                if isinstance(d, dict) and d.get("build") and "emulator" in d:
                    found.append((d["build"], d["emulator"]))
    return found


def op_result(run, L, op):
    need(op, "case", "status")
    c, st = get(L, "cases", op["case"]), op["status"]
    if st not in STATUSES:
        raise Bad(f"status must be one of {STATUSES}")
    rec = dict(at=now(), status=st)
    if st in ("PASS", "FAIL", "PARTIAL"):
        need(op, "steps", "expected", "actual", "evidence", "layers", "device")
        layers = set(op["layers"])
        if not layers <= LAYERS:
            raise Bad(f"layers must be from {sorted(LAYERS)}")
        rec.update(steps=txt(op["steps"]), expected=txt(op["expected"]), actual=txt(op["actual"]),
                   layers=sorted(layers), device=txt(op["device"]), evidence=evidence(run, L, op["evidence"]))
        missing = set(c["needs"]) - layers
        if "load" in c["needs"] and st in ("PASS", "FAIL"):
            if not any(e["path"].startswith("evidence/load/") and e["path"].endswith(".json") for e in rec["evidence"]):
                raise Bad(f"{c['id']} needs a file from load_test.py as evidence (evidence/load/...). A load or resilience "
                          "claim without a run behind it is not proof.")
        if "review" in c["needs"] and st in ("PASS", "FAIL"):
            if not any(e["path"].startswith("evidence/review/") and e["path"].endswith(".json") for e in rec["evidence"]):
                raise Bad(f"{c['id']} needs a file from senior_review.py as evidence (evidence/review/...). A code-review "
                          "claim without a scan behind it is not proof.")
        if "perf" in c["needs"] and st in ("PASS", "FAIL"):
            proof = perf_proof(run, rec["evidence"])
            real = [x for x in proof if x[0] != "debug"]
            if not real:
                raise Bad(f"{c['id']} needs a file from flutter_perf.mjs record or device.py perf, measured in a profile or release build"
                          + (". Debug builds are slow by design" if proof else ""))
            if st == "PASS" and all(emu for _, emu in real):
                raise Bad(f"{c['id']}: an emulator cannot prove speed on a phone. Measure on a physical phone, or record PARTIAL "
                          "with the reason 'measured on an emulator only'")
        if st == "PASS":
            db_gap = "db" in missing and len(c["needs"]) > 1 and not L["access"].get("db")
            if db_gap:
                missing.discard("db")
                rec["unverified"] = ["db"]
            if missing:
                raise Bad(f"{c['id']} needs {', '.join(sorted(missing))} verified too. "
                          "Verify it, or record PARTIAL and say what is missing")
            want = c["actors"] if c["actors"] > 1 or {"ui", "media", "perf"} & set(c["needs"]) else 0  # API and code checks need no device
            if want > int(L["access"].get("devices", 0) or 0):
                raise Bad(f"{c['id']} needs {want} devices or sessions; access.devices says "
                          f"{L['access'].get('devices', 0)}. Update access if that is wrong, else record PARTIAL")
            if "ui" in layers and not any(e["path"].lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".mp4", ".json"))
                                          for e in rec["evidence"]):
                raise Bad(f"{c['id']}: a UI check needs a screenshot, recording or step trace as evidence")
        if st == "PARTIAL":
            need(op, "reason")
        if st == "FAIL":
            need(op, "bug")
            for b in [op["bug"]] if isinstance(op["bug"], str) else op["bug"]:
                get(L, "bugs", b)
                if c["id"] not in get(L, "bugs", b)["cases"]:
                    get(L, "bugs", b)["cases"].append(c["id"])
            rec["bug"] = op["bug"]
    else:
        need(op, "reason")
        tip = howto().get(c["id"], {"needs": "local", "how": "carry it out on the emulator"})
        if st == "NOT_TESTED" and op.get("scope") != "user" and len(str(op.get("tried", ""))) < 15:
            raise Bad(f"{c['id']}: 'not tried' is not a result. {tip['how']}. If it still cannot be done, add 'tried': what you did and what "
                      "stopped you. If the user asked for a smaller test, add \"scope\": \"user\"")
        if st == "BLOCKED" and tip["needs"] == "local" and len(str(op.get("tried", ""))) < 15:
            raise Bad(f"{c['id']} can be tested with a local or staging server: {tip['how']}. If not in this project, add 'tried'")
        if op.get("tried"):
            rec["tried"] = txt(op["tried"])
        if st == "BLOCKED":
            need(op, "unblock")
            rec["unblock"] = txt(op["unblock"])
    if op.get("reason"):
        rec["reason"] = txt(op["reason"])
    if op.get("kind"):
        rec["kind"] = op["kind"]  # e.g. "regression"
    c["status"] = st
    c["history"].append(rec)


def op_bug(run, L, op):
    need(op, "title", "severity", "module", "device", "steps", "expected", "actual", "layer", "fix")
    if op["severity"] not in SEVS:
        raise Bad(f"severity must be one of {SEVS}")
    if op["layer"] not in ("frontend", "backend", "integration", "infrastructure"):
        raise Bad("layer must be frontend, backend, integration or infrastructure")
    conf = op.get("confidence", "CONFIRMED")
    if conf not in ("CONFIRMED", "SUSPECTED"):
        raise Bad("confidence must be CONFIRMED or SUSPECTED")
    ev = evidence(run, L, op.get("evidence"))
    if conf == "CONFIRMED" and not ev:
        raise Bad("a CONFIRMED bug needs evidence. Without it, record confidence SUSPECTED")
    if conf == "CONFIRMED" and not op.get("root_cause"):
        raise Bad("give root_cause, or write 'Not determined: ' and what is still needed to find it")
    if not any(m["key"] == op["module"] for m in L["modules"]) and op["module"] != "SEC":
        raise Bad(f"unknown module {op['module']}")
    bid = f"BUG-{len(L['bugs']) + 1:03d}"
    if op.get("id", bid) != bid:
        raise Bad(f"the next bug id is {bid}")
    L["bugs"].append(dict(id=bid, at=now(), title=txt(op["title"]), severity=op["severity"], module=op["module"],
                          screen=txt(op.get("screen", "")), device=txt(op["device"]),
                          environment=txt(op.get("environment") or L["environment"].get("name", "test")),
                          steps=txt(op["steps"]), expected=txt(op["expected"]), actual=txt(op["actual"]), evidence=ev,
                          root_cause=txt(op.get("root_cause", "")), layer=op["layer"], fix=txt(op["fix"]),
                          files=op.get("files", []), code=txt(op.get("code", "")), confidence=conf, state="OPEN",
                          effort=op.get("effort", ""), cases=op.get("cases", []), history=[]))
    print(f"  created {bid}: {L['bugs'][-1]['title']}")


def op_bug_update(run, L, op):
    need(op, "id")
    b = get(L, "bugs", op["id"])
    if "state" in op:
        if op["state"] not in BUG_STATES:
            raise Bad(f"state must be one of {BUG_STATES}")
        if op["state"] == "VERIFIED_FIXED":
            need(op, "retest_case")
            find = lambda i: get(L, "security" if i.startswith("SEC-") else "cases", i)
            c = find(op["retest_case"])
            if c["status"] != "PASS" or c["history"][-1]["at"] < b["at"]:
                raise Bad(f"{c['id']} has no PASS recorded after this bug was filed. Re-run it first")
            if c["id"] not in b["cases"]:
                raise Bad(f"{c['id']} is not linked to {b['id']}")
            stale = [x for x in b["cases"] if find(x)["status"] == "FAIL"]
            if stale:
                raise Bad(f"linked cases still FAIL: {', '.join(stale)}")
        elif op["state"] != "OPEN":
            need(op, "note")
    if op.get("severity", b["severity"]) not in SEVS:
        raise Bad("bad severity")
    if op.get("confidence") == "CONFIRMED" and not (b["evidence"] or op.get("evidence")):
        raise Bad("a CONFIRMED bug needs evidence")
    if op.get("evidence"):
        b["evidence"] += evidence(run, L, op["evidence"])
    b["history"].append(dict(at=now(), **{k: txt(v) for k, v in op.items() if k not in ("op", "id", "evidence")}))
    for k in ("state", "severity", "confidence", "title", "screen", "steps", "expected", "actual", "root_cause", "fix", "files", "code", "effort"):
        if k in op:
            b[k] = txt(op[k])


def op_security(run, L, op):
    need(op, "id", "status")
    s, st = get(L, "security", op["id"]), op["status"]
    if st not in ("PASS", "FAIL", "NOT_VERIFIED", "NA"):
        raise Bad("status must be PASS, FAIL, NOT_VERIFIED or NA")
    if st in ("PASS", "FAIL"):
        need(op, "method", "test", "expected", "actual", "evidence", "regression")
        if op["method"] not in ("active_test", "config_inspection", "scan", "code_review"):
            raise Bad("method must be active_test, config_inspection, scan or code_review")
        if st == "PASS" and op["method"] not in SEC[s["id"]][3]:
            raise Bad(f"{s['id']} can only PASS through {' or '.join(SEC[s['id']][3])}. "
                      "Reading code shows intent, not behaviour: record NOT_VERIFIED")
        if st == "FAIL":
            need(op, "root_cause", "remediation", "bug")
    else:
        need(op, "reason")
    if op.get("severity") and op["severity"] not in SEVS:
        raise Bad("bad severity")
    s["history"].append(dict(at=now(), status=st))
    s.update(status=st, severity=op.get("severity", SEC[s["id"]][2]) if st == "FAIL" else "none",
             evidence=evidence(run, L, op.get("evidence")), bug="")
    for k in ("method", "test", "expected", "actual", "root_cause", "remediation", "regression", "reason"):
        s[k] = txt(op.get(k, ""))
    if op.get("bug"):
        b = get(L, "bugs", op["bug"])
        s["bug"] = b["id"]
        if s["id"] not in b["cases"]:
            b["cases"].append(s["id"])


def op_endpoint(run, L, op):
    need(op, "method", "path", "status")
    if op["status"] not in ("PASS", "FAIL", "PARTIAL", "NOT_TESTED"):
        raise Bad("bad endpoint status")
    if op["status"] != "NOT_TESTED":
        need(op, "evidence", "http_status")
    e = {k: txt(op.get(k, "")) for k in ("method", "path", "auth", "http_status", "ms", "schema", "validation",
                                         "authorization", "persistence", "notes")}
    e.update(status=op["status"], evidence=evidence(run, L, op.get("evidence")))
    L["endpoints"] = [x for x in L["endpoints"] if (x["method"], x["path"]) != (e["method"], e["path"])] + [e]


def op_metric(run, L, op):
    if op.get("from"):  # take the numbers straight from the file a measuring tool wrote
        ev = evidence(run, L, [op["from"]])
        try:
            d = json.loads((run / ev[0]["path"]).read_text(encoding="utf-8"))
            rows = d["metrics"]
        except (ValueError, KeyError, TypeError):
            raise Bad(f"{op['from']} holds no metrics; use a file from flutter_perf.mjs or device.py perf")
        L["metrics"] = [m for m in L["metrics"] if m["evidence"][0]["sha256"] != ev[0]["sha256"]]
        for m in rows:
            L["metrics"].append(dict({k: txt(m.get(k, "")) for k in ("name", "value", "unit", "condition", "target", "samples")},
                                     build=d.get("build", ""), verdict=m.get("verdict", "INFO"), evidence=ev))
        return
    need(op, "name", "value", "unit", "condition", "build", "evidence")
    if op.get("verdict", "INFO") not in ("PASS", "FAIL", "INFO"):
        raise Bad("verdict must be PASS, FAIL or INFO")
    if str(op["build"]).lower() == "debug" and op.get("verdict", "INFO") != "INFO":
        raise Bad("a debug build cannot pass or miss a speed target: use verdict INFO, or measure in profile mode")
    L["metrics"].append(dict({k: txt(op.get(k, "")) for k in ("name", "value", "unit", "condition", "build", "target",
                             "samples")}, verdict=op.get("verdict", "INFO"), evidence=evidence(run, L, op["evidence"])))


def op_optimization(run, L, op):
    need(op, "title", "change", "from")
    ev = evidence(run, L, [op["from"]])
    try:
        d = json.loads((run / ev[0]["path"]).read_text(encoding="utf-8"))
        rows = d["rows"] if d["kind"] == "comparison" else None
    except (ValueError, KeyError, TypeError):
        rows = None
    if not rows:
        raise Bad(f"{op['from']} is not a file from flutter_perf.mjs compare")
    if op.get("bug"):
        get(L, "bugs", op["bug"])
    L.setdefault("optimizations", []).append(dict(at=now(), title=txt(op["title"]), change=txt(op["change"]), bug=op.get("bug", ""), kept=bool(op.get("kept", True)),
                                                  build=d["build"], emulator=d["emulator"], enough=d["enoughRuns"], rows=rows, evidence=ev))


def op_load(run, L, op):
    """Ingest one load_test.py result file, so the report can show what the crowd or the bot did."""
    need(op, "from")
    ev = evidence(run, L, [op["from"]])
    try:
        d = json.loads((run / ev[0]["path"]).read_text(encoding="utf-8"))
        mode = d["mode"]
    except (ValueError, KeyError, TypeError):
        raise Bad(f"{op['from']} is not a file from load_test.py")
    rec = dict(at=now(), mode=mode, title=txt(op.get("title", "")), request=redact_obj(d.get("request", {})),
               verdict=d.get("verdict", "INFO"), finding=txt(d.get("finding", "")), seconds=d.get("seconds"),
               health_before=d.get("health_before"), health_after=d.get("health_after"), server_crashed=bool(d.get("server_crashed")),
               status_spread=d.get("status_spread"), latency_ms=d.get("latency_ms"), steps=d.get("steps"),
               concurrency=d.get("concurrency"), capacity_limit=d.get("capacity_limit"), sent=d.get("sent"),
               attempts_before_defence=d.get("attempts_before_defence"), evidence=ev)
    L.setdefault("load", []).append(rec)
    for m in d.get("metrics", []):  # burst latency/throughput also show in the performance table
        L["metrics"].append(dict({k: txt(m.get(k, "")) for k in ("name", "value", "unit", "condition", "target", "samples")},
                                 build="", verdict=m.get("verdict", "INFO"), evidence=ev))
    if op.get("case"):
        if rec["verdict"] == "FAIL" and not op.get("bug"):
            raise Bad(f"{op['from']} is a FAIL. File the bug first, then pass bug=BUG-xxx so the case links to it.")
        needs = get(L, "cases", op["case"])["needs"]
        layers = sorted({l for l in needs if l != "db"} | {"load"})  # a load run covers api and load; storage (db) is checked separately
        op_result(run, L, dict(op="result", case=op["case"], status="PASS" if rec["verdict"] != "FAIL" else "FAIL",
                               steps=[f"load_test.py {mode}: {d['request'].get('method')} {d['request'].get('url')}"],
                               expected="The app survives the crowd or refuses the bot", actual=rec["finding"],
                               layers=layers, device="API", evidence=[ev[0]["path"]],
                               **({"bug": op["bug"]} if rec["verdict"] == "FAIL" else {})))


def op_review(run, L, op):
    """Ingest one senior_review.py result file, so the report can show the code-review findings."""
    need(op, "from")
    ev = evidence(run, L, [op["from"]])
    try:
        d = json.loads((run / ev[0]["path"]).read_text(encoding="utf-8"))
        area = d["area"]
    except (ValueError, KeyError, TypeError):
        raise Bad(f"{op['from']} is not a file from senior_review.py")
    rec = dict(at=now(), area=area, name=txt(op.get("title", d.get("name", area))), verdict=d.get("verdict", "INFO"),
               reviewed=bool(d.get("reviewed", True)), finding=txt(d.get("finding", "")),
               counts=d.get("counts", {}), findings=[redact_obj(x) for x in d.get("findings", [])], evidence=ev)
    L.setdefault("review", []).append(rec)
    if op.get("case"):
        if rec["verdict"] == "FAIL" and not op.get("bug"):
            raise Bad(f"{op['from']} is a FAIL. File the bug first, then pass bug=BUG-xxx so the case links to it.")
        op_result(run, L, dict(op="result", case=op["case"], status="PASS" if rec["verdict"] != "FAIL" else "FAIL",
                               steps=[f"senior_review.py {area} on the app source"],
                               expected="A senior developer would sign off on this area", actual=rec["finding"],
                               layers=["review"], device="code", evidence=[ev[0]["path"]],
                               **({"bug": op["bug"]} if rec["verdict"] == "FAIL" else {})))


def op_change(run, L, op):
    need(op, "bug", "files", "summary", "authorized_by")
    if not L["config"].get("allow_fixes"):
        raise Bad("allow_fixes is false in the audit config: propose the fix, do not apply it")
    get(L, "bugs", op["bug"])
    L["changes"].append(dict(at=now(), **{k: txt(op.get(k, "")) for k in ("bug", "files", "summary", "authorized_by",
                                                                         "tests", "commit")}))


OPS = {k[3:]: v for k, v in list(globals().items()) if k.startswith("op_")}


# ---------- derived results ----------
def cases_in(L, category):
    keys = {m["key"] for m in L["modules"] if m["category"] == category}
    return [c for c in L["cases"] if c["module"] in keys]


def open_bugs(L, min_sev="informational"):
    return [b for b in L["bugs"] if b["confidence"] == "CONFIRMED" and b["state"] in OPEN_STATES
            and RANK[b["severity"]] <= RANK[min_sev]]


def security_decision(L):
    fails = [s for s in L["security"] if s["status"] == "FAIL"]
    nv = [s for s in L["security"] if s["status"] == "NOT_VERIFIED"]
    bad = [s for s in fails if RANK[s["severity"]] <= 1]
    bad = [s for s in bad if not any(b["id"] == s.get("bug") and b["module"] == "SEC" for b in open_bugs(L, "high"))]
    sec_bugs = [b for b in open_bugs(L, "high") if b["module"] == "SEC"]
    if bad or sec_bugs:
        ids = [x["id"] for x in bad + sec_bugs]
        return "NOT SECURE", "Important vulnerabilities require remediation: " + ", ".join(ids) + "."
    core = [s["id"] for s in nv if SEC[s["id"]][2] == "critical"]
    if core or len(nv) > 5:
        return "NOT VERIFIED", f"{len(nv)} of 20 checks could not be verified" + (
            f", including the critical ones {', '.join(core)}." if core else ".")
    if fails or nv:
        return "SECURE WITH WARNINGS", f"{len(fails)} minor finding(s) and {len(nv)} unverified check(s) remain."
    return "SECURE", "No outstanding critical or high-risk finding within the tested scope."


def category_status(L, cat):
    bugs = [b for b in open_bugs(L) if b["module"] in {m["key"] for m in L["modules"] if m["category"] == cat}]
    if cat == "Security":
        d, why = security_decision(L)
        ran = [s for s in L["security"] if s["status"] in ("PASS", "FAIL")]
        st = {"NOT SECURE": "FAIL", "NOT VERIFIED": "NOT TESTED", "SECURE": "PASS"}.get(d, "PASS WITH WARNINGS")
        return dict(name=cat, status=st, run=len(ran), total=len([s for s in L["security"] if s["status"] != "NA"]), why=why)
    cs = [c for c in cases_in(L, cat) if c["status"] not in OUT]
    if not cs:
        return dict(name=cat, status="NOT APPLICABLE", run=0, total=0, why="The app has no such feature.")
    run = [c for c in cs if c["status"] in ("PASS", "FAIL", "PARTIAL")]
    fails = [c for c in cs if c["status"] == "FAIL"]
    crit_open = [c["id"] for c in cs if c["priority"] == "critical" and c["status"] not in ("PASS", "FAIL")]
    r = dict(name=cat, run=len(run), total=len(cs))
    big = [b["id"] for b in bugs if RANK[b["severity"]] <= 1]
    if big or any(RANK[c["priority"]] <= 1 for c in fails):
        r.update(status="FAIL", why="Open: " + ", ".join(big or [c["id"] for c in fails]))
    elif not run:
        r.update(status="NOT TESTED", why="No case was executed.")
    elif crit_open:
        r.update(status="NOT TESTED", why="Critical cases without a full result: " + ", ".join(crit_open))
    elif len([c for c in cs if c["status"] == "PASS"]) == len(cs) and not bugs:
        r.update(status="PASS", why="All applicable cases passed.")
    else:
        rest = [c["id"] for c in cs if c["status"] != "PASS"]
        r.update(status="PASS WITH WARNINGS", why="Not passed: " + ", ".join(rest) if rest else "Minor bugs open.")
    return r


WEIGHT = {"critical": 5, "high": 3, "medium": 2, "low": 1}


def score(L):
    cs = [c for c in L["cases"] if c["status"] not in OUT]
    pts = [(WEIGHT[c["priority"]], c["status"]) for c in cs] + \
          [(WEIGHT.get(SEC[s["id"]][2], 1), s["status"]) for s in L["security"] if s["status"] != "NA"]
    tot = sum(w for w, _ in pts) or 1
    got = sum(w for w, s in pts if s == "PASS") + 0.5 * sum(w for w, s in pts if s == "PARTIAL")
    ran = sum(w for w, s in pts if s in ("PASS", "FAIL", "PARTIAL"))
    raw = 100 * got / tot
    cap, why = 100, ""
    if open_bugs(L, "critical") or any(s["status"] == "FAIL" and s["severity"] == "critical" for s in L["security"]):
        cap, why = 40, "capped at 40 while a critical issue is open"
    elif open_bugs(L, "high") or any(s["status"] == "FAIL" and s["severity"] == "high" for s in L["security"]):
        cap, why = 70, "capped at 70 while a high-severity issue is open"
    return dict(score=int(min(raw, cap)), raw=round(raw, 1), coverage=round(100 * ran / tot, 1),
                cap=why if raw > cap else "")


def scope_note(L):
    names = {m["key"]: m["name"] for m in L["modules"]}
    out = [c for c in L["cases"] if c["status"] == "EXCLUDED"]
    if not out:
        return {}
    whole = [k for k in dict.fromkeys(c["module"] for c in out) if all(c["status"] in OUT for c in L["cases"] if c["module"] == k)]
    parts = [names[k].lower() for k in whole] + [c["id"] for c in out if c["module"] not in whole]
    return dict(qualifier="not covered, by the owner's choice: " + ", ".join(parts[:8]) + (f" and {len(parts) - 8} more" if len(parts) > 8 else ""))


def decision(L):
    crit_b, high_b = open_bugs(L, "critical"), [b for b in open_bugs(L, "high") if b["severity"] == "high"]
    listed = {b["id"] for b in open_bugs(L, "high")}  # a failed check is named through its bug, not twice
    sf = [s for s in L["security"] if s["status"] == "FAIL"]
    crit_s = [s for s in sf if s["severity"] == "critical" and s.get("bug") not in listed]
    high_s = [s for s in sf if s["severity"] == "high" and s.get("bug") not in listed]
    live = [c for c in L["cases"] if c["status"] not in OUT]
    left_out = [c for c in L["cases"] if c["status"] == "EXCLUDED" and RANK[c["priority"]] <= 1]
    crit_fail = [c for c in live if c["priority"] == "critical" and c["status"] == "FAIL"]
    crit_un = [c for c in live if c["priority"] == "critical" and c["status"] not in ("PASS", "FAIL")]
    sec_un = [s for s in L["security"] if s["status"] == "NOT_VERIFIED" and SEC[s["id"]][2] == "critical"]
    med = [b for b in open_bugs(L, "medium") if b["severity"] == "medium"]
    rest = [c for c in live if c["status"] != "PASS"]
    sus = [b for b in L["bugs"] if b["confidence"] == "SUSPECTED" and b["state"] == "OPEN" and RANK[b["severity"]] <= 1]
    why = []
    ids = lambda xs: ", ".join(x["id"] for x in xs[:12]) + (f" and {len(xs) - 12} more" if len(xs) > 12 else "")
    if crit_b or crit_s:
        why.append("Open critical issues: " + ids(crit_b + crit_s))
    if high_b or high_s:
        why.append("Open high-severity issues: " + ids(high_b + high_s))
    if crit_fail:
        why.append("Critical cases that fail: " + ids(crit_fail))
    if crit_un:
        why.append(f"{len(crit_un)} critical case(s) have no full result: " + ids(crit_un))
    if sec_un:
        why.append("Critical security checks not verified: " + ids(sec_un))
    if sus:
        why.append("Suspected serious bugs that still need a yes or no: " + ids(sus))
    if crit_b or crit_s:
        return dict(code=4, label="NOT READY - CRITICAL ISSUES FOUND", why=why)
    if high_b or high_s or crit_fail:
        return dict(code=3, label="NOT READY - MAJOR FIXES REQUIRED", why=why)
    if crit_un or sec_un or sus:
        return dict(code=3, label="NOT READY - MAJOR FIXES REQUIRED", qualifier="verification incomplete",
                    why=["No blocking defect was found in what was tested, but critical functionality is unverified, "
                         "so readiness cannot be claimed."] + why)
    if med or rest or sf or any(s["status"] == "NOT_VERIFIED" for s in L["security"]) or open_bugs(L, "low"):
        why.append(f"{len(med)} medium bug(s) open, {len(rest)} non-critical case(s) without a PASS.")
        return dict(code=2, label="PRODUCTION READY WITH MINOR FIXES", why=why, **scope_note(L))
    if left_out:
        return dict(code=2, label="PRODUCTION READY WITH MINOR FIXES", why=["Everything in scope passed. " + scope_note(L)["qualifier"].capitalize() + "."], **scope_note(L))
    return dict(code=1, label="PRODUCTION READY", why=["Every applicable case and security check passed with evidence."])


def counts(L):
    live = [c for c in L["cases"] if c["status"] not in OUT]
    d = {s: sum(c["status"] == s for c in L["cases"]) for s in STATUSES}
    b = {s: sum(x["severity"] == s for x in open_bugs(L)) for s in SEVS}
    return dict(total=len(live), **d, bugs=b,
                suspected=sum(x["confidence"] == "SUSPECTED" and x["state"] in OPEN_STATES for x in L["bugs"]),
                security={s: sum(x["status"] == s for x in L["security"]) for s in ("PASS", "FAIL", "NOT_VERIFIED", "NA")})


def problems(run, L):
    """(errors, warnings): errors stop the report from being called final."""
    err, warn = [], []
    use = {}
    for coll in ("cases", "bugs", "security", "endpoints", "metrics", "optimizations", "load", "review"):
        for x in L.get(coll, []):
            recs = x["history"][-1:] if coll == "cases" else [x]
            name = x.get("id") or x.get("name") or x.get("title") or x.get("mode") or x.get("area") or f"{x.get('method')} {x.get('path')}"
            for r in recs:
                for e in r.get("evidence", []):
                    p = run / e["path"]
                    if not p.is_file():
                        err.append(f"{name}: evidence disappeared: {e['path']}")
                    elif hashlib.sha256(p.read_bytes()).hexdigest() != e["sha256"]:
                        err.append(f"{name}: evidence changed after it was recorded: {e['path']}")
                    if coll == "cases" and r["status"] == "PASS":
                        use.setdefault(e["sha256"], set()).add(name)
    for ids in use.values():
        if len(ids) > 6:
            warn.append(f"one evidence file supports {len(ids)} passes, check it proves each: {', '.join(sorted(ids))}")
    skipped = [c["id"] for c in L["cases"] if c["status"] == "NOT_TESTED" and not c["history"]]
    if skipped:
        err.append(f"{len(skipped)} case(s) have no result and no reason: {', '.join(skipped[:15])}"
                   + (" ..." if len(skipped) > 15 else "") + ". Run them, or record BLOCKED / NOT_TESTED with a reason")
    tips = howto()
    lazy = [c["id"] for c in L["cases"] if c["status"] == "PARTIAL" and tips.get(c["id"], {}).get("needs") == "local"]
    if lazy:
        warn.append(f"{len(lazy)} partly checked case(s) can be finished on this computer, see 'audit.py gaps': {', '.join(lazy[:12])}")
    sec = [s["id"] for s in L["security"] if s["status"] == "NOT_VERIFIED" and not s.get("reason")]
    if sec:
        err.append(f"security checks without a result or a reason: {', '.join(sec)}")
    for b in L["bugs"]:
        if b["severity"] in ("critical", "high") and b["confidence"] == "SUSPECTED" and b["state"] == "OPEN":
            warn.append(f"{b['id']} is a suspected {b['severity']} bug: confirm it or mark NOT_REPRODUCED")
    if not L["inventory"]:
        err.append("the feature inventory is empty")
    for k in ("app_version", "build", "device", "os"):
        if not L["environment"].get(k):
            err.append(f"environment.{k} is missing (write 'unknown: why' if it cannot be found)")
    if not L["endpoints"] and L["access"].get("api"):
        warn.append("api access is true but no endpoint is recorded")
    return err, warn


# ---------- commands ----------
def cmd_init(a):
    cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
    for k in ("app_name", "app_id", "environment"):
        if not cfg.get(k):
            die(f"config needs {k}")
    for who, acc in cfg.get("accounts", {}).items():
        for k, v in acc.items():
            if k.endswith("_env") and not re.fullmatch(r"[A-Z][A-Z0-9_]*", str(v)) or re.fullmatch(r"(?i)password|token|otp|secret", k):
                die(f"accounts.{who}.{k}: write the NAME of an environment variable (for example password_env: TEST_A_PASSWORD), never the value")
    if any(rx.search(json.dumps(cfg)) for _, _, rx in COMPILED[:-1]):
        die("the config holds something that looks like a credential. Store the NAME of an environment variable instead")
    if any(h in cfg.get("production_hosts", []) for h in cfg.get("test_hosts", [])):
        die("a host is listed as both test and production")
    out = Path(a.out or Path(a.config).resolve().parent / "audit_output")
    rid = datetime.now().strftime("%Y%m%d-%H%M%S")
    run = out / rid
    for d in ("evidence/screens", "evidence/api", "evidence/logs", "evidence/security", "evidence/perf", "evidence/load", "evidence/review", "evidence/tests"):
        (run / d).mkdir(parents=True, exist_ok=True)
    mods, cases = load_catalog(a.catalog or HERE / "assets" / "catalog.psv")
    L = dict(version=1, run_id=rid, started=now(), started_ts=datetime.now().timestamp(),
             config=dict(allow_fixes=bool(cfg.get("allow_fixes"))),
             environment=dict(name=cfg["environment"], app_name=cfg["app_name"], app_id=cfg["app_id"]),
             access=dict(api=False, db=False, backend_source=False, devices=0, physical_devices=0),
             modules=mods, cases=cases, inventory=[], bugs=[], endpoints=[], metrics=[], changes=[],
             security=[dict(id=i, requirement=r, category=c, status="NOT_VERIFIED", severity="none", evidence=[],
                            history=[]) for i, (r, c, _, _) in SEC.items()])
    write_json(run / "ledger.json", L)
    write_json(run / "config.json", cfg)
    (out / "LATEST").write_text(rid, encoding="utf-8")
    gi = out / ".gitignore"
    if not gi.exists():
        gi.write_text("# evidence can contain private data\n*\n", encoding="utf-8")
    print(f"run folder: {run}\n{len(cases)} cases and 20 security checks are loaded, all without a result yet.")


def cmd_apply(a):
    run = find_run(a.run)
    raw = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8")
    try:
        ops = json.loads(raw)
    except json.JSONDecodeError as e:
        die(f"not valid JSON: {e}")
    ops = ops if isinstance(ops, list) else [ops]
    with lock(run):
        L = json.loads((run / "ledger.json").read_text(encoding="utf-8"))
        bad = []
        for i, op in enumerate(ops):
            try:
                if op.get("op") not in OPS:
                    raise Bad(f"unknown op {op.get('op')!r}; use one of {', '.join(OPS)}")
                if op.get("bug") == "@last" and L["bugs"]:
                    op["bug"] = L["bugs"][-1]["id"]
                OPS[op["op"]](run, L, op)
            except Bad as e:
                bad.append(f"  #{i + 1} {op.get('op')} {op.get('case') or op.get('id') or op.get('title') or ''}: {e}")
        if bad:
            die("nothing was saved. Fix these and send the whole batch again:\n" + "\n".join(bad))
        write_json(run / "ledger.json", L)
    print(f"saved {len(ops)} record(s)")
    line(L)


def line(L):
    c = counts(L)
    print(f"cases {c['total']}: {c['PASS']} pass, {c['FAIL']} fail, {c['PARTIAL']} partial, {c['BLOCKED']} blocked, "
          f"{c['NOT_TESTED']} not tested | not in this app {c['NA']} | open bugs " +
          " ".join(f"{k}:{v}" for k, v in c["bugs"].items() if v or k in SEVS[:2]))


def cmd_next(a):
    L = json.loads((find_run(a.run) / "ledger.json").read_text(encoding="utf-8"))
    todo = [c for c in L["cases"] if c["status"] == "NOT_TESTED" and not c["history"]
            and (not a.module or c["module"] == a.module)]
    order = {m["key"]: i for i, m in enumerate(L["modules"])}
    todo.sort(key=lambda c: (order[c["module"]], RANK[c["priority"]]) if a.module else
              (RANK[c["priority"]], order[c["module"]]))
    tips = howto()
    for c in todo[:a.n]:
        print(f"{c['id']:<10} {c['priority']:<8} verify:{'+'.join(c['needs']):<13} actors:{c['actors']}  {c['title']}")
        if c["id"] in tips:
            print(f"{'':<11}how: {tips[c['id']]['how']}")
    print(f"-- {len(todo)} case(s) without a result")
    if not todo:
        s = [x["id"] for x in L["security"] if not x["history"]]
        print("-- security checks without a result: " + (", ".join(s) or "none"))


def cmd_status(a):
    run = find_run(a.run)
    L = json.loads((run / "ledger.json").read_text(encoding="utf-8"))
    d, sc, (sd, sw) = decision(L), score(L), security_decision(L)
    cats = [category_status(L, c) for c in CATEGORIES]
    if a.json:
        print(json.dumps(dict(run=str(run), counts=counts(L), decision=d, score=sc, security=[sd, sw], categories=cats), indent=1))
        return
    print(f"run {run}")
    line(L)
    for c in cats:
        print(f"  {c['name']:<24} {c['status']:<19} {c['run']}/{c['total']}  {c['why'][:110]}")
    print(f"score {sc['score']}/100, coverage {sc['coverage']}% {sc['cap']}\nsecurity: {sd}. {sw}")
    print(f"decision: {d['label']}" + (f" ({d['qualifier']})" if d.get("qualifier") else ""))
    for w in d["why"]:
        print("  - " + w)


def cmd_show(a):
    L = json.loads((find_run(a.run) / "ledger.json").read_text(encoding="utf-8"))
    for coll in ("cases", "bugs", "security"):
        for x in L[coll]:
            if x["id"] == a.id:
                return print(json.dumps(x, indent=1, ensure_ascii=False))
    die(f"unknown id {a.id}")


def cmd_gaps(a):
    L, tips = json.loads((find_run(a.run) / "ledger.json").read_text(encoding="utf-8")), howto()
    order = {"local": "You can close these now", "phone": "Need a physical phone for a full result", "service": "Need an outside account"}
    todo = {k: [] for k in order}
    for c in sorted(L["cases"], key=lambda c: RANK[c["priority"]]):
        if c["status"] in ("NOT_TESTED", "PARTIAL", "BLOCKED"):
            t = tips.get(c["id"], dict(needs="local", how="carry it out on the emulator"))
            tried = c["history"] and c["history"][-1].get("tried")
            if not (t["needs"] == "phone" and c["status"] == "PARTIAL"):
                todo[t["needs"]].append(f"  {c['id']:<10} {c['priority']:<8} {c['status']:<10} {c['title']}\n{'':<13}{t['how']}" + (f"\n{'':<13}tried: {tried}" if tried else ""))
    for k, title in order.items():
        print(f"{title}: {len(todo[k])}")
        for x in todo[k]:
            print(x)


def cmd_coverage(a):
    files, cur = {}, None
    for l in Path(a.file).read_text(encoding="utf-8", errors="replace").splitlines():
        if l.startswith("SF:"):
            cur = l[3:]
        elif l.startswith("DA:") and not re.search(r"\.(g|freezed|gr|config|mocks)\.dart$|/l10n/|/generated/", cur or ""):
            files.setdefault(cur, []).append(int(l[3:].split(",")[1]) > 0)
    tot = [h for v in files.values() for h in v]
    if not tot:
        die("no coverage data in this file")
    print(f"{100 * sum(tot) / len(tot):.1f}% of {len(tot)} lines in {len(files)} files (generated code left out)")
    for f, v in sorted(files.items(), key=lambda x: (sum(x[1]) / len(x[1]), -len(x[1])))[:15]:
        print(f"{100 * sum(v) / len(v):5.0f}%  {len(v):>5} lines  {f}")


def cmd_diff(a):
    old, new = (json.loads((find_run(r) / "ledger.json").read_text(encoding="utf-8")) for r in (a.old, a.new))
    was = {c["id"]: c["status"] for c in old["cases"]} | {s["id"]: s["status"] for s in old["security"]}
    groups = {"fixed": [], "broken since": [], "no longer tested": [], "newly tested": []}
    ran = ("PASS", "FAIL", "PARTIAL")
    for x in new["cases"] + new["security"]:
        o, n = was.get(x["id"]), x["status"]
        g = ("fixed" if o == "FAIL" and n == "PASS" else "broken since" if o == "PASS" and n == "FAIL" else
             "no longer tested" if o in ran and n not in ran + ("NA",) else "newly tested" if o not in ran and n in ran else None)
        if g:
            groups[g].append(f"  {x['id']} {o or 'new'} -> {n}  {x.get('title') or x.get('requirement')}")
    v = lambda L: f"{L['environment'].get('app_version', '?')} ({L['run_id']}): {decision(L)['label']}, score {score(L)['score']}, coverage {score(L)['coverage']}%"
    print("old " + v(old) + "\nnew " + v(new))
    for g, items in groups.items():
        print(f"{g}: {len(items)}")
        print("\n".join(items[:40])) if items else None


def cmd_validate(a):
    run = find_run(a.run)
    err, warn = problems(run, json.loads((run / "ledger.json").read_text(encoding="utf-8")))
    for w in warn:
        print("warning: " + w)
    for e in err:
        print("ERROR: " + e)
    print("ledger is complete and consistent" if not err else f"{len(err)} error(s): the report would be marked DRAFT")
    raise SystemExit(1 if err else 0)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init"); s.add_argument("--config", required=True); s.add_argument("--out"); s.add_argument("--catalog")
    s = sub.add_parser("apply"); s.add_argument("file")
    s = sub.add_parser("next"); s.add_argument("-n", type=int, default=10); s.add_argument("--module")
    s = sub.add_parser("status"); s.add_argument("--json", action="store_true")
    s = sub.add_parser("show"); s.add_argument("id")
    s = sub.add_parser("diff"); s.add_argument("old"); s.add_argument("new", nargs="?")
    s = sub.add_parser("coverage"); s.add_argument("file")
    sub.add_parser("gaps")
    sub.add_parser("validate")
    for n, q in sub.choices.items():
        if n != "init":
            q.add_argument("--run", help="run folder; default: the latest one under ./audit_output")
    a = p.parse_args()
    globals()["cmd_" + a.cmd](a)


if __name__ == "__main__":
    main()
