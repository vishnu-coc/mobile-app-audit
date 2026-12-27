# Toolchain: OmniRoute, Headroom, Playwright, Maestro

Checked in December 2026 with OmniRoute 3.8.56, Headroom 0.46.0 and Playwright 1.67. These tools change often: if a command fails, trust `--help` over this page.

## What each tool is for

| Tool | Job here | Needed? |
|---|---|---|
| adb and emulator | install, control, logs, screenshots | yes, for any screen test |
| Playwright | drives native and Flutter widgets, WebViews and Chrome on the emulator | main driver |
| Maestro | drives long native flows; fallback when Playwright cannot find or type | optional |
| Headroom | shortens long tool output before it reaches the model, to save tokens | optional |
| OmniRoute | gateway that sends Claude Code's requests to the model providers you configured, with fallback | optional |

The path is: Claude Code -> Headroom (port 8787) -> OmniRoute (port 20128) -> provider.

## Set up

The user runs these in a normal terminal, because Claude Code reads its address only at start-up. A running session cannot reroute itself: give the commands and carry on testing.

```bash
# drivers, in the app project
npm i -D playwright && npx playwright install android
# gateway (Node 22.22.2+ or 24+) and compression (Python 3.11+)
npm i -g omniroute
uv tool install --python 3.13 "headroom-ai[proxy,mcp]"      # or: pip install "headroom-ai[proxy,mcp]"

omniroute serve --daemon --no-open       # then add providers at http://localhost:20128
omniroute health                         # give it about 15 seconds after starting
```

Start the chain. Terminal 1:

```bash
export ANTHROPIC_TARGET_API_URL=http://127.0.0.1:20128   # Headroom forwards to OmniRoute
export OPENAI_TARGET_API_URL=http://127.0.0.1:20128      # otherwise some model lookups go straight to OpenAI
export HEADROOM_CCR_TTL_SECONDS=43200                    # keep originals 12 hours; the default is 30 minutes
export HEADROOM_TELEMETRY=off
headroom proxy --port 8787 --rpm 300                     # the default of 60 requests a minute is low for long audits
```

Terminal 2, in the app project:

```bash
headroom mcp install --agent claude                      # adds headroom_retrieve, which fetches shortened originals
export ANTHROPIC_BASE_URL=http://127.0.0.1:8787          # no /v1 at the end
export ANTHROPIC_AUTH_TOKEN=YOUR_OMNIROUTE_KEY
export CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1
export TEST_A_EMAIL=... TEST_A_PASSWORD=...              # test accounts; never typed in chat
claude
```

PowerShell uses `$env:NAME = "value"` in place of `export NAME=value`.

Check with `preflight.py`: "headroom up -> http://127.0.0.1:20128; omniroute up; this session: http://127.0.0.1:8787". `headroom doctor` and `omniroute doctor` explain problems. Undo with `headroom mcp uninstall`, `omniroute stop` and a shell without these variables.

- Only OmniRoute: `omniroute launch` starts Claude Code through it. Only Headroom: `headroom wrap claude`.
- "Ambiguous model" from OmniRoute: choose an id with a provider prefix, for example from `omniroute models`.
- Headroom downloads a model on first use. Until then it passes text through unshortened, which is harmless.
- OmniRoute can compress too. Leave that off when Headroom is in front, so output is not shortened twice.

## Two things to tell the user before switching the gateway on

1. **Code and logs go to whichever provider OmniRoute picks.** For a private or client app, allow only providers whose data terms the user accepts, and do not use an "any free model" route.
2. **Use provider API keys.** Routing a personal chat subscription through a gateway may break that provider's terms; the user should check.

## Which model for which work

Map models in OmniRoute, or with `ANTHROPIC_DEFAULT_HAIKU_MODEL`, `ANTHROPIC_DEFAULT_SONNET_MODEL` and `ANTHROPIC_DEFAULT_OPUS_MODEL`.

| Work | Model strength |
|---|---|
| Summarising logs, listing endpoints, writing step files | small and cheap |
| Running modules, reading screenshots (needs image input) | medium |
| Root cause, security checks, judging evidence, final review | strongest available |

If the model changes in the middle of a run, for example after a fallback, reread `SKILL.md` and `audit.py status`. A weaker model must not close critical cases alone: have the strongest one recheck them.

## Accuracy with Headroom on

- The scripts here write full results to disk and print only a short summary, so little needs shortening in the first place.
- Text with a marker or a "retrieve" hint is not complete. Get the original with `headroom_retrieve`, or read the evidence file in parts.
- "No errors found" may never rest on shortened output. Search the file itself: `device.py logs-stop` does that.
- For a security phase you can turn shortening off: `headroom proxy --no-optimize`, or `--protect-tool-results Bash`.
