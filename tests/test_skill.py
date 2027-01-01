"""Tests of the audit tools. Run: python -m unittest discover -s tests -v   (needs reportlab, pillow, pypdf, Node 22+)"""
import copy, csv, json, os, shutil, socket, subprocess, sys, tempfile, time, unittest, urllib.error, urllib.request, zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
S = ROOT / "skills" / "mobile-app-audit" / "scripts"
sys.path.insert(0, str(S))
import audit, common  # noqa: E402

ENV = dict(os.environ, NO_PROXY="127.0.0.1", no_proxy="127.0.0.1", TEST_A_EMAIL="anna@example.com", TEST_A_PASSWORD="pw-not-real-77",
           TEST_B_TOKEN="tok-bbbb-1111-2222", PYTHONDONTWRITEBYTECODE="1")
ENV.pop("TEST_A_TOKEN", None)
DEV = "Pixel 8 emulator, Android 16"


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def fake_key():  # assembled here so that this repository never holds anything a secret scanner reports
    return "sk_" + "live_" + "9aZ8bY7cX6dW5eV4fU3g"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="audit test "))  # the space is deliberate
        self.port = port()
        self.api = subprocess.Popen([sys.executable, str(ROOT / "tests" / "demo_backend.py"), str(self.port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(50):
            try:
                op.open(f"http://127.0.0.1:{self.port}/api/health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        self.cfg = {"app_name": "Demo", "app_id": "com.example.demo_pair", "environment": "staging", "api_base": f"http://127.0.0.1:{self.port}/api", "test_hosts": ["127.0.0.1"],
                    "production_hosts": ["api.demo.example"], "health_path": "/health", "login": {"path": "/auth/login2", "body": {"email": "{email}", "password": "{password}"}, "token_field": "data.accessToken"},
                    "accounts": {"A": {"email_env": "TEST_A_EMAIL", "password_env": "TEST_A_PASSWORD"}, "B": {"token_env": "TEST_B_TOKEN"}}, "allow_fixes": True}
        (self.dir / "audit.config.json").write_text(json.dumps(self.cfg), encoding="utf-8")
        self.ok("audit.py", "init", "--config", "audit.config.json")
        self.run_dir = self.dir / "audit_output" / (self.dir / "audit_output" / "LATEST").read_text()

        self.accept(dict(op="access", api=True, devices=1))

    def tearDown(self):
        self.api.kill()
        self.api.wait()
        shutil.rmtree(self.dir, ignore_errors=True)

    def tool(self, name, *a, stdin=None, env=None):
        cmd = ["node" if name.endswith(".mjs") else sys.executable, str(S / name), *map(str, a)]
        return subprocess.run(cmd, cwd=self.dir, env={**ENV, **(env or {})}, input=stdin, capture_output=True, text=True, encoding="utf-8")

    def ok(self, *a, **k):
        r = self.tool(*a, **k)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def apply(self, *ops):
        return self.tool("audit.py", "apply", "-", stdin=json.dumps(list(ops)))

    def accept(self, *ops):
        r = self.apply(*ops)
        self.assertEqual(r.returncode, 0, r.stderr)

    def refuse(self, text, *ops):
        r = self.apply(*ops)
        self.assertNotEqual(r.returncode, 0, "should have been refused")
        self.assertIn(text, r.stderr)

    def ledger(self):
        return json.loads((self.run_dir / "ledger.json").read_text(encoding="utf-8"))

    def picture(self, name="shot"):
        from PIL import Image
        Image.new("RGB", (270, 570), "#0f4c5c").save(self.run_dir / f"evidence/screens/{name}.png")
        return f"evidence/screens/{name}.png"

    def text(self, name="log", content="50 lines, no crash"):
        (self.run_dir / f"evidence/logs/{name}.log").write_text(content, encoding="utf-8")
        return f"evidence/logs/{name}.log"

    def result(self, case, status, evidence, layers, **k):
        return dict(op="result", case=case, status=status, steps=["do it"], expected="works", actual="worked", device=DEV, layers=layers, evidence=evidence, **k)

    def bug(self, **k):
        return {**dict(op="bug", title="A bug", severity="high", module="BOOK", device=DEV, steps=["one", "two"], expected="x", actual="y", root_cause="z", layer="backend", fix="fix it"), **k}

    def complete(self):
        """Gives every open case a reason, so that a final report may be built."""
        L = self.ledger()
        ops = [dict(op="env", app_version="1.0", build="1", device=DEV, os="Android 16"), dict(op="inventory", module="AUTH", feature="Login", source="lib/")]
        ops += [dict(op="result", case=c["id"], status="NOT_TESTED", reason="outside this test", scope="user") for c in L["cases"] if not c["history"]]
        ops += [dict(op="security", id=s["id"], status="NOT_VERIFIED", reason="outside this test") for s in L["security"] if not s["history"]]
        self.accept(*ops)


class Honesty(Base):
    """A result that is not proven must be refused."""

    def test_unproven_results_are_refused(self):
        s, base = self.picture(), ["ui", "api"]
        self.accept(dict(op="access", devices=0))
        self.refuse("needs 1 devices", self.result("AUTH-10", "PASS", [s], base))
        self.accept(self.result("AUTO-01", "PASS", [self.text()], ["log"]), dict(op="access", devices=1))
        self.refuse("does not exist", self.result("AUTH-10", "PASS", ["evidence/screens/none.png"], base))
        self.refuse("needs api", self.result("AUTH-10", "PASS", [s], ["ui"]))
        self.refuse("needs 2 devices", self.result("CHAT-03", "PASS", [s], base))
        self.refuse("missing bug", self.result("AUTH-10", "FAIL", [s], base))
        self.refuse("inside the run folder", self.result("AUTH-10", "PASS", [str(S / "audit.py")], base))
        self.refuse("missing unblock", dict(op="result", case="AUTH-03", status="BLOCKED", reason="no inbox"))
        self.refuse("needs evidence", self.bug())
        self.refuse("can only PASS through", dict(op="security", id="SEC-007", status="PASS", method="code_review", test="t", expected="e", actual="a", evidence=[s], regression="r"))
        self.refuse("give the reason", dict(op="module_na", module="CALL", reason="none"))
        self.accept(self.result("AUTH-10", "PASS", [s], base))

    def test_old_and_broken_evidence_is_refused(self):
        s = self.picture()
        os.utime(self.run_dir / s, (1, 1))
        self.refuse("older than this run", self.result("AUTH-10", "PASS", [s], ["ui", "api"]))
        (self.run_dir / "evidence/screens/bad.png").write_text("error: device offline")
        self.refuse("not a valid image", self.result("AUTH-10", "PASS", ["evidence/screens/bad.png"], ["ui", "api"]))

    def test_batch_is_all_or_nothing(self):
        self.refuse("unknown op", self.bug(evidence=[self.text()]), dict(op="nope"))
        self.assertEqual(self.ledger()["bugs"], [])

    def test_bug_closes_only_after_a_retest(self):
        s = self.picture()
        self.accept(self.bug(evidence=[s]), self.result("BOOK-05", "FAIL", [s], ["ui", "api"], bug="@last"))
        self.refuse("Re-run it first", dict(op="bug_update", id="BUG-001", state="VERIFIED_FIXED", retest_case="BOOK-05"))
        time.sleep(1.1)
        self.accept(dict(op="access", devices=2))
        self.accept(self.result("BOOK-05", "PASS", [s], ["ui", "api"]), dict(op="bug_update", id="BUG-001", state="VERIFIED_FIXED", retest_case="BOOK-05"))

    def test_changed_evidence_blocks_the_report(self):
        s = self.text()
        self.accept(self.result("PERF-14", "PASS", [s], ["log"]))
        self.complete()
        (self.run_dir / s).write_text("edited later")
        r = self.tool("build_report.py")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("evidence changed", r.stderr)

    def test_parallel_writers_lose_nothing(self):
        s = self.text()
        with ThreadPoolExecutor(6) as ex:
            codes = list(ex.map(lambda i: self.apply(dict(op="metric", name=f"m{i}", value=i, unit="ms", condition="c", build="release", evidence=[s])).returncode, range(12)))
        self.assertEqual((set(codes), len(self.ledger()["metrics"])), ({0}, 12))

    def test_config_with_a_password_is_refused(self):
        bad = copy.deepcopy(self.cfg)
        bad["accounts"]["A"]["password_env"] = "hunter2-real"
        (self.dir / "bad.json").write_text(json.dumps(bad))
        self.assertIn("NAME of an environment variable", self.tool("audit.py", "init", "--config", "bad.json").stderr)


    def test_not_tried_is_no_reason(self):
        no = dict(op="result", case="UI-20", status="NOT_TESTED", reason="Not tried.")
        self.refuse("net_lab.py rule", no)
        self.refuse("can be tested with a local", dict(op="result", case="UI-20", status="BLOCKED", reason="r", unblock="u"))
        self.accept(dict(no, tried="Ran the lab with hang; the app pins its own server address"), dict(op="result", case="PAY-03", status="BLOCKED", reason="no store account", unblock="a licence tester"))
        out = self.ok("audit.py", "gaps")
        self.assertLess(out.index("You can close these now"), out.index("PAY-03"))

    def test_absent_and_excluded_features(self):
        from pypdf import PdfReader
        why = "Searched routes, packages and screens: the app has no such feature."
        self.accept(dict(op="module_na", module="CALL", reason=why), dict(op="module_na", module="CHAT", reason=why), dict(op="module_na", module="NOTIF", reason=why),
                    dict(op="result", case="PERF-09", status="NA", reason=why), dict(op="result", case="API-10", status="NA", reason=why),
                    dict(op="exclude", module="PAY", reason="tested by the store team", decided_by="owner, in chat"))
        self.complete()
        self.ok("build_report.py")
        text = " ".join("\n".join(p.extract_text() for p in PdfReader(str(self.run_dir / "Mobile_App_Production_Readiness_Audit_Report.pdf")).pages).split())
        for gone in ("Chat", "CHAT-", "CALL-", "calling", "Audio/video", "real-time", "Not applicable", "PERF-09", "PAY-0"):
            self.assertNotIn(gone, text)
        self.assertIn("by the owner's choice: subscription and payments", text)

    def test_howto_matches_the_catalogue(self):
        ids = {c["id"] for c in audit.load_catalog(S.parent / "assets" / "catalog.psv")[1]}
        self.assertEqual(set(audit.howto()) - ids, set())
        self.assertLessEqual({t["needs"] for t in audit.howto().values()}, {"local", "phone", "service"})


class Decision(Base):
    def code(self, change):
        x = self.ledger()
        for c in x["cases"]:
            c["status"] = "PASS"
        for s in x["security"]:
            s.update(status="PASS", severity="none", bug="")
        change(x)
        return audit.decision(x)["code"]

    def test_release_decision(self):
        b = lambda sev, conf="CONFIRMED", st="OPEN": lambda x: x["bugs"].append(dict(id="BUG-001", severity=sev, module="BOOK", confidence=conf, state=st, cases=[]))
        case = lambda i, st: lambda x: next(c for c in x["cases"] if c["id"] == i).update(status=st)
        sec = lambda i, st: lambda x: next(c for c in x["security"] if c["id"] == i).update(status=st)
        for want, name, change in [(1, "all pass", lambda x: None), (2, "low bug", b("low")), (2, "medium bug", b("medium")), (3, "high bug", b("high")), (4, "critical bug", b("critical")),
                                   (1, "critical, retested", b("critical", st="VERIFIED_FIXED")), (4, "critical, fix not retested", b("critical", st="FIXED_UNVERIFIED")),
                                   (4, "critical, accepted", b("critical", st="ACCEPTED_RISK")), (3, "critical suspicion", b("critical", "SUSPECTED")),
                                   (3, "critical case blocked", case("CALL-09", "BLOCKED")), (2, "medium case untested", case("UI-13", "NOT_TESTED")), (3, "RLS unverified", sec("SEC-004", "NOT_VERIFIED")), (2, "critical case excluded", case("PAY-03", "EXCLUDED"))]:
            with self.subTest(name):
                self.assertEqual(self.code(change), want)

    def test_an_empty_audit_is_not_ready(self):
        self.assertGreaterEqual(audit.decision(self.ledger())["code"], 3)


class ApiAndSecrets(Base):
    def probe(self, *a):
        return self.tool("api_probe.py", *a)

    def test_planted_bugs_are_found_and_secrets_stay_out(self):
        (self.dir / "tamper.json").write_text('{"premium": true, "role": "admin"}')
        (self.dir / "book.json").write_text('{"slot": "2027-01-05T10:00Z"}')
        (self.dir / "login.json").write_text('{"email": "$env:TEST_A_EMAIL", "password": "wrong-pass-1"}')
        self.ok("api_probe.py", "login", "A", "--name", "login-A")
        self.ok("api_probe.py", "GET", "/me", "--name", "no-token", "--expect", "401")
        for a in (("GET", "/users/b", "--as", "A", "--name", "idor", "--expect", "403,404"), ("PATCH", "/me", "--as", "A", "--json-file", "tamper.json", "--name", "tamper", "--expect", "400,403"),
                  ("POST", "/auth/login", "--json-file", "login.json", "--repeat", "12", "--until", "429", "--name", "rate"),
                  ("POST", "/bookings", "--as", "A", "--json-file", "book.json", "--parallel", "5", "--only-one", "201", "--name", "race")):
            r = self.probe(*a)
            self.assertEqual(r.returncode, 1, a)
            self.assertIn("UNEXPECTED", r.stdout)
        everything = "".join(f.read_text(encoding="utf-8") for f in (self.run_dir / "evidence").rglob("*.json"))
        for secret in ("tok-aaaa", "wrong-pass-1", "pw-not-real", "verysecret", "should-hide", "anna@", "$2b$12"):
            self.assertNotIn(secret, everything)

    def test_other_hosts_are_never_contacted(self):
        for url in ("https://api.demo.example/me", "http://127.0.0.1.evil.example/me", "http://127.0.0.1@evil.example/", "file:///etc/passwd"):
            r = self.probe("GET", url, "--name", "x")
            self.assertEqual(r.returncode, 2, url)

    def test_secret_scan(self):
        (self.dir / "lib").mkdir()
        (self.dir / "lib/a.dart").write_text(f"const k = '{fake_key()}';\nconst apiKey = 'YOUR_API_KEY';\nconst otpLength = 6;\n")
        out = self.ok("secret_scan.py", "code", ".")
        self.assertIn("1 distinct finding", out)
        self.assertNotIn(fake_key(), out)
        with zipfile.ZipFile(self.dir / "app.apk", "w") as z:
            z.writestr("lib/arm64-v8a/libapp.so", b"\x7fELF\0" + fake_key().encode() + b"\0")
            z.writestr("assets/flutter_assets/.env", "A=1\n")
        self.assertIn("2 distinct finding", self.ok("secret_scan.py", "apk", "app.apk"))

    def test_redaction(self):
        for t in (f"key {fake_key()}", "Authorization: Bearer abcdef1234567890", '"password": "hunter22222"', "cookie=abc123abc123", "otp: 481920"):
            self.assertIn("REDACTED", common.redact(t), t)
        for t in ("token_count: 512", "otp_length = 6", "GET /api/tokens 200", "Password field is empty"):
            self.assertEqual(common.redact(t), t)



class NetLab(Base):
    """The proxy that lets a server hang, answer slowly or leave fields out."""

    def setUp(self):
        super().setUp()
        self.lab = port()
        p = subprocess.Popen([sys.executable, str(S / "net_lab.py"), "serve", "--to", f"http://127.0.0.1:{self.port}", "--listen", str(self.lab), "--run", str(self.run_dir)], env=ENV, stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        self.assertIn("listening", p.stdout.readline())

    def get(self, path="/api/me", timeout=8, method="GET", data=None):
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        t = time.time()
        try:
            r = op.open(urllib.request.Request(f"http://127.0.0.1:{self.lab}{path}", data=data, method=method, headers={"Authorization": "Bearer tok-bbbb-1111-2222"}), timeout=timeout)
            return r.status, r.read(), time.time() - t
        except urllib.error.HTTPError as e:
            return e.code, e.read(), time.time() - t
        except Exception as e:
            return type(e).__name__, b"", time.time() - t

    def rule(self, *a):
        self.ok("net_lab.py", "rule", *a, "--listen", self.lab)

    def test_all_faults(self):
        self.assertEqual(json.loads(self.get()[1])["id"], "b")
        self.rule("GET /api/me", "status=401", "times=1")
        self.assertEqual([self.get()[0], self.get()[0]], [401, 200])
        self.rule("/api/me", "drop=email")
        self.assertNotIn("email", json.loads(self.get()[1]))
        self.ok("net_lab.py", "clear", "--listen", self.lab)
        self.rule("GET /api/me", "null=email")
        self.assertIsNone(json.loads(self.get()[1])["email"])
        self.ok("net_lab.py", "clear", "--listen", self.lab)
        self.rule("*", "delay=1200")
        self.assertGreater(self.get()[2], 1.1)
        self.ok("net_lab.py", "clear", "--listen", self.lab)
        self.rule("GET /api/items", "kbps=80")
        self.assertGreater(self.get("/api/items", 30)[2], 1.0)
        self.rule("GET /api/me", "hang")
        self.assertNotIn(self.get(timeout=1.5)[0], (200, 502))
        self.ok("net_lab.py", "clear", "--listen", self.lab)
        self.rule("GET /api/me", "cut")
        self.assertNotEqual(self.get()[0], 200)
        self.ok("net_lab.py", "clear", "--listen", self.lab)
        self.assertEqual(self.get("/api/bookings", method="POST", data=b'{"slot": "x"}')[0], 201)
        out = self.ok("net_lab.py", "log", "UI-20", "--bodies", "--listen", self.lab)
        self.assertIn("no answer", out)
        saved = (self.run_dir / "evidence/api/UI-20.net.json").read_text()
        self.assertNotIn("tok-bbbb", saved)
        self.assertNotIn("ben@", saved)

    def test_wrong_use(self):
        self.assertIn("unknown action", self.tool("net_lab.py", "rule", "/x", "explode").stderr)
        self.assertIn("not listed under test_hosts", self.tool("net_lab.py", "serve", "--to", "https://api.other.example").stderr)


class Load(Base):
    """Load and resilience: a crowd, a flood, a bot and a double tap — all bounded, staging only."""

    def body(self, name, obj):
        (self.dir / name).write_text(json.dumps(obj))
        return name

    def load(self, *a):
        return self.tool("load_test.py", *a)

    def test_production_is_refused(self):
        b = self.body("r.json", {"email": "u@example.com", "password": "x"})
        r = self.load("burst", "POST", "https://api.demo.example/register", "--name", "X", "--n", "3", "--json-file", b)
        self.assertEqual(r.returncode, 2)
        self.assertIn("production", r.stderr.lower())

    def test_crowd_stays_up(self):
        b = self.body("r.json", {"email": "u@example.com", "password": "x"})
        out = self.ok("load_test.py", "burst", "POST", "/register", "--name", "LOAD-01", "--n", "40", "--concurrency", "40", "--json-file", b, "--unique", "email")
        self.assertIn("201=40", out)  # 40 distinct sign-ups, no duplicate collision
        d = json.loads((self.run_dir / "evidence/load/LOAD-01.json").read_text())
        self.assertEqual((d["ok"], d["health_after"]), (40, True))

    def test_capacity_limit(self):
        out = self.ok("load_test.py", "ramp", "GET", "/feed_cap", "--name", "LOAD-02", "--steps", "10,40,130")
        d = json.loads((self.run_dir / "evidence/load/LOAD-02.json").read_text())
        self.assertTrue(d["capacity_limit"], out)

    def test_rate_limit_verdicts(self):
        b = self.body("w.json", {"email": "a@example.com", "password": "wrong"})
        bad = self.load("rate", "POST", "/auth/login", "--name", "LOAD-03-bad", "--rps", "40", "--seconds", "2", "--json-file", b)
        self.assertEqual((bad.returncode, "FAIL" in bad.stdout), (1, True))
        good = self.load("rate", "POST", "/login_rate", "--name", "LOAD-03-good", "--rps", "40", "--seconds", "2", "--json-file", b)
        self.assertEqual(good.returncode, 0)
        self.assertIn("429", good.stdout)

    def test_lockout_verdicts(self):
        b = self.body("w.json", {"username": "admin", "password": "wrong"})
        bad = self.load("lockout", "POST", "/auth/login", "--name", "L-bad", "--json-file", b, "--max", "15")
        self.assertEqual((bad.returncode, "FAIL" in bad.stdout), (1, True))
        good = self.load("lockout", "POST", "/login_rate", "--name", "L-good", "--json-file", b, "--max", "15")
        self.assertEqual(good.returncode, 0)
        saved = (self.run_dir / "evidence/load/L-bad.json").read_text()
        self.assertNotIn("wrong", json.loads(saved)["request"]["body"]["password"])  # password redacted

    def test_double_payment(self):
        b = self.body("pay.json", {"key": "order-1", "amount": 100})
        bad = self.load("double", "POST", "/pay_double", "--name", "LOAD-04-bad", "--n", "6", "--json-file", b)
        self.assertEqual((bad.returncode, "FAIL" in bad.stdout), (1, True))
        good = self.load("double", "POST", "/pay_idem", "--name", "LOAD-04-good", "--n", "6", "--json-file", b)
        self.assertIn("Exactly one", good.stdout)
        self.assertEqual(good.returncode, 0)

    def test_ledger_ingest_and_report(self):
        from pypdf import PdfReader
        b = self.body("w.json", {"email": "a@example.com", "password": "wrong"})
        self.ok("load_test.py", "rate", "POST", "/login_rate", "--name", "LOAD-03", "--rps", "40", "--seconds", "2", "--json-file", b)
        self.accept(dict(op="load", case="LOAD-03", **{"from": "evidence/load/LOAD-03.json"}))
        self.assertEqual(next(c["status"] for c in self.ledger()["cases"] if c["id"] == "LOAD-03"), "PASS")
        # a FAIL needs a bug first
        self.load("double", "POST", "/pay_double", "--name", "LOAD-04", "--n", "5", "--json-file", self.body("p.json", {"key": "k", "amount": 1}))
        self.refuse("File the bug first", dict(op="load", case="LOAD-04", **{"from": "evidence/load/LOAD-04.json"}))
        self.accept(self.bug(title="Double charge", module="BOOK", evidence=["evidence/load/LOAD-04.json"]),
                    dict(op="load", case="LOAD-04", bug="BUG-001", **{"from": "evidence/load/LOAD-04.json"}))
        self.assertEqual(next(c["status"] for c in self.ledger()["cases"] if c["id"] == "LOAD-04"), "FAIL")
        self.complete()
        self.ok("build_report.py")
        text = "\n".join(p.extract_text() for p in PdfReader(str(self.run_dir / "Mobile_App_Production_Readiness_Audit_Report.pdf")).pages)
        self.assertIn("Load and resilience", text)


class Privacy(Base):
    def test_sweep_flags_sensitive_fields(self):
        self.tool("api_probe.py", "GET", "/users/a", "--as", "B", "--name", "PRIV-idor")  # IDOR: returns user A's record
        r = self.tool("privacy_sweep.py")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)  # a critical leak makes it exit non-zero
        self.assertIn("password_hash", r.stdout)
        self.assertIn("Sensitive field", r.stdout)
        d = json.loads((self.run_dir / "evidence/security/privacy-sweep.json").read_text())
        self.assertTrue(any(h["severity"] == "critical" for h in d["findings"]))

    def test_sweep_needs_captured_responses(self):
        self.assertIn("no captured responses", self.tool("privacy_sweep.py").stderr.lower())


class Review(Base):
    """The senior developer's static review: it reads the source and refuses a claim with no scan behind it."""

    def app(self, *, debuggable=True, minify=False, sms=False, plaintext_secret=False, abandoned=False):
        a = self.dir / "app"
        (a / "android/app/src/main").mkdir(parents=True, exist_ok=True)
        (a / "lib").mkdir(parents=True, exist_ok=True)
        dbg = ' android:debuggable="true"' if debuggable else ""
        perm = '<uses-permission android:name="android.permission.READ_SMS"/>' if sms else ""
        (a / "android/app/src/main/AndroidManifest.xml").write_text(
            f'<manifest>{perm}<application{dbg} android:allowBackup="false"></application></manifest>')
        (a / "android/app/build.gradle").write_text(
            "android { defaultConfig { targetSdkVersion 34 } buildTypes { release { "
            + ("minifyEnabled true " if minify else "minifyEnabled false ")
            + "signingConfig signingConfigs.release } } }")
        deps = "  dio: ^5.0.0\n" + ("  charts_flutter: ^0.12.0\n" if abandoned else "")
        (a / "pubspec.yaml").write_text(f"name: fixture\ndependencies:\n  flutter:\n{deps}")
        secret = '    p.setString("auth_token", token);\n' if plaintext_secret else ""
        (a / "lib/main.dart").write_text(
            "import 'package:shared_preferences/shared_preferences.dart';\n"
            "class X {\n  void save(SharedPreferences p, String token) {\n" + secret + "  }\n}\n")
        return a

    def sr(self, area, app, *a):
        return self.tool("senior_review.py", area, str(app), *a)

    def test_build_flags_debuggable_release(self):
        r = self.sr("build", self.app(debuggable=True))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("debuggable", r.stdout.lower())
        d = json.loads((self.run_dir / "evidence/review/build.json").read_text())
        self.assertEqual(d["verdict"], "FAIL")
        self.assertTrue(any(f["severity"] == "critical" for f in d["findings"]))

    def test_hardened_build_passes(self):
        r = self.sr("build", self.app(debuggable=False, minify=True))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(json.loads((self.run_dir / "evidence/review/build.json").read_text())["verdict"], "PASS")

    def test_deps_flag_abandoned_and_unpinned(self):
        r = self.sr("deps", self.app(abandoned=True))
        self.assertEqual(r.returncode, 1)  # abandoned package is high -> FAIL
        self.assertIn("charts_flutter", r.stdout)

    def test_storage_flags_plaintext_secret(self):
        r = self.sr("storage", self.app(plaintext_secret=True))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("lib/main.dart", r.stdout)
        self.assertIn("plain storage", r.stdout)

    def test_perms_flag_high_risk(self):
        r = self.sr("perms", self.app(sms=True))
        self.assertEqual(r.returncode, 1)
        self.assertIn("READ_SMS", r.stdout)

    def test_analyze_is_info_without_sdk(self):
        r = self.sr("analyze", self.app())  # no flutter/dart on the test box
        self.assertEqual(r.returncode, 0)
        d = json.loads((self.run_dir / "evidence/review/analyze.json").read_text())
        self.assertEqual(d["verdict"], "INFO")
        self.assertFalse(d["reviewed"])

    def test_review_claim_needs_a_scan(self):
        # evidence that is NOT a senior_review.py file does not count for a REVIEW case
        (self.run_dir / "evidence/screens").mkdir(parents=True, exist_ok=True)
        (self.run_dir / "evidence/screens/x.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 40)
        self.refuse("senior_review.py", dict(op="result", case="REVIEW-09", status="PASS",
                    steps=["looked at it"], expected="clean", actual="clean", layers=["review"],
                    device="code", evidence=["evidence/screens/x.png"]))

    def test_ledger_ingest_and_report(self):
        from pypdf import PdfReader
        app = self.app(debuggable=True, sms=True)
        self.ok("senior_review.py", "arch", str(app), "--name", "arch")  # arch is clean -> exit 0
        self.sr("build", app)  # build FAILs (exits 1); we ingest the evidence file below
        self.accept(dict(op="review", case="REVIEW-09", **{"from": "evidence/review/arch.json"}))
        self.assertEqual(next(c["status"] for c in self.ledger()["cases"] if c["id"] == "REVIEW-09"), "PASS")
        # a FAIL area needs a bug first
        self.refuse("File the bug first", dict(op="review", case="REVIEW-01", **{"from": "evidence/review/build.json"}))
        self.accept(self.bug(title="Debuggable release", module="REVIEW", layer="frontend", evidence=["evidence/review/build.json"]),
                    dict(op="review", case="REVIEW-01", bug="BUG-001", **{"from": "evidence/review/build.json"}))
        self.assertEqual(next(c["status"] for c in self.ledger()["cases"] if c["id"] == "REVIEW-01"), "FAIL")
        self.complete()
        self.ok("build_report.py")
        text = "\n".join(p.extract_text() for p in PdfReader(str(self.run_dir / "Mobile_App_Production_Readiness_Audit_Report.pdf")).pages)
        self.assertIn("Senior developer review", text)


@unittest.skipIf(os.name == "nt", "the stand-in adb is a script")
class Device(Base):
    def setUp(self):
        super().setUp()
        b = self.dir / "sdk" / "platform-tools"
        b.mkdir(parents=True)
        shutil.copy(ROOT / "tests" / "fake_adb.py", b / "adb")
        (b / "adb").chmod(0o755)
        self.env = dict(ANDROID_HOME=str(self.dir / "sdk"), FAKE_ADB_DIR=str(self.dir), AUDIT_SERIAL="emulator-5554", MY_PASS="p w'd%s1")

    def d(self, *a, **e):
        return self.tool("device.py", *a, env={**self.env, **e})

    def test_commands(self):
        self.assertIn("choose one with --serial", self.d("shot", "x", AUDIT_SERIAL="").stderr)
        self.assertIn("physical phone", self.d("shot", "x", AUDIT_SERIAL="R58N123").stderr)
        a, b = self.d("shot", "home").stdout.strip(), self.d("shot", "home").stdout.strip()
        self.assertNotEqual(a, b, "earlier evidence must not be overwritten")
        self.assertIn("login_button", self.d("dump", "home").stdout)
        self.d("logs-start", "run")
        time.sleep(1.5)
        out = self.d("logs-stop", "run").stdout
        self.assertIn("DART EXCEPTION", out)
        log = next((self.run_dir / "evidence/logs").glob("run*.log")).read_text()
        self.assertNotIn("abcdef1234567890TOKEN", log)
        import device
        f = self.dir / "x.log"
        f.write_text("I AndroidRuntime: >>>>>> START com.android.internal.os.RuntimeInit uid 2000 <<<<<<\nE AndroidRuntime: FATAL EXCEPTION: main\nE AndroidRuntime: Process: com.other.app, PID: 9\n")
        self.assertEqual(list(device.scan_log(f, "com.mine")[1]), ["CRASH of another app or the system, not a finding"])
        self.assertEqual(list(device.scan_log(f, "com.other.app")[1]), ["CRASH"])
        self.assertIn("process is gone", self.d("kill").stdout)
        self.assertNotIn("p w", self.d("text", "$env:MY_PASS").stdout)


class Performance(Base):
    def app(self, **e):
        p = port()
        m = subprocess.Popen(["node", str(ROOT / "tests" / "fake_flutter_app.mjs")], env={**ENV, "PORT": str(p), **e})
        self.addCleanup(lambda: (m.kill(), m.wait()))
        time.sleep(1.2)
        hit = [sys.executable, "-c", f"import urllib.request as u; u.build_opener(u.ProxyHandler({{}})).open('http://127.0.0.1:{p}/act').read()"]
        return lambda *a: self.tool("flutter_perf.mjs", *a, "--vm", f"http://127.0.0.1:{p}/T=/", "--run", self.run_dir, "--serial", "emulator-5554", "--", *hit)

    def test_measure_fix_compare_record(self):
        slow, fast = self.app(JANK="0.2"), self.app(JANK="0.02")
        self.assertIn("janky 100 (20%)", slow("record", "--name", "before", "--cpu").stdout)
        self.assertEqual(fast("record", "--name", "after").returncode, 0)
        p = self.run_dir / "evidence/perf"
        self.assertIn("better", self.ok("flutter_perf.mjs", "compare", p / "before.frames.json", p / "after.frames.json", "--run", self.run_dir, "--name", "fix"))
        s = self.picture()
        frames = "evidence/perf/after.frames.json"
        self.refuse("cannot prove speed", self.result("PERF-11", "PASS", [frames, s], ["ui", "perf"]))
        self.refuse("needs a file from", self.result("PERF-11", "PASS", [s], ["ui", "perf"]))
        self.accept(dict(op="metric", **{"from": frames}), dict(op="optimization", title="List", change="builder", **{"from": "evidence/perf/fix.compare.json"}),
                    self.result("PERF-11", "PARTIAL", [frames, s], ["ui", "perf"], reason="emulator only"))
        self.complete()
        self.ok("build_report.py")

    def test_a_healthy_screen_is_not_called_a_leak(self):
        self.assertIn("no steady growth", self.app(MODE="debug")("leak", "--name", "ok", "--times", "5").stdout)

    def test_debug_build(self):
        dbg = self.app(MODE="debug", LEAK="1")
        self.assertIn("debug build", dbg("record", "--name", "x").stderr)
        self.assertIn("MessageTile", dbg("rebuilds", "--name", "x").stdout)
        self.assertIn("looks like a leak", dbg("leak", "--name", "x", "--times", "5").stdout)


class Report(Base):
    def test_report_and_developer_files(self):
        from pypdf import PdfReader
        s = self.picture()
        self.accept(self.bug(title="Very <b>odd</b> & long", severity="critical", steps=["word " * 2500], actual=f"leaked {fake_key()}", fix="=cmd()", files=["lib/a.dart:10"], code="if (a < b) {\n  // `x`\n}", evidence=[dict(path=s, caption="c", excerpt="line")]),
                    self.result("BOOK-05", "FAIL", [s], ["ui", "api"], bug="@last"))
        r = self.tool("build_report.py")
        self.assertIn("no result and no reason", r.stderr)
        self.assertEqual(self.tool("build_report.py", "--draft").returncode, 0)
        self.complete()
        self.ok("build_report.py")
        text = "\n".join(p.extract_text() for p in PdfReader(str(self.run_dir / "Mobile_App_Production_Readiness_Audit_Report.pdf")).pages)
        for want in ("NOT READY - CRITICAL ISSUES FOUND", "Fix these first", "Done when", "lib/a.dart:10", "APPLICATION SECURITY & PRODUCTION HARDENING AUDIT", "SEC-020"):
            self.assertIn(want, text)
        md = (self.run_dir / "DEVELOPER_FIX_LIST.md").read_text(encoding="utf-8")
        for want in ("## [ ] BUG-001", "`lib/a.dart:10`", "BOOK-05 passes", "**Reproduce**"):
            self.assertIn(want, md)
        with open(self.run_dir / "bugs.csv", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual((len(rows), rows[0]["fix"]), (1, "'=cmd()"))
        self.assertFalse(json.loads((self.run_dir / "audit_summary.json").read_text())["ready"])
        for f in (x for x in self.run_dir.iterdir() if x.is_file()):
            self.assertNotIn(fake_key().encode(), f.read_bytes(), f.name)

    def test_diff_between_runs(self):
        s, first = self.picture(), self.run_dir
        self.accept(self.result("AUTH-10", "PASS", [s], ["ui", "api"]), self.bug(evidence=[s]), self.result("AUTH-05", "FAIL", [s], ["ui", "api"], bug="@last"))
        time.sleep(1.1)
        self.ok("audit.py", "init", "--config", "audit.config.json")
        self.run_dir = self.dir / "audit_output" / (self.dir / "audit_output" / "LATEST").read_text()
        s = self.picture()
        self.accept(dict(op="access", devices=1), self.result("AUTH-05", "PASS", [s], ["ui", "api"]), self.bug(evidence=[s]), self.result("AUTH-10", "FAIL", [s], ["ui", "api"], bug="@last"))
        out = self.ok("audit.py", "diff", first)
        self.assertIn("fixed: 1\n  AUTH-05", out)
        self.assertIn("broken since: 1\n  AUTH-10", out)


class Node(unittest.TestCase):
    def test_node_parts(self):
        for f in ("playwright_runner.test.mjs", "flutter_http.test.mjs"):
            r = subprocess.run(["node", str(ROOT / "tests" / f)], capture_output=True, text=True, encoding="utf-8", env=ENV)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class Package(unittest.TestCase):
    def test_skill_file_and_links(self):
        text = (S.parent / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nname: mobile-app-audit\n"))
        import re
        for f in set(re.findall(r"`((?:references|assets)/[\w.\-/]+)`", text)):
            self.assertTrue((S.parent / f).is_file(), f)
        mods, cases = audit.load_catalog(S.parent / "assets" / "catalog.psv")
        self.assertEqual(len({c["id"] for c in cases}), len(cases), "case ids must be unique")
        self.assertEqual(len(audit.SEC), 20)


if __name__ == "__main__":
    unittest.main()
