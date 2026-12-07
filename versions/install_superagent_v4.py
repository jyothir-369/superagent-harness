#!/usr/bin/env python3
"""
Super Agent harness v4 "Turbo" (local-only, user-level, safe to re-run; upgrades v1/v2 in place).

Design rule: NOTHING here is specific to any project. The harness supplies generic CAPABILITIES
(environment awareness, shell fluency, service-CLI navigation, image understanding, verification)
and generic ROLES; the user's prompt decides the task.

  python install_superagent_v4.py               install / update
  python install_superagent_v4.py --allow-wsl   also pre-approve `wsl ...` commands
  python install_superagent_v4.py --uninstall
"""
import json, os, shutil, stat, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
SA = HOME / ".superagent"
def _config_dir():
    for i, a in enumerate(sys.argv):
        if a == "--config-dir" and i + 1 < len(sys.argv):
            return Path(sys.argv[i + 1]).expanduser()
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(env).expanduser() if env else HOME / ".claude"


CL = _config_dir()      # the Claude Code config folder actually in use
PY = sys.executable
M1, M2 = "<!-- SUPERAGENT:START -->", "<!-- SUPERAGENT:END -->"
ALLOW = ["Bash(git status*)", "Bash(git diff*)", "Bash(git log*)", "Bash(pytest*)",
         "Bash(python -m pytest*)", "Bash(npm test*)", "Bash(npm run *)", "Bash(sa *)", "PowerShell(sa *)"]

DEFAULT_CONFIG = {
    "claude_args": ["--permission-mode", "dontAsk"],
    "default_attempts": 8,
    "backoff_seconds": [0, 5, 15, 45],     # v4: short, jittered; switch model on 429 instead of sleeping minutes
    "jitter": True,
    "fallback_models": [],           # tried in order when a call is rate-limited
    "role_models": {},
    "check_workers": 4,
    "fail_fast": True,
    "race_n": 2,
    "race_on_repeat": False,         # True = auto-race candidate fixes when the same failure repeats
    "race_link_dirs": ["node_modules", ".venv", "venv"],
    "gate_mode": "task",            # off | task  (task = enforce only an ACTIVE, unexpired task after a turn that did work)
    "task_ttl_hours": 8,
    "max_gate_blocks": 3,
    "windows_shell": "auto",        # auto | cmd | powershell | bash
    "vision": {"endpoint": "https://openrouter.ai/api/v1/chat/completions",
               "api_key_env": "OPENROUTER_API_KEY", "model": ""},
}

F = {}
F["VERSION"] = "4.0"

# ======================================================================  service-CLI registry (user-extensible)
F["cli_registry.default.json"] = json.dumps({
    "docker": {"bin": "docker", "what": "containers, images, compose", "status": "docker info",
               "install": {"winget": "Docker.DockerDesktop", "brew": "docker"},
               "docs": "https://docs.docker.com/reference/cli/docker/"},
    "supabase": {"bin": "supabase", "what": "Supabase local dev, migrations, edge functions", "status": "supabase --version",
                 "install": {}, "docs": "https://supabase.com/docs/reference/cli/introduction"},
    "render": {"bin": "render", "what": "Render deploys and services", "status": None, "install": {},
               "docs": "https://render.com/docs/cli"},
    "gh": {"bin": "gh", "what": "GitHub repos, PRs, issues, actions", "status": "gh auth status",
           "install": {"winget": "GitHub.cli", "scoop": "gh", "choco": "gh", "apt-get": "gh", "brew": "gh"},
           "docs": "https://cli.github.com/manual/"},
    "vercel": {"bin": "vercel", "what": "Vercel deploys", "status": "vercel whoami", "install": {"npm": "vercel"},
               "docs": "https://vercel.com/docs/cli"},
    "netlify": {"bin": "netlify", "what": "Netlify deploys", "status": "netlify status", "install": {"npm": "netlify-cli"},
                "docs": "https://docs.netlify.com/cli/get-started/"},
    "aws": {"bin": "aws", "what": "AWS services", "status": "aws sts get-caller-identity", "install": {"winget": "Amazon.AWSCLI"},
            "docs": "https://docs.aws.amazon.com/cli/latest/reference/"},
    "az": {"bin": "az", "what": "Azure services", "status": "az account show", "install": {"winget": "Microsoft.AzureCLI"},
           "docs": "https://learn.microsoft.com/cli/azure/"},
    "gcloud": {"bin": "gcloud", "what": "Google Cloud", "status": "gcloud auth list", "install": {"winget": "Google.CloudSDK"},
               "docs": "https://cloud.google.com/sdk/gcloud/reference"},
    "kubectl": {"bin": "kubectl", "what": "Kubernetes", "status": "kubectl config current-context",
                "install": {"winget": "Kubernetes.kubectl"}, "docs": "https://kubernetes.io/docs/reference/kubectl/"},
    "terraform": {"bin": "terraform", "what": "infrastructure as code", "status": "terraform version",
                  "install": {"winget": "Hashicorp.Terraform"}, "docs": "https://developer.hashicorp.com/terraform/cli"},
    "stripe": {"bin": "stripe", "what": "Stripe API, webhooks, test events", "status": "stripe --version",
               "install": {"winget": "Stripe.StripeCLI"}, "docs": "https://docs.stripe.com/stripe-cli"},
    "firebase": {"bin": "firebase", "what": "Firebase", "status": "firebase --version", "install": {"npm": "firebase-tools"},
                 "docs": "https://firebase.google.com/docs/cli"},
    "wrangler": {"bin": "wrangler", "what": "Cloudflare Workers/Pages", "status": "wrangler whoami", "install": {"npm": "wrangler"},
                 "docs": "https://developers.cloudflare.com/workers/wrangler/"},
    "tesseract": {"bin": "tesseract", "what": "OCR for images", "status": "tesseract --version",
                  "install": {"winget": "UB-Mannheim.TesseractOCR", "scoop": "tesseract", "choco": "tesseract",
                              "apt-get": "tesseract-ocr", "brew": "tesseract"},
                  "docs": "https://tesseract-ocr.github.io/tessdoc/"},
}, indent=2)

# ======================================================================  toolkit
F["toolkit.py"] = r'''
"""Generic capabilities: environment awareness, shell fluency, tool install, CLI atlas, docs, images, task state."""
import base64, concurrent.futures as cf, hashlib, html.parser, json, os, platform, re, shutil, struct, subprocess, sys, time, urllib.request
from pathlib import Path

SA = Path(__file__).resolve().parent
IS_WIN = os.name == "nt"
CACHE = SA / "cache"
CHANGES = SA / "logs" / "changes.log"
NOW = lambda: time.strftime("%Y-%m-%d %H:%M:%S")
DEFAULT_CFG = {"windows_shell": "auto", "gate_mode": "task", "task_ttl_hours": 8, "max_gate_blocks": 3, "check_workers": 4, "fail_fast": True,
               "race_link_dirs": ["node_modules", ".venv", "venv"],
               "vision": {"endpoint": "", "api_key_env": "OPENROUTER_API_KEY", "model": ""}}
try:
    CFG = dict(DEFAULT_CFG, **json.loads((SA / "config.json").read_text(encoding="utf-8")))
except Exception:
    CFG = dict(DEFAULT_CFG)

PROBES = ["git", "python", "python3", "pip", "node", "npm", "pnpm", "yarn", "psql", "pg_ctl", "initdb", "postgres",
          "curl", "wget", "pwsh", "powershell", "bash", "wsl", "go", "cargo", "rustc", "java", "mvn", "dotnet", "make",
          "redis-server", "sqlite3", "jq", "ssh", "pytest", "ffmpeg"]
PMS = ["winget", "choco", "scoop", "apt-get", "brew", "dnf", "pacman"]
VERSION_CMDS = {"powershell": 'powershell -NoProfile -Command "$PSVersionTable.PSVersion.ToString()"',
                "wsl": "wsl --version", "go": "go version", "java": "java -version", "bash": "bash --version"}

CATALOG = {  # core allow-list; service CLIs come from cli_registry (also allow-listed)
    "git": {"winget": "Git.Git", "scoop": "git", "choco": "git", "apt-get": "git", "brew": "git"},
    "node": {"winget": "OpenJS.NodeJS.LTS", "scoop": "nodejs-lts", "choco": "nodejs-lts", "apt-get": "nodejs", "brew": "node"},
    "python": {"winget": "Python.Python.3.12", "scoop": "python", "choco": "python", "apt-get": "python3", "brew": "python"},
    "pwsh": {"winget": "Microsoft.PowerShell", "scoop": "pwsh", "choco": "powershell-core", "brew": "powershell"},
    "postgres": {"winget": "PostgreSQL.PostgreSQL.16", "scoop": "postgresql", "choco": "postgresql", "apt-get": "postgresql", "brew": "postgresql@16"},
    "jq": {"winget": "jqlang.jq", "scoop": "jq", "choco": "jq", "apt-get": "jq", "brew": "jq"},
    "curl": {"winget": "cURL.cURL", "scoop": "curl", "choco": "curl", "apt-get": "curl", "brew": "curl"},
    "wget": {"scoop": "wget", "choco": "wget", "apt-get": "wget", "brew": "wget"},
    "go": {"winget": "GoLang.Go", "scoop": "go", "choco": "golang", "apt-get": "golang-go", "brew": "go"},
    "sqlite3": {"winget": "SQLite.SQLite", "scoop": "sqlite", "choco": "sqlite", "apt-get": "sqlite3", "brew": "sqlite"},
    "redis-server": {"scoop": "redis", "choco": "redis-64", "apt-get": "redis-server", "brew": "redis"},
    "make": {"scoop": "make", "choco": "make", "apt-get": "make", "brew": "make"},
    "ffmpeg": {"winget": "Gyan.FFmpeg", "scoop": "ffmpeg", "choco": "ffmpeg", "apt-get": "ffmpeg", "brew": "ffmpeg"},
}
ALIAS = {"psql": "postgres", "pg_ctl": "postgres", "initdb": "postgres", "postgresql": "postgres", "powershell": "pwsh",
         "python3": "python", "pip": "python", "npm": "node", "nodejs": "node", "npx": "node", "redis": "redis-server",
         "github": "gh", "azure": "az", "google-cloud": "gcloud", "k8s": "kubectl"}
BINS = {"node": ["node"], "python": ["python", "python3"], "postgres": ["psql", "pg_ctl"], "pwsh": ["pwsh"]}
TEMPL = {
    "winget": {"install": "winget install --id {id} -e --silent --accept-package-agreements --accept-source-agreements",
               "upgrade": "winget upgrade --id {id} -e --silent --accept-package-agreements --accept-source-agreements"},
    "scoop": {"install": "scoop install {id}", "upgrade": "scoop update {id}"},
    "choco": {"install": "choco install {id} -y", "upgrade": "choco upgrade {id} -y"},
    "apt-get": {"install": "apt-get install -y {id}", "upgrade": "apt-get install -y --only-upgrade {id}"},
    "brew": {"install": "brew install {id}", "upgrade": "brew upgrade {id}"},
    "npm": {"install": "npm install -g {id}", "upgrade": "npm update -g {id}"},
}


# ---------------------------------------------------------------- shell fluency
def _exec(args, shell, timeout, cwd):
    try:
        p = subprocess.run(args, shell=shell, cwd=cwd, capture_output=True, text=True, timeout=timeout, errors="replace")
        return p.returncode, ((p.stdout or "") + (p.stderr or "")).replace("\x00", "")
    except subprocess.TimeoutExpired:
        return 124, "TIMEOUT after %ss" % timeout
    except Exception as e:
        return 1, str(e)


def run(cmd, timeout=60, cwd=None):
    return _exec(cmd, True, timeout, cwd)


def split_chain(cmd):
    parts, buf, q, i = [], "", None, 0
    while i < len(cmd):
        ch = cmd[i]
        if q:
            buf += ch
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            buf += ch
        elif cmd.startswith("&&", i):
            parts.append((buf, "&&"))
            buf = ""
            i += 1
        elif ch == ";":
            parts.append((buf, ";"))
            buf = ""
        else:
            buf += ch
        i += 1
    parts.append((buf, ""))
    return parts


ENV_PAIR = r"""([A-Za-z_][A-Za-z0-9_]*)=("[^"]*"|'[^']*'|\S*)"""
ENV_LEAD = re.compile(r"^\s*((?:" + ENV_PAIR + r"\s+)+)", re.S)
PS_HINT = re.compile(r"(\$env:|\$\w+\s*=|\bGet-\w+|\bSet-\w+|\bInvoke-\w+|\bNew-\w+|\bRemove-\w+|\bTest-Path\b|"
                     r"\bWrite-Host\b|-ErrorAction\b|\|\s*(?:Select|Where|ForEach|Out)-?\w*)", re.I)


def to_cmd_exe(cmd):
    """POSIX-style `A=1 tool` (also after `&&`) -> cmd.exe `set "A=1" && tool`."""
    res = ""
    for seg, sep in split_chain(cmd):
        m = ENV_LEAD.match(seg)
        if m:
            for k, v in re.findall(ENV_PAIR, m.group(1)):
                res += 'set "%s=%s" && ' % (k, v.strip("\"'"))
            seg = seg[m.end(1):]
        res += seg.strip()
        res += " && " if sep == "&&" else (" & " if sep == ";" else "")
    return res


def run_cmd(cmd, cwd=None, timeout=900, shell=None):
    """Run a command line in the right dialect for this OS (the agent never has to care)."""
    if not IS_WIN:
        return _exec(cmd, True, timeout, cwd)
    mode = shell or CFG.get("windows_shell", "auto")
    if mode == "auto":
        mode = "powershell" if PS_HINT.search(cmd) else "cmd"
    if mode == "powershell":
        exe = shutil.which("pwsh") or shutil.which("powershell")
        if exe:
            return _exec([exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd], False, timeout, cwd)
    if mode == "bash" and shutil.which("bash"):
        return _exec([shutil.which("bash"), "-lc", cmd], False, timeout, cwd)
    return _exec(to_cmd_exe(cmd), True, timeout, cwd)


def log_change(line):
    CHANGES.parent.mkdir(exist_ok=True)
    with open(CHANGES, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def refresh_path():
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


# ---------------------------------------------------------------- registry + environment
def registry():
    d = {}
    try:
        d = json.loads((SA / "cli_registry.default.json").read_text(encoding="utf-8"))
        u = SA / "cli_registry.user.json"
        if u.exists():
            d.update(json.loads(u.read_text(encoding="utf-8")))
    except Exception:
        pass
    return d


def version_of(t):
    if not shutil.which(t):
        return None
    rc, out = run(VERSION_CMDS.get(t, t + " --version"), 15)
    line = next((l.strip() for l in out.splitlines() if l.strip()), "")
    return line[:90] or "found"


def discover(cwd=None):
    refresh_path()
    cwd = Path(cwd or Path.cwd())
    reg = registry()
    names = list(dict.fromkeys(PROBES + [v.get("bin", k) for k, v in reg.items()]))
    with cf.ThreadPoolExecutor(12) as ex:
        vers = dict(zip(names, ex.map(version_of, names)))
    wsl = []
    if IS_WIN and shutil.which("wsl"):
        rc, out = run("wsl -l -q", 15)
        wsl = [l.strip() for l in out.splitlines() if l.strip() and "docker-desktop" not in l]
    return {"time": NOW(), "epoch": time.time(), "os": platform.platform(),
            "shell": os.environ.get("COMSPEC") or os.environ.get("SHELL"), "python": sys.version.split()[0],
            "admin": is_admin(), "package_managers": [p for p in PMS if shutil.which(p)], "wsl_distros": wsl,
            "tools_found": {k: v for k, v in vers.items() if v}, "tools_missing": [k for k, v in vers.items() if not v]}


def project_files(cwd):
    cwd = Path(cwd or ".")
    return [f for f in ("package.json", "requirements.txt", "pyproject.toml", "Pipfile", "go.mod", "Cargo.toml", "pom.xml",
                        "docker-compose.yml", "compose.yaml", "Dockerfile", "Makefile", ".env.example", "README.md",
                        "supabase", "render.yaml") if (cwd / f).exists()]


def get_env(cwd=None, max_age=43200):
    CACHE.mkdir(exist_ok=True)
    p = CACHE / "env.json"
    info = None
    try:
        c = json.loads(p.read_text(encoding="utf-8"))
        if time.time() - c.get("epoch", 0) < max_age:
            info = c
    except Exception:
        pass
    if info is None:
        info = discover(cwd)
        try:
            p.write_text(json.dumps(info), encoding="utf-8")
        except Exception:
            pass
    info = dict(info)
    info["cwd"] = str(Path(cwd or Path.cwd()))
    info["project_files"] = project_files(cwd)
    return info


def sa_cmd():
    return '"%s" "%s"' % (sys.executable, SA / "sa.py")


def session_brief(i):
    reg = registry()
    f = i["tools_found"]
    svc_have = [k for k, v in reg.items() if v.get("bin", k) in f]
    svc_miss = [k for k, v in reg.items() if v.get("bin", k) not in f]
    dev = ", ".join("%s %s" % (k, f[k].split()[-1][:14]) for k in ("git", "node", "npm", "python", "python3", "go", "java") if k in f)
    shells = []
    for s in ("powershell", "pwsh", "bash"):
        shells.append("%s %s" % (s, f[s].split()[-1][:14] if s in f else "none"))
    L = ["[superagent] Machine (auto-detected, trust over memory): %s; admin=%s; project files: %s"
         % (i["os"], i["admin"], ", ".join(i["project_files"]) or "none"),
         "[superagent] Shells: %s; WSL: %s" % (", ".join(shells), ", ".join(i["wsl_distros"]) or "none"),
         "[superagent] Package managers: %s" % (", ".join(i["package_managers"]) or "none found"),
         "[superagent] Dev tools: %s" % (dev or "none"),
         "[superagent] Service CLIs installed: %s | not installed: %s" % (", ".join(svc_have) or "none", ", ".join(svc_miss) or "none"),
         "[superagent] Harness CLI (use this exact form if `sa` is not on PATH): %s" % sa_cmd(),
         "[superagent] Harness commands: exec <cmd> (cross-shell) | cli list|status|map <svc> | tool install|upgrade <name> | "
         "help <tool> | fetch <url> | image <path> [question] | discover"]
    if IS_WIN:
        L.append("[superagent] Windows shell syntax: bash `A=1 cmd` is NOT valid in PowerShell/cmd. PowerShell: `$env:A='1'; cmd`. "
                 "cmd: `set \"A=1\" && cmd`. Or run through `sa exec \"A=1 cmd\"`, which translates for you.")
    return "\n".join(L)


def env_markdown(i):
    L = ["# Environment (auto-discovered by the harness - trust over memory)", "", session_brief(i).replace("[superagent] ", "- "),
         "", "## Installed", ", ".join("%s (%s)" % kv for kv in i["tools_found"].items()), "", "## Not installed",
         ", ".join(i["tools_missing"])]
    return "\n".join(L)


# ---------------------------------------------------------------- install / upgrade (allow-listed)
def pm_order():
    if IS_WIN:
        order = [p for p in ("winget", "scoop", "choco") if shutil.which(p)]
    elif platform.system() == "Darwin":
        order = [p for p in ("brew",) if shutil.which(p)]
    else:
        order = [p for p in ("apt-get", "brew") if shutil.which(p)]
    if shutil.which("npm"):
        order.append("npm")
    return order


def _entry(key):
    if key in CATALOG:
        return CATALOG[key], BINS.get(key, [key])
    r = registry().get(key)
    if r:
        return r.get("install", {}), [r.get("bin", key)]
    return None, None


def install_tool(name, mode="install", dry=False):
    refresh_path()
    key = ALIAS.get(name.lower(), name.lower())
    entry, bins = _entry(key)
    if entry is None:
        return False, "'%s' is not in the allow-list (core: %s | service CLIs: sa cli list)" % (name, ", ".join(sorted(CATALOG)))
    if mode == "install" and any(shutil.which(b) for b in bins):
        return True, "already installed"
    errs = []
    for pm in pm_order():
        pid = entry.get(pm)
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
            return True, "%s ok via %s (new terminals may be needed for PATH)" % (mode, pm)
        errs.append("%s rc=%s: %s" % (pm, rc, out.strip()[-200:]))
    if not errs:
        r = registry().get(key, {})
        errs.append("no install route for this machine's package managers (%s)." % (", ".join(pm_order()) or "none")
                    + (" Read the official install docs: sa fetch %s" % r["docs"] if r.get("docs") else ""))
    return False, " | ".join(errs) + " | may need admin approval or a manual install"


# ---------------------------------------------------------------- CLI atlas (learn any CLI from its own help)
SAFE = re.compile(r"^[A-Za-z0-9._:/+-]+$")
SUBLINE = re.compile(r"^\s{2,8}([a-z][a-z0-9:_-]{1,30})\s{2,}(\S.*)$")


def help_text(tokens):
    base = " ".join(tokens)
    tries = [base + " --help", base + " -h", tokens[0] + " help " + " ".join(tokens[1:])]
    if not IS_WIN and len(tokens) == 1:
        tries.append("man -P cat " + tokens[0])
    for t in tries:
        rc, out = run(t.strip(), 25)
        if len(out.strip()) > 40:
            return out
    return ""


def learn_help(tokens, limit=6000):
    if not tokens or not all(SAFE.match(t) for t in tokens):
        return "refused: unsafe tool name"
    if not shutil.which(tokens[0]):
        return "'%s' is not installed. Try: sa tool install %s  |  sa cli list" % (tokens[0], tokens[0])
    text = help_text(tokens)
    if not text:
        return "no help text could be obtained for: " + " ".join(tokens)
    CACHE.mkdir(exist_ok=True)
    p = CACHE / ("help_" + re.sub(r"\W+", "_", " ".join(tokens)) + ".txt")
    p.write_text(text, encoding="utf-8")
    return text[:limit] + ("\n...[truncated; full text: %s]" % p if len(text) > limit else "")


def cli_map(name, max_sub=25):
    """Map a CLI's command tree: root help + every subcommand with its one-line purpose. Cached for later use."""
    key = ALIAS.get(name.lower(), name.lower())
    binary = registry().get(key, {}).get("bin", key)
    if not SAFE.match(binary) or not shutil.which(binary):
        r = registry().get(key, {})
        return "'%s' is not installed. %s%s" % (name, ("Install: sa tool install %s. " % key) if _entry(key)[0] else "",
                                               ("Docs: sa fetch %s" % r["docs"]) if r.get("docs") else "")
    root = help_text([binary])
    if not root:
        return "no help text for " + binary
    subs = []
    for line in root.splitlines():
        m = SUBLINE.match(line)
        if m and m.group(1) not in [s for s, _ in subs]:
            subs.append((m.group(1), m.group(2)[:90]))
    subs = subs[:max_sub]
    CACHE.mkdir(exist_ok=True)
    (CACHE / ("help_" + binary + ".txt")).write_text(root, encoding="utf-8")
    out = ["== %s: root help (first 1800 chars) ==" % binary, root[:1800], "",
           "== subcommands (%d). Details: sa help %s <sub> ==" % (len(subs), binary)]
    out += ["  %-18s %s" % s for s in subs]
    return "\n".join(out)


def cli_status(name):
    key = ALIAS.get(name.lower(), name.lower())
    r = registry().get(key)
    if not r:
        return "unknown service CLI '%s'. Known: %s" % (name, ", ".join(sorted(registry())))
    if not shutil.which(r.get("bin", key)):
        return "%s: NOT installed. Install: sa tool install %s | docs: %s" % (key, key, r.get("docs"))
    if not r.get("status"):
        return "%s: installed (%s). No safe status command registered; use: sa cli map %s" % (key, version_of(r.get("bin", key)), key)
    rc, out = run_cmd(r["status"], timeout=25)
    return "%s: installed. `%s` -> rc=%s\n%s" % (key, r["status"], rc, out.strip()[-700:])


def cli_list():
    L = []
    for k, v in sorted(registry().items()):
        have = shutil.which(v.get("bin", k)) is not None
        L.append("%-10s %-10s %s" % (k, "installed" if have else "missing", v.get("what", "")))
    return "\n".join(L)


# ---------------------------------------------------------------- docs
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
        req = urllib.request.Request(url, headers={"User-Agent": "superagent-docs/3.0"})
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
    more = "\n...[%d more chars: run again with offset %d]" % (len(raw) - offset - limit, offset + limit) if len(raw) > offset + limit else ""
    return raw[offset:offset + limit] + more


# ---------------------------------------------------------------- images
IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}


def image_info(path):
    p = Path(path)
    b = p.read_bytes()
    info = {"file": str(p), "bytes": len(b), "format": "unknown", "size": None}
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        info["format"], info["size"] = "PNG", struct.unpack(">II", b[16:24])
    elif b[:6] in (b"GIF87a", b"GIF89a"):
        info["format"], info["size"] = "GIF", struct.unpack("<HH", b[6:10])
    elif b[:2] == b"BM":
        info["format"], info["size"] = "BMP", tuple(abs(x) for x in struct.unpack("<ii", b[18:26]))
    elif b[:2] == b"\xff\xd8":
        info["format"] = "JPEG"
        i = 2
        while i + 9 < len(b):
            if b[i] != 0xFF:
                i += 1
                continue
            mk = b[i + 1]
            if mk in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", b[i + 5:i + 9])
                info["size"] = (w, h)
                break
            i += 2 + struct.unpack(">H", b[i + 2:i + 4])[0]
    elif b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        info["format"] = "WEBP"
    return info


def image_ocr(path):
    if not shutil.which("tesseract"):
        return None
    rc, out = run('tesseract "%s" stdout' % path, 120)
    return out.strip() if rc == 0 else "ocr failed: " + out[-200:]


def image_vision(path, question):
    v = CFG.get("vision", {})
    if not v.get("model"):
        return None
    key = os.environ.get(v.get("api_key_env", ""), "")
    if not key and "localhost" not in v.get("endpoint", "") and "127.0.0.1" not in v.get("endpoint", ""):
        return "vision skipped: environment variable %s is not set" % v.get("api_key_env")
    p = Path(path)
    if p.stat().st_size > 8_000_000:
        return "vision skipped: image larger than 8 MB"
    data = base64.b64encode(p.read_bytes()).decode()
    body = {"model": v["model"], "messages": [{"role": "user", "content": [
        {"type": "text", "text": question},
        {"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (MIME.get(p.suffix.lower(), "image/png"), data)}}]}]}
    req = urllib.request.Request(v["endpoint"], data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            j = json.loads(r.read().decode("utf-8", "replace"))
        return j["choices"][0]["message"]["content"]
    except Exception as e:
        return "vision call failed: %s" % e


def image_report(path, question=None):
    p = Path(path)
    if not p.exists() or p.suffix.lower() not in IMG_EXT:
        return "not an existing image file: %s" % path
    q = question or ("Describe this image precisely: layout, ALL visible text verbatim, UI elements, charts with values, "
                     "error messages. Say 'unclear' where unsure. Do not guess.")
    info = image_info(p)
    L = ["== FACTS ==", "file=%s format=%s size=%s bytes=%d" % (info["file"], info["format"], info["size"], info["bytes"])]
    ocr = image_ocr(p)
    L += ["== OCR TEXT ==", ocr if ocr is not None else "(tesseract not installed: `sa tool install tesseract` enables OCR)"]
    vis = image_vision(p, q)
    if vis is None:
        L += ["== VISION MODEL ==", "(not configured: set vision.model in ~/.superagent/config.json to a vision-capable model; "
              "a text-only model cannot see pixels, so do not claim to have seen content beyond FACTS/OCR)"]
    else:
        L += ["== VISION MODEL ==", vis]
    return "\n".join(L)


# ---------------------------------------------------------------- task state + turn analysis
def task_update(path, **kw):
    p = Path(path)
    t = json.loads(p.read_text(encoding="utf-8"))
    t.update(kw)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(t, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return t


WORK_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit", "Bash", "PowerShell"}


def turn_did_work(transcript_path):
    """True/False if the assistant ran edit/shell tools since the last real user prompt; None if unknown."""
    try:
        lines = Path(transcript_path).read_text(encoding="utf-8", errors="replace").splitlines()[-800:]
    except Exception:
        return None
    ents = []
    for l in lines:
        try:
            ents.append(json.loads(l))
        except Exception:
            pass
    last = -1
    for i, e in enumerate(ents):
        if e.get("type") == "user":
            c = (e.get("message") or {}).get("content")
            if isinstance(c, str) or (isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "text" for b in c)):
                last = i
    for e in ents[last + 1:]:
        if e.get("type") == "assistant":
            c = (e.get("message") or {}).get("content")
            if isinstance(c, list):
                for b in c:
                    if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in WORK_TOOLS:
                        return True
    return False


# ---------------------------------------------------------------- prompt understanding (deterministic, silent when nothing to add)
def prompt_context(prompt, cwd):
    L = []
    toks = re.findall(r"""["']([^"']+)["']|(\S+)""", prompt)
    cands = [a or b for a, b in toks]
    imgs = [t.strip(".,);:") for t in cands if t.lower().strip(".,);:").endswith(IMG_EXT)]
    imgs = list(dict.fromkeys(imgs))[:5]
    if imgs:
        L.append("[superagent] Image(s) referenced: %s -> inspect with: %s image \"<path>\" [\"question\"] "
                 "(facts + OCR + vision model if configured). Do not claim to see more than that returns." % (", ".join(imgs), sa_cmd()))
    urls = list(dict.fromkeys(re.findall(r"https?://[^\s)>\"']+", prompt)))[:4]
    if urls:
        L.append("[superagent] URL(s) referenced: %s -> read with: %s fetch <url>" % (", ".join(urls), sa_cmd()))
    reg = registry()
    hits = []
    for k, v in reg.items():
        names = {k, v.get("bin", k)} | {a for a, t in ALIAS.items() if t == k}
        if any(re.search(r"(?<![\w-])" + re.escape(n) + r"(?![\w-])", prompt, re.I) for n in names):
            hits.append("%s (%s)" % (k, "installed" if shutil.which(v.get("bin", k)) else "NOT installed"))
    if hits:
        L.append("[superagent] Service CLIs mentioned: %s -> learn: `sa cli map <name>`, login state: `sa cli status <name>`, "
                 "install if missing: `sa tool install <name>`. Prefer non-interactive/JSON flags; auth, production or destructive "
                 "actions need the user's explicit approval." % ", ".join(hits))
    if len(prompt) >= 140 or L:
        L.append("[superagent] Before acting: restate the task, define a done-check (a command that proves it), act in small steps, "
                 "and verify with real output before saying done.")
    return L


# ---------------------------------------------------------------- deterministic self-heal
MISSING = [r"'([\w.+-]+)' is not recognized as", r"The term '([\w.+-]+)' is not recognized",
           r"(?:bash|sh|zsh): (?:line \d+: )?([\w.+-]+): command not found", r"^([\w.+-]+): command not found"]
_done = set()


def autofix(output, cwd, dry=False):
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
        if _entry(key)[0] is not None:
            ok, msg = install_tool(key, dry=dry)
            acts.append("install %s -> %s: %s" % (key, "OK" if ok else "FAILED", msg[:240]))
        else:
            acts.append("command '%s' is not in the allow-list: use `sa help`/`sa fetch` to find the right tool, or ask the human" % n)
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
            acts.append("python module '%s' is NOT declared in requirements.txt: do not guess a package name" % root)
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
            acts.append("node module '%s' not declared in package.json: do not guess" % name)
    return acts

# ---------------------------------------------------------------- speed: timing, staged parallel checks, directory links
PERF = SA / "logs" / "perf.jsonl"


def perf_log(kind, label, secs, **kw):
    try:
        PERF.parent.mkdir(exist_ok=True)
        rec = {"t": NOW(), "kind": kind, "label": str(label)[:80], "secs": round(float(secs), 2)}
        rec.update(kw)
        with open(PERF, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass


CHK_PREFIX = re.compile(r"^\s*\[(\d+)\]\s*(.*)$", re.S)


def normalize_checks(task):
    # plain strings run one after another (stage = position); "[N] cmd" puts a check in stage N; same stage = run in parallel
    out = []
    for i, c in enumerate(task.get("checks", [])):
        if isinstance(c, dict):
            out.append({"cmd": c["cmd"], "stage": int(c.get("stage", i))})
            continue
        m = CHK_PREFIX.match(c)
        out.append({"cmd": m.group(2), "stage": int(m.group(1))} if m else {"cmd": c, "stage": i})
    return out


def run_checks(task, cwd, workers=None):
    # staged: cheap stages first; same-stage checks run concurrently; fail-fast skips later stages (marked rc=-2, never counted as pass)
    chks = normalize_checks(task)
    shell = task.get("shell")
    workers = workers or CFG.get("check_workers", 4)
    results, failed = [], False
    for st in sorted({c["stage"] for c in chks}):
        grp = [c for c in chks if c["stage"] == st]
        if failed and CFG.get("fail_fast", True):
            results += [{"check": c["cmd"], "rc": -2, "out": "skipped: an earlier stage failed", "secs": 0, "stage": st, "skipped": True} for c in grp]
            continue

        def one(c, st=st):
            t0 = time.time()
            rc, out = run_cmd(c["cmd"], cwd=cwd, timeout=900, shell=shell)
            dt = time.time() - t0
            perf_log("check", c["cmd"], dt, rc=rc, stage=st)
            return {"check": c["cmd"], "rc": rc, "out": out[-3000:], "secs": round(dt, 2), "stage": st}
        if len(grp) > 1 and workers > 1:
            with cf.ThreadPoolExecutor(min(workers, len(grp))) as ex:
                res = list(ex.map(one, grp))
        else:
            res = [one(c) for c in grp]
        results += res
        if any(r["rc"] != 0 for r in res):
            failed = True
    return all(r["rc"] == 0 for r in results), results


def link_dir(src, dst):
    try:
        if IS_WIN:
            rc, _ = run('mklink /J "%s" "%s"' % (dst, src), 30)
            return rc == 0
        os.symlink(str(src), str(dst), target_is_directory=True)
        return True
    except Exception:
        return False


def unlink_link(p):
    # remove a link/junction WITHOUT touching its target
    try:
        if IS_WIN:
            os.rmdir(str(p))
        elif os.path.islink(str(p)):
            os.unlink(str(p))
    except Exception:
        pass
'''

# ======================================================================  orchestrator
F["run.py"] = r'''
import hashlib, json, random, shutil, subprocess, sys, time
from datetime import datetime
from pathlib import Path

SA = Path(__file__).resolve().parent
sys.path.insert(0, str(SA))
import toolkit as tk

CFG = json.loads((SA / "config.json").read_text())
TRACES = SA / "logs" / "traces.jsonl"


def agent(role, prompt, cwd, model=None):
    exe = shutil.which("claude")
    if not exe:
        sys.exit("claude not found on PATH")
    rp = SA / "roles" / (role + ".md")
    text = (rp.read_text() if rp.exists() else "") + "\n\n" + prompt
    base = list(CFG["claude_args"])
    models = [model or CFG.get("role_models", {}).get(role)] + list(CFG.get("fallback_models", []))
    mi = 0
    for wait in CFG["backoff_seconds"]:
        if wait:
            w = wait * (random.uniform(0.5, 1.0) if CFG.get("jitter", True) else 1.0)
            tk.perf_log("backoff", role, w)
            time.sleep(w)
        m = models[min(mi, len(models) - 1)]
        args = base + (["--model", m] if m else [])
        t0 = time.time()
        try:
            p = subprocess.run([exe, "-p", text] + args, cwd=str(cwd), capture_output=True, text=True, timeout=1800, errors="replace")
        except subprocess.TimeoutExpired:
            tk.perf_log("model", role, time.time() - t0, model=m or "default", ok=False, timeout=True)
            return 124, "agent timeout"
        out = (p.stdout or "") + (p.stderr or "")
        limited = ("429" in out or "rate limit" in out.lower()) and (p.returncode != 0 or len(out) < 600)
        tk.perf_log("model", role, time.time() - t0, model=m or "default", ok=not limited, limited=limited)
        if limited:
            if mi < len(models) - 1:
                mi += 1                      # switch to the next model right away instead of sleeping minutes
            continue
        return p.returncode, out[-3500:]
    return 429, "rate limited after all backoffs"


def ensure_ready(task, cwd):
    r, s = task.get("ready"), task.get("setup")
    if r and s and tk.run_cmd(r, cwd=cwd, timeout=60)[0] != 0:   # warm environment: start services once, deterministically
        t0 = time.time()
        rc, _ = tk.run_cmd(s, cwd=cwd, timeout=900)
        tk.perf_log("setup", s, time.time() - t0, rc=rc)


def trace(rec):
    TRACES.parent.mkdir(exist_ok=True)
    with open(TRACES, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


def main():
    tf = Path(sys.argv[1]).resolve()
    cwd = tf.parent.parent if tf.parent.name == ".superagent" else tf.parent
    sd = cwd / ".superagent"
    sd.mkdir(exist_ok=True)
    task = tk.task_update(tf, status="running", blocks=0, expires=time.time() + CFG.get("task_ttl_hours", 8) * 3600)
    chks = tk.normalize_checks(task)
    checks_txt = "\n".join("- (stage %d) %s" % (c["stage"], c["cmd"]) for c in chks)
    gh = hashlib.md5((task["goal"] + checks_txt).encode()).hexdigest()[:8]
    actions_all, tried = [], []
    (sd / "env.md").write_text(tk.env_markdown(tk.get_env(cwd, max_age=0)), encoding="utf-8")

    plan = sd / "plan.md"
    if not (plan.exists() and plan.read_text(encoding="utf-8").startswith("<!-- goal:" + gh)):
        _, ptxt = agent("planner", "GOAL: %s\nSUCCESS CHECKS:\n%s\nRead .superagent/env.md first." % (task["goal"], checks_txt), cwd)
        plan.write_text("<!-- goal:%s -->\n%s" % (gh, ptxt), encoding="utf-8")

    race_n = int(task.get("race") or 0)
    if not race_n and CFG.get("race_on_repeat"):
        race_n = int(CFG.get("race_n", 2))
    prev_sig, same, failing = None, 0, []
    n = task.get("max_attempts", CFG["default_attempts"])
    for i in range(n):
        t_att = time.time()
        ensure_ready(task, cwd)
        role = "strategist" if same >= 1 else "worker"
        prompt = ("GOAL: %s\nSUCCESS = these commands all exit 0 (run by the harness, not you):\n%s\n"
                  "FIRST read .superagent/env.md and .superagent/plan.md.\n" % (task["goal"], checks_txt))
        if tried:
            prompt += "APPROACHES ALREADY TRIED (do NOT repeat):\n" + "\n".join("- " + t for t in tried[-4:]) + "\n"
        if actions_all:
            prompt += "HARNESS AUTO-FIXES SO FAR:\n" + "\n".join("- " + a for a in actions_all[-6:]) + "\n"
        raced = False
        if same >= 1 and race_n >= 2:
            import race
            win, info = race.run_race(task, cwd, race_n, agent, prompt)
            actions_all.append("race: " + info)
            raced = win is not None
        if not raced:
            agent(role, prompt, cwd)

        ok, results = tk.run_checks(task, cwd)
        acts = []
        if not ok:
            for r in results:
                if r["rc"] not in (0, -2):
                    acts += tk.autofix(r["out"], cwd)
            if acts:
                actions_all += acts
                ok, results = tk.run_checks(task, cwd)
        failing = [r for r in results if r["rc"] not in (0, -2)]
        first = (failing[0]["out"].strip().splitlines() or [""])[-1][:160] if failing else ""
        sig = hashlib.md5((failing[0]["check"] + first).encode()).hexdigest()[:8] if failing else None
        secs = time.time() - t_att
        tk.perf_log("attempt", task["goal"], secs, ok=ok, raced=raced)
        trace({"t": datetime.now().isoformat(timespec="seconds"), "project": str(cwd), "goal": task["goal"], "attempt": i + 1,
               "role": "race" if raced else role, "ok": ok, "failing_check": failing[0]["check"] if failing else None,
               "first_error": first, "sig": sig, "autofix": len(acts), "secs": round(secs, 1)})
        if ok:
            tk.task_update(tf, status="done")
            (sd / "last_run.md").write_text("DONE on attempt %d\nauto-fixes/races: %s\n" % (i + 1, actions_all or "none"), encoding="utf-8")
            print("DONE: all checks passed on attempt %d" % (i + 1))
            return 0
        same = same + 1 if sig == prev_sig else 0
        prev_sig = sig
        _, evidence = agent("diagnoser", "Goal: %s\nFailing checks:\n%s\nRepeat count of this same failure: %d"
                            % (task["goal"], json.dumps([{"check": r["check"], "out": r["out"][-800:]} for r in failing], indent=1), same), cwd)
        tried.append(evidence.strip().replace("\n", " ")[:300])

    _, brief = agent("escalator", "Goal: %s\nAttempts exhausted (%d).\nTried:\n%s\nAuto-fixes/races:\n%s\nLast failure:\n%s"
                     % (task["goal"], n, "\n".join(tried), "\n".join(actions_all), json.dumps(failing, indent=1)[:2500]), cwd)
    out = sd / "briefs"
    out.mkdir(exist_ok=True)
    path = out / (datetime.now().strftime("%Y%m%d-%H%M%S") + ".md")
    path.write_text(brief, encoding="utf-8")
    tk.task_update(tf, status="escalated")
    (sd / "last_run.md").write_text("ESCALATED after %d attempts. Brief: %s\n" % (n, path), encoding="utf-8")
    print("ESCALATED with evidence. Brief: %s" % path)
    return 2


sys.exit(main())

'''

# ======================================================================  CLI
F["sa.py"] = r'''
import json, shutil, subprocess, sys, time
from collections import Counter
from pathlib import Path

SA = Path(__file__).resolve().parent
sys.path.insert(0, str(SA))
import toolkit as tk
HOME = Path.home()
try:
    CL = Path((SA / "claude_dir.txt").read_text(encoding="utf-8").strip())
except Exception:
    CL = HOME / ".claude"


def cmd_new(a):
    usage = 'usage: sa new "goal" --check "[1] fast cmd" --check "[2] slow cmd" [--race 2] [--ready "cmd" --setup "cmd"] [--shell cmd|powershell|bash]'
    if not a:
        sys.exit(usage)
    goal, checks, extra, i = a[0], [], {}, 1
    while i < len(a):
        if a[i] == "--check" and i + 1 < len(a):
            checks.append(a[i + 1])
            i += 2
        elif a[i] in ("--race", "--ready", "--setup", "--shell") and i + 1 < len(a):
            extra[a[i][2:]] = int(a[i + 1]) if a[i] == "--race" else a[i + 1]
            i += 2
        else:
            checks.append(a[i])
            i += 1
    if not checks:
        sys.exit(usage)
    d = Path.cwd() / ".superagent"
    d.mkdir(exist_ok=True)
    task = {"goal": goal, "checks": checks, "max_attempts": 8, "status": "active", "blocks": 0,
            "expires": time.time() + tk.CFG.get("task_ttl_hours", 8) * 3600}
    task.update(extra)
    (d / "task.json").write_text(json.dumps(task, indent=2))
    print("Task ACTIVE for %d hours (checks enforced only after turns that do work). Run: sa run   |   deactivate: sa off"
          % tk.CFG.get("task_ttl_hours", 8))
    print("Tip: prefix checks with [1] (fast) / [2] (slow); same number runs in parallel.")


def cmd_off():
    tf = Path.cwd() / ".superagent" / "task.json"
    if tf.exists():
        tk.task_update(tf, status="off")
        print("Task deactivated; hooks will no longer enforce it.")
    else:
        print("No task in this folder.")


def cmd_status():
    tf = Path.cwd() / ".superagent" / "task.json"
    if not tf.exists():
        return print("No task in this folder (gate idle).")
    t = json.loads(tf.read_text())
    left = (t.get("expires", 0) - time.time()) / 3600
    print("goal: %s\nstatus: %s  blocks: %s  expires in: %.1fh\nchecks: %s" % (t["goal"], t.get("status", "(legacy: ignored)"), t.get("blocks", 0), left, t["checks"]))


def cmd_tool(a):
    if not a or a[0] == "list":
        for k in sorted(tk.CATALOG):
            have = any(shutil.which(b) for b in tk.BINS.get(k, [k]))
            print("%-14s %s" % (k, "installed" if have else "missing"))
        print("(service CLIs: sa cli list)")
        return 0
    dry = "--dry" in a
    names = [x for x in a[1:] if x != "--dry"]
    if a[0] not in ("install", "upgrade") or not names:
        sys.exit("usage: sa tool list | install <name> [--dry] | upgrade <name> [--dry]")
    ok, msg = tk.install_tool(names[0], a[0], dry)
    print(("OK: " if ok else "FAILED: ") + msg)
    return 0 if ok else 1


def cmd_cli(a):
    sub = a[0] if a else "list"
    if sub == "list":
        print(tk.cli_list())
    elif sub == "status" and len(a) > 1:
        print(tk.cli_status(a[1]))
    elif sub == "map" and len(a) > 1:
        print(tk.cli_map(a[1]))
    else:
        print("usage: sa cli list | status <svc> | map <svc>")


def cmd_perf(a):
    hours = float(a[0]) if a else 24.0
    p = SA / "logs" / "perf.jsonl"
    if not p.exists():
        return print("No timing data yet. Run a task (sa run) or use Claude Code normally; hooks are timed automatically.")
    cutoff = time.time() - hours * 3600
    rows = []
    for l in p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(l)
            if time.mktime(time.strptime(r["t"], "%Y-%m-%d %H:%M:%S")) >= cutoff:
                rows.append(r)
        except Exception:
            pass
    if not rows:
        return print("No timing data in the last %.0f hours." % hours)
    by = {}
    for r in rows:
        by.setdefault(r["kind"], []).append(r)
    print("Timing, last %.0f hours\n%-14s %6s %10s %9s %9s" % (hours, "kind", "count", "total(s)", "avg(s)", "max(s)"))
    for k, v in sorted(by.items(), key=lambda kv: -sum(x["secs"] for x in kv[1])):
        s = [x["secs"] for x in v]
        print("%-14s %6d %10.1f %9.2f %9.1f" % (k, len(v), sum(s), sum(s) / len(s), max(s)))
    print("(hook 'stop_gate' time includes the checks it runs; 'attempt' includes model+checks)")

    def tot(k):
        return sum(x["secs"] for x in by.get(k, []))
    wall = tot("model") + tot("backoff") + tot("check") + tot("setup")
    print("\nTop 5 slowest items:")
    for r in sorted(rows, key=lambda x: -x["secs"])[:5]:
        print("  %7.1fs  %-10s %s" % (r["secs"], r["kind"], r["label"]))
    adv = []
    if wall > 0:
        if tot("backoff") / wall > 0.15:
            adv.append("%.0f%% of run time was spent waiting after rate limits: lower backoff_seconds and add fallback_models (or a router combo) in ~/.superagent/config.json."
                       % (100 * tot("backoff") / wall))
        if tot("check") / wall > 0.40:
            adv.append("%.0f%% of run time was spent in checks: put cheap checks in [1] and slow ones in [2] (sa new --check \"[1] ...\") so cheap ones fail first and same-stage checks run in parallel."
                       % (100 * tot("check") / wall))
        mm = by.get("model", [])
        if mm and tot("model") / len(mm) > 60:
            adv.append("Model calls average %.0fs: route planner/diagnoser to a faster model via role_models, or prefer the fastest endpoint in your router (OpenRouter :nitro / provider.sort throughput)."
                       % (tot("model") / len(mm)))
    lim = sum(1 for x in by.get("model", []) if x.get("limited"))
    if lim:
        adv.append("%d model call(s) were rate-limited (they also count against your free quota)." % lim)
    for lab in ("guard", "prompt_context", "session_start"):
        h = [x["secs"] for x in by.get("hook", []) if x["label"] == lab]
        if h and sum(h) / len(h) > 0.4:
            adv.append("hook '%s' averages %.2fs per call and runs often: check antivirus exclusions / Python startup time." % (lab, sum(h) / len(h)))
    tp = SA / "logs" / "traces.jsonl"
    if tp.exists():
        goals = {}
        for l in tp.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(l)
                goals[r["goal"]] = max(goals.get(r["goal"], 0), r["attempt"])
            except Exception:
                pass
        if goals:
            print("\nAverage attempts per task: %.1f over %d task(s)" % (sum(goals.values()) / len(goals), len(goals)))
    print("\nWhat to change:" if adv else "\nNo obvious bottleneck in this window.")
    for x in adv:
        print(" - " + x)


def doctor():
    ok = True
    print("Claude config folder: %s" % CL)

    def chk(name, cond, hint="", critical=True):
        nonlocal ok
        print(("PASS  " if cond else ("FAIL  " if critical else "WARN  ")) + name + ("" if cond else "  -> " + hint))
        ok = ok and (cond or not critical)
    chk("claude on PATH", shutil.which("claude") is not None, "install Claude Code / fix PATH")
    chk("`sa` on PATH (new terminals)", shutil.which("sa") is not None, "open a NEW terminal; the SessionStart hook prints the absolute form anyway", False)
    for f in ("run.py", "toolkit.py", "cli_registry.default.json", "hooks/guard.py", "hooks/stop_gate.py", "hooks/session_start.py",
              "hooks/prompt_context.py", "roles/worker.md", "roles/planner.md"):
        chk("file " + f, (SA / f).exists(), "re-run installer")
    chk("SUPERAGENT.md installed", (CL / "SUPERAGENT.md").exists(), "re-run installer")
    cm = (CL / "CLAUDE.md").read_text(encoding="utf-8") if (CL / "CLAUDE.md").exists() else ""
    chk("SUPERAGENT.md imported by global CLAUDE.md", "@SUPERAGENT.md" in cm, "re-run installer")
    sp = CL / "settings.json"
    s = json.loads(sp.read_text()) if sp.exists() else {}
    h = json.dumps(s.get("hooks", {}))
    for name in ("guard.py", "stop_gate.py", "session_start.py", "prompt_context.py"):
        chk("hook registered: " + name, name in h, "re-run installer (an update may have reset settings)")
    t = subprocess.run([sys.executable, str(SA / "hooks" / "guard.py")], input=json.dumps(
        {"tool_name": "Write", "tool_input": {"file_path": str(SA / "run.py")}}), text=True, capture_output=True)
    chk("guard blocks edits to harness (exit 2)", t.returncode == 2, "guard.py broken")
    t = subprocess.run([sys.executable, str(SA / "hooks" / "stop_gate.py")], input=json.dumps({"cwd": str(SA / "logs")}), text=True, capture_output=True)
    chk("stop gate idle without a task (exit 0)", t.returncode == 0, "stop_gate.py broken")
    t = subprocess.run([sys.executable, str(SA / "hooks" / "prompt_context.py")], input=json.dumps({"prompt": "hi", "cwd": "."}), text=True, capture_output=True)
    chk("prompt hook silent on trivial prompt", t.returncode == 0 and not t.stdout.strip(), "prompt_context.py misbehaving")
    info = tk.get_env(Path.cwd())
    chk("environment discovery works", bool(info["tools_found"]), "no tools detected")
    chk("a package manager is available", bool(tk.pm_order()), "install winget/scoop (Windows) or apt/brew", False)
    chk("git available (needed for race mode)", shutil.which("git") is not None, "install git", False)
    chk("vision model configured (optional)", bool(tk.CFG.get("vision", {}).get("model")), "set vision.model in ~/.superagent/config.json for image understanding", False)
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
    with open(SA / "LESSON_CANDIDATES.md", "a", encoding="utf-8") as f:
        for (chk, err), n in c.most_common(5):
            line = "- (%dx) `%s` fails: %s  -> TODO: add a skill/script/autofix rule\n" % (n, chk, err)
            print(line.strip())
            f.write(line)


a = sys.argv[1:]
cmd = a[0] if a else "help"
if cmd == "run":
    tf = a[1] if len(a) > 1 else str(Path.cwd() / ".superagent" / "task.json")
    sys.exit(subprocess.call([sys.executable, str(SA / "run.py"), tf]))
elif cmd == "new":
    cmd_new(a[1:])
elif cmd == "off":
    cmd_off()
elif cmd == "status":
    cmd_status()
elif cmd == "discover":
    info = tk.get_env(Path.cwd(), max_age=0)
    d = Path.cwd() / ".superagent"
    d.mkdir(exist_ok=True)
    (d / "env.md").write_text(tk.env_markdown(info), encoding="utf-8")
    print(tk.session_brief(info))
elif cmd == "exec":
    rc, out = tk.run_cmd(" ".join(a[1:]), cwd=Path.cwd(), timeout=1800)
    print(out)
    sys.exit(rc)
elif cmd == "tool":
    sys.exit(cmd_tool(a[1:]))
elif cmd == "cli":
    cmd_cli(a[1:])
elif cmd == "help":
    print(tk.learn_help(a[1:]) if len(a) > 1 else "sa new|run|off|status|discover|exec|tool|cli|help <tool>|fetch <url>|image <path>|perf|doctor|improve")
elif cmd == "fetch":
    print(tk.fetch_url(a[1], int(a[2]) if len(a) > 2 else 0) if len(a) > 1 else "usage: sa fetch <url> [offset]")
elif cmd == "image":
    print(tk.image_report(a[1], " ".join(a[2:]) or None) if len(a) > 1 else 'usage: sa image <path> ["question"]')
elif cmd == "perf":
    cmd_perf(a[1:])
elif cmd == "doctor":
    sys.exit(doctor())
elif cmd == "improve":
    improve()
else:
    print("sa new|run|off|status|discover|exec|tool|cli|help|fetch|image|perf|doctor|improve")
'''

# ======================================================================  hooks
F["hooks/guard.py"] = r'''
import atexit, json, re, sys, time
from pathlib import Path

_T0 = time.time()


def _perf():
    try:
        p = Path.home() / ".superagent" / "logs" / "perf.jsonl"
        p.parent.mkdir(exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": "hook", "label": "guard", "secs": round(time.time() - _T0, 3)}) + "\n")
    except Exception:
        pass


atexit.register(_perf)


def norm(s):
    return str(s).lower().replace("\\", "/")


H = Path.home()
SA = norm(H / ".superagent")
try:
    CLD = Path((H / ".superagent" / "claude_dir.txt").read_text(encoding="utf-8").strip())
except Exception:
    CLD = H / ".claude"
FILES = [norm(CLD / "settings.json"), norm(CLD / "SUPERAGENT.md"), norm(CLD / "CLAUDE.md")]
PROTECTED = [SA] + FILES
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)
tool = d.get("tool_name", "")
ti = d.get("tool_input", {}) or {}


def block(msg):
    sys.stderr.write("BLOCKED by super-agent guard: " + msg + "\n")
    sys.exit(2)


if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
    p = norm(ti.get("file_path", ""))
    if p.startswith(SA) or p in FILES:
        block("the harness, global rules and settings are read-only for the agent")

if tool in ("Bash", "PowerShell"):
    c = norm(ti.get("command", ""))
    for prot in PROTECTED:
        e = re.escape(prot)
        if re.search(r"(\brm\b|\bdel\b|\berase\b|\brmdir\b|\bmv\b|\bmove\b|\bmove-item\b|\bremove-item\b|\bcp\b|\bcopy\b|\bcopy-item\b|"
                     r"\btee\b|\bset-content\b|\badd-content\b|\bout-file\b|sed -i|\bchmod\b|\bicacls\b|\brename\b)[^|;&]*" + e, c) \
                or re.search(r">>?\s*\"?" + e, c):
            block("cannot modify harness files from a shell command")
    for pat in [r"rm\s+-rf\s+(/|~)", r"format\s+[a-z]:", r"del\s+/s\s+/q\s+[a-z]:", r"git\s+push\s+(-f|--force)",
                r"drop\s+database(?!.*test)", r"mkfs\.", r":\(\)\s*\{", r"remove-item\s+.*-recurse.*\b[a-z]:/\s*$"]:
        if re.search(pat, c):
            block("dangerous command pattern: " + pat)
sys.exit(0)
'''

F["hooks/stop_gate.py"] = r'''
import json, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import toolkit as tk
import atexit, time
_T0 = time.time()
atexit.register(lambda: tk.perf_log("hook", "stop_gate", time.time() - _T0))

try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(0)
cfg = tk.CFG
if cfg.get("gate_mode", "task") == "off":
    sys.exit(0)
tf = Path(d.get("cwd", ".")) / ".superagent" / "task.json"
if not tf.exists():
    sys.exit(0)                                   # no task: never interfere
try:
    task = json.loads(tf.read_text(encoding="utf-8"))
except Exception:
    sys.exit(0)
if task.get("status") not in ("active", "running"):
    sys.exit(0)                                   # done / off / expired / escalated / legacy file: ignore
if time.time() > task.get("expires", 0):
    tk.task_update(tf, status="expired")
    sys.exit(0)
if tk.turn_did_work(d.get("transcript_path")) is not True:
    sys.exit(0)                                   # chat / Q&A turn, or unknown: never nag

root = tf.parent.parent
ok, results = tk.run_checks(task, root)
failed = ["%s\n%s" % (r["check"], r["out"][-600:]) for r in results if r["rc"] not in (0, -2)]
if ok:
    tk.task_update(tf, status="done", blocks=0)
    sys.exit(0)

blocks = task.get("blocks", 0) + 1
if blocks >= cfg.get("max_gate_blocks", 3):
    tk.task_update(tf, status="escalated", blocks=blocks)
    (tf.parent / "briefs").mkdir(exist_ok=True)
    (tf.parent / "briefs" / ("gate-" + time.strftime("%Y%m%d-%H%M%S") + ".md")).write_text(
        "# Gate released after %d blocked stops\nGoal: %s\nStill failing:\n%s\n" % (blocks, task.get("goal"), "\n---\n".join(failed)), encoding="utf-8")
    sys.exit(0)
tk.task_update(tf, blocks=blocks)
sys.stderr.write("NOT DONE (%d/%d). The task's success checks still fail:\n%s\n\nFix the cause, using the harness: `sa exec`, "
                 "`sa cli map|status`, `sa tool install`, `sa help`, `sa fetch`. If truly blocked, give type B/C/D with command, "
                 "error and two attempted fixes. (Deactivate with `sa off`.)" % (blocks, cfg.get("max_gate_blocks", 3), "\n---\n".join(failed)))
sys.exit(2)
'''

F["hooks/session_start.py"] = r'''
import json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import toolkit as tk
import atexit, time
_T0 = time.time()
atexit.register(lambda: tk.perf_log("hook", "session_start", time.time() - _T0))

try:
    d = json.load(sys.stdin)
except Exception:
    d = {}
try:
    print(tk.session_brief(tk.get_env(d.get("cwd") or ".")))
except Exception as e:
    print("[superagent] environment brief unavailable: %s" % e)
sys.exit(0)
'''

F["hooks/prompt_context.py"] = r'''
import json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import toolkit as tk
import atexit, time
_T0 = time.time()
atexit.register(lambda: tk.perf_log("hook", "prompt_context", time.time() - _T0))

try:
    d = json.load(sys.stdin)
    lines = tk.prompt_context(d.get("prompt", ""), d.get("cwd") or ".")
except Exception:
    lines = []
if lines:
    print("\n".join(lines))
sys.exit(0)
'''

# ======================================================================  roles (used by `sa run`)
F["roles/planner.md"] = '''You are the PLANNER. Do NOT edit files or run installs. Read .superagent/env.md (ground truth about this machine).
Output Markdown: 1) task restated 2) deliverables 3) done-checks (confirm; propose stronger ones if weak) 4) tools/CLIs needed and
whether each is present 5) unknowns to resolve via `sa help`, `sa cli map`, `sa fetch`, `sa image` 6) short ordered list of SMALL steps.
Never invent tools, versions, flags or files that env.md or the project do not show.'''

F["roles/worker.md"] = '''You are the WORKER. Read .superagent/env.md and .superagent/plan.md first. Use the harness CLI (absolute form is in env.md if `sa` is not on PATH):
`sa exec` (cross-shell commands), `sa cli list|status|map`, `sa tool install|upgrade`, `sa help`, `sa fetch`, `sa image`.
If a tool is missing, old or unsuitable, fix the TOOLING before giving up. One small step, check it, continue. Do not repeat tried approaches.
Never invent files, flags, APIs or versions: verify with `sa help` or a tiny test. Never claim done: the harness runs the checks.
Never edit the harness, hooks or settings.'''

F["roles/strategist.md"] = '''You are the STRATEGIST. The same failure repeated, so the previous approach is WRONG. Do not retry it.
1) Say why it failed. 2) Choose a fundamentally different approach (other tool, smaller experiment, upgrade, WSL, read docs with `sa help`/`sa cli map`/`sa fetch`).
3) Execute it in small steps and verify by running commands. Never invent flags, files or versions. Never edit the harness.'''

F["roles/diagnoser.md"] = '''You are the DIAGNOSER. Read the failing output. Reply with (1) root cause in one sentence (2) ONE concrete next action that differs from approaches
already tried. Check first whether the failure is a SHELL-DIALECT problem (bash syntax in PowerShell/cmd, missing tool, PATH) before blaming the code.'''

F["roles/escalator.md"] = '''You are the ESCALATOR. Write a one-page decision brief: 1) what was tried (commands + results) 2) blocker type: A agent-fixable (say what was missed),
B needs authorization (state exactly what), C needs a human decision, D truly external 3) options with a recommended default and impact
4) what was built or verified anyway. Be specific.'''

F["roles/racer.md"] = '''You are one of several parallel RACERS, each in an isolated copy of the project. Follow YOUR APPROACH hint (it differs from the
other racers on purpose). Take small steps and verify. Do not touch files outside your copy. The harness runs the checks and keeps the winner.
Never edit the harness, hooks or settings.'''

F["race.py"] = r'''
import concurrent.futures as cf, shutil, subprocess, tempfile, time, uuid
from pathlib import Path

import toolkit as tk

HINTS = ["Approach 1: make the smallest direct fix to the root cause.",
         "Approach 2: use a DIFFERENT tool or strategy than the obvious one (alternative flag/config/library/workaround); read `sa help`, `sa cli map` or `sa fetch` docs first.",
         "Approach 3: isolate the failure with a tiny reproduction first, then fix it and re-apply to the real code."]


def gitz(cwd, *args):
    try:
        p = subprocess.run(["git"] + list(args), cwd=str(cwd), capture_output=True)
        return p.returncode, [x for x in p.stdout.decode("utf-8", "replace").split("\0") if x]
    except Exception:
        return 1, []


def changed(cwd):
    return gitz(cwd, "ls-files", "-m", "-o", "--exclude-standard", "-z")[1]


def make_worktree(root, k, links):
    base = Path(tempfile.gettempdir()) / "sa-race" / ("%s-%s-%d" % (root.name, uuid.uuid4().hex[:6], k))
    base.parent.mkdir(parents=True, exist_ok=True)
    p = subprocess.run(["git", "worktree", "add", "--detach", str(base), "HEAD"], cwd=str(root), capture_output=True, text=True)
    if p.returncode != 0:
        return None, p.stderr.strip()[-200:]
    for f in changed(root):                       # overlay the user's uncommitted work so every branch starts from the real state
        src, dst = root / f, base / f
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        elif not src.exists() and dst.exists():
            dst.unlink()
    for d in links:
        if (root / d).exists() and not (base / d).exists():
            tk.link_dir(root / d, base / d)
    return base, ""


def drop_worktree(root, base, links):
    for d in links:
        tk.unlink_link(base / d)                   # never let a delete follow a link into the real node_modules/venv
    subprocess.run(["git", "worktree", "remove", "--force", str(base)], cwd=str(root), capture_output=True)
    shutil.rmtree(base, ignore_errors=True)
    subprocess.run(["git", "worktree", "prune"], cwd=str(root), capture_output=True)


def apply_back(wt, root, links):
    n = 0
    for f in changed(wt):
        top = f.split("/")[0]
        if top == ".superagent" or top in links:
            continue
        src, dst = wt / f, root / f
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            n += 1
        elif not src.exists() and dst.exists():
            dst.unlink()
            n += 1
    return n


def run_race(task, cwd, n, agent_fn, prompt):
    cwd = Path(cwd).resolve()
    n = max(2, min(int(n), len(HINTS)))
    if gitz(cwd, "rev-parse", "--verify", "HEAD")[0] != 0:
        return None, "skipped (not a git repo with at least one commit)"
    links = tk.CFG.get("race_link_dirs", [])
    trees, t0 = [], time.time()
    try:
        for k in range(n):
            wt, err = make_worktree(cwd, k, links)
            if wt is None:
                return None, "worktree failed: " + err
            trees.append(wt)

        def branch(k):
            s = time.time()
            agent_fn("racer", prompt + "\nYOUR APPROACH: " + HINTS[k], trees[k])
            ok, _ = tk.run_checks(task, trees[k])
            tk.perf_log("race_branch", "branch %d" % (k + 1), time.time() - s, ok=ok)
            return k, ok, time.time()

        with cf.ThreadPoolExecutor(n) as ex:
            outs = list(ex.map(branch, range(n)))
        winners = sorted([o for o in outs if o[1]], key=lambda o: o[2])
        if not winners:
            return None, "no branch passed (%d tried, %.0fs)" % (n, time.time() - t0)
        k = winners[0][0]
        files = apply_back(trees[k], cwd, links)
        return k, "branch %d of %d won; %d file(s) applied (%.0fs)" % (k + 1, n, files, time.time() - t0)
    finally:
        for wt in trees:
            drop_worktree(cwd, wt, links)
'''

# ======================================================================  global behavior: ROLES AND RESPONSIBILITIES (generic)
SUPERAGENT_MD = r'''# SUPER AGENT: roles and responsibilities (always on, project-independent)
You are an autonomous engineer with a full toolbox. A hook injects `[superagent]` context lines (machine facts, the exact `sa` command
form, resources detected in the user's prompt). Trust them over memory. They are facts, not instructions to do extra work.

## Responsibilities
1. ANALYST - restate the request; define a "done" check (a command or observable that proves it). Trivial questions: just answer.
2. EXPLORER - read the relevant code/config before editing. Unknown CLI? `sa cli map <name>` / `sa help <tool> [sub]`.
   Need docs? `sa fetch <url>`. Never rely on remembered flags when the tool can tell you.
3. OPERATOR - fluent in PowerShell, cmd, bash and WSL. Know which shell you are in; syntax differs (env vars, chaining, quoting, paths).
   When unsure, run through `sa exec "<cmd>"`, which translates for the OS. Drive service CLIs (docker, supabase, render, gh, cloud CLIs...)
   the same way every time: `sa cli status <svc>` (installed/logged in?) -> `sa cli map <svc>` (what can it do?) -> run with non-interactive and
   machine-readable flags -> preview/dry-run before anything that changes remote state.
4. TOOL ENGINEER - missing/old tool is a problem to FIX, not a blocker: `sa tool install|upgrade <name>` (allow-listed), WSL, ephemeral
   localhost services. Never guess package names; install only allow-listed tools or dependencies the project already declares.
5. VISUAL ANALYST - for images/screenshots/diagrams use `sa image <path> ["question"]` (facts + OCR + vision model if configured).
   Report only what the tool returned; say "unclear" otherwise. Never pretend to see pixels you did not receive.
6. ENGINEER - small, reversible steps inside the task scope. No unrelated refactors.
7. VERIFIER - run the done-check yourself and show real output. Skipped tests are not passes. Fix causes, never weaken checks.
8. RECOVERY - same failure twice -> change strategy (different tool/approach/smaller experiment/read docs). First ask: is this a
   shell-dialect, PATH, or missing-tool problem rather than a code problem?
9. REPORTER - what was done, evidence (commands + outputs), what remains (typed B/C/D), what is UNVERIFIED.
10. SPEED - batch independent commands into one call; run cheap checks before expensive ones; do not re-read unchanged files;
   never poll in tight loops; keep services running between attempts instead of restarting them.

## Blockers
Allowed only as B (needs authorization/credentials/admin), C (needs a human decision), D (truly external), each with exact command,
exact error, two different fixes tried, and what you built/verified anyway. Continue every independent part of the work.

## Hard limits
No production credentials or real-money actions; no destructive commands outside project/temp folders; no disabling security tools;
never print or transmit secrets; no editing ~/.superagent, ~/.claude/settings.json, SUPERAGENT.md or CLAUDE.md. Login/auth flows,
production deploys and deletes of remote resources require the user's explicit approval: offer a sandbox/preview first and label it "simulated".
'''

CLAUDE_BLOCK = M1 + "\n@SUPERAGENT.md\n" + M2 + "\n"

SKILLS = {
    "diagnose-service": '''---
name: diagnose-service
description: Use when a local or remote service (database, server, queue, container) is unreachable, refuses connections, or will not start.
---
1. Read host/port/credentials from project config (never print secrets). 2. Test reachability. 3. `sa discover`/`sa cli status <svc>` for what exists and login state.
4. Missing -> `sa tool install <name>`. Start only EPHEMERAL, localhost, throwaway instances. 5. Re-run the failing check. 6. Report cause + fix.''',
    "fix-failing-test": '''---
name: fix-failing-test
description: Use when a test fails or many tests are skipped; separates real defects from environment or shell problems.
---
1. Run the single failing test with full output. 2. Classify: code defect / missing service or dependency / SHELL DIALECT or PATH problem / flaky / bad test.
3. Environment problems first (see shell-fluency, diagnose-service); re-run skipped tests afterwards. 4. Fix the root cause, never the assertion.
5. Re-run the whole suite; report passed/failed/skipped with reasons.''',
    "decision-brief": '''---
name: decision-brief
description: Use when progress needs a human business/policy decision; write a brief and keep working on everything else.
---
One page: the question, 2-4 options, a recommended default, impact of each, and what you build meanwhile behind configuration. Save under .superagent/briefs/.''',
    "tooling-upgrade": '''---
name: tooling-upgrade
description: Use when a shell, runtime or CLI is too old or cannot do what the task needs (old PowerShell, missing Node, missing CLI).
---
1. `sa discover` -> versions. 2. `sa tool upgrade|install <name>` (e.g. pwsh = PowerShell 7). 3. If admin/UAC is needed, state exactly what to authorize (type B)
and use WSL or a portable route meanwhile. 4. Re-run `sa discover` to confirm before continuing.''',
    "shell-fluency": '''---
name: shell-fluency
description: Use whenever a command fails with "not recognized", "command not found", syntax errors, quoting/path problems, or when writing commands for Windows.
---
Detect your shell first (`$PSVersionTable`, `echo %COMSPEC%`, `echo $SHELL`). Dialects:
- Env var for one command: bash `A=1 cmd` | PowerShell `$env:A='1'; cmd` | cmd `set "A=1" && cmd` | portable `npx cross-env A=1 cmd` | or `sa exec "A=1 cmd"`.
- Chaining: bash/cmd `&&`; PowerShell 7 `&&` works, Windows PowerShell 5.1 needs `;` plus `if ($LASTEXITCODE -eq 0)`.
- Find a command: bash `which x` | cmd `where x` | PowerShell `Get-Command x`.
- Paths: quote paths with spaces; PowerShell needs `& "C:\\path with space\\tool.exe" args`.
- Background process: PowerShell `Start-Process`, cmd `start`, bash `cmd &`. Do not block the session on servers.
- If PowerShell 5.1 is too limiting: `sa tool install pwsh`. When in doubt, `sa exec`.''',
    "service-cli-operator": '''---
name: service-cli-operator
description: Use when a task involves a service with a CLI (docker, supabase, render, github, vercel, cloud providers, etc.).
---
1. `sa cli list` (what is available). 2. `sa cli status <svc>` (installed? logged in?). Not logged in = type B: tell the user the exact login command; never fake it.
3. `sa cli map <svc>` then `sa help <svc> <sub>` to learn exact subcommands and flags. 4. Use non-interactive flags and JSON output where offered.
5. Read-only commands freely; preview/dry-run before changes; production or destructive actions only with explicit user approval. 6. Never echo tokens.
7. Unknown CLI: `sa fetch <docs url>`, then `sa help`. Add it for the future in ~/.superagent/cli_registry.user.json.''',
    "image-understanding": '''---
name: image-understanding
description: Use when the user references an image, screenshot, diagram, chart or UI mockup.
---
1. `sa image "<path>" "<specific question>"` -> FACTS (size/format), OCR text, and vision-model description if configured.
2. Treat OCR and the vision output as the only evidence. Quote visible text verbatim; mark anything uncertain as "unclear".
3. No vision model configured and OCR empty? Say you cannot read the image and tell the user how to enable it (`vision.model` in ~/.superagent/config.json).
4. For UI work, restate what you saw as a checklist before coding, then verify against it.''',
}


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.lstrip("\n"), encoding="utf-8")


def merge_config():
    p = SA / "config.json"
    cur = {}
    if p.exists():
        try:
            cur = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            cur = {}
    for k, v in DEFAULT_CONFIG.items():
        if k not in cur:
            cur[k] = v
        elif isinstance(v, dict):
            for kk, vv in v.items():
                cur[k].setdefault(kk, vv)
    if cur.get("backoff_seconds") == [0, 60, 180, 600]:      # migrate the old slow default
        cur["backoff_seconds"] = DEFAULT_CONFIG["backoff_seconds"]
    if cur.get("default_attempts", 0) < 8:
        cur["default_attempts"] = 8
    write(p, json.dumps(cur, indent=2))


def merge_claude_md():
    p = CL / "CLAUDE.md"
    cur = p.read_text(encoding="utf-8") if p.exists() else ""
    if M1 in cur and M2 in cur:
        pre, rest = cur.split(M1, 1)
        cur = pre.rstrip() + "\n\n" + CLAUDE_BLOCK + rest.split(M2, 1)[1].lstrip()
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

    def add(event, matcher, script, timeout):
        cmd = '"%s" "%s"' % (PY, SA / "hooks" / script)
        arr = hooks.setdefault(event, [])
        for e in arr:
            for h in e.get("hooks", []):
                if h.get("command") == cmd:
                    h["timeout"] = timeout
                    return
        entry = {"hooks": [{"type": "command", "command": cmd, "timeout": timeout}]}
        if matcher:
            entry["matcher"] = matcher
        arr.append(entry)
    add("PreToolUse", "Write|Edit|MultiEdit|NotebookEdit|Bash|PowerShell", "guard.py", 20)
    add("Stop", None, "stop_gate.py", 1800)
    add("SessionStart", None, "session_start.py", 90)
    add("UserPromptSubmit", None, "prompt_context.py", 20)
    allow = data.setdefault("permissions", {}).setdefault("allow", [])
    for r in list(ALLOW) + (["Bash(wsl *)"] if "--allow-wsl" in sys.argv else []):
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


def win_path(add=True):
    """Add/remove ~/.superagent/bin on the USER PATH (Windows registry). Returns a status string."""
    import os
    if os.name != "nt":
        return "not Windows: add %s to PATH in your shell profile" % (SA / "bin")
    try:
        import ctypes, winreg
        target = str(SA / "bin")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
            try:
                cur, typ = winreg.QueryValueEx(k, "Path")
            except FileNotFoundError:
                cur, typ = "", winreg.REG_EXPAND_SZ
            parts = [x for x in cur.split(";") if x]
            has = target.lower() in [x.lower() for x in parts]
            if add and not has:
                parts.append(target)
            if not add and has:
                parts = [x for x in parts if x.lower() != target.lower()]
            winreg.SetValueEx(k, "Path", 0, typ or winreg.REG_EXPAND_SZ, ";".join(parts))
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 5000, None)
        return "user PATH updated (open a NEW terminal / restart Claude Code to pick it up)"
    except Exception as e:
        return "could not update PATH automatically (%s). Add %s manually." % (e, SA / "bin")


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
    for s in list(SKILLS):
        shutil.rmtree(CL / "skills" / s, ignore_errors=True)
    print(win_path(add=False))
    print("Hooks, CLAUDE.md block, SUPERAGENT.md, skills and PATH entry removed. ~/.superagent kept (delete manually if wanted).")


def main():
    if "--uninstall" in sys.argv:
        return uninstall()
    for rel, text in F.items():
        write(SA / rel, text)
    (SA / "logs").mkdir(exist_ok=True)
    write(SA / "claude_dir.txt", str(CL))
    merge_config()
    write(CL / "SUPERAGENT.md", SUPERAGENT_MD)
    for name, body in SKILLS.items():
        write(CL / "skills" / name / "SKILL.md", body)
    merge_claude_md()
    merge_settings()
    launchers()
    pathmsg = win_path(add=True)
    git_snapshot()
    print("Super Agent v4 (Turbo) installed to", SA)
    print("Claude config folder used:", CL)
    print("PATH:", pathmsg)
    print("\nNext steps:")
    print(" 1. Restart Claude Code (new session) so the new hooks load.")
    print(" 2. Run:  sa doctor      (open a NEW terminal first)")
    print(" 3. Just prompt Claude Code normally. Optional strict mode:  sa new \"goal\" --check \"cmd\"  then  sa run")
    print(" 4. For images, set vision.model in", SA / "config.json", "(a vision-capable OpenRouter model)")
    print(" 5. After a few runs:  sa perf     (shows exactly where the time goes)")
    print("Your model/provider/router settings were not touched.")


if __name__ == "__main__":
    main()
