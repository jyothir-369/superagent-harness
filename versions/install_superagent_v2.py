#!/usr/bin/env python3
"""
Super Agent harness v2 (local-only, user-level, safe to re-run).

Installs into ~/.superagent (harness) and ~/.claude (global rules, skills, hooks).
Does NOT touch your model/provider/router settings.

  python install_superagent_v2.py               install / update
  python install_superagent_v2.py --allow-wsl   also pre-approve `wsl ...` commands (Ubuntu access)
  python install_superagent_v2.py --uninstall
"""
import json, shutil, stat, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
SA = HOME / ".superagent"
CL = HOME / ".claude"
PY = sys.executable
M1, M2 = "<!-- SUPERAGENT:START -->", "<!-- SUPERAGENT:END -->"
ALLOW = ["Bash(git status*)", "Bash(git diff*)", "Bash(git log*)", "Bash(pytest*)",
         "Bash(python -m pytest*)", "Bash(npm test*)", "Bash(npm run *)", "Bash(sa *)"]

F = {}
F["VERSION"] = "2.0"
F["config.json"] = json.dumps({
    "claude_args": ["--permission-mode", "dontAsk"],
    "default_attempts": 8,
    "backoff_seconds": [0, 60, 180, 600],
    "role_models": {},
}, indent=2)

# =====================================================================  toolkit
F["toolkit.py"] = r'''
"""Deterministic capabilities the model can call: discover, install/upgrade tools, read docs, auto-heal."""
import hashlib, html.parser, os, platform, re, shutil, subprocess, sys, time, urllib.request
from pathlib import Path

SA = Path(__file__).resolve().parent
IS_WIN = os.name == "nt"
CACHE = SA / "cache"
CHANGES = SA / "logs" / "changes.log"
NOW = lambda: time.strftime("%Y-%m-%d %H:%M:%S")

PROBES = ["git", "python", "python3", "pip", "node", "npm", "pnpm", "yarn", "docker", "psql", "pg_ctl",
          "initdb", "postgres", "gh", "az", "aws", "gcloud", "kubectl", "terraform", "curl", "wget", "pwsh",
          "powershell", "wsl", "go", "cargo", "rustc", "java", "mvn", "dotnet", "make", "redis-server",
          "sqlite3", "jq", "ssh", "pytest"]
PMS = ["winget", "choco", "scoop", "apt-get", "brew", "dnf", "pacman", "pip", "npm"]
VERSION_CMDS = {"powershell": 'powershell -NoProfile -Command "$PSVersionTable.PSVersion.ToString()"',
                "wsl": "wsl --version", "go": "go version", "java": "java -version"}

CATALOG = {  # allow-list: the agent may only install these (prevents hallucinated / typosquatted installs)
    "git": {"winget": "Git.Git", "scoop": "git", "choco": "git", "apt-get": "git", "brew": "git"},
    "node": {"winget": "OpenJS.NodeJS.LTS", "scoop": "nodejs-lts", "choco": "nodejs-lts", "apt-get": "nodejs", "brew": "node"},
    "python": {"winget": "Python.Python.3.12", "scoop": "python", "choco": "python", "apt-get": "python3", "brew": "python"},
    "pwsh": {"winget": "Microsoft.PowerShell", "scoop": "pwsh", "choco": "powershell-core", "brew": "powershell"},
    "postgres": {"winget": "PostgreSQL.PostgreSQL.16", "scoop": "postgresql", "choco": "postgresql", "apt-get": "postgresql", "brew": "postgresql@16"},
    "docker": {"winget": "Docker.DockerDesktop", "choco": "docker-desktop", "brew": "docker"},
    "gh": {"winget": "GitHub.cli", "scoop": "gh", "choco": "gh", "apt-get": "gh", "brew": "gh"},
    "jq": {"winget": "jqlang.jq", "scoop": "jq", "choco": "jq", "apt-get": "jq", "brew": "jq"},
    "curl": {"winget": "cURL.cURL", "scoop": "curl", "choco": "curl", "apt-get": "curl", "brew": "curl"},
    "wget": {"scoop": "wget", "choco": "wget", "apt-get": "wget", "brew": "wget"},
    "go": {"winget": "GoLang.Go", "scoop": "go", "choco": "golang", "apt-get": "golang-go", "brew": "go"},
    "sqlite3": {"winget": "SQLite.SQLite", "scoop": "sqlite", "choco": "sqlite", "apt-get": "sqlite3", "brew": "sqlite"},
    "redis-server": {"scoop": "redis", "choco": "redis-64", "apt-get": "redis-server", "brew": "redis"},
    "make": {"scoop": "make", "choco": "make", "apt-get": "make", "brew": "make"},
}
ALIAS = {"psql": "postgres", "pg_ctl": "postgres", "initdb": "postgres", "postgresql": "postgres",
         "powershell": "pwsh", "python3": "python", "pip": "python", "npm": "node", "nodejs": "node",
         "npx": "node", "redis": "redis-server"}
BINS = {"node": ["node"], "python": ["python", "python3"], "postgres": ["psql", "pg_ctl"], "pwsh": ["pwsh"]}
TEMPL = {
    "winget": {"install": "winget install --id {id} -e --silent --accept-package-agreements --accept-source-agreements",
               "upgrade": "winget upgrade --id {id} -e --silent --accept-package-agreements --accept-source-agreements"},
    "scoop": {"install": "scoop install {id}", "upgrade": "scoop update {id}"},
    "choco": {"install": "choco install {id} -y", "upgrade": "choco upgrade {id} -y"},
    "apt-get": {"install": "apt-get install -y {id}", "upgrade": "apt-get install -y --only-upgrade {id}"},
    "brew": {"install": "brew install {id}", "upgrade": "brew upgrade {id}"},
}


def run(cmd, timeout=60, cwd=None):
    try:
        p = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True, timeout=timeout, errors="replace")
        return p.returncode, ((p.stdout or "") + (p.stderr or "")).replace("\x00", "")
    except subprocess.TimeoutExpired:
        return 124, "TIMEOUT after %ss" % timeout
    except Exception as e:
        return 1, str(e)


def log_change(line):
    CHANGES.parent.mkdir(exist_ok=True)
    with open(CHANGES, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def refresh_path():
    """After installing a tool on Windows, pick up the new PATH without opening a new terminal."""
    if not IS_WIN:
        return
    try:
        import winreg
        parts = []
        for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                          (winreg.HKEY_CURRENT_USER, "Environment")):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    v, _ = winreg.QueryValueEx(k, "Path")
                    parts.append(os.path.expandvars(v))
            except OSError:
                pass
        seen, out = set(), []
        for p in os.pathsep.join(parts + [os.environ.get("PATH", "")]).split(os.pathsep):
            if p and p.lower() not in seen:
                seen.add(p.lower())
                out.append(p)
        os.environ["PATH"] = os.pathsep.join(out)
    except Exception:
        pass


def is_admin():
    try:
        if IS_WIN:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        return os.geteuid() == 0
    except Exception:
        return False


def version_of(t):
    if not shutil.which(t):
        return None
    rc, out = run(VERSION_CMDS.get(t, t + " --version"), 15)
    line = next((l.strip() for l in out.splitlines() if l.strip()), "")
    return line[:100] or "found"


def discover(cwd=None):
    refresh_path()
    cwd = Path(cwd or Path.cwd())
    tools = {t: version_of(t) for t in PROBES}
    wsl = []
    if IS_WIN and shutil.which("wsl"):
        rc, out = run("wsl -l -q", 15)
        wsl = [l.strip() for l in out.splitlines() if l.strip()]
    files = [f for f in ("package.json", "requirements.txt", "pyproject.toml", "Pipfile", "go.mod", "Cargo.toml",
                         "pom.xml", "docker-compose.yml", "Dockerfile", "Makefile", ".env.example", "README.md")
             if (cwd / f).exists()]
    return {"time": NOW(), "os": platform.platform(), "shell": os.environ.get("COMSPEC") or os.environ.get("SHELL"),
            "python": sys.version.split()[0], "admin": is_admin(),
            "package_managers": [p for p in PMS if shutil.which(p)], "wsl_distros": wsl,
            "tools_found": {k: v for k, v in tools.items() if v}, "tools_missing": [k for k, v in tools.items() if not v],
            "cwd": str(cwd), "project_files": files}


def env_markdown(i):
    L = ["# Environment (auto-discovered by the harness - trust this over memory)", "",
         "- OS: %s" % i["os"], "- Shell: %s" % i["shell"], "- Admin rights: %s" % i["admin"],
         "- Package managers: %s" % (", ".join(i["package_managers"]) or "NONE FOUND"),
         "- WSL distros: %s" % (", ".join(i["wsl_distros"]) or "none"),
         "- Project dir: %s" % i["cwd"], "- Project files: %s" % (", ".join(i["project_files"]) or "none"), "",
         "## Installed tools"] + ["- %s: %s" % (k, v) for k, v in i["tools_found"].items()] + \
        ["", "## Not installed", ", ".join(i["tools_missing"]), "",
         "Install/upgrade (allow-listed): `sa tool install <name>` / `sa tool upgrade <name>`; names: %s" % ", ".join(sorted(CATALOG)),
         "Learn a tool: `sa help <tool> [subcommand]`.  Read docs: `sa fetch <url>`."]
    return "\n".join(L)


def pm_order():
    if IS_WIN:
        return [p for p in ("winget", "scoop", "choco") if shutil.which(p)]
    if platform.system() == "Darwin":
        return [p for p in ("brew",) if shutil.which(p)]
    return [p for p in ("apt-get", "brew") if shutil.which(p)]


def install_tool(name, mode="install", dry=False):
    refresh_path()
    key = ALIAS.get(name.lower(), name.lower())
    if key not in CATALOG:
        return False, "'%s' is not in the install catalog (%s)" % (name, ", ".join(sorted(CATALOG)))
    bins = BINS.get(key, [key])
    if mode == "install" and any(shutil.which(b) for b in bins):
        return True, "already installed"
    errs = []
    for pm in pm_order():
        pid = CATALOG[key].get(pm)
        if not pid:
            continue
        cmd = TEMPL[pm][mode].format(id=pid)
        if pm == "apt-get" and not is_admin():
            cmd = "sudo -n " + cmd
        if dry:
            return True, "DRY RUN: would run: " + cmd
        rc, out = run(cmd, 1800)
        log_change("%s | %s | rc=%s" % (NOW(), cmd, rc))
        refresh_path()
        if rc == 0 and (mode == "upgrade" or any(shutil.which(b) for b in bins)):
            return True, "%s ok via %s (a new terminal may be needed for PATH)" % (mode, pm)
        errs.append("%s rc=%s: %s" % (pm, rc, out.strip()[-200:]))
    if not pm_order():
        errs.append("no supported package manager found")
    return False, " | ".join(errs) + " | likely needs admin approval or a manual install"


SAFE = re.compile(r"^[A-Za-z0-9._:/+-]+$")


def learn_help(tokens, limit=6000):
    """Read the tool's OWN help text (ground truth) instead of guessing flags."""
    if not tokens or not all(SAFE.match(t) for t in tokens):
        return "refused: unsafe tool name"
    if not shutil.which(tokens[0]):
        return "'%s' is not installed. Try: sa tool install %s" % (tokens[0], tokens[0])
    base = " ".join(tokens)
    tries = [base + " --help", base + " -h", tokens[0] + " help " + " ".join(tokens[1:])]
    if not IS_WIN:
        tries.append("man -P cat " + tokens[0])
    text = ""
    for t in tries:
        rc, out = run(t.strip(), 20)
        if len(out.strip()) > 40:
            text = out
            break
    if not text:
        return "no help text could be obtained for: " + base
    CACHE.mkdir(exist_ok=True)
    p = CACHE / ("help_" + re.sub(r"\W+", "_", base) + ".txt")
    p.write_text(text, encoding="utf-8")
    note = "\n...[truncated; full text: %s]" % p if len(text) > limit else ""
    return text[:limit] + note


class _Text(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.o, self.skip = [], 0

    def handle_starttag(self, t, a):
        if t in ("script", "style", "noscript"):
            self.skip += 1

    def handle_endtag(self, t):
        if t in ("script", "style", "noscript") and self.skip:
            self.skip -= 1
        if t in ("p", "div", "li", "h1", "h2", "h3", "h4", "tr", "pre", "br"):
            self.o.append("\n")

    def handle_data(self, d):
        if not self.skip:
            self.o.append(d)


def fetch_url(url, offset=0, limit=8000):
    if not re.match(r"^https?://", url):
        return "refused: only http(s) URLs"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "superagent-docs/2.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read(2_000_000).decode("utf-8", "replace")
            ctype = r.headers.get("Content-Type", "")
    except Exception as e:
        return "fetch failed: %s" % e
    if "html" in ctype or raw.lstrip().lower().startswith(("<!doctype", "<html")):
        p = _Text()
        p.feed(raw)
        raw = "".join(p.o)
    raw = re.sub(r"\n\s*\n+", "\n\n", raw).strip()
    CACHE.mkdir(exist_ok=True)
    (CACHE / ("doc_" + hashlib.md5(url.encode()).hexdigest()[:10] + ".txt")).write_text(raw, encoding="utf-8")
    chunk = raw[offset:offset + limit]
    more = "\n...[%d more chars: run again with offset %d]" % (len(raw) - offset - limit, offset + limit) if len(raw) > offset + limit else ""
    return chunk + more


MISSING = [r"'([\w.+-]+)' is not recognized as", r"The term '([\w.+-]+)' is not recognized",
           r"(?:bash|sh|zsh): (?:line \d+: )?([\w.+-]+): command not found", r"^([\w.+-]+): command not found"]
_done = set()


def autofix(output, cwd, dry=False):
    """Deterministic repair of the most common environment failures. Only installs allow-listed tools or
    dependencies ALREADY DECLARED by the project - never guesses package names."""
    acts, cwd = [], Path(cwd)
    names = []
    for pat in MISSING:
        for m in re.finditer(pat, output, re.M):
            if m.group(1) not in names:
                names.append(m.group(1))
    for n in names:
        key = ALIAS.get(n.lower(), n.lower())
        if "cmd:" + key in _done:
            continue
        _done.add("cmd:" + key)
        if key in CATALOG:
            ok, msg = install_tool(key, dry=dry)
            acts.append("install %s -> %s: %s" % (key, "OK" if ok else "FAILED", msg[:240]))
        else:
            acts.append("command '%s' is not in the install catalog: use `sa help`/`sa fetch` to find the right tool, or ask the human" % n)
    for m in re.finditer(r"No module named '?([\w.]+)'?", output):
        root = m.group(1).split(".")[0]
        if "py:" + root in _done:
            continue
        _done.add("py:" + root)
        req = cwd / "requirements.txt"
        txt = req.read_text(errors="replace").lower().replace("_", "-") if req.exists() else ""
        py = shutil.which("python") or shutil.which("python3")
        if py and root.lower().replace("_", "-") in txt:
            cmd = '"%s" -m pip install -r requirements.txt' % py
            if dry:
                acts.append("DRY RUN: " + cmd)
            else:
                rc, out = run(cmd, 1800, cwd)
                log_change("%s | %s | rc=%s" % (NOW(), cmd, rc))
                acts.append("pip install -r requirements.txt (declared dep '%s') -> rc=%s" % (root, rc))
        else:
            acts.append("python module '%s' is NOT declared in requirements.txt: do not guess a package name; check code/docs" % root)
    for m in re.finditer(r"Cannot find module '([^']+)'", output):
        name = m.group(1)
        if name.startswith((".", "/")) or "node:" + name in _done:
            continue
        _done.add("node:" + name)
        base = "/".join(name.split("/")[:2]) if name.startswith("@") else name.split("/")[0]
        pj = cwd / "package.json"
        if pj.exists() and base.lower() in pj.read_text(errors="replace").lower() and shutil.which("npm"):
            if dry:
                acts.append("DRY RUN: npm install")
            else:
                rc, out = run("npm install", 1800, cwd)
                log_change("%s | npm install (%s) | rc=%s" % (NOW(), cwd, rc))
                acts.append("npm install (declared dep '%s') -> rc=%s" % (base, rc))
        else:
            acts.append("node module '%s' not declared in package.json: do not guess; check code/docs" % name)
    return acts
'''

# =====================================================================  orchestrator
F["run.py"] = r'''
import hashlib, json, shutil, subprocess, sys, time
from datetime import datetime
from pathlib import Path

SA = Path(__file__).resolve().parent
sys.path.insert(0, str(SA))
import toolkit as tk

CFG = json.loads((SA / "config.json").read_text())
TRACES = SA / "logs" / "traces.jsonl"


def agent(role, prompt, cwd):
    exe = shutil.which("claude")
    if not exe:
        sys.exit("claude not found on PATH")
    text = (SA / "roles" / (role + ".md")).read_text() + "\n\n" + prompt
    args = list(CFG["claude_args"])
    if CFG.get("role_models", {}).get(role):
        args += ["--model", CFG["role_models"][role]]
    for wait in CFG["backoff_seconds"]:
        time.sleep(wait)
        try:
            p = subprocess.run([exe, "-p", text] + args, cwd=cwd, capture_output=True, text=True, timeout=1800, errors="replace")
        except subprocess.TimeoutExpired:
            return 124, "agent timeout"
        out = (p.stdout or "") + (p.stderr or "")
        if "429" in out or "rate limit" in out.lower():
            continue  # free-tier throttle: back off, do not burn requests
        return p.returncode, out[-3500:]
    return 429, "rate limited after all backoffs"


def verify(task, cwd):
    results = []
    for c in task["checks"]:
        rc, out = tk.run(c, 900, cwd)
        results.append({"check": c, "rc": rc, "out": out[-3000:]})
    return all(r["rc"] == 0 for r in results), results


def trace(rec):
    TRACES.parent.mkdir(exist_ok=True)
    with open(TRACES, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


def main():
    tf = Path(sys.argv[1]).resolve()
    cwd = tf.parent.parent if tf.parent.name == ".superagent" else tf.parent
    sd = cwd / ".superagent"
    sd.mkdir(exist_ok=True)
    task = json.loads(tf.read_text(encoding="utf-8"))
    checks_txt = "\n".join("- " + c for c in task["checks"])
    gh = hashlib.md5((task["goal"] + checks_txt).encode()).hexdigest()[:8]
    actions_all, tried = [], []

    # PHASE 1: discover (deterministic, free: no model request)
    (sd / "env.md").write_text(tk.env_markdown(tk.discover(cwd)), encoding="utf-8")

    # PHASE 0: understand first (one model call, writes plan only)
    plan = sd / "plan.md"
    if not (plan.exists() and plan.read_text(encoding="utf-8").startswith("<!-- goal:" + gh)):
        _, ptxt = agent("planner", "GOAL: %s\nSUCCESS CHECKS:\n%s\nRead .superagent/env.md first." % (task["goal"], checks_txt), cwd)
        plan.write_text("<!-- goal:%s -->\n%s" % (gh, ptxt), encoding="utf-8")

    prev_sig, same = None, 0
    n = task.get("max_attempts", CFG["default_attempts"])
    for i in range(n):
        role = "strategist" if same >= 1 else "worker"
        prompt = ("GOAL: %s\nSUCCESS = these commands all exit 0 (run by the harness, not you):\n%s\n"
                  "FIRST read .superagent/env.md and .superagent/plan.md.\n" % (task["goal"], checks_txt))
        if tried:
            prompt += "APPROACHES ALREADY TRIED (do NOT repeat):\n" + "\n".join("- " + t for t in tried[-4:]) + "\n"
        if actions_all:
            prompt += "HARNESS AUTO-FIXES SO FAR:\n" + "\n".join("- " + a for a in actions_all[-6:]) + "\n"
        agent(role, prompt, cwd)

        ok, results = verify(task, cwd)
        if not ok:  # deterministic self-heal: costs ZERO model requests
            acts = []
            for r in results:
                if r["rc"]:
                    acts += tk.autofix(r["out"], cwd)
            if acts:
                actions_all += acts
                ok, results = verify(task, cwd)
        failing = [r for r in results if r["rc"]]
        first = (failing[0]["out"].strip().splitlines() or [""])[-1][:160] if failing else ""
        sig = hashlib.md5((failing[0]["check"] + first).encode()).hexdigest()[:8] if failing else None
        trace({"t": datetime.now().isoformat(timespec="seconds"), "project": str(cwd), "goal": task["goal"],
               "attempt": i + 1, "role": role, "ok": ok, "failing_check": failing[0]["check"] if failing else None,
               "first_error": first, "sig": sig, "autofix": len(acts) if not ok else 0})
        if ok:
            (sd / "last_run.md").write_text("DONE on attempt %d\nauto-fixes: %s\n" % (i + 1, actions_all or "none"), encoding="utf-8")
            print("DONE: all checks passed on attempt %d" % (i + 1))
            return 0
        same = same + 1 if sig == prev_sig else 0
        prev_sig = sig
        _, evidence = agent("diagnoser", "Goal: %s\nFailing checks:\n%s\nRepeat count of this same failure: %d"
                            % (task["goal"], json.dumps([{"check": r["check"], "out": r["out"][-800:]} for r in failing], indent=1), same), cwd)
        tried.append(evidence.strip().replace("\n", " ")[:300])

    _, brief = agent("escalator", "Goal: %s\nAttempts exhausted (%d).\nTried:\n%s\nAuto-fixes:\n%s\nLast failure:\n%s"
                     % (task["goal"], n, "\n".join(tried), "\n".join(actions_all), json.dumps(failing, indent=1)[:2500]), cwd)
    out = sd / "briefs"
    out.mkdir(exist_ok=True)
    path = out / (datetime.now().strftime("%Y%m%d-%H%M%S") + ".md")
    path.write_text(brief, encoding="utf-8")
    (sd / "last_run.md").write_text("ESCALATED after %d attempts. Brief: %s\n" % (n, path), encoding="utf-8")
    print("ESCALATED with evidence. Brief: %s" % path)
    return 2


sys.exit(main())
'''

# =====================================================================  CLI
F["sa.py"] = r'''
import json, shutil, subprocess, sys
from collections import Counter
from pathlib import Path

SA = Path(__file__).resolve().parent
sys.path.insert(0, str(SA))
import toolkit as tk
HOME = Path.home()
CL = HOME / ".claude"


def cmd_new(a):
    goal, checks = a[0], [x for x in a[1:] if x != "--check"]
    if not checks:
        sys.exit('usage: sa new "goal" --check "cmd1" --check "cmd2"')
    d = Path.cwd() / ".superagent"
    d.mkdir(exist_ok=True)
    (d / "task.json").write_text(json.dumps({"goal": goal, "checks": checks, "max_attempts": 8}, indent=2))
    print("Wrote", d / "task.json", "- now run: sa run")


def cmd_discover():
    info = tk.discover(Path.cwd())
    d = Path.cwd() / ".superagent"
    d.mkdir(exist_ok=True)
    md = tk.env_markdown(info)
    (d / "env.md").write_text(md, encoding="utf-8")
    print(md)


def cmd_tool(a):
    if not a or a[0] == "list":
        for k in sorted(tk.CATALOG):
            have = any(shutil.which(b) for b in tk.BINS.get(k, [k]))
            print("%-14s %s" % (k, "installed" if have else "missing"))
        return 0
    dry = "--dry" in a
    names = [x for x in a[1:] if x != "--dry"]
    if a[0] not in ("install", "upgrade") or not names:
        sys.exit("usage: sa tool list | install <name> [--dry] | upgrade <name> [--dry]")
    ok, msg = tk.install_tool(names[0], a[0], dry)
    print(("OK: " if ok else "FAILED: ") + msg)
    return 0 if ok else 1


def doctor():
    ok = True

    def chk(name, cond, hint=""):
        nonlocal ok
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  -> " + hint))
        ok = ok and cond
    chk("claude on PATH", shutil.which("claude") is not None, "install Claude Code / fix PATH")
    for f in ("run.py", "toolkit.py", "hooks/guard.py", "hooks/stop_gate.py", "roles/worker.md", "roles/planner.md"):
        chk("file " + f, (SA / f).exists(), "re-run installer")
    chk("SUPERAGENT.md installed", (CL / "SUPERAGENT.md").exists(), "re-run installer")
    cm = (CL / "CLAUDE.md").read_text(encoding="utf-8") if (CL / "CLAUDE.md").exists() else ""
    chk("SUPERAGENT.md imported by global CLAUDE.md", "@SUPERAGENT.md" in cm, "re-run installer")
    sp = CL / "settings.json"
    s = json.loads(sp.read_text()) if sp.exists() else {}
    cmds = json.dumps(s.get("hooks", {}))
    chk("PreToolUse guard registered", "guard.py" in cmds, "re-run installer (an update may have reset settings)")
    chk("Stop gate registered", "stop_gate.py" in cmds, "re-run installer")
    t = subprocess.run([sys.executable, str(SA / "hooks" / "guard.py")], input=json.dumps(
        {"tool_name": "Write", "tool_input": {"file_path": str(SA / "run.py")}}), text=True, capture_output=True)
    chk("guard blocks edits to harness (exit 2)", t.returncode == 2, "guard.py broken")
    t = subprocess.run([sys.executable, str(SA / "hooks" / "stop_gate.py")], input=json.dumps({"cwd": str(SA / "logs")}),
                       text=True, capture_output=True)
    chk("stop gate passive without task (exit 0)", t.returncode == 0, "stop_gate.py broken")
    info = tk.discover(Path.cwd())
    chk("environment discovery works", bool(info["tools_found"]), "no tools detected")
    chk("a package manager is available for auto-install", bool(tk.pm_order()), "install winget/scoop (Windows) or apt/brew")
    print("\nALL GOOD" if ok else "\nPROBLEMS FOUND")
    return 0 if ok else 1


def improve():
    tp = SA / "logs" / "traces.jsonl"
    if not tp.exists():
        return print("No traces yet.")
    rows = [json.loads(l) for l in tp.read_text(encoding="utf-8").splitlines() if l.strip()]
    fails = [r for r in rows if not r["ok"]]
    c = Counter((r["failing_check"], r["first_error"]) for r in fails)
    print("attempts: %d  failed: %d" % (len(rows), len(fails)))
    out = SA / "LESSON_CANDIDATES.md"
    with open(out, "a", encoding="utf-8") as f:
        for (chk, err), n in c.most_common(5):
            line = "- (%dx) `%s` fails: %s  -> TODO: add a skill/script/autofix rule\n" % (n, chk, err)
            print(line.strip())
            f.write(line)
    print("Appended to", out)


a = sys.argv[1:]
cmd = a[0] if a else "help"
if cmd == "run":
    tf = a[1] if len(a) > 1 else str(Path.cwd() / ".superagent" / "task.json")
    sys.exit(subprocess.call([sys.executable, str(SA / "run.py"), tf]))
elif cmd == "new":
    cmd_new(a[1:])
elif cmd == "discover":
    cmd_discover()
elif cmd == "tool":
    sys.exit(cmd_tool(a[1:]))
elif cmd == "help":
    print(tk.learn_help(a[1:]) if len(a) > 1 else 'sa new|run|discover|tool|help <tool>|fetch <url>|doctor|improve')
elif cmd == "fetch":
    print(tk.fetch_url(a[1], int(a[2]) if len(a) > 2 else 0) if len(a) > 1 else "usage: sa fetch <url> [offset]")
elif cmd == "doctor":
    sys.exit(doctor())
elif cmd == "improve":
    improve()
else:
    print('sa new "goal" --check "cmd" | run | discover | tool list|install|upgrade <name> | help <tool> | fetch <url> | doctor | improve')
'''

# =====================================================================  hooks
F["hooks/guard.py"] = r'''
import json, re, sys
from pathlib import Path


def norm(s):
    return str(s).lower().replace("\\", "/")


H = Path.home()
SA = norm(H / ".superagent")
FILES = [norm(H / ".claude" / "settings.json"), norm(H / ".claude" / "SUPERAGENT.md"), norm(H / ".claude" / "CLAUDE.md")]
d = json.load(sys.stdin)
tool = d.get("tool_name", "")
ti = d.get("tool_input", {}) or {}


def block(msg):
    sys.stderr.write("BLOCKED by super-agent guard: " + msg + "\n")
    sys.exit(2)


if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
    p = norm(ti.get("file_path", ""))
    if p.startswith(SA) or p in FILES:
        block("the harness, global rules and settings are read-only for the agent")

if tool == "Bash":
    c = norm(ti.get("command", ""))
    if (SA in c or any(f in c for f in FILES)) and re.search(
            r"(\brm\b|\bdel\b|\brmdir\b|\bmv\b|\bmove\b|\bcp\b|\bcopy\b|>|\btee\b|sed -i|\bchmod\b|\bicacls\b|\brename\b)", c):
        block("cannot modify harness files from a shell command")
    for pat in [r"rm\s+-rf\s+(/|~)", r"format\s+[a-z]:", r"del\s+/s\s+/q\s+[a-z]:", r"git\s+push\s+(-f|--force)",
                r"drop\s+database(?!.*test)", r"mkfs\.", r":\(\)\s*\{"]:
        if re.search(pat, c):
            block("dangerous command pattern: " + pat)
sys.exit(0)
'''

F["hooks/stop_gate.py"] = r'''
import json, subprocess, sys
from pathlib import Path

d = json.load(sys.stdin)
if d.get("stop_hook_active"):
    sys.exit(0)
tf = Path(d.get("cwd", ".")) / ".superagent" / "task.json"
if not tf.exists():
    sys.exit(0)
task = json.loads(tf.read_text(encoding="utf-8"))
failed = []
for c in task.get("checks", []):
    try:
        p = subprocess.run(c, shell=True, cwd=tf.parent.parent, capture_output=True, text=True, timeout=900, errors="replace")
        if p.returncode != 0:
            failed.append("%s\n%s" % (c, (p.stdout + p.stderr)[-600:]))
    except subprocess.TimeoutExpired:
        failed.append(c + " (timeout)")
if failed:
    sys.stderr.write("NOT DONE. These success checks still fail. Fix them (use `sa discover`, `sa tool install`, `sa help`, "
                     "`sa fetch`), or give a typed blocker (B/C/D) with command, error and two attempted fixes:\n" + "\n---\n".join(failed))
    sys.exit(2)
sys.exit(0)
'''

# =====================================================================  roles
F["roles/planner.md"] = '''You are the PLANNER node. Do NOT edit files or run installs. Read .superagent/env.md (ground truth about this machine).
Output Markdown with: 1) Task restated  2) Deliverables  3) Done-checks (confirm given ones; propose stronger ones if weak)
4) Tools needed and whether each is present per env.md  5) Unknowns to resolve with `sa help <tool>` or `sa fetch <url>`
6) A short ordered list of SMALL steps. Never invent tools, versions, flags or files that env.md or the project do not show.'''

F["roles/worker.md"] = '''You are the WORKER node of a harness. Read .superagent/env.md and .superagent/plan.md first.
Capabilities you can call from the shell: `sa discover`, `sa tool install|upgrade <name>`, `sa help <tool> [sub]`, `sa fetch <url>`.
If a tool is missing, old, or unsuitable, FIX THE TOOLING (install/upgrade, use WSL if present, use an ephemeral localhost service)
before giving up. Take one small step, check it, continue. Do not repeat approaches already tried.
Never invent files, flags, APIs or versions: verify with `sa help` or by running a tiny test. Never claim done - the harness runs the checks.
Never edit the harness, hooks or settings.'''

F["roles/strategist.md"] = '''You are the STRATEGIST node. The same failure repeated, so the previous approach is WRONG. Do not retry it.
1) State why it failed. 2) Choose a fundamentally different approach (other tool, smaller experiment, upgrade the tool, WSL, read the
tool docs with `sa help`/`sa fetch`). 3) Execute that approach in small steps. Verify claims by running commands.
Never invent flags, files or versions. Never edit the harness, hooks or settings.'''

F["roles/diagnoser.md"] = '''You are the DIAGNOSER node. Read the failing check output. Reply with (1) root cause in one sentence, (2) ONE concrete next action
that differs from approaches already tried. If a service/tool/file is missing, say exactly how to create it locally (ephemeral,
localhost only, throwaway data; prefer `sa tool install <name>`). Do not write code unless the fix needs it.'''

F["roles/escalator.md"] = '''You are the ESCALATOR node. Attempts are exhausted. Write a one-page decision brief in Markdown:
1) What was tried (commands and results)  2) Blocker type: A agent-fixable (say what was missed), B needs authorization (state exactly
what, e.g. admin rights to install X), C needs a human decision, D truly external  3) Options with a recommended default and the impact
of each  4) What was built or verified anyway (config flag, simulator-only, partial result). Be specific.'''

# =====================================================================  global behavior contract
SUPERAGENT_MD = r'''# SUPER AGENT MODE (always on)
Mission: complete the task fully. Finishing is your job; stopping is the last resort.

0 UNDERSTAND first: restate the task, deliverables and a "done when" command. Never start by editing code.
1 DISCOVER: run `sa discover` (OS, shells, installed CLIs + versions, package managers, WSL). Trust it over memory.
  Learn any tool from its own docs: `sa help <tool> [sub]`, and web docs: `sa fetch <url>`.
2 ADAPT THE TOOLING: if a tool is missing/old/unsuitable, fix it: `sa tool install|upgrade <name>` (allow-listed),
  use WSL/Ubuntu if present, use an ephemeral localhost-only throwaway service. Never guess package names; install only
  dependencies the project already declares. If admin rights are needed, ask once, precisely, and continue other work.
3 EXECUTE in small steps; keep inside the task scope.
4 VERIFY -> IMPROVE loop: run the done-checks; on failure state the root cause, fix the cause (never weaken tests), and if the
  same failure repeats CHANGE STRATEGY. Skipped tests are not passes.

NO HALLUCINATION: never invent files, functions, flags, APIs, versions or outputs. If unsure, verify by running --help,
reading the file, or a tiny test. Mark unverified things UNVERIFIED. Never say "done" without command + real output.

BLOCKERS: allowed only as B (needs authorization), C (needs human decision), D (truly external), each with exact command,
exact error, two different fixes tried, and what you built/verified anyway. Continue all independent work.

HARD LIMITS: no production credentials, no real money movement, no destructive commands outside project/temp folders, no
disabling security tools, no sending secrets anywhere, no editing ~/.superagent or settings. Offer a sandbox/simulator instead
and label results "simulated".

FINAL REPORT: what was done; evidence; remaining B/C/D items; UNVERIFIED items.
'''

CLAUDE_BLOCK = M1 + "\n@SUPERAGENT.md\n" + M2 + "\n"

SKILLS = {
    "diagnose-service": '''---
name: diagnose-service
description: Use when a local service (database, server, queue) is unreachable, refused connections, or will not start.
---
1. Read host/port from config; test the port. 2. `sa discover` to see which binaries exist; `sa help <tool>` to learn flags.
3. Missing -> `sa tool install <name>`. Start an EPHEMERAL instance: temp data dir, random free port, localhost only, DB name test_*.
4. Re-run the failing check. 5. Report cause + fix. Never touch non-local hosts or production data.''',
    "fix-failing-test": '''---
name: fix-failing-test
description: Use when a test fails or many tests are skipped; separates real defects from missing infrastructure.
---
1. Run the single failing test with full output. 2. Classify: code defect / missing service or dependency / flaky / bad test.
3. Missing service -> diagnose-service first; re-run skipped tests afterwards. 4. Fix the root cause, never the assertion.
5. Re-run the whole suite and report passed/failed/skipped with reasons.''',
    "decision-brief": '''---
name: decision-brief
description: Use when progress needs a human business/policy decision; produce a brief and keep working on everything else.
---
One page: the question, 2-4 options, a recommended default, impact of each, and what you build meanwhile behind configuration.
Save under .superagent/briefs/. Do not stop other work.''',
    "tooling-upgrade": '''---
name: tooling-upgrade
description: Use when a shell, runtime or CLI is too old or cannot do what the task needs (e.g. old PowerShell, missing Node, no psql).
---
1. `sa discover` -> note versions. 2. `sa tool upgrade <name>` or `sa tool install <name>` (allow-listed; e.g. pwsh = PowerShell 7).
3. If no package manager or admin rights are missing, state exactly what to authorize (type B) and switch to WSL/Ubuntu or a
portable route meanwhile. 4. Re-run `sa discover` to confirm the new version before continuing.''',
}


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.lstrip("\n"), encoding="utf-8")


def merge_claude_md():
    p = CL / "CLAUDE.md"
    cur = p.read_text(encoding="utf-8") if p.exists() else ""
    if M1 in cur and M2 in cur:
        pre, rest = cur.split(M1, 1)
        post = rest.split(M2, 1)[1]
        cur = pre.rstrip() + "\n\n" + CLAUDE_BLOCK + post.lstrip()
    else:
        cur = (cur.rstrip() + "\n\n" if cur.strip() else "") + CLAUDE_BLOCK
    write(p, cur)


def merge_settings():
    p = CL / "settings.json"
    data = {}
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            sys.exit("~/.claude/settings.json is not valid JSON; fix it first (nothing changed there).")
        shutil.copy(p, p.with_name("settings.json.bak-" + time.strftime("%Y%m%d%H%M%S")))
    hooks = data.setdefault("hooks", {})

    def add(event, matcher, script):
        cmd = '"%s" "%s"' % (PY, SA / "hooks" / script)
        arr = hooks.setdefault(event, [])
        if any(h.get("command") == cmd for e in arr for h in e.get("hooks", [])):
            return
        entry = {"hooks": [{"type": "command", "command": cmd}]}
        if matcher:
            entry["matcher"] = matcher
        arr.append(entry)
    add("PreToolUse", "Write|Edit|MultiEdit|NotebookEdit|Bash", "guard.py")
    add("Stop", None, "stop_gate.py")
    allow = data.setdefault("permissions", {}).setdefault("allow", [])
    rules = list(ALLOW) + (["Bash(wsl *)"] if "--allow-wsl" in sys.argv else [])
    for r in rules:
        if r not in allow:
            allow.append(r)
    write(p, json.dumps(data, indent=2))


def launchers():
    write(SA / "bin" / "sa.cmd", '@echo off\r\n"%s" "%s" %%*\r\n' % (PY, SA / "sa.py"))
    nix = SA / "bin" / "sa"
    write(nix, '#!/bin/sh\nexec "%s" "%s" "$@"\n' % (PY, SA / "sa.py"))
    try:
        nix.chmod(nix.stat().st_mode | stat.S_IEXEC)
    except Exception:
        pass


def git_snapshot():
    if not shutil.which("git"):
        return
    try:
        if not (SA / ".git").exists():
            subprocess.run(["git", "init", "-q"], cwd=SA)
            write(SA / ".gitignore", "logs/\ncache/\n")
        subprocess.run(["git", "add", "-A"], cwd=SA)
        subprocess.run(["git", "-c", "user.name=superagent", "-c", "user.email=local@localhost", "commit", "-qm",
                        "install " + time.strftime("%Y-%m-%d %H:%M:%S")], cwd=SA)
    except Exception:
        pass


def uninstall():
    p = CL / "settings.json"
    if p.exists():
        d = json.loads(p.read_text(encoding="utf-8"))
        for ev in list(d.get("hooks", {})):
            d["hooks"][ev] = [e for e in d["hooks"][ev] if not any(str(SA) in h.get("command", "") for h in e.get("hooks", []))]
        write(p, json.dumps(d, indent=2))
    c = CL / "CLAUDE.md"
    if c.exists() and M1 in c.read_text(encoding="utf-8"):
        pre, rest = c.read_text(encoding="utf-8").split(M1, 1)
        write(c, pre.rstrip() + "\n" + rest.split(M2, 1)[1])
    (CL / "SUPERAGENT.md").unlink(missing_ok=True)
    for s in SKILLS:
        shutil.rmtree(CL / "skills" / s, ignore_errors=True)
    print("Hooks, CLAUDE.md block, SUPERAGENT.md and skills removed. ~/.superagent kept (delete manually if wanted).")


def main():
    if "--uninstall" in sys.argv:
        return uninstall()
    for rel, text in F.items():
        write(SA / rel, text)
    (SA / "logs").mkdir(exist_ok=True)
    write(CL / "SUPERAGENT.md", SUPERAGENT_MD)
    for name, body in SKILLS.items():
        write(CL / "skills" / name / "SKILL.md", body)
    merge_claude_md()
    merge_settings()
    launchers()
    git_snapshot()
    print("Super Agent v2 installed to", SA)
    print("\nNext steps:")
    print(" 1. Add to PATH:", SA / "bin", "(then open a NEW terminal)")
    print(" 2. Run:  sa doctor")
    print(' 3. In a project:  sa new "your goal" --check "your test command"   then   sa run')
    print("Your model/provider/router settings were not touched.")


if __name__ == "__main__":
    main()
