#!/usr/bin/env python3
"""Finds out what this machine and project can really test. Changes nothing.

  preflight.py PROJECT_DIR [--json] [--save RUN/evidence/logs/preflight.json]
"""
import argparse, json, os, platform, re, shutil, subprocess, sys, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import now, redact, write_json
from device import ADB, online, sdk_tool


def ver(*cmd, timeout=60):
    exe = shutil.which(cmd[0])
    if not exe:
        return None
    try:
        r = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=timeout, errors="replace")
        return ((r.stdout or r.stderr).strip().splitlines() or ["installed"])[0][:120]
    except (OSError, subprocess.TimeoutExpired):
        return "installed, but it did not answer"


def java_version():
    exe = shutil.which("java")
    r = subprocess.run([exe, "-version"], capture_output=True, text=True, errors="replace") if exe else None
    return next((l for l in (r.stderr + r.stdout).splitlines() if "version" in l), None) if r else None


def http(url):
    try:
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return op.open(url, timeout=5).read(500_000).decode("utf-8", "replace")
    except Exception:
        return None


def project(root):
    rd = lambda p: (root / p).read_text(encoding="utf-8", errors="replace") if (root / p).is_file() else ""
    pub, pkg = rd("pubspec.yaml"), rd("package.json")
    try:
        deps = json.loads(pkg) if pkg else {}
        deps = {**deps.get("dependencies", {}), **deps.get("devDependencies", {})}
    except ValueError:
        deps = {}
    kind = ("flutter" if re.search(r"^\s+flutter:\s*$|sdk:\s*flutter", pub, re.M) else "expo" if "expo" in deps else
            "react-native" if "react-native" in deps else "capacitor/cordova" if any("capacitor" in d or "cordova" in d for d in deps) else
            "android-native" if any((root / p).exists() for p in ("settings.gradle", "settings.gradle.kts")) else "unknown")
    gr = rd("android/app/build.gradle") + rd("android/app/build.gradle.kts") + rd("app/build.gradle") + rd("app/build.gradle.kts")
    g = lambda rx, s: (re.search(rx, s, re.M) or [None, None])[1]
    flavors = re.search(r"productFlavors\s*\{(.*)", gr, re.S)
    names = [n for pair in re.findall(r"create\(\"(\w+)\"\)|^\s{4,12}(\w+)\s*\{", flavors[1] if flavors else "", re.M) for n in pair if n]
    look = {"RevenueCat": "purchases_flutter|react-native-purchases", "WebRTC": "flutter_webrtc|react-native-webrtc",
            "Agora": "agora", "Firebase Messaging": "firebase_messaging|@react-native-firebase/messaging", "OneSignal": "onesignal",
            "Supabase": "supabase", "Firebase Auth": "firebase_auth|firebase/auth", "Stripe": "stripe", "Socket.IO": "socket_io|socket.io",
            "BLoC": r"flutter_bloc|\bbloc:", "Riverpod": "riverpod", "Dio": r"\bdio:", "Secure storage": "flutter_secure_storage|react-native-keychain",
            "Maps": "google_maps|react-native-maps", "WebView": "webview", "Sentry": "sentry", "In-app purchase": "in_app_purchase|react-native-iap"}
    blob = pub + "\n" + "\n".join(deps)
    r = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True) if shutil.which("git") else None
    return dict(kind=kind, name=g(r"^name:\s*(\S+)", pub) or (json.loads(pkg).get("name") if deps else None), version=g(r"^version:\s*(\S+)", pub),
                application_id=g(r"applicationId\s*=?\s*[\"']([\w.]+)", gr), flavors=[n for n in names if n not in ("buildTypes", "release", "debug")][:8],
                integrations=[k for k, rx in look.items() if re.search(rx, blob)],
                tests=dict(unit_widget=len(list((root / "test").rglob("*_test.dart"))) if (root / "test").is_dir() else 0,
                           integration=len(list((root / "integration_test").rglob("*.dart"))) if (root / "integration_test").is_dir() else 0,
                           maestro=len(list((root / ".maestro").rglob("*.y*ml"))) if (root / ".maestro").is_dir() else 0),
                platforms=[p for p in ("android", "ios", "web") if (root / p).is_dir()], commit=r.stdout.strip() if r and r.returncode == 0 else None)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--save")
    a = ap.parse_args()
    root = Path(a.project).resolve()
    emu = sdk_tool("emulator", "emulator")
    avds = subprocess.run([emu, "-list-avds"], capture_output=True, text=True).stdout.split() if emu else []
    devs = [d[2] for d in online()] if ADB else []
    base = os.environ.get("ANTHROPIC_BASE_URL", "")
    hr, om = http("http://127.0.0.1:8787/health"), http("http://127.0.0.1:20128/api/monitoring/health")
    try:
        up = json.loads(hr or "{}").get("checks", {}).get("upstream", {}).get("url")
    except ValueError:
        up = None
    pw = any((d / "node_modules" / n).is_dir() for d in [root, Path(os.environ.get("PLAYWRIGHT_HOME") or root)] for n in ("playwright", "playwright-core"))
    r = dict(at=now(), host=f"{platform.system()} {platform.release()} {platform.machine()}", project=project(root), adb=bool(ADB), emulator=bool(emu), avds=avds, devices=devs,
             tools=dict(flutter=ver("flutter", "--version", "--suppress-analytics"), java=java_version(), node=ver("node", "--version"), maestro=ver("maestro", "--version"),
                        playwright="installed in the project" if pw else None, git=ver("git", "--version"), osv_scanner=ver("osv-scanner", "--version")),
             routing=dict(headroom_running=bool(hr), headroom_upstream=up, omniroute_running=bool(om), this_session=redact(base) or "direct to the default API",
                          chained=bool(hr and om and up and ":20128" in up and ":8787" in base)))
    t = r["tools"]
    r["can"] = dict(native_ui=bool(ADB and (devs or avds)), two_users_native=len(devs) + len(avds) >= 2 or (bool(avds) and bool(emu)),
                    playwright_android=bool(pw and ADB and (devs or avds)), flutter_tests=bool(t["flutter"]), ios=platform.system() == "Darwin" and bool(shutil.which("xcrun")))
    todo = []
    if not ADB: todo.append("Install Android platform-tools, or set ANDROID_HOME. Without adb no app screen can be tested")
    if ADB and not (devs or avds): todo.append("Create an emulator (Android Studio > Device Manager). Choose an image with Google Play for push and billing tests")
    if r["project"]["kind"] == "flutter" and not t["flutter"]: todo.append("Put the Flutter SDK on PATH")
    if not pw: todo.append("npm i -D playwright && npx playwright install android   (run in the project folder)")
    if not t["maestro"]: todo.append("Optional: install Maestro, the fallback driver for long native flows (needs Java 17 or newer)")
    if not r["routing"]["chained"]: todo.append("Optional: OmniRoute and Headroom do not carry this session. See references/toolchain.md; it needs a restart of Claude Code")
    r["todo"] = todo
    if a.save:
        write_json(a.save, r)
    if a.json:
        return print(json.dumps(r, indent=1))
    p = r["project"]
    print(f"project   {p['kind']}  {p['name']} {p['version'] or ''}  app id {p['application_id'] or 'not found'}  commit {p['commit'] or '-'}")
    print(f"          platforms {', '.join(p['platforms']) or '-'}; flavors {', '.join(p['flavors']) or '-'}; tests {p['tests']}")
    print(f"          integrations: {', '.join(p['integrations']) or 'none recognised'}")
    print(f"devices   online: {len(devs)}; AVDs: {', '.join(avds) or 'none'}")
    for k, v in t.items():
        print(f"{k:<19}{v or 'missing'}")
    q = r["routing"]
    print(f"routing   headroom {'up' if q['headroom_running'] else 'off'} -> {q['headroom_upstream'] or '-'}; omniroute {'up' if q['omniroute_running'] else 'off'}; this session: {q['this_session']}")
    print("can test  " + ", ".join(f"{k}={'yes' if v else 'NO'}" for k, v in r["can"].items()))
    for x in todo:
        print("  to do: " + x)


if __name__ == "__main__":
    main()
