# Security notes
This project installs **hooks that run code** on your machine and can **install software**. Read before using.

- It edits your Claude Code `settings.json` (backed up with a timestamp first) and adds hooks that run Python on every tool call / prompt / stop.
- `sa tool install` only installs from a built-in allow-list. `sa pkg install` and `sa mcp add` install only packages that pass vetting (age, downloads, repository link, not deprecated); everything else is reported as "needs your approval" with the exact command.
- Vetting reduces risk, it does not eliminate it. MCP servers run with your privileges. Review what you add. Set `web.install_policy` and `web.mcp_policy` to `ask` or `off` in `~/.superagent/config.json` to tighten.
- Web content is treated as untrusted data; prompt injection from web pages is a real risk with any agent.
- The reader-proxy fallback sends public URLs to a third-party service. Disable with `web.reader_fallback: "off"`.
- The guard hook protects the harness files and blocks some dangerous commands. It is a safety net, not a sandbox.
- No telemetry. Logs stay in `~/.superagent/logs/`.

Report vulnerabilities privately via GitHub Security Advisories on this repository.
