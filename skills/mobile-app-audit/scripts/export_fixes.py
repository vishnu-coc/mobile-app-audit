#!/usr/bin/env python3
"""Turns the ledger into working files for the development team. build_report.py runs this by itself.

  export_fixes.py [--run RUN]

Writes next to the PDF:  DEVELOPER_FIX_LIST.md  checklist in the order to fix, ready to paste into an issue tracker
                         bugs.csv               one row per bug, for a spreadsheet, Jira or Linear import
                         audit_summary.json     decision, score and counts for a build pipeline
"""
import argparse, csv, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit import RANK, counts, decision, open_bugs, score, security_decision
from common import find_run, now, write_json


def lines(v):
    return v if isinstance(v, list) else [v] if v else []


def fence(text):
    """A code fence longer than any run of backticks inside the text."""
    n = 3
    while "`" * n in text:
        n += 1
    return f"{'`' * n}\n{text}\n{'`' * n}"


def done_when(L, b):
    names = {c["id"]: c["title"] for c in L["cases"]} | {s["id"]: s["requirement"] for s in L["security"]}
    return [f"{i} passes: {names.get(i, '')}" for i in b["cases"]] or ["the steps above give the expected result, and a test covers them"]


def fix_list(L):
    e, d, sc = L["environment"], decision(L), score(L)
    bugs = sorted(open_bugs(L), key=lambda b: (RANK[b["severity"]], b["id"]))
    o = [f"# Fix list: {e['app_name']} {e.get('app_version', '')} ({e.get('build', '')})", "",
         f"Audit {L['run_id']}, commit {e.get('commit') or 'not recorded'}. **{d['label']}**" + (f" ({d['qualifier']})" if d.get("qualifier") else "")
         + f". Score {sc['score']} of 100.", "",
         f"{len(bugs)} open bug(s), most serious first. Evidence paths are relative to this folder. Severity shows effect on users, not effort.", ""]
    for b in bugs:
        o += [f"## [ ] {b['id']} {b['title']}", "",
              f"**{b['severity'].capitalize()}** | {b['layer']} | {b['module']}" + (f", {b['screen']}" if b["screen"] else "") + (f" | effort: {b['effort']}" if b["effort"] else ""), ""]
        if b["files"]:
            o += ["**Files:** " + ", ".join(f"`{f}`" for f in lines(b["files"])), ""]
        o += ["**Reproduce** on " + f"{b['device']}, {b['environment']}", ""] + [f"{i}. {s}" for i, s in enumerate(lines(b["steps"]), 1)] + [""]
        o += [f"- **Expected:** {b['expected']}", f"- **Actual:** {b['actual']}", f"- **Cause:** {b['root_cause'] or 'Not determined'}", f"- **Fix:** {b['fix']}", ""]
        if b["code"]:
            o += [fence(str(b["code"])), ""]
        o += ["**Done when**", ""] + [f"- [ ] {x}" for x in done_when(L, b)] + [""]
        if b["evidence"]:
            o += ["Evidence: " + ", ".join(f"`{x['path']}`" for x in b["evidence"]), ""]
    sus = [b for b in L["bugs"] if b["confidence"] == "SUSPECTED" and b["state"] == "OPEN"]
    if sus:
        o += ["## Check these: suspected, not proven", ""] + [f"- [ ] {b['id']} ({b['severity']}) {b['title']}: {b['actual']}" for b in sus] + [""]
    blocked = {}
    for c in L["cases"]:
        if c["status"] == "BLOCKED":
            blocked.setdefault(c["history"][-1].get("unblock", ""), []).append(c["id"])
    if blocked:
        o += ["## Needed to finish testing", ""] + [f"- [ ] {k} ({len(v)} case(s), from {v[0]})" for k, v in blocked.items()] + [""]
    return "\n".join(o)


def export(run, L):
    (run / "DEVELOPER_FIX_LIST.md").write_text(fix_list(L), encoding="utf-8")
    safe = lambda v: "'" + v if v[:1] in ("=", "+", "-", "@") else v  # a cell must never run as a spreadsheet formula
    with open(run / "bugs.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        cols = ["id", "title", "severity", "state", "confidence", "layer", "module", "screen", "files", "steps", "expected", "actual", "root_cause", "fix", "effort", "cases"]
        w.writerow(cols + ["evidence"])
        for b in L["bugs"]:
            w.writerow([safe(" | ".join(map(str, lines(b[c]))) if isinstance(b[c], list) else str(b[c])) for c in cols] + [" | ".join(e["path"] for e in b["evidence"])])
    d, (sd, sw) = decision(L), security_decision(L)
    write_json(run / "audit_summary.json", dict(at=now(), run=L["run_id"], app=L["environment"]["app_name"], version=L["environment"].get("app_version"), commit=L["environment"].get("commit"),
                                                ready=d["code"] <= 2, decision=d, score=score(L), security=dict(decision=sd, basis=sw), counts=counts(L)))
    return ["DEVELOPER_FIX_LIST.md", "bugs.csv", "audit_summary.json"]


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--run")
    run = find_run(a.parse_args().run)
    for f in export(run, json.loads((run / "ledger.json").read_text(encoding="utf-8"))):
        print(run / f)


if __name__ == "__main__":
    main()
