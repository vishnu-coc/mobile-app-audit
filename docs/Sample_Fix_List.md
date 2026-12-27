# Fix list: DemoPair (sample data) 1.4.0 (27)

Audit 20261227-214331, commit 6bdae65. **NOT READY - CRITICAL ISSUES FOUND**. Score 12 of 100.

6 open bug(s), most serious first. Evidence paths are relative to this folder. Severity shows effect on users, not effort.

## [ ] BUG-001 Any signed-in user can read another user's profile

**Critical** | backend | SEC, none, API | effort: Half a day

**Files:** `backend/users.py`

**Reproduce** on Pixel 8 emulator, Android 16 (API 36), staging

1. Sign in as test user A.
2. Request GET /api/users/{id of B} with A's token.

- **Expected:** 403 or 404.
- **Actual:** 200 with B's email, role and password hash field.
- **Cause:** The handler loads the record by id and never compares its owner with the token's user.
- **Fix:** Check ownership in the handler and return only public fields through an allowlist.

```
if record.id != current_user.id:
    raise NotFound()
return PublicProfile.from_record(record)
```

**Done when**

- [ ] SEC-007 passes: Lock record access (IDOR)

Evidence: `evidence/api/SEC-007-read-other.json`

## [ ] BUG-002 Users can grant themselves premium and the admin role

**Critical** | backend | SEC, none, API | effort: Half a day

**Files:** `backend/me.py`

**Reproduce** on Pixel 8 emulator, Android 16 (API 36), staging

1. Sign in as A.
2. Send PATCH /api/me with premium true and role admin.
3. Read /api/me again.

- **Expected:** The fields are ignored or refused.
- **Actual:** Both fields are stored and returned.
- **Cause:** The request body is merged into the user record without a field allowlist.
- **Fix:** Accept only display_name, bio and languages. Set role and premium on the server only.

**Done when**

- [ ] SEC-008 passes: Block field tampering

Evidence: `evidence/api/SEC-008-tamper.json`

## [ ] BUG-005 Supabase service-role key is still in Git history

**Critical** | infrastructure | SEC, none, repository | effort: Two hours

**Reproduce** on Pixel 8 emulator, Android 16 (API 36), staging

1. Run secret_scan.py history on the repository.

- **Expected:** No live credential in any commit.
- **Actual:** The key appears in lib/admin.dart in commit history.
- **Cause:** The file was deleted but history was never cleaned.
- **Fix:** Rotate the key first, then clean the history with git filter-repo.

**Done when**

- [ ] SEC-002 passes: Purge Git secrets

Evidence: `evidence/security/secret-scan-history.json`

## [ ] BUG-003 Five parallel requests book the same slot five times

**High** | backend | BOOK, ConfirmScreen | effort: Half a day

**Files:** `backend/bookings.py`, `migrations/014_unique_slot.sql`

**Reproduce** on Pixel 8 emulator, Android 16 (API 36), staging

1. Pick a free slot.
2. Send five POST /api/bookings for it at the same moment.

- **Expected:** One 201 and four 409.
- **Actual:** Five 201 responses.
- **Cause:** The free-slot check and the insert are separate steps with no unique constraint.
- **Fix:** Add a unique index on slot id and treat the violation as 409.

```
CREATE UNIQUE INDEX one_booking_per_slot ON bookings (slot_id) WHERE cancelled_at IS NULL;
```

**Done when**

- [ ] BOOK-05 passes: Two users cannot book the same slot

Evidence: `evidence/api/BOOK-05-race.json`

## [ ] BUG-004 Login has no rate limit

**High** | backend | AUTH, LoginScreen | effort: One day

**Reproduce** on Pixel 8 emulator, Android 16 (API 36), staging

1. Send 12 wrong passwords in a row.

- **Expected:** 429 or a cooldown.
- **Actual:** 12 plain 401 responses.
- **Cause:** No limiter is configured on the auth routes.
- **Fix:** Limit by account and by address, with a growing cooldown.

**Done when**

- [ ] SEC-011 passes: Rate limit login

Evidence: `evidence/api/SEC-011-login.json`

## [ ] BUG-006 Booking confirmation overflows with large text

**Medium** | frontend | BOOK, ConfirmScreen | effort: Two hours

**Files:** `lib/features/booking/confirm_screen.dart`

**Reproduce** on Pixel 8 emulator, Android 16 (API 36), staging

1. Set the font scale to 2.0.
2. Open a slot and tap Continue.

- **Expected:** Text wraps and the button stays visible.
- **Actual:** The confirm button is cut off at the bottom.
- **Cause:** The screen is a fixed-height Column without scrolling.
- **Fix:** Wrap the content in SingleChildScrollView and pin the button.

**Done when**

- [ ] UI-02 passes: No overflow or rendering exceptions

Evidence: `evidence/screens/BOOK-02-overflow.png`

## Check these: suspected, not proven

- [ ] BUG-007 (medium) A cancelled slot may stay hidden until a restart: The slot cache is not cleared after a cancellation in the code.

## Needed to finish testing

- [ ] Sandbox access and a licence-tester Google account (12 case(s), from PAY-01)
- [ ] Read-only staging database access (6 case(s), from DB-01)
