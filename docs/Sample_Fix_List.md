# Fix list: DemoPair (sample data) 1.4.0 (27)

Audit 20270101-153419, commit not recorded. **NOT READY - CRITICAL ISSUES FOUND**. Score 0 of 100.

3 open bug(s), most serious first. Evidence paths are relative to this folder. Severity shows effect on users, not effort.

## [ ] BUG-003 Clicking pay twice charges twice

**Critical** | backend | BOOK

**Reproduce** on API, staging

1. Send the same payment 6 times at once

- **Expected:** One charge
- **Actual:** 6 charges
- **Cause:** No idempotency key on the payment route
- **Fix:** Require an idempotency key; de-duplicate

**Done when**

- [ ] LOAD-04 passes: Clicking pay or submit twice creates one charge or record, not several

Evidence: `evidence/load/LOAD-04.json`

## [ ] BUG-001 One client can flood login: no rate limit

**High** | backend | AUTH

**Reproduce** on API, staging

1. Send login fast from one client

- **Expected:** 429 after a few requests
- **Actual:** All fast requests served
- **Cause:** No limiter on the auth route
- **Fix:** Rate limit by account and address

**Done when**

- [ ] LOAD-03 passes: One fast client cannot flood the server: rate limiting kicks in

Evidence: `evidence/load/LOAD-03.json`

## [ ] BUG-002 No login lockout: a bot can guess passwords all night

**High** | backend | AUTH

**Reproduce** on API, staging

1. Send 25 wrong passwords in a row

- **Expected:** Lockout or throttle
- **Actual:** All 25 answered normally
- **Cause:** No lockout
- **Fix:** Lock the account and add a cooldown

**Done when**

- [ ] LOAD-05 passes: Login is locked or throttled before a bot can try many passwords

Evidence: `evidence/load/LOAD-05.json`
