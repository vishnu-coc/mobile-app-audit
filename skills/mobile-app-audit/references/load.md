# Load, resilience and privacy

Two questions a developer asks before production: does the app survive a crowd and a bot, and does it leak data it shouldn't? This page covers both. Everything here is defensive: it tests your own app on staging.

## The golden rule

`load_test.py` only contacts a host in `test_hosts`, never one in `production_hosts`, and every mode is capped. A real load test can slow or stop a server, so **point it at staging, never production**. If the app has no separate staging, ask the user to stand one up, or record the LOAD cases as BLOCKED. Do not load-test a live app real people use.

The flood and brute-force checks send a bounded burst to prove a defence fires, then stop. They never run the real attack, and they never try to actually guess a password or take a server down.

## Prepare

1. The app (or `api_probe.py login`) signed in, so `--as A` has a token for endpoints that need one.
2. Enough seeded data for the endpoint under test.
3. A health path in the config so the tool can tell whether the server survived: add `"health_path": "/health"`. Without it the tool checks the API base.
4. A request body file where the endpoint needs one, values as `$env:NAME`.

## The five tests

### LOAD-01 — a crowd at the same second

```bash
python3 S/load_test.py burst POST /auth/register --name LOAD-01 --n 100 --concurrency 100 --json-file reg.json --unique email
```

`--unique email` makes each of the 100 sign-ups distinct (it inserts a tag into the email), so this is 100 real new accounts, not the same one 100 times. Afterwards, read the accounts table: the count should be exactly the number of 2xx responses, with no duplicates and no half-written rows (LOAD-06). The tool reports the status spread, latency and whether the server was still up at the end.

### LOAD-02 — capacity

```bash
python3 S/load_test.py ramp GET /feed --name LOAD-02 --steps 10,25,50,100,200 --as A
```

It raises the crowd step by step and reports the point where errors climb or latency runs away: the capacity limit. This is a number for the team ("it starts to struggle around 100 at once"), not a pass or fail on its own.

### LOAD-03 — one client cannot flood (rate limiting)

```bash
python3 S/load_test.py rate POST /auth/login --name LOAD-03 --rps 50 --seconds 10 --json-file wrong.json
```

One client sending fast. PASS if the server starts refusing (429 or 503, or a clear slow-down): a single bot cannot overwhelm it. FAIL if every fast request is served — then a bot could flood the server. The tool stops as soon as the defence fires.

### LOAD-04 — clicking pay twice

```bash
python3 S/load_test.py double POST /payments --name LOAD-04 --n 6 --json-file pay.json --as A
```

It sends the same payment several times at once, the way a double tap or a retry on a flaky network does. PASS only if exactly one succeeds and the rest are refused or de-duplicated. FAIL if more than one succeeds — that is a double charge. Give the request a stable idempotency key or order id in the body if the app uses one, so the test matches real behaviour. Use the same test on any "create" that must happen once: booking, order, transfer.

### LOAD-05 — a bot cannot guess passwords all night

```bash
python3 S/load_test.py lockout POST /auth/login --name LOAD-05 --json-file wrong.json --max 25
```

`wrong.json` holds a real test account's id and a wrong password. The tool sends wrong passwords one after another, up to `--max` (hard cap 100), and stops the moment a lockout or throttle appears. PASS if it appears before the cap: a bot trying thousands overnight would be stopped. FAIL if 25 wrong passwords in a row are all answered normally. This proves the defence without ever running a real brute-force attack. Only ever use a throwaway test account, because a working defence will lock it.

## Recording load results

`load_test.py` writes a file under `evidence/load/`. Feed it straight into the ledger; do not retype numbers:

```json
[{"op":"load","case":"LOAD-03","from":"evidence/load/LOAD-03.json"},
 {"op":"load","case":"LOAD-01","from":"evidence/load/LOAD-01.json"}]
```

For a FAIL, file the bug first and link it:

```json
[{"op":"bug","title":"Login has no rate limit or lockout","severity":"high","module":"AUTH","device":"API","steps":["Send wrong passwords in a row"],"expected":"A lockout or 429 after a few tries","actual":"25 in a row all returned 401","root_cause":"No limiter on the auth route","layer":"backend","fix":"Rate limit and lock by account and by address","evidence":["evidence/load/LOAD-05.json"]},
 {"op":"load","case":"LOAD-05","bug":"@last","from":"evidence/load/LOAD-05.json"}]
```

The `load` record also maps to the security checks: a FAIL on LOAD-03 or LOAD-05 is the evidence for SEC-011 (rate limit login), and LOAD-03 for SEC-012 (bot protection). Record those too.

## Privacy: what data leaves the app

Run this after the API and load phases, once responses have been captured:

```bash
python3 S/privacy_sweep.py
```

It reads every response already saved under `evidence/api` and `evidence/load` and flags, in one file:

- **Sensitive fields in a response** (PRIV-01): a password, hash, token, card number or the like should never reach the client. Critical.
- **Personal fields** that are fine in the owner's own record but a leak in someone else's. Confirm against SEC-007 (IDOR): fetch user B's record as user A and see whether these fields come back.
- **Internals in an error** (PRIV-02): a stack trace, SQL, or a server file path in a 4xx/5xx body helps an attacker. Trigger errors with `net_lab.py rule "*" status=500` and malformed input.

The sweep points you at things to confirm, not proven leaks: a field named plainly can still hold private data, so read the key `/me` and list responses by eye too. For PRIV-03, capture the device log with `device.py logs-start`, use the app, `logs-stop`, and search the log for emails, tokens and passwords. For PRIV-04, compare the fields a response returns with what the screen actually shows: a profile screen that needs a name and photo should not receive the whole user row.

## When not to do any of this

- No staging server the user controls → LOAD cases BLOCKED, with "needs a staging server" as what would unblock them.
- The user asks to test a live app people are using → decline the load and flood tests, explain the risk, and offer to run them once staging exists.
- A real account instead of a test one for LOAD-05 → do not; a working lockout will lock the real user out.
