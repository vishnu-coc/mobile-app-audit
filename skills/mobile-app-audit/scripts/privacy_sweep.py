#!/usr/bin/env python3
"""Reads every response already captured this run and flags data that should not leave the server.

  privacy_sweep.py [--run RUN]

It looks through evidence/api and evidence/load for: sensitive fields in a response (password, hash, token, card, another
person's details), and error bodies that leak internals (stack traces, SQL, file paths). It writes one consolidated file,
evidence/security/privacy-sweep.json, and prints a summary. It reads only what this run already saved, and changes nothing.

This does not replace looking with your own eyes: a field named innocently can still hold private data. Treat each hit as
something to confirm, then record PRIV-01..04 and, for a real leak, a bug."""
import argparse, json, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import die, find_run, now, write_json

# field names that should almost never appear in a response sent to a normal user's device
SENSITIVE_FIELD = re.compile(r"(?i)(password|passwd|pwd|hash|salt|secret|token|api[_-]?key|private[_-]?key|credential|"
                             r"ssn|social_?security|national_?id|\bcvv\b|card[_-]?number|pan\b|cvc|"
                             r"session[_-]?id|refresh[_-]?token|access[_-]?token|otp|passcode|security_?answer)")
# fields that are fine for the owner but a leak if another user's record carries them
PERSONAL_FIELD = re.compile(r"(?i)(email|phone|mobile|address|dob|date_?of_?birth|latitude|longitude|ip_?address|device_?token|push_?token)")
INTERNAL = [("Stack trace", r"Traceback \(most recent call last\)|\n\s+at [\w.$]+\([\w.]+:\d+\)|goroutine \d+ \[|\bat [\w./]+\.dart:\d+"),
            ("SQL in an error", r"(?i)\b(SQLSTATE|syntax error at or near|SELECT .+ FROM |INSERT INTO |ORA-\d{5}|near \"[^\"]+\": syntax)"),
            ("Server file path", r"(?i)(/usr/|/var/www/|/home/\w+/|[A-Z]:\\\\[\w\\]+\.(js|py|ts|dart|php)|/app/node_modules/)"),
            ("Framework internals", r"(?i)(nestjs|at Object\.<anonymous>|Laravel|Symfony|Werkzeug Debugger|Rails\.root|\.espacio)"),
            ("Exception class name", r"(?i)\b([A-Z][A-Za-z]+(Exception|Error))\b: ")]


def walk_fields(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield (f"{path}.{k}" if path else k), k
            yield from walk_fields(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for v in obj[:5]:
            yield from walk_fields(v, path + "[]")


def scan_file(p, rel):
    hits, blob = [], p.read_text(encoding="utf-8", errors="replace")
    try:
        d = json.loads(blob)
    except ValueError:
        d = {}
    # 1. field names, from the recorded field list or the body itself
    fields = set(d.get("response_fields") or [])
    body = d.get("response_body") if isinstance(d.get("response_body"), (dict, list)) else d.get("received")
    for full, name in walk_fields(body):
        fields.add(full)
    status = d.get("status") or (d.get("statuses") or [None])[-1]
    for f in sorted(fields):
        leaf = f.split(".")[-1].rstrip("[]")
        if SENSITIVE_FIELD.search(leaf):
            hits.append(dict(severity="critical", kind="Sensitive field in a response", where=f"{rel}  field: {f}",
                             note="a password, hash, token or card detail should never be sent to the client"))
        elif PERSONAL_FIELD.search(leaf):
            hits.append(dict(severity="medium", kind="Personal field in a response", where=f"{rel}  field: {f}",
                             note="fine for the owner's own record; a leak if this is another user's data (check with PRIV-01)"))
    # 2. internals leaking in an error body
    if isinstance(status, int) and status >= 400 or status is None:
        for label, rx in INTERNAL:
            if re.search(rx, blob):
                hits.append(dict(severity="high", kind=label + " in an error response", where=rel,
                                 note="error responses should be short and generic; internals help an attacker"))
                break
    return hits


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--run")
    run = find_run(a.parse_args().run)
    files = sorted((run / "evidence" / "api").glob("*.json")) + sorted((run / "evidence" / "load").glob("*.json"))
    if not files:
        die("no captured responses yet. Run api_probe.py or load_test.py first.")
    seen, all_hits = set(), []
    for p in files:
        rel = p.relative_to(run).as_posix()
        for h in scan_file(p, rel):
            key = (h["kind"], h["where"].split("field:")[-1].strip())
            if key not in seen:  # the same field across many files is one finding
                seen.add(key)
                all_hits.append(h)
    order = {"critical": 0, "high": 1, "medium": 2}
    all_hits.sort(key=lambda h: order.get(h["severity"], 3))
    out = run / "evidence" / "security" / "privacy-sweep.json"
    write_json(out, dict(at=now(), files_scanned=len(files), findings=all_hits))
    for h in all_hits[:40]:
        print(f"{h['severity']:<9} {h['kind']}\n          {h['where']}\n          {h['note']}")
    print(f"\n{len(all_hits)} thing(s) to check across {len(files)} captured response(s).")
    print("Each is a pointer to confirm by eye, not a proven leak. " + (out.relative_to(run).as_posix()))
    raise SystemExit(1 if any(h["severity"] == "critical" for h in all_hits) else 0)


if __name__ == "__main__":
    main()
