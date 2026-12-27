# Flutter performance: measure, find the cause, fix, prove it

Contents: The two builds, Emulator or phone, The six steps, Performance overlay, DevTools, Symptom to fix, Memory, start-up and size, Recording, Other frameworks

## The two builds

| Build | Use it for | Never use it for |
|---|---|---|
| **Debug** `flutter run --debug` | all functional testing (hot reload, asserts, overflow stripes, network reading) and *finding causes*: rebuild counts, repaint rainbow, oversized images | any speed number |
| **Profile** `flutter run --profile` | every speed number, performance overlay, CPU profile, before/after comparison | functional PASS on its own |
| Release | final smoke test, app size, secret scan | measuring: no tools can connect |

Debug mode is slow on purpose (asserts, compiling while running), so a janky debug app may be perfectly fine and a debug number misleads the user. The ledger refuses a speed PASS or FAIL from a debug build.

```bash
# functional phases: leave this running in the background
flutter run --debug   --flavor staging -d emulator-5554 --vmservice-out-file RUN/.vm
# performance phase: stop the debug run first, because both builds use the same app id
flutter run --profile --flavor staging -d emulator-5554 --vmservice-out-file RUN/.vm
node S/flutter_perf.mjs info --vm RUN/.vm        # must say "build": "profile"
```

Drop `--flavor` if the app has none. If the file does not appear, copy the "Dart VM Service" address from the output and pass it to `--vm`. Restarting the app from the launcher or with `{"launch":"cold"}` breaks this connection: use `{"launch":"warm"}`, or start `flutter run` again. Never touch the profile build's API address: it must be staging too.

## Emulator or phone

Flutter's own guidance is to judge performance on a physical phone, ideally the slowest one real users have, because emulator hardware is different. Some Flutter pages say profile mode is unavailable on emulators. On a 64-bit Android emulator the tool usually accepts it; iOS simulators do not. So:

- **Emulator:** good for finding causes and for "is it better than before?" on the same emulator. Record PERF-01, 02, 10, 11 and 15 as PARTIAL, "measured on an emulator only".
- **Phone:** required for a PASS. Ask once for one. With the owner's yes add `--allow-physical` to `device.py`, and set `physical_devices` in `access`.
- If profile mode will not start on the emulator, say so, do the debug steps, and mark the timing cases BLOCKED. Do not fall back to debug numbers.

## The six steps

**1. Choose the interactions.** Take the busiest three to six from the inventory: longest list, chat history, opening the heaviest screen, main tab change, biggest animation, typing in a search field. Fill the test account with realistic data, because ten rows never lag.

**2. Read the code for suspects.** Search `lib/` for the patterns in the table below. A suspect is not a finding until step 3 or 4 shows the effect.

**3. Debug build: find causes.**

```bash
node S/flutter_perf.mjs rebuilds --vm RUN/.vm --run RUN --name UI-16-chat -- python3 S/device.py scroll --times 6
node S/flutter_perf.mjs toggle invertOversizedImages on --vm RUN/.vm   # images decoded too big appear upside down, colours inverted
node S/flutter_perf.mjs toggle repaintRainbow on --vm RUN/.vm          # areas that repaint change border colour
python3 S/device.py shot PERF-17-images
node S/flutter_perf.mjs reset --vm RUN/.vm                             # always, or later screenshots are spoiled
```

**4. Profile build: measure.** Everything after `--` is the interaction. It runs five times by default, because one run says nothing: identical builds differ from run to run. Use at least 200 frames a run (more `--times`), or the 99th percentile is a single frame.

```bash
node S/flutter_perf.mjs record --vm RUN/.vm --run RUN --name PERF-11-list --serial emulator-5554 --cpu -- python3 S/device.py scroll --times 12
node S/flutter_perf.mjs record --vm RUN/.vm --run RUN --name PERF-02-open-chat --serial emulator-5554 -- node S/pw_android.mjs open_chat.json --run RUN --name PERF-02 --device A=emulator-5554
```

It prints janky frames, UI and raster thread times (50th, 90th, 99th percentile, worst), the thread to blame, and the functions using the CPU. Prefer `device.py scroll` for frame figures: Playwright and Maestro switch on the accessibility tree, which adds work. Compare only runs made with the same command.

**5. Fix one thing at a time.** Without `allow_fixes`, file the bug with the exact change. With it: baseline, one change, new profile build, same `record`, then

```bash
node S/flutter_perf.mjs compare RUN/evidence/perf/PERF-11-list.frames.json RUN/evidence/perf/PERF-11-list-2.frames.json --run RUN --name PERF-11-fix
```

"no clear change" means undo the edit, however sensible it looks. Optimizations that do not measure only make code harder to read. Rerun the functional case of that screen in the debug build afterwards.

**6. Record** the figures, the optimizations and the cases (see Recording).

## Performance overlay

```bash
node S/flutter_perf.mjs overlay on --vm RUN/.vm
python3 S/device.py scroll --times 8 && python3 S/device.py shot PERF-10-overlay-chat
node S/flutter_perf.mjs overlay off --vm RUN/.vm
```

Pressing `P` in the `flutter run` terminal does the same. Open the screenshot and read the two graphs:

- **Top: raster (GPU) thread. Bottom: UI thread.** Each shows the last 300 frames; the white lines are 16 ms apart.
- A red bar is a frame over budget. Red at the bottom: Dart code is too slow. Red at the top: the picture is too expensive. Red in both: start with the UI thread.

Take one overlay screenshot for each key screen in the profile build. The overlay also opens in debug, but its bars are not meaningful there. It is a picture for people; the figures come from `record`.

## DevTools

`flutter_perf.mjs` reads the same live data as DevTools, in a form that can be stored as evidence. DevTools itself draws on a canvas, so do not try to click through it with Playwright. Give the user the DevTools link that `flutter run` prints when they want to look themselves, and say what to open:

| DevTools page | Look for |
|---|---|
| Performance, Flutter frames | red frames; choose one and read "Frame analysis" |
| Performance, enhance tracing | track builds, layouts, paints: which widget costs the time. Adds overhead, so switch off before measuring |
| Performance, more debugging options | switch off clip, opacity or shape layers: if the jank goes, that effect is the cause |
| CPU profiler | functions with high self time |
| Memory | snapshots before and after opening and closing a screen |
| App size tool | the file from `--analyze-size` |

## Symptom to fix

| Sign | Look in code for | Usual fix |
|---|---|---|
| UI thread slow, long list | `ListView(children:`, `Column` in `SingleChildScrollView`, `shrinkWrap: true` | `ListView.builder` or slivers, `itemExtent` or `prototypeItem` |
| Many rebuilds per frame | `setState` high in the tree, `BlocBuilder` around a whole screen, `context.watch` at the top, `MediaQuery.of` | smaller widgets, `const`, `BlocSelector` or `buildWhen`, `context.select`, `MediaQuery.sizeOf` |
| Rebuilds during an animation | `AnimatedBuilder` or `ListenableBuilder` without `child` | pass the unchanging part as `child` |
| Work inside `build` | sorting, `jsonDecode`, `DateFormat(` or `RegExp(` created in `build`, a future created in `FutureBuilder` | compute once in the cubit or `initState`; keep the future in a field |
| One long freeze | large JSON, image or database work on the main isolate | `compute` or `Isolate.run` |
| Raster thread slow | `Opacity` around big areas or animated, `ShaderMask`, `BackdropFilter`, `Clip.antiAliasWithSaveLayer`, large blurred shadows | a semi-transparent colour, `FadeTransition` or `AnimatedOpacity`, `borderRadius` on the decoration, a smaller blur area |
| Static picture repainted with a moving one | spinner, chart or map next to static content | `RepaintBoundary` around the moving part. Measure it: too many cost memory |
| Images | `Image.network` without a size limit, photos in small avatars | `cacheWidth`, a resized version from the server, a cached image package |
| Slow layout | `IntrinsicHeight`, `IntrinsicWidth`, tables in lists | fixed sizes |
| Slow start | many `await`s before `runApp`, SDKs started at once | show the first frame, then start what is not needed yet |
| Grows with time | missing `dispose`, `cancel`, `close` | release controllers, subscriptions, timers, sockets, WebRTC renderers |

`flutter analyze` already reports missing `const` when the lint is on. Adding `const` everywhere is tidy but rarely a visible gain, so do not sell it as an optimization.

## Memory, start-up and size

- **Leaks (UI-17):** write a step file that opens and closes one screen, then
  `node S/flutter_perf.mjs leak --vm RUN/.vm --run RUN --name UI-17-chat --times 8 -- node S/pw_android.mjs chat_open_close.json --run RUN --name UI-17 --device A=emulator-5554`.
  A class growing by one per round, such as `_ChatScreenState`, points at the leak. Check chat, calls, video, maps and long lists. Growth of the shared image cache up to its limit is normal.
- **Start-up (PERF-01):** `device.py perf PERF-01` with the profile build. For the time to the first frame add `flutter run --profile --trace-startup`, which writes `build/start_up_info.json`: copy it to the evidence folder.
- **Size (PERF-19):** `flutter build appbundle --analyze-size --target-platform android-arm64` prints the breakdown. Look for unused assets, uncompressed images and fonts, and packages used for one function.
- **Repeatable test:** for the most important list, offer an integration test with `traceAction`, run by `flutter drive --profile --no-dds --driver=test_driver/perf_driver.dart --target=integration_test/scroll_test.dart`. It catches later slowdowns.

## Recording

```json
[{"op":"metric","from":"evidence/perf/PERF-11-list.frames.json"},
 {"op":"optimization","title":"Chat history scroll","change":"ListView.builder in place of a Column; cacheWidth on avatars.","bug":"BUG-012","kept":true,"from":"evidence/perf/PERF-11-fix.compare.json"},
 {"op":"result","case":"PERF-11","status":"PARTIAL","reason":"Measured on an emulator only.","steps":["12 flings in chat history, 5 runs, profile build"],
  "expected":"1 percent janky frames or fewer","actual":"2 percent janky, raster thread, after the fix; 20 percent before",
  "layers":["ui","perf"],"device":"Pixel 8 emulator, 60 Hz","evidence":["evidence/perf/PERF-11-list-2.frames.json","evidence/screens/PERF-10-overlay-chat.png"]}]
```

`from` copies the figures from the tool's file, so nobody retypes them. The default target is that no more than 1 percent of frames are janky and that the 99th percentile stays inside one frame (16.7 ms at 60 Hz, 8.3 ms at 120 Hz). It is this skill's working target and can be changed with `--jank-limit`; tell the user which one you used.

Severity: a freeze over 0.7 s in a main flow is high; clearly visible stutter in a main list is medium; a leak that ends in a crash or a dropped call is high. If you saw it on an emulator only, record the bug as SUSPECTED unless the cause is proven in the code or by rebuild counts.

## Other frameworks

`flutter_perf.mjs` is for Flutter. For React Native, native Android and Capacitor use `device.py perf` on a release build: its frame figures are valid there. The two builds, one change at a time, and before/after rules apply just the same.
