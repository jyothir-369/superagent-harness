# superagent-harness

A local-only harness that makes a coding agent finish what it starts: **verify, recover, research, and stop pretending it's done.**

It wraps [Claude Code](https://code.claude.com/) using its documented extension points (CLAUDE.md, skills, hooks, settings) plus a small cross-platform CLI called `sa`. It was built and used day-to-day on Windows + PowerShell 7 with Claude Code routed through a local gateway to free OpenRouter models, a setup where agents tend to quit early, report false blockers, fail on shell syntax, and can't use the web.

> **Not a model upgrade.** It does not make a weak model smarter. It removes the failure modes around the model: giving up, trusting its own "done", wrong-shell commands, missing tools, blocked web access, wasted waiting.
> Not affiliated with or endorsed by Anthropic or OpenAI.

## Why this exists
Running an agent on a free or weaker model through a router showed the same problems again and again:

| Observed failure | What the harness does |
|---|---|
| Declares "blocked" on things it could fix (a service not running, a failing test) | Classifies every obstacle (A fixable / B needs authorization / C needs a human decision / D external) and requires evidence before reporting a blocker |
| Says "done" without proof | The harness runs your done-checks itself; a Stop hook refuses to finish while they fail |
| `VAR=x cmd` breaks on Windows | `sa exec` translates command dialects (bash / cmd / PowerShell) |
| Missing or old CLIs (docker, supabase, render, gh...) | `sa cli` maps any CLI from its own `--help`; `sa tool install` installs from an allow-list |
| Built-in web search/fetch returns empty, 403, 404 | `sa web search` + `sa fetch` with fallbacks (browser headers, Wayback, local headless browser, reader) |
| Needs a tool or MCP server | `sa find` -> `sa vet` -> `sa pkg install` / `sa mcp add`, only if vetted |
| Hooks that fire on stale state and nag | Hooks are scoped: silent unless an active task exists and the turn actually did work |
| Iterations take an hour | Staged parallel checks, short jittered backoff + model fallback, auto-planning, optional race mode, `sa perf` to find the real bottleneck |

## How it works
```
 your prompt
    |
    v
 UserPromptSubmit hook --> adds facts: images / URLs / service CLIs / research needed (silent for "hi")
 SessionStart hook ------> machine facts: OS, shells, tools + versions, package managers, WSL
    |
    v
 Claude Code  <---- CLAUDE.md -> SUPERAGENT.md (roles + responsibilities, project-independent)
    |   \--- skills (shell fluency, service CLIs, web research, images, diagnose, ...)
    |   \--- `sa` CLI: exec | cli | tool | web | fetch | find | vet | pkg | mcp | image | read | batch | perf
    v
 PreToolUse guard hook --> protects the harness and settings; blocks dangerous commands
 Stop gate hook --------> only for an ACTIVE task: re-runs your checks, blocks "done" if they fail (bounded: releases after 3 blocks)

 Optional strict mode:  sa new "goal" --check "[1] fast check" --check "[2] slow check"   then   sa run
    plan -> work -> verify (staged, parallel) -> auto-heal -> strategy change / race -> escalate with evidence
```
Design rules: **capabilities, not scripts** (nothing project-specific lives in the harness), **verify, don't trust**, **bounded autonomy** (hard limits, vetted installs, typed blockers), **measure** (`sa perf`).

## Quick start
Requires Python 3 (CI runs 3.12) and Claude Code.

**Windows (PowerShell)**
```powershell
python .\install_superagent.py
# if you launch Claude with a custom profile folder, set it first so the harness installs there:
#   $env:CLAUDE_CONFIG_DIR="$HOME\.claude\profiles\my-profile"
$env:Path += ";$HOME\.superagent\bin"   # current session (new terminals pick it up automatically)
sa doctor
sa launch        # starts Claude Code with speed-friendly settings
```
**macOS / Linux**
```bash
python3 install_superagent.py
export PATH="$HOME/.superagent/bin:$PATH"
sa doctor
```
Restart Claude Code after installing so the hooks load. Uninstall: `python install_superagent.py --uninstall`. Your existing `settings.json` is backed up first.

## Commands
| Command | Purpose |
|---|---|
| `sa discover` / `sa exec "<cmd>"` | Machine facts; run a command in the right shell dialect |
| `sa cli list\|status\|map <svc>` | Learn and check service CLIs (docker, supabase, render, gh, aws, az, ...) from their own help |
| `sa tool install\|upgrade <name>` | Allow-listed installs (winget / scoop / choco / apt / brew / npm) |
| `sa web search "<q>"`, `sa fetch <url>` | Web access that does not depend on the agent's built-in tools |
| `sa find cli\|npm\|github\|mcp <q>`, `sa vet npm\|pypi <name>` | Discover and vet resources before installing |
| `sa pkg install ...`, `sa mcp add <name> -- npx -y <pkg>` | Install only if vetted; otherwise report exactly what the user must approve |
| `sa image <path> "<question>"` | File facts + OCR (if tesseract) + a vision model if you configure one |
| `sa read`, `sa batch` | Fewer round trips: many file reads / parallel commands in one call |
| `sa new`, `sa run`, `sa off`, `sa status` | Strict, verified task mode |
| `sa perf` | Where the time actually goes (model waits vs. checks vs. rate limits) |
| `sa bench [model ...]` | Measure real answer latency of candidate models through *your* gateway, to pick the fastest |
| `sa launch` | Start Claude Code with speed settings |

Search quality: set `BRAVE_API_KEY` (Brave Search API) or `web.searxng_url` in `~/.superagent/config.json`. Keyless search can be blocked.

## Version history
Each version came from a real failure observed while using the previous one. See [CHANGELOG.md](CHANGELOG.md).
`install_superagent.py` at the repo root is the latest (v6); all versions are in [`versions/`](versions/).

## What it changes on your machine
`~/.superagent/` (the harness, logs, cache) and, in your Claude Code config folder: `CLAUDE.md` (one import line), `SUPERAGENT.md`, `skills/`, and `settings.json` (4 hooks + a few allow rules). On Windows it adds `~/.superagent/bin` to your user PATH. Nothing is sent anywhere by the harness itself, except explicit web commands. See [SECURITY.md](SECURITY.md).

## Honest limits
- Doesn't raise model intelligence; hard reasoning stays model-limited.
- Can't remove real blockers (credentials, admin rights, human decisions). It turns them into precise, typed requests.
- Developed on Windows; CI runs a smoke test on Windows, macOS and Linux. Parts that depend on third-party services (real search engines, Wayback, reader proxy, headless Edge/Chrome, the MCP registry) were developed against mocks and need real-world feedback.
- Claude Code-specific pieces: hooks, skills, CLAUDE.md. The `sa` CLI works with any agent that can run shell commands. See [`integrations/codex`](integrations/codex/AGENTS.md) (experimental, untested).

## Contributing
Issues and PRs welcome, especially: failure reports from other setups, other OS/shell combinations, other agent integrations. Please include `sa doctor` and `sa perf` output.

## License
MIT. See [LICENSE](LICENSE).
