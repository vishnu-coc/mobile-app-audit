"""Runs the skill's tools against a real Flutter app on a real Android emulator. Used by .github/workflows/emulator.yml.

Usage: python tests/e2e/e2e.py FLUTTER_PROJECT     (an emulator must be online; the backend is started here)
"""
import json, os, re, subprocess, sys, time, traceback
from pathlib import Path

ROOT, APP = Path(__file__).resolve().parents[2], Path(sys.argv[1]).resolve()
S = ROOT / "skills" / "mobile-app-audit" / "scripts"
SERIAL = os.environ.get("AUDIT_SERIAL", "emulator-5554")
ENV = dict(os.environ, AUDIT_SERIAL=SERIAL, TEST_A_EMAIL="anna@example.com", TEST_A_PASSWORD="e2e-Pass-4711", PLAYWRIGHT_HOME=os.environ.get("PLAYWRIGHT_HOME", str(ROOT)))
results = []


def sh(*cmd, ok=True, timeout=400):
    print("\n$ " + " ".join(Path(str(c)).name if "/" in str(c) else str(c) for c in cmd), flush=True)
    r = subprocess.run([str(c) for c in cmd], cwd=APP, env=ENV, capture_output=True, text=True, timeout=timeout)
    print((r.stdout + r.stderr)[-3500:], flush=True)
    if ok and r.returncode:
        raise AssertionError(f"exit {r.returncode}")
    return r.stdout + r.stderr


py = lambda name, *a, **k: sh(sys.executable, S / name, *a, **k)
js = lambda name, *a, **k: sh("node", S / name, *a, **k)


def step(title):
    def deco(f):
        print(f"\n{'=' * 20} {title}", flush=True)
        try:
            f()
            results.append((title, True, ""))
        except Exception as e:
            traceback.print_exc()
            results.append((title, False, str(e)[:200]))
            look()
        return f
    return deco


def has(text, *words):
    for w in words:
        assert w in text, f"{w!r} is missing"


def look(name=None):
    """Prints a small screenshot into the log, because that is all some environments can read."""
    import base64, io
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(subprocess.run(["adb", "-s", SERIAL, "exec-out", "screencap", "-p"], capture_output=True).stdout) if not name else name).convert("RGB")
        im.thumbnail((300, 640))
        b = io.BytesIO()
        im.save(b, "JPEG", quality=45)
        d = base64.b64encode(b.getvalue()).decode()
        print("IMG-START\n" + "\n".join(d[i:i + 180] for i in range(0, len(d), 180)) + "\nIMG-END", flush=True)
    except Exception as e:
        print("no picture:", e)


def flutter_run(mode):
    vm = RUN / ".vm"
    vm.unlink(missing_ok=True)
    log = open(APP / f"flutter-{mode}.txt", "w")
    p = subprocess.Popen(["flutter", "run", f"--{mode}", "-d", SERIAL, "--vmservice-out-file", str(vm)], cwd=APP, env=ENV, stdout=log, stderr=log, stdin=subprocess.DEVNULL)
    t = time.time()
    while time.time() - t < 600 and not (vm.is_file() and vm.read_text().strip()):
        if p.poll() is not None:
            break
        time.sleep(2)
    print(Path(log.name).read_text()[-2500:])
    assert vm.is_file(), f"flutter run --{mode} gave no VM service address"
    time.sleep(6)
    py("device.py", "ready", ok=False)
    return p


def stop(p):
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(20)
        except subprocess.TimeoutExpired:
            p.kill()


def steps(name, items):
    f = APP / f"{name}.json"
    f.write_text(json.dumps(items))
    return ["node", S / "pw_android.mjs", f, "--run", RUN, "--name", name, "--device", f"A={SERIAL}"]


backend = subprocess.Popen([sys.executable, str(ROOT / "tests" / "demo_backend.py"), "8099"])
(APP / "audit.config.json").write_text(json.dumps(dict(app_name="Demo app (end-to-end test)", app_id="com.example.demo_pair", environment="local demo", api_base="http://127.0.0.1:8099/api", test_hosts=["127.0.0.1"], health_path="/health",
    login=dict(path="/auth/login2", body=dict(email="{email}", password="{password}"), token_field="data.accessToken"), accounts=dict(A=dict(email_env="TEST_A_EMAIL", password_env="TEST_A_PASSWORD")))))
sh("adb", "-s", SERIAL, "shell", "settings put global hide_error_dialogs 1")
sh("adb", "-s", SERIAL, "shell", "wm size 720x1600; wm density 280")   # a software-drawn emulator needs a small screen
py("audit.py", "init", "--config", "audit.config.json")
RUN = APP / "audit_output" / (APP / "audit_output" / "LATEST").read_text()
lab = subprocess.Popen([sys.executable, str(S / "net_lab.py"), "serve", "--to", "http://127.0.0.1:8099", "--run", str(RUN)])
VM = ["--vm", RUN / ".vm"]
LOGIN = [{"fill": {"id": "email_field"}, "value": "$env:TEST_A_EMAIL", "timeout": 30000}, {"fill": {"id": "password_field"}, "value": "$env:TEST_A_PASSWORD"}, {"tap": {"id": "login_button"}},
         {"expect": "Items", "timeout": 20000}, {"expect": {"label": "Item 1"}}, {"shot": "AUTH-10-items"}]
app = dict(p=None)


@step("preflight and device info")
def _():
    has(py("preflight.py", "."), "flutter", "native_ui=yes")
    has(py("device.py", "info"), '"api"', '"google_play": false')
    py("device.py", "ready")
    look()


@step("debug build starts and is recognised")
def _():
    app["p"] = flutter_run("debug")
    has(js("flutter_perf.mjs", "info", *VM), '"build": "debug"')


@step("widget ids and labels are visible to the drivers")
def _():
    look()
    has(py("device.py", "dump", "login"), "email_field", "password_field", "login_button")


@step("the network lab brings server errors to the app")
def _():
    py("net_lab.py", "mark")
    py("net_lab.py", "rule", "POST /auth/login2", "status=500")
    try:
        sh(*steps("UI-07", LOGIN[:3] + [{"expect": "Could not sign in"}, {"shot": "UI-07-error"}]))
        has(py("net_lab.py", "log", "UI-07"), "500", "/auth/login2")
    finally:
        py("net_lab.py", "clear")


@step("login through Playwright, with its API calls")
def _():
    py("device.py", "logs-start", "AUTH-10")
    js("flutter_http.mjs", "mark", *VM)
    sh(*steps("AUTH-10", LOGIN))
    has(js("flutter_http.mjs", "read", *VM, "--run", RUN, "--name", "AUTH-10", "--bodies"), "POST", "/auth/login2", "/items")
    has(py("device.py", "logs-stop", "AUTH-10"), "no crash")


@step("a wrong expectation fails")
def _():
    out = sh(*steps("NEG-1", [{"expect": "Text that is not there", "timeout": 2500}]), ok=False)
    has(out, "FAIL", "trace")


@step("open and close a screen, scroll and read")
def _():
    sh(*steps("OPEN", [{"tap": "Item 2"}, {"expect": "Detail page"}, {"press": "Back"}, {"expect": "Items"}, {"scrollTo": "Item 30"}, {"shot": "scrolled"}]))


@step("rebuild count finds the planted rebuilds")
def _():
    has(js("flutter_perf.mjs", "rebuilds", *VM, "--run", RUN, "--name", "UI-16", "--", sys.executable, S / "device.py", "scroll", "--times", "4"), "ItemTile", "lib/main.dart")


@step("debug aids switch on and off")
def _():
    for a in ("repaintRainbow", "invertOversizedImages"):
        js("flutter_perf.mjs", "toggle", a, "on", *VM)
    py("device.py", "shot", "rainbow")
    js("flutter_perf.mjs", "reset", *VM)


@step("leak check finds the planted leak")
def _():
    py("device.py", "scroll", "down", "--times", "12")
    py("device.py", "scroll", "down", "--times", "12")
    sh(*steps("TOP", [{"scrollTo": "Item 1", "direction": "up"}]))
    has(js("flutter_perf.mjs", "leak", *VM, "--run", RUN, "--name", "UI-17", "--times", "5", "--", *steps("OC", [{"tap": "Item 1"}, {"expect": "Detail page"}, {"press": "Back"}, {"expect": "Items"}])), "_DetailScreenState", "looks like a leak")


@step("a healthy screen is not called a leak")
def _():
    has(js("flutter_perf.mjs", "leak", *VM, "--run", RUN, "--name", "UI-17-ok", "--times", "5", "--", *steps("OK", [{"tap": "Help"}, {"expect": "Help page"}, {"press": "Back"}, {"expect": "Items"}])), "no steady growth")


@step("speed is not measured in a debug build")
def _():
    has(js("flutter_perf.mjs", "record", *VM, "--run", RUN, "--name", "x", "--", "true", ok=False), "debug build")


@step("profile build starts on the emulator")
def _():
    stop(app["p"])
    app["p"] = flutter_run("profile")
    has(js("flutter_perf.mjs", "info", *VM), '"build": "profile"')


@step("frame times, CPU profile and overlay in profile mode")
def _():
    sh(*steps("LOGIN-P", LOGIN))
    js("flutter_perf.mjs", "overlay", "on", *VM)
    py("device.py", "scroll", "--times", "4")
    py("device.py", "shot", "PERF-10-overlay")
    look()
    js("flutter_perf.mjs", "overlay", "off", *VM)
    out = js("flutter_perf.mjs", "record", *VM, "--run", RUN, "--name", "PERF-11", "--cpu", "--", sys.executable, S / "device.py", "scroll", "--times", "8")
    has(out, "profile build", "UI thread", "raster thread")
    assert "CPU profile not available" not in out
    js("flutter_perf.mjs", "record", *VM, "--run", RUN, "--name", "PERF-11-again", "--", sys.executable, S / "device.py", "scroll", "--times", "8")
    e = RUN / "evidence" / "perf"
    has(js("flutter_perf.mjs", "compare", e / "PERF-11.frames.json", e / "PERF-11-again.frames.json", "--run", RUN, "--name", "same"), "Janky frames")


@step("lifecycle, network, look and logs")
def _():
    stop(app["p"])
    py("device.py", "logs-start", "LIFE")
    has(py("device.py", "launch"), "start")
    has(py("device.py", "net", "offline"), "down")
    py("device.py", "shot", "offline")
    time.sleep(2)
    py("device.py", "net", "online")
    time.sleep(8)
    has(py("device.py", "net", "slow"), "slow")
    py("device.py", "net", "normal")
    py("device.py", "set", "dark", "on"); py("device.py", "set", "font", "2.0"); time.sleep(2); py("device.py", "shot", "dark-large")
    py("device.py", "set", "dark", "off"); py("device.py", "set", "font", "1.0")
    has(py("device.py", "kill"), "process is gone")
    has(py("device.py", "launch"), "start")
    py("device.py", "lowmem")
    py("device.py", "record", "clip", "--seconds", "4")
    py("device.py", "logs-stop", "LIFE")
    py("device.py", "splash", "LIFE-03")
    from PIL import Image
    Image.new("RGB", (900, 600), "#3377aa").save(APP / "photo.jpg")
    has(py("device.py", "gallery", "photo.jpg"), "in the gallery")
    has(py("device.py", "perf", "PERF-01"), '"build": "profile or release"', "Cold start, median")


@step("API checks find the planted bugs")
def _():
    py("api_probe.py", "login", "A", "--name", "login-A")
    has(py("api_probe.py", "GET", "/users/b", "--as", "A", "--name", "SEC-007", "--expect", "403,404", ok=False), "UNEXPECTED")


@step("load tests find the planted weaknesses on staging")
def _():
    (APP / "reg.json").write_text('{"email":"u@example.com","password":"x"}')
    (APP / "wrong.json").write_text('{"username":"a","password":"wrong"}')
    (APP / "pay.json").write_text('{"key":"o1","amount":1}')
    has(py("load_test.py", "burst", "POST", "/register", "--name", "LOAD-01", "--n", "40", "--concurrency", "40", "--json-file", "reg.json", "--unique", "email"), "201=40")
    has(py("load_test.py", "rate", "POST", "/auth/login", "--name", "LOAD-03", "--rps", "40", "--seconds", "2", "--json-file", "wrong.json", ok=False), "overwhelm")     # no limit -> FAIL
    has(py("load_test.py", "rate", "POST", "/login_rate", "--name", "LOAD-03b", "--rps", "40", "--seconds", "2", "--json-file", "wrong.json"), "cannot flood")            # limited -> PASS
    has(py("load_test.py", "double", "POST", "/pay_double", "--name", "LOAD-04", "--n", "6", "--json-file", "pay.json", ok=False), "charge")                              # not idempotent -> FAIL
    has(py("load_test.py", "burst", "POST", "https://api.prod.example/register", "--name", "NOPE", "--n", "3", "--json-file", "reg.json", ok=False), "production")        # never production


@step("privacy sweep flags data that should not leave the server")
def _():
    has(py("privacy_sweep.py", ok=False), "password_hash")   # /me and /users return a hash: critical


@step("senior review reads the source and flags the planted issues")
def _():
    fx = APP / "_review_fixture"
    (fx / "android/app/src/main").mkdir(parents=True, exist_ok=True)
    (fx / "lib").mkdir(parents=True, exist_ok=True)
    (fx / "android/app/src/main/AndroidManifest.xml").write_text(
        '<manifest><uses-permission android:name="android.permission.READ_SMS"/>'
        '<application android:debuggable="true" android:allowBackup="true"></application></manifest>')
    (fx / "android/app/build.gradle").write_text("android { buildTypes { release { minifyEnabled false } } }")
    (fx / "pubspec.yaml").write_text("name: fx\ndependencies:\n  flutter:\n  charts_flutter: ^0.12.0\n")
    (fx / "lib/main.dart").write_text("class X { void s(SharedPreferences p, String token){ p.setString('auth_token', token); } }")
    has(py("senior_review.py", "build", str(fx), ok=False), "debuggable")        # debuggable release -> FAIL
    has(py("senior_review.py", "perms", str(fx), ok=False), "READ_SMS")          # high-risk permission -> FAIL
    has(py("senior_review.py", "storage", str(fx), ok=False), "plain storage")   # plaintext secret -> FAIL
    has(py("senior_review.py", "deps", str(fx), ok=False), "charts_flutter")     # abandoned package -> FAIL
    py("senior_review.py", "arch", str(fx))                                      # clean, exits 0


@step("secret scan reads the built app")
def _():
    py("secret_scan.py", "apk", next((APP / "build/app/outputs/flutter-apk").glob("app-profile.apk")))


@step("no password in any evidence")
def _():
    for f in RUN.rglob("*"):
        if f.is_file():
            assert ENV["TEST_A_PASSWORD"].encode() not in f.read_bytes(), f


@step("a report from real evidence")
def _():
    L = json.loads((RUN / "ledger.json").read_text())
    shots, dev = "evidence/screens/", "Android emulator"
    find = lambda d, pat: next(p.relative_to(RUN).as_posix() for p in sorted((RUN / "evidence" / d).glob(pat)))
    info = json.loads(re.search(r"\{.*\}", py("device.py", "info"), re.S)[0])
    ev = lambda **k: dict(op="result", device=dev, **k)
    ops = [dict(op="env", app_version="1.0.0", build="1", device=info["model"], os=f"Android {info['android']} (API {info['api']})", framework="Flutter", tools="Playwright, adb, Dart VM service",
                auditor_note="This report comes from the automated end-to-end test of the skill: a small demo app with planted bugs on a real Android emulator."),
           dict(op="access", api=True, devices=1, backend_source=True), dict(op="inventory", module="AUTH", feature="Login", screens="LoginScreen", endpoints="POST /auth/login2", source="lib/main.dart"),
           dict(op="metric", **{"from": "evidence/perf/PERF-11.frames.json"}), dict(op="metric", **{"from": find("perf", "PERF-01*.json")}),
           ev(case="AUTH-10", status="PASS", steps=["Type the test account", "Tap Continue"], expected="Items opens, login returns 200", actual="Items opened, POST /auth/login2 returned 200", layers=["ui", "api"], evidence=[find("screens", "AUTH-10-items*.png"), find("api", "AUTH-10*.json")]),
           ev(case="PERF-11", status="PARTIAL", reason="Measured on an emulator only.", steps=["8 flings, 3 runs, profile build"], expected="1 percent janky frames or fewer", actual="See the performance table", layers=["ui", "perf"], evidence=["evidence/perf/PERF-11.frames.json", find("screens", "PERF-10-overlay*.png")]),
           dict(op="bug", title="Detail screen is never released", severity="medium", module="UI", screen="DetailScreen", device=dev, steps=["Open and close an item five times"], expected="The screen is freed", actual="One more _DetailScreenState stays in memory each time", root_cause="The periodic timer is never cancelled",
                layer="frontend", fix="Keep the timer in a field and cancel it in dispose", files=["lib/main.dart"], evidence=[find("perf", "UI-17.leak.json")]),
           ev(case="UI-17", status="FAIL", bug="@last", steps=["Open and close five times"], expected="No growth", actual="Grows by one screen each time", layers=["log"], evidence=[find("perf", "UI-17.leak.json")])]
    done = {o.get("case") for o in ops}
    ops += [dict(op="result", case=c["id"], status="NOT_TESTED", reason="Outside this end-to-end test.", scope="user") for c in L["cases"] if c["id"] not in done]
    ops += [dict(op="security", id=s["id"], status="NOT_VERIFIED", reason="Outside this end-to-end test.") for s in L["security"]]
    (APP / "batch.json").write_text(json.dumps(ops))
    py("audit.py", "apply", "batch.json")
    has(py("build_report.py"), "no credential pattern")


stop(app["p"])
backend.kill()
lab.kill()
print("\n\nRESULT")
for t, good, why in results:
    print(f"{'ok  ' if good else 'FAIL'} {t}" + (f"   {why}" if why else ""))
sys.exit(0 if all(r[1] for r in results) else 1)
