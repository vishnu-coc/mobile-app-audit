# How to test each module

Contents: Authentication, Onboarding and profile, Assessment, Matching, Chat, Calls, Booking, Payments, Notifications, Settings, Lists and shop, Frontend, Backend and database, Automated tests

The case ids are in `assets/catalog.psv`. This page says how to run them well, and what looks like a bug but is not.

## Authentication
- Read codes from a test inbox or a staging-only endpoint the user points to. No access: AUTH-03 and AUTH-04 are BLOCKED. Never ask for a real person's code.
- Try: wrong code, old code after a resend, the same code twice, a code for another e-mail, spaces and capitals in the e-mail, double tap on Send.
- Expiry: shorten the lifetime in the test server's settings, or move `expires_at` of your own test code into the past. A changed device clock does not test the server.
- Refresh: when the access token has expired, send several requests at once. One refresh should happen, and no logout.
- Logout: press Back, relaunch, then use the old token with `api_probe.py`. If it still works, that is a SEC-009 finding.
- Error texts for "unknown e-mail" and "wrong password" should not reveal who has an account.

## Onboarding and profile
- Kill the app on every step and reopen. Go back and change an early answer, then check that dependent answers are reset.
- After the last step read the profile from the API and compare **every** field with what was entered. Similar fields get swapped easily, such as two language choices, or level labels and stored values.
- Edit on device A, then open the profile on device B or after a restart. Cancel must change nothing, on the server either.

## Assessment
- Get the scoring rule from the backend or the specification. Calculate the expected result yourself for all-wrong, all-right and each border value, then compare.
- Send the answers twice, send none, and leave halfway. The level must come from the server and not from the request.

## Matching
- Make test accounts with known combinations. Write the expected list first, then compare it with the API and the screen.
- Compatibility usually has two directions: A teaches what B learns, and B teaches what A learns. Check both.
- Change A's profile and refresh. Block or reject someone and make sure they do not come back.

## Chat
- Two devices, unique text for each message. Send 20 quickly and compare order and count on both sides **and** in the history from the API.
- Test empty, spaces only, 5,000 characters, emoji with skin tone, Arabic, Hindi, `<b>x</b>`, a link, line breaks.
- Offline: send, go online, and check that exactly one copy arrives. Drop the network right after tapping Send, which is where duplicates come from.
- Compare times with devices in two time zones.

## Calls
An open call screen proves nothing. Proof is media arriving at the other side.

- Collect WebRTC statistics twice, 10 seconds apart, on **both** devices: `bytesReceived` for audio and video, `framesDecoded`, `totalAudioEnergy`, and the selected candidate pair. They must grow. If the app does not log them, propose a debug-only log of `getStats()`.
- Video: take two screenshots of the remote picture some seconds apart. Black or identical frames are a fail. The emulator's `virtualscene` back camera moves, which helps.
- Audio: an emulator proves packets, not sound. Without two real phones and a listener, CALL-09 is PARTIAL.
- Two emulators sit behind separate virtual networks, so a direct path often fails. Working only through TURN is normal. Failing completely usually means TURN is missing, and real users on mobile networks will have the same problem.
- CALL-22: force relay (`iceTransportPolicy: relay`) in a debug build.
- Check endings: hang up on each side, kill one app, cut one network, no answer, both hang up together. Neither side may stay "in call", and the server record must close with the right duration.
- For events, line up both logs by time and look for repeated offer, answer or end messages.

## Booking
- Race: `api_probe.py POST /bookings --as A --json-file b.json --parallel 5 --only-one 201 --name BOOK-05`, then once more with A and B. Read the bookings back: two 201 answers are a bug, and so are two rows after one 201.
- Send a past date, a slot that does not exist and one from another host **directly to the API**. A disabled button is not a rule.
- Set the devices to India and New York. Book the hour next to a daylight-saving change. Store UTC, show local.
- After cancelling, the slot is free again and the partner sees it.

## Payments
- Sandbox only: Play licence testers, or RevenueCat's test store. The account name on the purchase sheet must be the tester's, and the sheet must say it is a test. If it does not, stop.
- The user completes the purchase sheet if it needs a password.
- Compare three states each time: the app, the RevenueCat customer record, and the backend. Test subscriptions renew every few minutes, so expiry can be watched.
- PAY-12: call the premium API with a free account's token. If it answers, the paywall is decoration.
- Compare webhooks arriving twice, late, or for an unknown user, if staging allows.

## Notifications
- Use a Google Play image. Allow the permission on Android 13 and newer.
- App states: foreground, background, and killed with `device.py kill`. After a force-stop nothing arrives, and that is Android's design.
- Tap each notification from each state and check the screen and the content. After logout, send again: nothing may arrive.
- See what was posted: `adb shell dumpsys notification --noredact`. Save only the app's own part.

## Settings
- SET-04 only on a throwaway account created for this test. Then log in again, and check that the profile no longer shows for others and what remains stored.
- An export must hold the person's own data and nobody else's.

## Lists and shop
- Scroll to the end, count, and compare with the API total. Change data on the server while scrolling and look for repeats and gaps.
- Send your own price, a negative quantity and a used coupon to the API. The server must calculate the total.

## Frontend
Go through every screen in the inventory with this short list: loading (`net slow`), empty (new account), error (`net offline`), long text, keyboard open, dark mode, font 2.0, 720x1280, tablet size, Back button. Open every screenshot.

- Overflow shows as yellow and black stripes in debug builds only, but the cut-off content stays in release builds too.
- Accessibility: every tappable thing has a name in `device.py dump`, targets are at least 48 dp, and normal text contrast is at least 4.5 to 1.
- Slow or stuttering screens, rebuild counts and leaks (UI-16, UI-17): `references/performance.md`.
- For state bugs look in the code for `emit` after `close`, `BuildContext` used after `await`, controllers and subscriptions that are never closed, and requests started in `build`. Then prove the effect on the device. Code alone gives a SUSPECTED bug.

## Backend and database
- List the endpoints from the API client in the app, not only from the backend. For each: valid call, no token, other user's id, missing field, wrong type, too long, unknown field.
- Compare the response field by field with the app's model. A field the model needs but the API can leave out is a crash waiting to happen.
- PERF-03: `--repeat 20` for each important read. Give the median and the 95th percentile.
- Slow queries and N+1: use the query log or `EXPLAIN` on staging. Compare the query count for 5 and 50 items.
- Database checks are read-only. Look for duplicates, orphans, missing unique keys and foreign keys, and multi-step writes outside a transaction.

## Automated tests
Save complete output to `evidence/tests/` and record the real result:

```bash
flutter analyze 2>&1 | tee RUN/evidence/tests/analyze.txt
flutter test --coverage 2>&1 | tee RUN/evidence/tests/unit.txt
flutter test integration_test --flavor staging -d emulator-5554 2>&1 | tee RUN/evidence/tests/integration.txt
```

- `audit.py coverage coverage/lcov.info` gives total coverage and the weakest files. Run the backend's own tests too (AUTO-04): look in its `package.json`, `Makefile` or CI file.
- `flutter analyze` fails on mere notices too. `--no-fatal-infos` separates them from real warnings.
- Never skip, delete or loosen a failing test. Decide whether the test or the app is wrong, and say which.
- With `allow_fixes`, add tests in the project's own style (mocktail, bloc_test and so on): first one for each confirmed bug, then for critical paths without any.
- A new test must fail against the bug before it passes with the fix. Otherwise it proves nothing.
