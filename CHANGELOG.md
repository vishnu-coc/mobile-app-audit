# Changelog

## 1.1.0

Load, resilience and privacy testing, with the results in the report.

- `load_test.py`: five checks against a staging host — a crowd hitting one route at once (burst), the crowd size where latency or errors set in (ramp/capacity), whether a single client can flood a route unchecked (rate), whether repeated wrong passwords get locked or throttled (lockout), and whether a double-tap on Pay is charged twice (double). Every mode is capped and refuses production hosts; the flood and brute-force checks send a bounded burst to prove a defence fires, then stop — they never run the real attack.
- `privacy_sweep.py`: reads every captured response and flags passwords, hashes, tokens, card and personal fields that should not leave the server, plus stack traces, SQL and file paths in error bodies. Reads only; changes nothing.
- Report gains a "Load and resilience" section with a capacity chart, and runs the privacy sweep before the release decision.
- Ledger gains a `load` layer and `op:"load"` so a load result is evidence like any other; no case can PASS or FAIL on load without a `load_test.py` file behind it.
- 10 new catalog cases: LOAD-01..06 (load and resilience) and PRIV-01..04 (data privacy and exposure). 249 cases total.
- Load and privacy covered by unit tests on Linux, macOS and Windows, and exercised in the end-to-end emulator run.

## 1.0.0

First public version.

- Ledger with proof rules, 239 test cases, 20 security checks, and a calculated release decision
- PDF report, developer fix list, CSV and JSON, and comparison of two audits
- Emulator control, Playwright step files for one or two devices, Flutter request reader
- Network lab for slow, silent, failing or incomplete servers
- Flutter speed tools: frame times, overlay, CPU, rebuilds, leaks, before/after comparison
- Secret scan of code, Git history and built apps
- Tests on Linux, macOS and Windows, and an end-to-end test on a real Android emulator
