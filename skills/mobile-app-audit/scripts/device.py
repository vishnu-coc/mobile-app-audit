#!/usr/bin/env python3
"""Android emulator control and evidence capture through adb.

  device.py devices | avds | boot AVD [--port 5554] [--wipe] | info
  device.py install APK [--upgrade] | uninstall | clear | launch | stop | kill | background | foreground
  device.py shot NAME | dump NAME | record NAME --seconds 20 | tap X Y | text VALUE | key BACK | link URI
  device.py logs-start NAME | logs-stop NAME          then a crash summary is printed
  device.py net offline|online|slow|normal|wifi-off|wifi-on
  device.py perm grant|revoke android.permission.CAMERA
  device.py set dark on|off | set font 2.0 | set rotate 0..3 | set size 720x1280|reset
  device.py perf NAME            start time, memory, frames, CPU
  device.py lowmem | ready                             "ready" closes a hung system dialog and waits until the emulator is calm
  device.py splash NAME                                pictures during a cold start: splash and loading screens
  device.py gallery FILE                               puts a picture or file into the device's gallery and Downloads
  device.py scroll [up|down] --times 10 --ms 250      flings the middle of the screen, there and back; needs no widget ids

--serial picks the device (or AUDIT_SERIAL). The app id comes from the audit config. Files go to the run folder.
"""
import argparse, contextlib, json, os, re, shutil, signal, subprocess, sys, time
import xml.etree.ElementTree as ET
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import die, expand_env, find_run, load_config, redact, write_json


def sdk_tool(name, *sub):
    exe = name + (".exe" if os.name == "nt" else "")
    for root in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
                 str(Path.home() / "Library/Android/sdk"), str(Path.home() / "Android/Sdk"),
                 str(Path(os.environ.get("LOCALAPPDATA", "/nonexistent")) / "Android/Sdk")):
        if root and (Path(root) / Path(*sub) / exe).is_file():
            return str(Path(root) / Path(*sub) / exe)
    return shutil.which(name)


ADB = sdk_tool("adb", "platform-tools")
SERIAL = None


def adb(*args, ok=False, binary=False, timeout=90):
    if not ADB:
        die("adb not found. Install Android platform-tools or set ANDROID_HOME")
    r = subprocess.run([ADB, *(["-s", SERIAL] if SERIAL else []), *args], capture_output=True, timeout=timeout)
    if r.returncode and not ok:
        die(f"adb {' '.join(args[:4])}: {(r.stderr or r.stdout).decode(errors='replace').strip()[:400]}")
    return r.stdout if binary else r.stdout.decode(errors="replace")


def sh(cmd, **k):
    return adb("shell", cmd, **k)


def online():
    if not ADB:
        die("adb not found. Install Android platform-tools or set ANDROID_HOME")
    out = subprocess.run([ADB, "devices", "-l"], capture_output=True, text=True, timeout=30).stdout
    return [(l.split()[0], l.split()[1], l) for l in out.splitlines()[1:] if len(l.split()) >= 2]


def pick(serial, allow_physical):
    global SERIAL
    ready = [d for d in online() if d[1] == "device"]
    if serial and serial not in [d[0] for d in ready]:
        die(f"{serial} is not online. Online: {', '.join(d[0] for d in ready) or 'none'}")
    if not serial:
        if len(ready) != 1:
            die(f"{len(ready)} devices online ({', '.join(d[0] for d in ready) or 'none'}): choose one with --serial")
        serial = ready[0][0]
    SERIAL = serial
    if not serial.startswith("emulator-") and sh("getprop ro.kernel.qemu", ok=True).strip() != "1" and not allow_physical:
        die(f"{serial} looks like a physical phone. Add --allow-physical only if the owner said this phone may be used")


def is_emulator():
    return SERIAL.startswith("emulator-")


def pid(pkg):
    return sh(f"pidof {pkg}", ok=True).strip().split(" ")[0]


def resolve(pkg):
    out = sh(f"cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {pkg}", ok=True).strip().splitlines()
    if not out or "/" not in out[-1]:
        die(f"{pkg} is not installed or has no launcher activity")
    return out[-1]


def start(pkg):
    out = sh(f"am start -W -n {resolve(pkg)}")
    g = lambda k: (re.search(rf"{k}: (\S+)", out) or [None, "?"])[1]
    return dict(state=g("LaunchState"), total_ms=g("TotalTime"), wait_ms=g("WaitTime"), raw=out.strip())


CRASH = [("CRASH", r"FATAL EXCEPTION|Fatal signal \d+|name: .*>>> \S+ <<<"), ("ANR", r"ANR in |Input dispatching timed out"),
         ("DART EXCEPTION", r"Unhandled Exception|EXCEPTION CAUGHT BY|\[ERROR:flutter"),
         ("RENDER OVERFLOW", r"A RenderFlex overflowed|overflowed by [\d.]+ pixels"),
         ("STRICT MODE / LEAK", r"was leaked|has leaked")]


def scan_log(path, pkg=""):
    hits, lines = {}, Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    for i, l in enumerate(lines):
        for name, rx in CRASH:
            if re.search(rx, l):
                if name in ("CRASH", "ANR") and pkg and pkg not in " ".join(lines[max(0, i - 3):i + 6]):
                    name = f"{name} of another app or the system, not a finding"
                hits.setdefault(name, []).append((i + 1, " / ".join(x.strip()[-160:] for x in lines[i:i + 3])))
                break
    return len(lines), hits


def front():
    """The window in front. A system "isn't responding" dialog there explains most puzzling failures."""
    # "dumpsys window" starts with the state at the last hang, so only the last entry is current
    m = re.findall(r"mCurrentFocus=Window\{\S+ \S+ (.+?)\}", sh("dumpsys window displays", ok=True))
    return m[-1] if m else "unknown"


def package_info(pkg):
    d = sh(f"dumpsys package {pkg}", ok=True)
    return " ".join(re.findall(r"versionName=\S+|versionCode=\d+", d)[:2])


def build_kind(pkg):
    """Flutter marks profile builds as debuggable too, so look at what is inside the app."""
    apk = next((l[8:].strip() for l in sh(f"pm path {pkg}", ok=True).splitlines() if l.startswith("package:")), "")
    names = sh(f"unzip -l '{apk}' 2>/dev/null | grep -E 'kernel_blob.bin|flutter_assets/AssetManifest'", ok=True) if apk else ""
    if "flutter_assets" in names:
        return "debug" if "kernel_blob.bin" in names else "profile or release"
    return "debug" if re.search(r"\bDEBUGGABLE\b", sh(f"dumpsys package {pkg}", ok=True)) else "profile or release"


def ready(pkg):
    """A slow emulator often shows "System UI isn't responding". That is the emulator's trouble, not the app's."""
    tree = ET.Element("none")
    for _ in range(20):
        w, load = front(), sh("cat /proc/loadavg", ok=True).split()
        if "Not Responding" in w and pkg not in w:
            with contextlib.suppress(SystemExit):
                tree = ui_tree()
            for n in tree.iter("node"):
                if n.get("resource-id") == "android:id/aerr_wait":
                    b = list(map(int, re.findall(r"-?\d+", n.get("bounds"))))
                    sh(f"input tap {(b[0] + b[2]) // 2} {(b[1] + b[3]) // 2}")
            time.sleep(6)
            continue
        if not load or float(load[0]) < 6:
            return w
        time.sleep(6)
    return front()


def ui_tree():
    """uiautomator needs a quiet screen, so an animation or a slow emulator can make it fail at first."""
    said = ""
    for _ in range(4):
        sh("rm -f /sdcard/audit_ui.xml", ok=True)
        said = sh("uiautomator dump /sdcard/audit_ui.xml 2>&1", ok=True).strip()
        xml = sh("cat /sdcard/audit_ui.xml", ok=True)
        if xml.lstrip().startswith("<?xml"):
            return ET.fromstring(xml)
        time.sleep(2)
    die(f"the screen could not be read: {said[:200] or 'no answer'}. In front: {front()}. An endless animation, or a connected Playwright or Maestro session, blocks this")


def png(path):
    data = adb("exec-out", "screencap", "-p", binary=True)
    if not data.startswith(b"\x89PNG"):
        die("screencap did not return an image (screen off, or the app blocks screenshots with FLAG_SECURE)")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def perf(pkg, out):
    debug = build_kind(pkg) == "debug"
    r = {"serial": SERIAL, "emulator": is_emulator() or sh("getprop ro.kernel.qemu", ok=True).strip() == "1",
         "build": "debug" if debug else "profile or release"}
    if debug:
        print("warning: this is a debug build, so these numbers say nothing about real speed. Install a profile or release build")
    cold = []
    for _ in range(5):
        sh(f"am force-stop {pkg}")
        time.sleep(1.5)
        cold.append(start(pkg)["total_ms"])
        time.sleep(3)
    vals = sorted(int(x) for x in cold if x.isdigit())
    r["cold_start_ms"] = dict(samples=cold, median=vals[len(vals) // 2] if vals else None)
    sh("input keyevent HOME")
    time.sleep(1)
    back = start(pkg)
    r["resume_ms"] = next((int(v) for v in (back["total_ms"], back["wait_ms"]) if v.isdigit()), None)
    time.sleep(2)
    mem = sh(f"dumpsys meminfo {pkg}", ok=True)
    m = re.search(r"TOTAL PSS:\s*(\d+)|^\s*TOTAL\s+(\d+)", mem, re.M)
    r["memory_pss_mb"] = round(int(m[1] or m[2]) / 1024, 1) if m else None
    gfx = sh(f"dumpsys gfxinfo {pkg}", ok=True)
    for k, rx in (("frames", r"Total frames rendered: (\d+)"), ("janky_percent", r"Janky frames: \d+ \(([\d.]+)%\)"),
                  ("p90_ms", r"90th percentile: (\d+)ms"), ("p99_ms", r"99th percentile: (\d+)ms")):
        g = re.search(rx, gfx)
        r[k] = float(g[1]) if g else None
    r["frames_note"] = "gfxinfo does not see Flutter's own rendering; for a Flutter app use flutter_perf.mjs record"
    p = pid(pkg)
    top = sh(f"top -b -n 2 -d 3 -p {p}", ok=True) if p else ""
    rows = [l.split() for l in top.splitlines() if p and l.split()[:1] == [p]]
    r["cpu_percent"] = rows[-1][8] if rows and len(rows[-1]) > 8 else None
    con = f"{'' if SERIAL.startswith('emulator') else 'phone '}{SERIAL}, 5 cold starts"
    r["metrics"] = [dict(name=n, value=v, unit=u, condition=c, samples=k) for n, v, u, c, k in (
        ("Cold start, median", r["cold_start_ms"]["median"], "ms", con, len(vals)), ("Return to app", r["resume_ms"], "ms", con, 1),
        ("Memory, PSS after start", r["memory_pss_mb"], "MB", con, 1), ("CPU after start", r["cpu_percent"], "%", con, 1)) if v not in (None, "?")]
    write_json(out, r)
    (out.with_suffix(".raw.txt")).write_text(redact(mem + "\n" + gfx + "\n" + top), encoding="utf-8")
    print(json.dumps(r, indent=1))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd")
    ap.add_argument("args", nargs="*")
    ap.add_argument("--serial", default=os.environ.get("AUDIT_SERIAL"))
    ap.add_argument("--run")
    ap.add_argument("--app")
    ap.add_argument("--allow-physical", action="store_true")
    ap.add_argument("--port", type=int, default=5554)
    ap.add_argument("--wipe", action="store_true")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--upgrade", action="store_true")
    ap.add_argument("--seconds", type=int, default=20)
    ap.add_argument("--times", type=int, default=10)
    ap.add_argument("--ms", type=int, default=250)
    a = ap.parse_args()
    c, x = a.cmd, a.args

    def arg(i, name):
        if len(x) <= i:
            die(f"{c} needs {name}")
        return x[i]

    if c == "devices":
        for d in online():
            print(d[2])
        return
    emu = sdk_tool("emulator", "emulator")
    if c in ("avds", "boot") and not emu:
        die("the emulator binary was not found. Install 'Android Emulator' in the SDK manager or set ANDROID_HOME")
    if c == "avds":
        print(subprocess.run([emu, "-list-avds"], capture_output=True, text=True).stdout.strip() or "no AVD exists")
        return
    if c == "boot":
        global SERIAL
        SERIAL = f"emulator-{a.port}"
        if SERIAL not in [d[0] for d in online()]:
            flags = ["-avd", arg(0, "an AVD name"), "-port", str(a.port), "-no-snapshot-save", "-no-boot-anim",
                     "-camera-back", "virtualscene", "-camera-front", "emulated"]
            flags += ["-wipe-data"] * a.wipe + ["-no-window", "-gpu", "swiftshader_indirect"] * a.headless
            kw = dict(creationflags=0x8 | 0x200) if os.name == "nt" else dict(start_new_session=True)
            subprocess.Popen([emu, *flags], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
        t0 = time.time()
        while time.time() - t0 < 300:
            if any(d[0] == SERIAL and d[1] == "device" for d in online()) and \
                    sh("getprop sys.boot_completed", ok=True).strip() == "1":
                sh("svc power stayon true", ok=True)
                sh("settings put global hide_error_dialogs 1", ok=True)  # crashes and hangs are read from the log instead
                sh("input keyevent 82", ok=True)
                print(f"{SERIAL} is ready after {time.time() - t0:.0f}s")
                return
            time.sleep(3)
        die("the emulator did not finish booting in 5 minutes. Check hardware acceleration: emulator -accel-check")

    pick(a.serial, a.allow_physical)
    if c == "info":
        p = lambda k: sh(f"getprop {k}").strip()
        print(json.dumps(dict(serial=SERIAL, model=p("ro.product.model"), android=p("ro.build.version.release"),
                              api=p("ro.build.version.sdk"), abi=p("ro.product.cpu.abi"), size=sh("wm size").strip(),
                              front=front(),
                              # images without Google Play carry a stub of the store app, but are not "user" builds
                              google_play=("com.android.vending" in sh("pm list packages com.android.vending", ok=True) and p("ro.build.type") == "user")), indent=1))
        return
    run = find_run(a.run)
    cfg = load_config(run)
    pkg = a.app or cfg.get("app_id") or die("no app id: set app_id in the audit config")
    if not re.fullmatch(r"[A-Za-z0-9_.]+", pkg):
        die("bad app id")
    tag = SERIAL.replace(":", "_")

    def out(folder, name, ext):
        if not re.fullmatch(r"[A-Za-z0-9._\-]+", name):
            die("use letters, digits, dot, dash and underscore in names")
        f = run / "evidence" / folder / f"{name}.{tag}.{ext}"
        n = 2
        while f.exists():  # earlier evidence is never overwritten
            f = run / "evidence" / folder / f"{name}-{n}.{tag}.{ext}"
            n += 1
        return f
    rel = lambda f: f.relative_to(run).as_posix()

    if c == "install":
        apk, before = arg(0, "an APK path"), package_info(pkg)
        if not a.upgrade:
            adb("uninstall", pkg, ok=True)
        print(adb("install", *(["-r"] if a.upgrade else []), "-t", apk, timeout=300).strip())
        after = package_info(pkg)
        print(f"{before or 'not installed'} -> {after}, {build_kind(pkg)} build")
        if a.upgrade and before == after:
            print("warning: the version did not change. Build the new file with a higher --build-number")
    elif c == "uninstall":
        print(adb("uninstall", pkg).strip())
    elif c == "clear":
        print(sh(f"pm clear {pkg}").strip())
    elif c in ("launch", "foreground"):
        r = start(pkg)
        print(f"{r['state']} start, {r['total_ms']} ms, pid {pid(pkg) or 'NOT RUNNING'}")
    elif c == "stop":
        sh(f"am force-stop {pkg}")
        print("force-stopped. Android delivers no push messages to a force-stopped app: use 'kill' for that test")
    elif c == "kill":
        sh("input keyevent HOME")
        for _ in range(12):  # Android gives up a process only some seconds after it left the screen
            time.sleep(1.5)
            sh(f"am kill {pkg}")
            if not pid(pkg):
                break
        else:
            sh(f"run-as {pkg} kill -9 {pid(pkg)}", ok=True)  # works for debug builds
            time.sleep(1)
        print("process is gone, as after a system kill" if not pid(pkg) else "still running: a foreground service or another app keeps it alive")
    elif c == "background":
        sh("input keyevent HOME")
        print("in background")
    elif c == "shot":
        f = out("screens", arg(0, "a name"), "png")
        png(f)
        print(rel(f))
    elif c == "dump":
        # uiautomator cannot run while a Playwright Android session is connected: both need the same system service
        root = ui_tree()
        items = []
        for n in root.iter("node"):
            g = n.attrib
            label = g.get("content-desc") or g.get("text")
            if label or g.get("resource-id") or g.get("clickable") == "true":
                b = list(map(int, re.findall(r"-?\d+", g["bounds"])))
                items.append(dict(id=g.get("resource-id", ""), label=redact(label or ""), cls=g["class"].split(".")[-1],
                                  tap=g.get("clickable") == "true", on=g.get("enabled") == "true",
                                  at=[(b[0] + b[2]) // 2, (b[1] + b[3]) // 2], size=[b[2] - b[0], b[3] - b[1]]))
        f = out("screens", arg(0, "a name"), "ui.json")
        write_json(f, items)
        for it in items[:60]:
            print(f"{'*' if it['tap'] else ' '} {it['at']} {it['cls'][:14]:<14} id={it['id'] or '-'}  {it['label'][:80]!r}")
        print(f"{len(items)} nodes, {rel(f)}" + ("" if len(items) > 1 else
              "\nAlmost nothing is exposed: the widgets have no semantics, or a Playwright session holds the service"))
    elif c == "tap":
        sh(f"input tap {int(arg(0, 'x'))} {int(arg(1, 'y'))}")
    elif c == "text":
        v = expand_env(arg(0, "a value"))
        if not v.isascii():
            die("adb can only type ASCII. Use the Playwright driver for other scripts")
        for part in re.split(r"(?<=%)(?=s)", v):  # Android types "%s" as a space, so a literal one is sent in two parts
            sh("input text '" + part.replace("'", "'\\''").replace(" ", "%s") + "'")
        print(f"typed {len(v)} characters")
    elif c == "scroll":
        w, h = map(int, re.findall(r"(\d+)x(\d+)", sh("wm size"))[-1])
        lo, hi = int(h * .75), int(h * .3)
        first = (x[0] if x else "up") == "up"
        for i in range(min(a.times, 100)):
            up = first if i < (a.times + 1) // 2 else not first  # half one way, half back, so the end state matches the start
            sh(f"input swipe {w // 2} {lo if up else hi} {w // 2} {hi if up else lo} {a.ms}")
            time.sleep(.35)
        print(f"{min(a.times, 100)} flings on {w}x{h}")
    elif c == "key":
        k = arg(0, "a key")
        if not re.fullmatch(r"[A-Z0-9_]+", k):
            die("bad key name")
        sh(f"input keyevent {k}")
    elif c == "link":
        u = arg(0, "a URI")
        print(sh("am start -W -a android.intent.action.VIEW -d '" + u.replace("'", "%27") + f"' {pkg}").strip())
    elif c == "record":
        f = out("screens", arg(0, "a name"), "mp4")
        sh(f"screenrecord --time-limit {min(a.seconds, 180)} /sdcard/audit.mp4", timeout=a.seconds + 60)
        adb("pull", "/sdcard/audit.mp4", str(f))
        print(rel(f))
    elif c == "logs-start":
        f = out("logs", arg(0, "a name"), "raw.log")
        adb("logcat", "-c", ok=True)
        kw = dict(creationflags=0x8 | 0x200) if os.name == "nt" else dict(start_new_session=True)
        with open(f, "wb") as fh:
            p = subprocess.Popen([ADB, "-s", SERIAL, "logcat", "-v", "threadtime"], stdout=fh, stderr=subprocess.DEVNULL, **kw)
        write_json(run / f".logcat.{tag}.json", dict(pid=p.pid, file=str(f), name=x[0]))
        print(f"logging to {rel(f)}")
    elif c == "logs-stop":
        st = run / f".logcat.{tag}.json"
        if not st.is_file():
            die("no log capture is running for this device")
        j = json.loads(st.read_text())
        try:
            os.kill(j["pid"], signal.SIGTERM)
        except OSError:
            print("warning: the log process had already ended, so the end of the log may be missing")
        time.sleep(0.5)
        raw = Path(j["file"])
        f = raw.with_name(raw.name.replace(".raw.log", ".log"))
        f.write_text(redact(raw.read_text(encoding="utf-8", errors="replace")), encoding="utf-8")
        raw.unlink()  # the raw log may hold tokens; the redacted copy is the evidence
        st.unlink()
        n, hits = scan_log(f, pkg)
        print(f"{rel(f)}: {n} lines")
        for k, v in hits.items():
            print(f"{k}: {len(v)}")
            for ln, t in v[:3]:
                print(f"  line {ln}: {t[:420]}")
        if not any("not a finding" not in k for k in hits):
            print("no crash, ANR, Dart exception or overflow found in this window")
    elif c == "net":
        m = arg(0, "offline, online, slow, normal, wifi-off or wifi-on")
        if m in ("offline", "online"):
            on = "enable" if m == "offline" else "disable"
            sh(f"cmd connectivity airplane-mode {on}", ok=True)
            time.sleep(1)
            want = "1" if m == "offline" else "0"
            if sh("settings get global airplane_mode_on").strip() != want:
                sh(f"svc wifi {'disable' if m == 'offline' else 'enable'}; svc data {'disable' if m == 'offline' else 'enable'}")
        elif m in ("wifi-off", "wifi-on"):
            sh(f"svc wifi {'disable' if m == 'wifi-off' else 'enable'}")
        elif m in ("slow", "normal"):
            if not is_emulator():
                die("network shaping works on an emulator only")
            adb("emu", "network", "speed", "edge" if m == "slow" else "full")
            adb("emu", "network", "delay", "gprs" if m == "slow" else "none")
        else:
            die("unknown network mode")
        time.sleep(2)
        r = sh("ping -c 1 -W 3 10.0.2.2 >/dev/null 2>&1 && echo up || echo down", ok=True).strip()
        print(f"network: {m} (host reachable: {r})")
    elif c == "perm":
        act = arg(0, "grant or revoke")
        if act not in ("grant", "revoke") or not re.fullmatch(r"[A-Za-z0-9_.]+", arg(1, "a permission")):
            die("usage: perm grant|revoke android.permission.CAMERA")
        sh(f"pm {act} {pkg} {x[1]}")
        print(f"{act} {x[1]}")
    elif c == "set":
        k, v = arg(0, "dark, font, rotate or size"), arg(1, "a value")
        if not re.fullmatch(r"[A-Za-z0-9.]+", v):
            die("bad value")
        cmds = {"dark": f"cmd uimode night {'yes' if v == 'on' else 'no'}", "font": f"settings put system font_scale {v}",
                "rotate": f"settings put system accelerometer_rotation 0; settings put system user_rotation {v}",
                "size": f"wm size {v}"}
        sh(cmds.get(k) or die("set dark, font, rotate or size"))
        print(f"{k} = {v}")
    elif c == "ready":
        print("in front: " + ready(pkg))
    elif c == "splash":
        arg(0, "a name")
        sh(f"am force-stop {pkg}")
        time.sleep(1)
        act, t0 = resolve(pkg), time.time()
        sh(f"am start -n {act}")
        for i in range(6):
            f = out("screens", f"{x[0]}-{i + 1}", "png")
            png(f)
            print(f"{time.time() - t0:4.1f}s {rel(f)}")
            time.sleep(0.3)
    elif c == "gallery":
        f = Path(arg(0, "a file"))
        if not f.is_file() or not re.fullmatch(r"[A-Za-z0-9._\-]+", f.name):
            die("the file does not exist, or its name has spaces or special characters")
        for d in ("Pictures", "Download"):
            adb("push", str(f), f"/sdcard/{d}/{f.name}")
            sh(f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file:///sdcard/{d}/{f.name}", ok=True)
        print(f"{f.name} is in the gallery and in Downloads")
    elif c == "lowmem":
        print(sh(f"am send-trim-memory {pkg} RUNNING_CRITICAL", ok=True).strip() or "sent RUNNING_CRITICAL")
        print(f"pid after: {pid(pkg) or 'PROCESS DIED'}")
    elif c == "perf":
        f = out("perf", arg(0, "a name"), "json")
        perf(pkg, f)
        print(rel(f))
    else:
        die(f"unknown command {c}; see --help")


if __name__ == "__main__":
    main()
