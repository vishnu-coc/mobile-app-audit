# Ledger records

`python3 S/audit.py apply batch.json` takes one object or a list. A batch is saved completely or not at all. Evidence paths are relative to the run folder and must be created during this run.

## Set-up

```json
[
 {"op":"env","app_version":"1.4.0","build":"27","device":"Pixel 8 emulator (two)","os":"Android 16, API 36","commit":"6bdae65","framework":"Flutter 3.x, BLoC","backend":"NestJS, PostgreSQL","tools":"Playwright, adb"},
 {"op":"access","api":true,"db":false,"backend_source":true,"devices":2,"physical_devices":0,"notes":"no database access"},
 {"op":"inventory","module":"AUTH","feature":"Email login with OTP","screens":"LoginScreen, OtpScreen","endpoints":"POST /auth/login","source":"lib/features/auth/"},
 {"op":"module_na","module":"SHOP","reason":"Searched routes, dependencies and API client: no cart or orders."},
 {"op":"case","id":"MATCH-20","module":"MATCH","priority":"high","layers":["ui","api"],"actors":2,"title":"Blocked users never appear"}
]
```

`access` must be true to life: `devices` is the number of devices or sessions really in use. For a module the catalogue lacks, add `module_name` and `category` to its first `case`.

## Results

```json
{"op":"result","case":"AUTH-10","status":"PASS","steps":["Enter test account A","Tap Sign in"],
 "expected":"Home opens, login returns 200 and a token","actual":"Home opened in 1.9 s; POST /auth/login returned 200",
 "layers":["ui","api"],"device":"Pixel 8 emulator, API 36",
 "evidence":["evidence/screens/AUTH-10-home.A.png","evidence/api/AUTH-10.http.json"]}
```

| Status | Meaning | Also needed |
|---|---|---|
| PASS | done, and every needed layer was checked | evidence |
| FAIL | done, and it does not work | `bug` |
| PARTIAL | done, but a layer or side is unverified | `reason` |
| BLOCKED | impossible without something you lack | `reason`, `unblock` |
| NOT_TESTED | attempted, but it could not be done | `reason` and `tried` (what you did, what stopped you), or `"scope":"user"` if the user asked for a smaller test |
| NA | the app has no such thing; it disappears from the report | `reason` |

To leave something out by the owner's decision: `{"op":"exclude","module":"PAY","reason":"...","decided_by":"owner, in chat"}`, or `"cases":["AUTH-03"]`. Only the owner decides this. It leaves the counts, the report names it in one line, and with important cases excluded the result can be no better than "ready with minor fixes".

BLOCKED is for outside accounts and hardware. For a case that a local server can cover, it also needs `tried`.

`layers` lists what you really checked. `actual` states what was seen, not "works". If the database is out of reach, a PASS is allowed but the report marks storage as unverified.

## Bugs

```json
[{"op":"bug","title":"Two users can book the same slot","severity":"critical","module":"BOOK","screen":"ConfirmScreen",
  "device":"API and Pixel 8 emulator","steps":["Send two bookings for one slot at once"],"expected":"One 201, one 409","actual":"Two 201",
  "root_cause":"Check and insert are separate, no unique index (bookings.service.ts:88)","layer":"backend",
  "fix":"Unique index on the active slot, map the violation to 409","files":["bookings.service.ts"],"code":"CREATE UNIQUE INDEX ...","effort":"half a day",
  "evidence":[{"path":"evidence/api/BOOK-05.json","caption":"Two 201 for one slot","excerpt":"statuses: 201, 201"}]},
 {"op":"result","case":"BOOK-05","status":"FAIL","bug":"@last", "...":"..."}]
```

- `@last` is the bug created just before in the same batch. Ids are given out in order.
- `layer`: frontend, backend, integration or infrastructure. `module` may be `SEC`.
- No proof yet? Add `"confidence":"SUSPECTED"`. It is listed apart and not counted, but an open suspected critical or high bug still blocks release until you confirm it or set `NOT_REPRODUCED`.

| Severity | Use for |
|---|---|
| critical | crash in a main flow, security hole, payment failure, data loss, core function unusable |
| high | a major feature, login, calls or matching fails; wrong business rule on the server |
| medium | partly broken, wrong sync, serious usability problem |
| low | small visual defect |
| informational | suggestion |

Judge by the effect on a user, not by how hard the fix is.

## Fix and retest

```json
[{"op":"change","bug":"BUG-003","files":["bookings.service.ts"],"summary":"Unique index and 409","authorized_by":"owner, in chat","tests":"test/booking_race_test.dart"},
 {"op":"result","case":"BOOK-05","status":"PASS","kind":"regression","...":"..."},
 {"op":"bug_update","id":"BUG-003","state":"VERIFIED_FIXED","retest_case":"BOOK-05"}]
```

States: OPEN, FIXED_UNVERIFIED, VERIFIED_FIXED, NOT_REPRODUCED, ACCEPTED_RISK (needs `note`; still counts as open). A bug closes only after a linked case or SEC check passes again. Write a failing test first, then fix, then rerun the neighbours too.

## Security, endpoints, metrics

```json
[{"op":"security","id":"SEC-007","status":"FAIL","bug":"BUG-001","method":"active_test","test":"A requests B's profile","expected":"403 or 404","actual":"200 with B's email",
  "root_cause":"No ownership check","remediation":"Compare owner and token user","regression":"API test for every record route","evidence":["evidence/api/SEC-007.json"]},
 {"op":"security","id":"SEC-010","status":"NOT_VERIFIED","reason":"No access to the user table or auth provider settings"},
 {"op":"endpoint","method":"GET","path":"/slots","status":"PASS","auth":"Bearer","http_status":200,"ms":140,"schema":"matches SlotDto","validation":"bad date gives 400","authorization":"ok","persistence":"n/a","evidence":["evidence/api/slots.json"]},
 {"op":"metric","name":"Cold start, median","value":1240,"unit":"ms","condition":"Pixel 8 emulator","build":"profile","target":"","samples":5,"verdict":"INFO","evidence":["evidence/logs/start.log"]}]
```

For figures from `flutter_perf.mjs` or `device.py perf` do not type them: `{"op":"metric","from":"evidence/perf/PERF-11.frames.json"}`. A before/after proof is `{"op":"optimization","title":"...","change":"...","bug":"BUG-012","kept":true,"from":"evidence/perf/PERF-11-fix.compare.json"}`.

The layer `perf` (PERF-01, 02, 10, 11, 15) means timed in a profile or release build, with the tool's file as evidence. A PASS also needs a physical phone; on an emulator record PARTIAL.

For a load or resilience result, take it straight from `load_test.py`: `{"op":"load","case":"LOAD-03","from":"evidence/load/LOAD-03.json"}`. It reads the verdict, finding and numbers from the file, stores them for the report's "Load and resilience" section, and sets the case PASS or FAIL for you. A FAIL needs a bug first, then link it: `{"op":"load","case":"LOAD-05","bug":"BUG-012","from":"..."}`. The layer `load` (LOAD-01..06) means a `load_test.py` run backs the claim. See `references/load.md`.

`method`: active_test, config_inspection, scan or code_review. Reading code alone never earns a security PASS.
