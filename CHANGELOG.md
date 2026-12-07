# Changelog
Each version fixes failures seen in real use of the previous one.

## v6 "Velocity+Web"
- **Problem:** the agent's built-in WebSearch returned nothing behind a router, and WebFetch got 403/404 from bot-blocking sites.
- Added `web.py`: `sa web search` (Brave -> SearXNG -> DuckDuckGo -> Wikipedia), `sa fetch` with fallbacks (browser headers -> Wayback -> local headless browser -> reader proxy), `sa find`, `sa vet`, `sa pkg install`, `sa mcp add` (installs only when vetted), per-prompt research nudge, `web-research` skill, researcher role.
- `sa launch` applies speed-friendly environment settings; UTF-8-safe console output.

## v5 "Velocity"
- **Problem:** iterations took an hour or more.
- Auto planning (skip the planner when evidence exists), time budget, hedged read-only calls, per-role timeouts, deterministic diagnosis, `sa read`, `sa batch`, `sa bench` (measures candidate-model latency through your gateway).

## v4 "Turbo"
- **Problem:** long waits after rate limits; checks ran one by one; no visibility into where time went.
- `sa perf`, short jittered backoff with immediate model fallback, staged parallel checks (`[1]`, `[2]`), warm environment (`--ready/--setup`), optional race mode using git worktrees, honors `CLAUDE_CONFIG_DIR`.

## v3
- **Problem:** the Stop hook nagged on a stale task file; `VAR=x cmd` failed on Windows; `sa` wasn't on PATH; harness text had become project-specific.
- Generic roles-and-responsibilities contract; scoped hooks (active task + turn did work + expiry + bounded blocks); SessionStart and UserPromptSubmit context injection; shell-dialect translation; service-CLI atlas; image understanding; automatic PATH on Windows.

## v2
- **Problem:** the agent gave up when a tool was missing or the shell couldn't do something.
- Environment discovery, allow-listed tool install/upgrade, docs access, plan-first loop, strategy change after repeated failure, auto-heal of missing *declared* dependencies.

## v1
- Verify-and-retry loop (`sa run`), guard hook, stop gate, core rules and skills.
