#!/usr/bin/env python3
"""Looks for committed or shipped credentials. Values are always masked, in the output and in the evidence.

  secret_scan.py code DIR               current files
  secret_scan.py history DIR            every line ever added in Git, on all branches
  secret_scan.py apk FILE.apk|.aab      strings in the built app, including Dart code in libapp.so
"""
import argparse, base64, json, re, subprocess, sys, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import COMPILED, die, find_run, mask, now, write_json

SKIP_DIR = {".git", "node_modules", "build", ".dart_tool", "Pods", ".gradle", "dist", ".next", "venv", ".venv",
            "__pycache__", "audit_output", ".idea"}
SKIP_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".ttf", ".otf", ".woff", ".woff2", ".mp3", ".mp4", ".zip",
            ".jar", ".so", ".aar", ".pdf", ".apk", ".aab", ".dill", ".class", ".lock"}
FAKE = re.compile(r"(?i)example|placeholder|your[_\-]|changeme|dummy|xxxx|\*\*\*|<[^>]+>|\bfoo\b|sample|redacted|insert[_-]")
RISKY_NAME = re.compile(r"(?i)(^|/)(\.env(\.(?!example|sample|template)[\w.]+)?|key\.properties|.*\.(jks|keystore|p12|pfx|p8|pem)|"
                        r"service[-_]?account.*\.json|.*-firebase-adminsdk-.*\.json|google-play.*\.json)$")


def jwt_role(tok):
    try:
        p = tok.split(".")[1]
        d = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
        return d.get("role") if isinstance(d, dict) else None
    except Exception:
        return None


def scan_line(line):
    seen = []
    for name, sev, rx in COMPILED:
        for m in rx.finditer(line):
            v = m.group(1) if m.groups() else m.group(0)
            if any(v in s or s in v for s in seen):
                continue
            seen.append(v)
            if FAKE.search(v) or len(set(v)) < 5 or re.fullmatch(r"[A-Z][A-Z0-9_]*_[A-Z0-9_]*", v):  # an environment variable name
                continue
            note = ""
            if name == "JSON Web Token":
                role = jwt_role(v)
                if role == "service_role":
                    name2, sev2, note = "Supabase service-role key", "critical", "bypasses row-level security"
                elif role == "anon":
                    name2, sev2, note = "Supabase anon key", "informational", "public by design; safe only with RLS (SEC-004)"
                else:
                    name2, sev2 = name, sev
                yield name2, sev2, v, note
                continue
            yield name, sev, v, note


def code(root):
    r = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True)
    tracked = set(r.stdout.decode(errors="replace").split("\0")) if r.returncode == 0 else None
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if not p.is_file() or p.is_symlink() or SKIP_DIR & set(rel.parts):
            continue
        rp = rel.as_posix()
        where = "" if tracked is None else ("tracked in Git" if rp in tracked else "not tracked in Git")
        if RISKY_NAME.search(rp):
            yield dict(kind="Credential file", severity="high" if where != "not tracked in Git" else "low", at=rp, value="(file)", note=where)
        if p.suffix.lower() in SKIP_EXT or p.stat().st_size > 3_000_000:
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for n, s, v, note in scan_line(line[:5000]):
                yield dict(kind=n, severity=s, at=f"{rp}:{i}", value=mask(v), note="; ".join(x for x in (note, where) if x))


def history(root):
    if subprocess.run(["git", "-C", str(root), "rev-parse", "--git-dir"], capture_output=True).returncode:
        die(f"{root} is not a Git repository")
    if subprocess.run(["git", "-C", str(root), "rev-parse", "--is-shallow-repository"], capture_output=True, text=True).stdout.strip() == "true":
        print("warning: this is a shallow clone, older history is missing. Run: git fetch --unshallow", file=sys.stderr)
    p = subprocess.Popen(["git", "-C", str(root), "log", "--all", "-p", "-U0", "--no-color", "--no-ext-diff", "--no-textconv",
                          "--format=%x01%h %ad", "--date=short"], stdout=subprocess.PIPE)
    commit = file = ""
    for raw in p.stdout:
        l = raw.decode("utf-8", "replace").rstrip("\n")
        if l.startswith("\x01"):
            commit = l[1:]
        elif l.startswith("+++ "):
            file = l[6:] if l.startswith("+++ b/") else ""
            if file and RISKY_NAME.search(file):
                yield dict(kind="Credential file in history", severity="high", at=f"{commit} {file}", value="(file)", note="")
        elif l.startswith("+") and Path(file).suffix.lower() not in SKIP_EXT:
            for n, s, v, note in scan_line(l[1:5000]):
                yield dict(kind=n, severity=s, at=f"{commit} {file}", value=mask(v), note=note)
    if p.wait():
        die("git log failed")


def apk(f):
    if not zipfile.is_zipfile(f):
        die("not an APK or AAB")
    with zipfile.ZipFile(f) as z:
        for i in z.infolist():
            ext = Path(i.filename).suffix.lower()
            if i.is_dir() or i.file_size > 200_000_000 or ext in SKIP_EXT - {".so", ".lock"} or (ext == ".so" and "libapp" not in i.filename):
                continue
            data = z.read(i)
            if RISKY_NAME.search(i.filename):
                yield dict(kind="Credential file shipped in the app", severity="critical", at=i.filename, value="(file)", note="")
            for s in re.findall(rb"[\x20-\x7e]{12,}", data) + [x.replace(b"\0", b"") for x in re.findall(rb"(?:[\x20-\x7e]\0){12,}", data)]:
                for n, sev, v, note in scan_line(s.decode("ascii")[:5000]):
                    yield dict(kind=n, severity=sev, at=i.filename, value=mask(v), note=note)


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("mode", choices=["code", "history", "apk"])
    a.add_argument("target")
    a.add_argument("--run")
    a = a.parse_args()
    run, t = find_run(a.run), Path(a.target).resolve()
    if not t.exists():
        die(f"{t} does not exist")
    uniq = {}
    for h in {"code": code, "history": history, "apk": apk}[a.mode](t):
        k = (h["kind"], h["value"], h["at"] if h["value"] == "(file)" else "")
        if k in uniq:
            uniq[k]["count"] += 1
        else:
            uniq[k] = dict(h, count=1)
    order = ["critical", "high", "medium", "low", "informational"]
    found = sorted(uniq.values(), key=lambda h: order.index(h["severity"]))
    f = run / "evidence" / "security" / f"secret-scan-{a.mode}.json"
    write_json(f, dict(at=now(), mode=a.mode, target=t.name, patterns=len(COMPILED), findings=found))
    for h in found[:40]:
        print(f"{h['severity']:<13} {h['kind']}  {h['value']}  {h['at']}" + (f"  x{h['count']}" if h["count"] > 1 else "") + (f"  ({h['note']})" if h["note"] else ""))
    if len(found) > 40:
        print(f"... {len(found) - 40} more in the evidence file")
    print(f"{len(found)} distinct finding(s); pattern matches need a human look before they count as leaks\n{f.relative_to(run).as_posix()}")


if __name__ == "__main__":
    main()
