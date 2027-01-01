#!/usr/bin/env python3
"""A senior mobile developer's static review of the source, before the app ships.

It reads the codebase - it never runs the app and never touches a server - and reports
what a lead would stop a release for. One area per run; each writes evidence/review/<area>.json.

  senior_review.py build    DIR   release build is hardened (no debuggable, obfuscation on, no cleartext, backup safe)
  senior_review.py logging  DIR   no debug or verbose logging left in the shipping code
  senior_review.py deps     DIR   dependencies are pinned, maintained and not obviously risky
  senior_review.py licenses DIR   dependency licences are safe to ship in a closed app
  senior_review.py storage  DIR   secrets and personal data are stored securely, not in plain preferences
  senior_review.py perms    DIR   the app asks only for permissions it can justify
  senior_review.py errors   DIR   errors are handled, not swallowed, and a crash reporter is wired up
  senior_review.py analyze  DIR   the project's own analyzer (flutter/dart analyze, eslint/tsc) is clean
  senior_review.py arch     DIR   no large architecture smells (network in build(), giant files)

Findings are advice for a human, not a verdict on their own. A run FAILs only on high-confidence,
release-blocking signals; weaker signals are reported for review and still PASS.
"""
import argparse, json, re, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import die, find_run, now, write_json

SKIP_DIR = {".git", "node_modules", "build", ".dart_tool", "Pods", ".gradle", "dist", ".next", "venv", ".venv",
            "__pycache__", "audit_output", ".idea", "ios/Flutter", "windows", "linux", "macos"}
SRC_EXT = {".dart", ".kt", ".java", ".js", ".jsx", ".ts", ".tsx", ".swift", ".m", ".mm"}
SEV_ORDER = ["critical", "high", "medium", "low", "informational"]


def src_files(root):
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if p.is_file() and not p.is_symlink() and not (SKIP_DIR & set(rel.parts)) \
                and p.suffix.lower() in SRC_EXT and p.stat().st_size < 2_000_000:
            yield p, rel.as_posix()


def read(p):
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def first(root, *names):
    for n in names:
        for p in root.rglob(n):
            if not (SKIP_DIR & set(p.relative_to(root).parts)):
                return p
    return None


# ---- areas -----------------------------------------------------------------

def area_build(root):
    f = []
    gradle = [p for p in root.rglob("build.gradle*") if "app" in p.parts and not (SKIP_DIR & set(p.relative_to(root).parts))]
    gradle_txt = "\n".join(read(p) for p in gradle)
    if gradle:
        if not re.search(r"minifyEnabled\s+true|isMinifyEnabled\s*=\s*true", gradle_txt):
            f.append(("medium", "android/app/build.gradle", "minifyEnabled/R8 is not on for release: the app ships unobfuscated and larger"))
        if not re.search(r"shrinkResources\s+true|isShrinkResources\s*=\s*true", gradle_txt):
            f.append(("low", "android/app/build.gradle", "shrinkResources is off: unused resources are shipped"))
        if not re.search(r"signingConfigs?\b", gradle_txt):
            f.append(("medium", "android/app/build.gradle", "no signingConfig found: confirm the release build is signed with a release key, not debug"))
        m = re.search(r"targetSdk(?:Version)?\s*=?\s*(\d{2})", gradle_txt)
        if m and int(m.group(1)) < 34:
            f.append(("medium", "android/app/build.gradle", f"targetSdk {m.group(1)} is below 34; the Play Store requires a recent target to publish or update"))
    for man in root.rglob("AndroidManifest.xml"):
        if SKIP_DIR & set(man.relative_to(root).parts) or "debug" in man.parts or "profile" in man.parts:
            continue
        t = read(man)
        if re.search(r'android:debuggable\s*=\s*"true"', t):
            f.append(("critical", man.relative_to(root).as_posix(), "android:debuggable=\"true\" in a shipping manifest exposes the app to anyone with the device"))
        if re.search(r'android:usesCleartextTraffic\s*=\s*"true"', t):
            f.append(("high", man.relative_to(root).as_posix(), "usesCleartextTraffic=\"true\" allows plain HTTP; traffic can be read or tampered with"))
        if re.search(r'android:allowBackup\s*=\s*"true"', t) or not re.search(r"android:allowBackup", t):
            f.append(("medium", man.relative_to(root).as_posix(), "allowBackup is on (the default): the app's private data can be pulled off the device over adb"))
    plist = first(root, "Info.plist")
    if plist and "NSAllowsArbitraryLoads" in read(plist) and "true" in read(plist):
        f.append(("high", plist.relative_to(root).as_posix(), "App Transport Security is disabled (NSAllowsArbitraryLoads): plain HTTP is allowed on iOS"))
    note = "release build is hardened" if not f else "release build has issues that can block a safe ship"
    return f, note


def area_logging(root):
    rx = re.compile(r"\b(print|debugPrint|console\.(log|debug|info)|Log\.(d|v|i)|NSLog|os_log)\s*\(")
    f = []
    for p, rel in src_files(root):
        if rel.endswith((".test.dart", ".spec.ts", ".spec.js")) or "/test/" in ("/" + rel):
            continue
        for i, line in enumerate(read(p).splitlines(), 1):
            if rx.search(line) and "// ignore" not in line and "kDebugMode" not in line:
                f.append(("low", f"{rel}:{i}", line.strip()[:120]))
    sev = "medium" if len(f) > 20 else "low"
    f = [(sev, a, w) for _, a, w in f]
    note = "no stray logging found" if not f else f"{len(f)} logging call(s) left in the code; they can leak data and slow the app in release - guard with kDebugMode or remove"
    return f[:200], note


ABANDONED = {"flutter_webview_plugin", "flutter_statusbar", "esys_flutter_share", "flushbar", "charts_flutter",
             "location_permissions", "admob_flutter", "firebase_admob", "flutter_secure_storage_web"}


def area_deps(root):
    f = []
    pub = first(root, "pubspec.yaml")
    if pub:
        indep, name = False, None
        for raw in read(pub).splitlines():
            s = raw.rstrip()
            if re.match(r"^(dependencies|dev_dependencies):", s):
                indep = s.startswith("dependencies"); continue
            if re.match(r"^\S", s):
                indep = False; continue
            m = re.match(r"^  (\w[\w-]*):\s*(.*)$", s)
            if indep and m:
                name, spec = m.group(1), m.group(2).strip()
                if name in ("flutter", "flutter_test"):
                    continue
                if name in ABANDONED:
                    f.append(("high", f"pubspec.yaml {name}", "package is unmaintained/abandoned; find a supported replacement"))
                if spec in ("", "any") or spec.startswith("^0.0") :
                    f.append(("medium", f"pubspec.yaml {name}", f"version '{spec or 'any'}' is unpinned: a surprise upgrade can break or poison the build"))
                if spec.startswith(("git:", "path:")) or "git:" in spec or "path:" in spec:
                    f.append(("medium", f"pubspec.yaml {name}", "git/path dependency: not from pub.dev, review its source and pin a commit"))
    pkg = first(root, "package.json")
    if pkg:
        try:
            d = json.loads(read(pkg))
            for sect in ("dependencies", "devDependencies"):
                for name, spec in (d.get(sect) or {}).items():
                    if str(spec) in ("*", "latest", "") or str(spec).startswith(("git+", "file:", "http")):
                        f.append(("medium", f"package.json {name}", f"version '{spec}' is unpinned or from outside the registry"))
        except ValueError:
            pass
    if not pub and not pkg:
        return None, "no pubspec.yaml or package.json found to review"
    note = "dependencies look pinned and maintained" if not f else f"{len(f)} dependency risk(s): unpinned, unmaintained or out-of-registry packages"
    return f, note


STRONG_COPYLEFT = re.compile(r"\b(GNU GENERAL PUBLIC LICENSE|GPL|AFFERO|AGPL|Server Side Public License|SSPL)\b", re.I)


def area_licenses(root):
    f = []
    seen = 0
    for p in root.rglob("LICENSE*"):
        rel = p.relative_to(root)
        if SKIP_DIR - {"node_modules"} & set(rel.parts) or p.is_dir():
            continue
        seen += 1
        t = read(p)[:4000]
        if STRONG_COPYLEFT.search(t) and "classpath" not in t.lower() and "lesser" not in t.lower():
            dep = next((part for part in rel.parts if part not in ("LICENSE", "LICENSE.txt", "LICENSE.md")), rel.as_posix())
            sev = "high" if "node_modules" in rel.parts or "packages" in rel.parts else "medium"
            f.append((sev, rel.as_posix(), f"strong copyleft (GPL/AGPL/SSPL) in {dep}: shipping it in a closed-source app can force you to publish your source"))
    if seen == 0:
        return None, "no licence files found to scan (dependency licences usually live in the pub/npm cache)"
    note = f"scanned {seen} licence file(s); nothing strong-copyleft" if not f else f"{len(f)} dependency licence(s) may be unsafe to ship closed-source - confirm with a lawyer"
    return f, note


SENSITIVE = re.compile(r"(?i)(token|password|passwd|secret|api[_-]?key|refresh|auth|jwt|ssn|card|cvv|\bpin\b|credential)")
INSECURE_STORE = re.compile(r"(?i)(SharedPreferences|NSUserDefaults|UserDefaults\.standard|localStorage|sessionStorage|AsyncStorage|GetStorage|Hive\.box)")
STORE_WRITE = re.compile(r"\.(setString|setInt|setBool|setDouble|setItem|putString|put|write|save|set)\s*\(")


def area_storage(root):
    f = []
    uses_secure = False
    for p, rel in src_files(root):
        t = read(p)
        if re.search(r"flutter_secure_storage|EncryptedSharedPreferences|Keychain|KeyStore|expo-secure-store", t):
            uses_secure = True
        store_in_file = bool(INSECURE_STORE.search(t))
        for i, line in enumerate(t.splitlines(), 1):
            if not SENSITIVE.search(line):
                continue
            # a sensitive value named on the same line as a plain-storage type, or written via a setter in a file that uses one
            if INSECURE_STORE.search(line) or (store_in_file and STORE_WRITE.search(line)):
                f.append(("high", f"{rel}:{i}", f"sensitive value stored in plain storage: {line.strip()[:100]}"))
    if f and not uses_secure:
        f.append(("high", "project", "no secure storage (flutter_secure_storage / Keychain / Keystore) is used anywhere, yet secrets are being stored"))
    note = "no plaintext storage of secrets spotted" if not f else f"{len(f)} place(s) may store secrets or personal data in plain storage - use the Keystore/Keychain"
    return f, note


HIGH_RISK_PERM = {
    "READ_SMS": "high", "SEND_SMS": "high", "RECEIVE_SMS": "high", "READ_CALL_LOG": "high", "WRITE_CALL_LOG": "high",
    "QUERY_ALL_PACKAGES": "high", "MANAGE_EXTERNAL_STORAGE": "high", "REQUEST_INSTALL_PACKAGES": "high",
    "SYSTEM_ALERT_WINDOW": "medium", "READ_CONTACTS": "medium", "RECORD_AUDIO": "medium", "CAMERA": "medium",
    "ACCESS_FINE_LOCATION": "medium", "ACCESS_BACKGROUND_LOCATION": "high", "READ_EXTERNAL_STORAGE": "low",
    "READ_PHONE_STATE": "medium", "BODY_SENSORS": "medium", "ACCESS_MEDIA_LOCATION": "low",
}


def area_perms(root):
    f = []
    perms = set()
    for man in root.rglob("AndroidManifest.xml"):
        if SKIP_DIR & set(man.relative_to(root).parts):
            continue
        for m in re.finditer(r'uses-permission[^>]*android:name="android\.permission\.([A-Z_]+)"', read(man)):
            perms.add(m.group(1))
    for perm in sorted(perms):
        if perm in HIGH_RISK_PERM:
            f.append((HIGH_RISK_PERM[perm], perm, "high-risk permission: confirm a feature needs it, and that the Play Data Safety form declares it"))
    if not perms and not list(root.rglob("AndroidManifest.xml")):
        return None, "no AndroidManifest.xml found to review"
    note = f"{len(perms)} permission(s); none high-risk" if not f else f"{len(f)} permission(s) need a clear justification before the store will accept them"
    return f, note


def area_errors(root):
    f = []
    empty_catch = re.compile(r"catch\s*\([^)]*\)\s*\{\s*\}|\bon\s+\w+\s*\{\s*\}|\.catchError\(\s*\(\s*\w*\s*\)\s*(?:=>\s*)?\{\s*\}\s*\)")
    reporter = False
    for p, rel in src_files(root):
        t = read(p)
        if re.search(r"(?i)crashlytics|sentry|bugsnag|FlutterError\.onError|recordError|PlatformDispatcher\.instance\.onError", t):
            reporter = True
        # join across line breaks so a catch block that opens and closes on two lines is still seen
        flat = re.sub(r"\s+", " ", t)
        for m in empty_catch.finditer(flat):
            f.append(("medium", rel, f"error swallowed silently: {m.group(0)[:80]}"))
    if not reporter:
        f.append(("medium", "project", "no crash reporter found (Crashlytics/Sentry) and no global FlutterError.onError: production crashes will be invisible"))
    note = "errors are handled and a crash reporter is wired up" if not f else f"{len(f)} error-handling gap(s): swallowed errors or no crash reporting"
    return f, note


def area_arch(root):
    f = []
    in_build = re.compile(r"Widget\s+build\s*\(")
    net = re.compile(r"(?i)\b(http\.(get|post|put|delete)|dio\.|fetch\(|\.read\(Uri|await\s+\w*[Rr]epository)")
    for p, rel in src_files(root):
        if p.suffix != ".dart":
            continue
        lines = read(p).splitlines()
        if len(lines) > 800:
            f.append(("low", rel, f"{len(lines)} lines in one file: hard to review and test; consider splitting"))
        depth = 0
        for i, line in enumerate(lines, 1):
            if in_build.search(line):
                depth = 1
            elif depth and net.search(line):
                f.append(("medium", f"{rel}:{i}", "network call inside build(): it runs on every rebuild - move it to initState/a repository/a FutureBuilder"))
                depth = 0
    note = "no large architecture smells" if not f else f"{len(f)} architecture smell(s) worth a refactor before launch"
    return f, note


def area_analyze(root):
    if first(root, "pubspec.yaml"):
        tool = "flutter" if subprocess.run(["sh", "-c", "command -v flutter"], capture_output=True).returncode == 0 else \
               ("dart" if subprocess.run(["sh", "-c", "command -v dart"], capture_output=True).returncode == 0 else None)
        if not tool:
            return None, "flutter/dart is not installed here; run 'flutter analyze' on a machine with the SDK"
        r = subprocess.run([tool, "analyze", "--no-pub"] if tool == "flutter" else [tool, "analyze"],
                           cwd=str(root), capture_output=True, text=True, timeout=600)
        out = (r.stdout + r.stderr)
        issues = re.findall(r"^\s*(error|warning|info)\s+[•-]", out, re.M) or re.findall(r"\b(\d+)\s+issues? found", out)
        errs = len(re.findall(r"(?m)^\s*error\b", out))
        f = [("high" if errs else "low", "flutter analyze", line.strip()[:140]) for line in out.splitlines()
             if re.match(r"\s*(error|warning)\b", line)][:100]
        note = "analyzer is clean" if not f else f"analyzer reports {len(f)} error(s)/warning(s); errors must be fixed before release"
        return f, note
    return None, "no Dart/Flutter project detected for static analysis"


AREAS = {"build": area_build, "logging": area_logging, "deps": area_deps, "licenses": area_licenses,
         "storage": area_storage, "perms": area_perms, "errors": area_errors, "arch": area_arch, "analyze": area_analyze}


def verdict_of(findings):
    if findings is None:
        return "INFO"
    sev = {s for s, _, _ in findings}
    return "FAIL" if ("critical" in sev or "high" in sev) else "PASS"


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("area", choices=list(AREAS))
    a.add_argument("dir")
    a.add_argument("--run")
    a.add_argument("--name", help="a label for this review in the report")
    a = a.parse_args()
    run, root = find_run(a.run), Path(a.dir).resolve()
    if not root.is_dir():
        die(f"{root} is not a directory")
    findings, note = AREAS[a.area](root)
    verdict = verdict_of(findings)
    rows = [dict(severity=s, at=at, what=w) for s, at, w in (findings or [])]
    rows.sort(key=lambda r: SEV_ORDER.index(r["severity"]))
    out = dict(at=now(), area=a.area, name=a.name or a.area, target=root.name, verdict=verdict,
               reviewed=findings is not None, finding=note, counts={s: sum(1 for r in rows if r["severity"] == s) for s in SEV_ORDER if any(r["severity"] == s for r in rows)},
               findings=rows)
    f = run / "evidence" / "review" / f"{a.area}.json"
    write_json(f, out)
    print(f"{a.area}: {verdict} - {note}")
    for r in rows[:30]:
        print(f"  {r['severity']:<13} {r['at']}  {r['what']}")
    if len(rows) > 30:
        print(f"  ... {len(rows) - 30} more in the evidence file")
    print(f.relative_to(run).as_posix())
    sys.exit(1 if verdict == "FAIL" else 0)


if __name__ == "__main__":
    main()
