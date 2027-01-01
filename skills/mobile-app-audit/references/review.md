# Senior developer code review

Before a release, a lead reads the code, not just the running app. `senior_review.py` does that pass: it reads the source, the build config, the manifests and the dependency list, and reports what would stop a sign-off. It runs no code and contacts no server, so it is safe to run on any checkout.

Point it at the app's project directory (where `pubspec.yaml` or `package.json` lives). One area per run; each writes `evidence/review/<area>.json`. A run exits non-zero when it finds a release-blocker, so CI can gate on it.

## What it reviews

| Area | Command | What a lead is checking |
|------|---------|--------------------------|
| Release hardening | `senior_review.py build DIR` | `debuggable` off, R8/minify on, signing config present, recent `targetSdk`, no cleartext HTTP, backup and iOS ATS safe |
| Debug logging | `senior_review.py logging DIR` | no `print` / `console.log` / `Log.d` left in the shipping code |
| Dependencies | `senior_review.py deps DIR` | versions pinned, nothing abandoned, nothing from outside the registry |
| Licences | `senior_review.py licenses DIR` | no strong copyleft (GPL/AGPL/SSPL) that is unsafe to ship closed-source |
| Secure storage | `senior_review.py storage DIR` | secrets and personal data in the Keystore/Keychain, not plain preferences |
| Permissions | `senior_review.py perms DIR` | only permissions the app can justify to the store's Data Safety form |
| Error handling | `senior_review.py errors DIR` | no swallowed `catch` blocks; a crash reporter is wired up |
| Static analyzer | `senior_review.py analyze DIR` | the project's own `flutter analyze` / `dart analyze` is clean |
| Architecture | `senior_review.py arch DIR` | no network calls inside `build()`, no giant files |

## How to read a result

Each run prints a verdict and writes the evidence file:

- **FAIL** — a high-confidence, release-blocking signal (a debuggable release build, a plaintext token, a GPL dependency, a high-risk permission). File a bug, then link it.
- **PASS** — the area was reviewed. It may still list medium or low findings worth a developer's eye; those do not block a release on their own.
- **INFO** — the area could not be assessed here (for example `analyze` needs the Flutter SDK installed, which a CI or emulator box has but this sandbox may not). Not a pass and not a fail: say so, or run it where the toolchain exists.

Findings are **advice for a human**, not a verdict on their own. The tool is deliberately conservative so it does not cry wolf; read each finding and confirm it before it counts.

## Recording it in the ledger

Ingest each result with the `review` op, exactly like a load run:

```json
{"op": "review", "from": "evidence/review/build.json", "case": "REVIEW-01", "bug": "BUG-001"}
```

- `from` — the evidence file the run wrote.
- `case` — optional; the REVIEW case it answers (REVIEW-01…09). With a case, the ledger creates the PASS or FAIL for you, on the `review` layer.
- `bug` — required when the file is a FAIL. File the bug first (module `REVIEW`, layer `frontend`/`backend`, with the evidence file), then pass its id here so the case links to it.

No REVIEW case can PASS or FAIL without a `senior_review.py` file behind it — a code-review claim with no scan is not proof, the same rule the rest of the ledger follows.

## The REVIEW cases

`REVIEW-01` release hardening (critical) · `REVIEW-02` logging · `REVIEW-03` dependencies · `REVIEW-04` licences · `REVIEW-05` secure storage · `REVIEW-06` permissions · `REVIEW-07` error handling · `REVIEW-08` analyzer · `REVIEW-09` architecture. They sit in the **Code quality** category and feed the production-readiness score like any other.

## What this does not replace

This is a static read. It finds what the source reveals; it cannot see runtime behaviour. The offline, lifecycle, deep-link and accessibility cases (LIFE, LINK, OFFLINE, UI-14) still need the app running on the emulator — their how-to hints in `assets/howto.psv` give the exact adb commands. Run both: the static review and the live cases together are the senior-developer pass.
