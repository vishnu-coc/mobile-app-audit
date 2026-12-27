# Driving the app on the emulator

## Prepare a device

```bash
python3 S/device.py avds
python3 S/device.py boot Pixel_8 --port 5554
python3 S/device.py boot Pixel_8_B --port 5556      # second user: a second AVD
export AUDIT_SERIAL=emulator-5554
python3 S/device.py info
```

- Push and billing need an image **with Google Play** and a signed-in test Google account. The user signs in; you never type that password.
- No second AVD? `emulator -avd NAME -read-only -port 5556` runs a second copy.
- Run the staging flavour in **debug** for all functional work: `flutter run --debug --flavor staging -d emulator-5554 --vmservice-out-file RUN/.vm`. Profile is for speed (`references/performance.md`); release is for the final smoke test, the secret scan and anything ProGuard or R8 can break.

## Choose a driver

| Target | Use |
|---|---|
| Flutter or native widgets | `pw_android.mjs` (Playwright) first, Maestro when it struggles |
| WebView, checkout page, Chrome | `pw_android.mjs` with `webview` steps |
| Flutter web build, admin panel | ordinary Playwright or its MCP server. This is evidence for the *web* build, never for Android |
| System dialogs, quick settings | `device.py perm`, `set`, `net`, or Playwright by text |
| Nothing exposes the widget | `device.py tap X Y` from a screenshot, and report the missing label under UI-14 |

**Only one driver at a time per device.** Playwright, Maestro and `device.py dump` all need Android's single automation service. `shot`, `logs`, `net` and `perm` work alongside any of them.

Playwright's Android support is marked experimental by its makers. If it cannot connect: run `npx playwright install android`, check `adb devices`, wake the screen, then fall back to Maestro and write that in the tools field.

## Playwright step files

```json
[
  {"launch": "cold"},
  {"fill": {"id": "email_field"}, "value": "$env:TEST_A_EMAIL"},
  {"fill": {"id": "password_field"}, "value": "$env:TEST_A_PASSWORD"},
  {"tap": {"id": "login_button"}},
  {"expect": {"text": "Home"}, "timeout": 15000},
  {"shot": "AUTH-10-home"}
]
```

`node S/pw_android.mjs login.json --run RUN --name AUTH-10 --device A=emulator-5554`

Two users in one flow, which is how to test chat, calls and bookings:

```json
[
  {"on": "A", "fill": {"id": "message_input"}, "value": "ping 1734"},
  {"on": "A", "tap": {"id": "send_button"}},
  {"on": "B", "expect": {"label": "ping 1734"}, "timeout": 5000},
  {"on": "B", "shot": "CHAT-03-received"}
]
```

Steps: `launch` (cold or warm), `tap`, `longTap`, `fill`, `type`, `press` (Back, Home, Enter), `swipe`, `scrollTo`, `expect`, `expectGone`, `readText`, `shot`, `wait`, `webview`. Targets: `id`, `desc`, `text`, `label` (tries description, then text), plus `"contains": true`, `enabled`, `checked`. The run stops at the first failed step, takes a screenshot, and writes a trace that counts as evidence.

- Matches are exact on purpose. Use `contains` only when needed: "Sent" also matches "Not Sent".
- Prefer `expect` with a timeout to `wait`. Use unique text ("ping 1734") so an old message cannot satisfy the check.

## Finding Flutter widgets

Drivers see Flutter's semantics tree, not `Key`s. `Text` and labelled buttons work as they are. For the rest, propose this small change (Flutter 3.19+), which also helps screen readers when a label is added:

```dart
Semantics(identifier: 'login_button', child: ElevatedButton(...))
```

Run `device.py dump NAME` to list what is exposed. Few nodes on a full screen is itself an accessibility finding. For a Flutter *web* build call `SemanticsBinding.instance.ensureSemantics()` in `main()`, or Playwright sees only a canvas.

React Native: `testID` appears as the id. Compose: set `testTagsAsResourceId = true`.

## Maestro

```yaml
appId: com.example.myapp
---
- launchApp: { clearState: true }
- tapOn: { id: "email_field" }
- inputText: ${EMAIL}
- tapOn: { id: "login_button" }
- assertVisible: "Home"
- takeScreenshot: AUTH-10-home
```

`maestro --device emulator-5554 test -e EMAIL="$TEST_A_EMAIL" --format junit --output RUN/evidence/tests/auth.xml --test-output-dir RUN/evidence/tests/auth auth.yaml`

Maestro's debug files can hold typed values. Check them before citing them as evidence.

## Reading the app's requests

Flutter ignores Android's proxy setting, so a normal proxy shows nothing. Use the Dart VM service in a debug or profile build:

1. Keep the `flutter run` above going, or `flutter attach` to an installed debug build. `--vm` takes the address it prints or the file `RUN/.vm`.
2. `node S/flutter_http.mjs mark --vm URI`, act, then `node S/flutter_http.mjs read --vm URI --run RUN --name AUTH-10 --bodies`.

It covers `http` and `dio`. It does not show WebSocket messages or requests made by native SDKs such as RevenueCat and Firebase: use their debug logs in logcat. Requests repeated within a second are flagged (UI-18). Other frameworks: a debug build that trusts a mitmproxy certificate, on staging only.

## Lifecycle and network

| Want | Command | Trap |
|---|---|---|
| Killed by the system | `device.py kill` | `stop` is a force-stop: Android then delivers **no** push at all, which looks like a bug and is not |
| Offline and back | `net offline`, `net online` | log how long the app takes to recover |
| Slow network | `net slow`, then `net normal` | always reset it |
| Low memory | `lowmem` | |
| Upgrade | `install OLD.apk`, use the app, `install NEW.apk --upgrade` | both need the same signing key |
| Dark, large text, size | `set dark on`, `set font 2.0`, `set size 720x1280` | reset with `set dark off`, `set font 1.0`, `set size reset` |

## Performance

See `references/performance.md`: debug build for causes, profile build for figures, overlay, DevTools, memory and fixes.
