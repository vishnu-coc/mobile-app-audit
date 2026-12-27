# The 20 security checks

Staging, test accounts and harmless payloads only. A PASS needs the method in the table; reading code shows intent, not behaviour. A FAIL needs a linked bug (`module: SEC`). When access is missing, record NOT_VERIFIED with the reason.

| Id | Check | How | PASS through |
|---|---|---|---|
| SEC-001 | API keys hidden | `secret_scan.py code .` **and** `secret_scan.py apk app-release.apk` | scan |
| SEC-002 | Git secrets | `secret_scan.py history .` on a full clone | scan |
| SEC-003 | Public database keys | find the client key's role; use it alone, without a user, to read and write tables | active test, settings |
| SEC-004 | Row-level security | as A, then with no user: read, insert, update and delete B's rows through the database API | active test |
| SEC-005 | Encryption | TLS (SEC-019), stored files (below), encryption-at-rest setting, logs | active test, settings |
| SEC-006 | Server-side login check | every protected endpoint with no token, a broken token and an expired one | active test |
| SEC-007 | Record access | with A's token and B's ids: profile, messages, bookings, sessions, files; read, change, delete | active test |
| SEC-008 | Field tampering | send `role`, `premium`, `user_id`, `created_at` in every write, **then read back** | active test |
| SEC-009 | Tokens and cookies | where the token is stored, expiry, refresh reuse, old token after logout; cookie flags | active test |
| SEC-010 | Password hashing | provider documentation and settings, or the format of a test user's hash | settings |
| SEC-011 | Login rate limit | wrong login, code request, code check, reset: `--repeat 15 --until 429` | active test |
| SEC-012 | Bot protection | scripted sign-up with test addresses, App Check or Play Integrity settings | active test, settings |
| SEC-013 | Safe queries | a single quote, `' OR '1'='1`, `%`, `{"$ne":null}` in search, filter, sort and id | active test |
| SEC-014 | Input validation | missing, wrong type, too long, negative, unknown enum, broken JSON | active test |
| SEC-015 | User content | `<b>x</b>`, `<img src=x onerror=1>`, a `javascript:` link in name, bio and chat; view in the app, WebView, admin page and e-mail | active test |
| SEC-016 | Uploads | renamed file type, oversize, `../` in the name, SVG with a script; open B's file as A and with no login | active test |
| SEC-017 | Lean responses | `response_fields` in each probe file: hashes, tokens, other people's e-mail, internal fields | active test |
| SEC-018 | Security headers | `api_probe.py headers URL` for the API, website and admin page | active test |
| SEC-019 | HTTPS | same command: certificate, version, plain HTTP; app: cleartext and trust settings | active test |
| SEC-020 | Dependencies | `flutter pub outdated`, `osv-scanner scan source -r .`, `npm audit --json`; licences, abandoned packages | scan |

## Notes that prevent wrong verdicts

- **SEC-001.** A Supabase *anon* or *publishable* key, a Firebase `AIza` key and a RevenueCat *public* key belong in the app. They are fine if SEC-003 and SEC-004 pass and the Google key is restricted. A `service_role` or `sb_secret_` key is critical wherever it is.
- **SEC-002.** Rotate first, then clean history. A key that was ever pushed counts as leaked, whether or not the file is gone. Do not test a found key against a live service.
- **SEC-004 and SEC-007.** First show that A reads A's own record (200). Without that, a 404 may only mean a wrong address. An empty list with 200 can be correct under row-level security: check that B's row exists.
- **SEC-008.** A 200 may mean the field was ignored. The read-back decides. Put the test account back afterwards.
- **SEC-009.** On a debug build: `adb shell run-as APP_ID ls -R`, then look in `shared_prefs` and databases for a readable token. Record only that it exists, never the value. `flutter_secure_storage` is right.
- **SEC-011.** Keep to 15 tries and use only your own test account. If it gets locked, that is a result. Wait before going on.
- **SEC-013.** A 500 on a quote is a strong sign, not yet proof. Compare a true and a false condition. Never send a payload that changes or deletes data, and nothing slower than a normal request.
- **SEC-018.** Content-Security-Policy and framing rules matter for web pages, not for a JSON API. Do not raise a JSON API's missing CSP above low.
- **SEC-019.** Check the *merged* release manifest for `usesCleartextTraffic` and `network_security_config`, and Dart code for `badCertificateCallback` returning true, which is critical in a release build. Certificate pinning is a suggestion, not a requirement.
- **SEC-020.** Report a vulnerability as high only if the affected code is reachable in the app. Otherwise say it is present and reachability is unknown.

If you find real personal data, or a way into other accounts, stop at the first proof. Do not collect more. Tell the user at once.
