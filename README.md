# Mobile App Audit

A Claude Code skill that tests a mobile app the way a QA team would: it uses the app on an Android emulator, checks the API behind every tap, looks for security holes, measures speed, and ends with a PDF report and a fix list for the developers.

[![tests](https://github.com/vishnu-coc/mobile-app-audit/actions/workflows/tests.yml/badge.svg)](https://github.com/vishnu-coc/mobile-app-audit/actions/workflows/tests.yml)
[![emulator](https://github.com/vishnu-coc/mobile-app-audit/actions/workflows/emulator.yml/badge.svg)](https://github.com/vishnu-coc/mobile-app-audit/actions/workflows/emulator.yml)

![Pages of a sample report](docs/report-preview.png)

[Sample report (PDF)](docs/Sample_Audit_Report.pdf) · [Sample developer fix list](docs/Sample_Fix_List.md)

## Why another testing skill

AI-written test reports tend to say "passed" about things nobody ran. Here every result goes through a ledger that refuses it unless there is proof:

- A PASS needs a fresh screenshot, log or API record, and the checks below the screen that the case calls for.
- "Not tried" is refused as a reason. The tool answers with how to test it.
- Speed results from a debug build are refused. A speed PASS needs a real phone.
- Counts, score, charts and the release decision are calculated, never typed.
- Features the app does not have never appear in the report.

## Install

In Claude Code:

```
/plugin marketplace add vishnu-coc/mobile-app-audit
/plugin install mobile-app-audit@vishnu-coc-mobile-qa
```

Or copy the skill into one project:

```bash
git clone https://github.com/vishnu-coc/mobile-app-audit
mkdir -p YOUR_APP/.claude/skills
cp -r mobile-app-audit/skills/mobile-app-audit YOUR_APP/.claude/skills/
```

## Use

Open your app's folder in Claude Code and say what you want:

```
audit my app
is my app ready for the Play Store?
test only login and booking
my list is laggy, find out why and fix it
retest after my fixes and compare with the last audit
```

The skill first shows what your computer can test and what is missing. It asks once for what it cannot find itself, such as test accounts.

### You need

| For | Install |
|---|---|
| Everything | Claude Code, Python 3.10+, Node 22+, `pip install reportlab pillow pypdf` |
| Testing screens | Android SDK with an emulator, and in your app project: `npm i -D playwright && npx playwright install android` |
| Flutter apps | the Flutter SDK |
| Optional | [Maestro](https://maestro.dev) as a second driver |

Set test accounts as environment variables before starting Claude Code. Never type passwords into the chat.

## What it tests

| Area | Examples |
|---|---|
| Features | sign-in, onboarding, profile, search, booking, chat, calls, payments, notifications, uploads, offline use |
| Server behaviour | rules enforced by the server, two users at once, missing fields, errors, slow or silent servers |
| Security | 20 checks: leaked keys (code, Git history, built app), reading other users' data, field tampering, rate limits, tokens, HTTPS and more |
| Load and resilience | 100 people hitting sign-up in the same second, the crowd size where it breaks, whether one bot can flood a route, whether repeated wrong passwords get locked out, and what a double-tap on Pay does |
| Privacy before production | reads every captured response and flags passwords, hashes, tokens, card or personal data that should never leave the server, plus stack traces and SQL in error bodies |
| Senior code review | reads the source the way a lead would before sign-off: release-build hardening (debuggable, R8, signing, backup, cleartext), dependency and licence risk, secrets in plain storage, permission bloat, swallowed errors and missing crash reporting, analyzer cleanliness, and architecture smells |
| Speed (Flutter) | profile mode, performance overlay, slow frames and their cause, widget rebuilds, memory leaks, before/after proof for each fix |
| Quality | dark mode, large text, small screens, accessibility, empty and error states |

258 cases are ready in [`catalog.psv`](skills/mobile-app-audit/assets/catalog.psv), a plain text file you can extend.

The load and brute-force checks are **bounded and staging-only**: they send a short, capped burst to prove whether a defence fires, then stop. They never run the real attack and refuse to touch a production host. See [SECURITY.md](SECURITY.md).

## What you get

In `audit_output/<run>/`:

| File | For |
|---|---|
| `Mobile_App_Production_Readiness_Audit_Report.pdf` | release decision, results, evidence |
| `DEVELOPER_FIX_LIST.md` | each bug with steps, cause, files, fix and "done when" |
| `bugs.csv` | import into Jira, Linear or a spreadsheet |
| `audit_summary.json` | your build pipeline |
| `evidence/` | screenshots, logs and API records, with passwords and tokens removed |

`audit.py diff OLD_RUN` shows what a new version fixed and what it broke.

## Tools you can also use alone

| Script | Does |
|---|---|
| `net_lab.py` | proxy that makes your test server slow, silent, broken or incomplete, and records requests |
| `flutter_perf.mjs` | frame times, CPU, rebuilds, leaks and the overlay from the command line |
| `pw_android.mjs` | step files for one or two emulators, by id, label or text |
| `flutter_http.mjs` | requests of a running Flutter app |
| `device.py` | emulator control: network, permissions, dark mode, kill, logs with crash summary |
| `api_probe.py` | one request, a race, a repeat, or a header and TLS check, on allowed hosts only |
| `load_test.py` | bounded burst, capacity ramp, flood/rate-limit, brute-force lockout and double-payment checks on staging hosts only |
| `privacy_sweep.py` | reads captured responses and flags anything sensitive that should not leave the server |
| `senior_review.py` | static senior-developer review of the source: build hardening, dependencies, licences, secure storage, permissions, error handling, analyzer and architecture |
| `secret_scan.py` | leaked keys in code, Git history and the built app |

## Limits

- Android. iOS needs a Mac, and those cases are reported as not tested.
- Flutter has the deepest support. React Native, Capacitor and native Android use the same drivers and API tools, but not the Flutter speed tools, and are less tested.
- An emulator cannot prove real camera, sound, battery or speed. Those stay "partial" without a phone.
- Store purchases, push messages and SMS need your own sandbox accounts.
- Playwright's Android support is experimental.
- A passed audit is evidence, not a guarantee.

## Safety

Use it on apps you own or may test. It contacts only the hosts you list, uses test accounts, sends harmless payloads, never buys for real, and changes your code only if you set `allow_fixes`. See [SECURITY.md](SECURITY.md).

## How the skill itself is tested

`python -m unittest discover -s tests` runs on Linux, macOS and Windows. A second workflow builds a real Flutter app with planted bugs, starts a real Android emulator, and checks that the skill drives it, finds the bugs and writes the report.

## Licence

[MIT](LICENSE). The report font is Source Sans 3, under the [SIL Open Font License](skills/mobile-app-audit/assets/fonts/OFL.txt).

Not affiliated with Anthropic, Google, Microsoft or the makers of the tools named here.
