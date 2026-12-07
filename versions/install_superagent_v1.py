#!/usr/bin/env python3
"""
Super Agent harness installer (local-only, user-level, safe to re-run).

Installs into:
  ~/.superagent/   the harness (orchestrator, hooks, roles, logs, git history)
  ~/.claude/       global CLAUDE.md block, skills, hooks + permissions merged into settings.json

It does NOT touch your model/provider/router settings (ANTHROPIC_BASE_URL, OmniRoute, keys).
Usage:  python install_superagent.py            (install / update)
        python install_superagent.py --uninstall
"""
import json, os, shutil, stat, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
SA = HOME / ".superagent"
CL = HOME / ".claude"
PY = sys.executable
M1, M2 = "<!-- SUPERAGENT:START -->", "<!-- SUPERAGENT:END -->"

ALLOW = [
    "Bash(git status*)", "Bash(git diff*)", "Bash(git log*)",
    "Bash(pytest*)", "Bash(python -m pytest*)", "Bash(npm test*)", "Bash(npm run *)",
]

F = {}  # files under ~/.superagent

F["config.json"] = json.dumps({
    "claude_args": ["--permission-mode", "dontAsk"],
    "default_attempts": 6,
    "backoff_seconds": [0, 60, 180, 600],
}, indent=2)

# ---------------------------------------------------------------- orchestrator
F["run.py"] = r'''
import hashlib, json, shutil, subprocess, sys, time
from datetime import datetime
from pathlib import Path

SA = Path(__file__).resolve().parent
CFG = json.loads((SA / "config.json").read_text())
TRACES = SA / "logs" / "traces.jsonl"

def sh(cmd, cwd, timeout=900):
    try:
        p = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr)[-3000:]
    except subprocess.TimeoutExpired:
        return 124, "TIMEOUT after %ss" % timeout

def agent(role, prompt, cwd):
    exe = shutil.which("claude")
    if not exe:
        sys.exit("claude not found on PATH")
    text = (SA / "roles" / (role + ".md")).read_text() + "\n\n" + prompt
    for wait in CFG["backoff_seconds"]:
        time.sleep(wait)
        try:
            p = subprocess.run([exe, "-p", text] + CFG["claude_args"], cwd=cwd,
                               capture_output=True, text=True, timeout=1800)
        except subprocess.TimeoutExpired:
            return 124, "agent timeout"
        out = (p.stdout or "") + (p.stderr or "")
        if "429" in out or "rate limit" in out.lower():
            continue  # free-tier throttle: back off instead of burning requests
        return p.returncode, out[-3000:]
    return 429, "rate limited after all backoffs"

def verify(task, cwd):
    results = []
    for c in task["checks"]:
        rc, out = sh(c, cwd)
        results.append({"check": c, "rc": rc, "out": out[-800:]})
    return all(r["rc"] == 0 for r in results), results

def trace(rec):
    TRACES.parent.mkdir(exist_ok=True)
    with open(TRACES, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")

def main():
    tf = Path(sys.argv[1]).resolve()
    cwd = tf.parent.parent if tf.parent.name == ".superagent" else tf.parent
    task = json.loads(tf.read_text(encoding="utf-8"))
    checks_txt = "\n".join("- " + c for c in task["checks"])
    evidence = "(first attempt)"
    for i in range(task.get("max_attempts", CFG["default_attempts"])):
        agent("worker",
              "GOAL: %s\nSUCCESS = these commands all exit 0 (run by the harness, not by you):\n%s\n"
              "EVIDENCE FROM PREVIOUS ATTEMPT:\n%s" % (task["goal"], checks_txt, evidence), cwd)
        ok, results = verify(task, cwd)
        failing = [r for r in results if r["rc"]]
        first = (failing[0]["out"].strip().splitlines() or [""])[0][:160] if failing else ""
        trace({"t": datetime.now().isoformat(timespec="seconds"), "project": str(cwd),
               "goal": task["goal"], "attempt": i + 1, "ok": ok,
               "failing_check": failing[0]["check"] if failing else None, "first_error": first,
               "sig": hashlib.md5((str(failing[0]["check"]) + first).encode()).hexdigest()[:8] if failing else None})
        if ok:
            print("DONE: all checks passed on attempt %d" % (i + 1))
            return 0
        _, evidence = agent("diagnoser",
              "Goal: %s\nThese checks failed:\n%s\nGive the root cause and ONE concrete fix."
              % (task["goal"], json.dumps(failing, indent=1)), cwd)
    _, brief = agent("escalator",
          "Goal: %s\nAttempts exhausted. Last evidence:\n%s\nWrite the decision brief." % (task["goal"], evidence), cwd)
    outdir = cwd / ".superagent" / "briefs"
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / (datetime.now().strftime("%Y%m%d-%H%M%S") + ".md")
    path.write_text(brief, encoding="utf-8")
    print("ESCALATED with evidence. Brief: %s" % path)
    return 2

sys.exit(main())
'''

# ---------------------------------------------------------------- CLI
F["sa.py"] = r'''
import json, subprocess, sys, shutil, os
from pathlib import Path
from collections import Counter

SA = Path(__file__).resolve().parent
HOME = Path.home()

def new(args):
    goal = args[0]
    checks = [a for a in args[1:] if a != "--check"]
    if not checks:
        sys.exit('usage: sa new "goal" --check "cmd1" --check "cmd2"')
    d = Path.cwd() / ".superagent"
    d.mkdir(exist_ok=True)
    (d / "task.json").write_text(json.dumps({"goal": goal, "checks": checks, "max_attempts": 6}, indent=2))
    print("Wrote", d / "task.json", "- now run: sa run")

def doctor():
    ok = True
    def chk(name, cond, hint=""):
        nonlocal ok
        print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else "  -> " + hint))
        ok = ok and cond
    chk("claude on PATH", shutil.which("claude") is not None, "install Claude Code / fix PATH")
    for f in ("run.py", "hooks/guard.py", "hooks/stop_gate.py", "roles/worker.md"):
        chk("file " + f, (SA / f).exists(), "re-run installer")
    sp = HOME / ".claude" / "settings.json"
    s = json.loads(sp.read_text()) if sp.exists() else {}
    cmds = json.dumps(s.get("hooks", {}))
    chk("PreToolUse guard registered", "guard.py" in cmds, "re-run installer (Claude Code update may have reset settings)")
    chk("Stop gate registered", "stop_gate.py" in cmds, "re-run installer")
    t = subprocess.run([sys.executable, str(SA / "hooks" / "guard.py")], input=json.dumps(
        {"tool_name": "Write", "tool_input": {"file_path": str(SA / "run.py")}}), text=True, capture_output=True)
    chk("guard blocks edits to harness (exit 2)", t.returncode == 2, "guard.py broken")
    t = subprocess.run([sys.executable, str(SA / "hooks" / "stop_gate.py")], input=json.dumps(
        {"cwd": str(SA / "logs")}), text=True, capture_output=True)
    chk("stop gate passive without task (exit 0)", t.returncode == 0, "stop_gate.py broken")
    print("\nALL GOOD" if ok else "\nPROBLEMS FOUND")
    return 0 if ok else 1

def improve():
    tp = SA / "logs" / "traces.jsonl"
    if not tp.exists():
        return print("No traces yet.")
    rows = [json.loads(l) for l in tp.read_text(encoding="utf-8").splitlines() if l.strip()]
    fails = [r for r in rows if not r["ok"]]
    c = Counter((r["failing_check"], r["first_error"]) for r in fails)
    print("runs: %d  failed attempts: %d" % (len(rows), len(fails)))
    out = SA / "LESSON_CANDIDATES.md"
    with open(out, "a", encoding="utf-8") as f:
        for (chk, err), n in c.most_common(5):
            line = "- (%dx) check `%s` fails with: %s  -> TODO: write a skill/script/rule that fixes this class\n" % (n, chk, err)
            print(line.strip()); f.write(line)
    print("Appended to", out, "- review it, then turn real patterns into skills/rules (human-approved).")

cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
if cmd == "run":
    tf = sys.argv[2] if len(sys.argv) > 2 else str(Path.cwd() / ".superagent" / "task.json")
    sys.exit(subprocess.call([sys.executable, str(SA / "run.py"), tf]))
elif cmd == "new":
    new(sys.argv[2:])
elif cmd == "doctor":
    sys.exit(doctor())
elif cmd == "improve":
    improve()
else:
    print('sa new "goal" --check "cmd" ...  |  sa run [task.json]  |  sa doctor  |  sa improve')
'''

# ---------------------------------------------------------------- hooks
F["hooks/guard.py"] = r'''
import json, re, sys
from pathlib import Path

def norm(s):
    return str(s).lower().replace("\\", "/")

SA = norm(Path.home() / ".superagent")
CLS = norm(Path.home() / ".claude" / "settings.json")
d = json.load(sys.stdin)
tool = d.get("tool_name", "")
ti = d.get("tool_input", {}) or {}

def block(msg):
    sys.stderr.write("BLOCKED by super-agent guard: " + msg + "\n")
    sys.exit(2)

if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
    p = norm(ti.get("file_path", ""))
    if p.startswith(SA) or p == CLS:
        block("the harness and its settings are read-only for the agent")

if tool == "Bash":
    c = norm(ti.get("command", ""))
    touches = (SA in c) or (CLS in c)
    if touches and re.search(r"(\brm\b|\bdel\b|\brmdir\b|\bmv\b|\bmove\b|\bcp\b|\bcopy\b|>|\btee\b|sed -i|\bchmod\b|\bicacls\b|\brename\b)", c):
        block("cannot modify harness files from a shell command")
    deny = [r"rm\s+-rf\s+(/|~)", r"format\s+[a-z]:", r"del\s+/s\s+/q\s+[a-z]:", r"git\s+push\s+(-f|--force)",
            r"drop\s+database(?!.*test)", r"mkfs\.", r":\(\)\s*\{"]
    for pat in deny:
        if re.search(pat, c):
            block("dangerous command pattern: " + pat)
sys.exit(0)
'''

F["hooks/stop_gate.py"] = r'''
import json, subprocess, sys
from pathlib import Path

d = json.load(sys.stdin)
if d.get("stop_hook_active"):      # already forced one continuation: never loop forever
    sys.exit(0)
tf = Path(d.get("cwd", ".")) / ".superagent" / "task.json"
if not tf.exists():                # ordinary session, no harness task: stay out of the way
    sys.exit(0)
task = json.loads(tf.read_text(encoding="utf-8"))
failed = []
for c in task.get("checks", []):
    try:
        p = subprocess.run(c, shell=True, cwd=tf.parent.parent, capture_output=True, text=True, timeout=900)
        if p.returncode != 0:
            failed.append("%s\n%s" % (c, (p.stdout + p.stderr)[-600:]))
    except subprocess.TimeoutExpired:
        failed.append(c + " (timeout)")
if failed:
    sys.stderr.write("NOT DONE. These success checks still fail - fix them, or state a typed blocker "
                     "(A/B/C/D) with command, error output and two attempted fixes:\n" + "\n---\n".join(failed))
    sys.exit(2)
sys.exit(0)
'''

# ---------------------------------------------------------------- roles
F["roles/worker.md"] = '''You are the WORKER node of a harness. Do the smallest set of actions that moves the GOAL toward its success checks.
- Use the evidence from the previous attempt. Do not repeat a fix that already failed.
- Prefer existing scripts and skills over inventing commands.
- Do not claim you are done: the harness runs the checks, not you.
- Never edit the harness, hooks or settings.'''

F["roles/diagnoser.md"] = '''You are the DIAGNOSER node. Read the failing check output. Reply with (1) root cause in one sentence,
(2) ONE concrete next action. If the output shows a missing service, tool or file, say exactly how to create or start it locally
(ephemeral, localhost only, throwaway data). Do not write code unless the fix needs it.'''

F["roles/escalator.md"] = '''You are the ESCALATOR node. Attempts are exhausted. Write a one-page decision brief in Markdown:
1. What was tried (commands and results). 2. Blocker type: A fixable-by-agent (then say what was missed), B needs authorization,
C needs a human decision, D truly external. 3. Options with a recommended default and the impact of each.
4. What was built or verified anyway (behind config, simulator-only, etc.). Be specific; no vague statements.'''

# ---------------------------------------------------------------- global CLAUDE.md block
CLAUDE_BLOCK = M1 + '''
# Operating contract (super-agent harness)
- Work in small steps. Write progress to files, not just chat.
- Before saying "blocked": show the exact command, the exact error, and two different fixes you tried.
- Classify any obstacle: A agent can fix it (so fix it), B needs authorization (say precisely what to authorize),
  C needs a human decision (write options + recommended default, continue other work), D truly external (use a simulator, label it).
- A missing local service (database, tool, dependency) is type A: diagnose and start an ephemeral, localhost-only, throwaway instance.
- Never use production credentials or move real money. Never count skipped tests as passing.
- Done means: the success checks pass. Run them; do not assume.
- Lessons: when you solve a new class of problem, add one line to ~/.superagent/LESSON_CANDIDATES.md (read-only for edits to harness code).
''' + M2 + "\n"

SKILLS = {
    "diagnose-service": '''---
name: diagnose-service
description: Use when a local service (database, server, queue) is unreachable, refused connections, or will not start.
---
1. Identify host/port from config. Test the port. 2. Check whether the binary exists (e.g. postgres, pg_ctl, initdb) and whether a container runtime is running.
3. If missing, start an EPHEMERAL instance: temp data dir, random free port, localhost only, throwaway DB name starting with test_.
4. Re-run the failing check. 5. Report cause + fix. Never touch non-local hosts or production data.''',
    "fix-failing-test": '''---
name: fix-failing-test
description: Use when a test fails or many tests are skipped; separates real defects from missing infrastructure.
---
1. Run the single failing test with full output. 2. Classify: code defect / missing dependency or service / flaky / bad test.
3. Missing service -> use diagnose-service first; skipped tests must be re-run after it is fixed. 4. Fix the root cause, not the assertion.
5. Re-run the whole suite and report passed/failed/skipped counts with reasons.''',
    "decision-brief": '''---
name: decision-brief
description: Use when progress needs a human business or policy decision; produce a brief and keep working on everything else.
---
Write a one-page brief: the question, 2-4 options, a recommended default, the impact of each option, and what you will build meanwhile
behind configuration so the decision can be swapped in later. Save it under .superagent/briefs/. Do not stop other work.''',
}

ALLOW_MSG = "Added conservative allow rules; extend them for your own test commands via /permissions."


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.lstrip("\n"), encoding="utf-8")


def merge_claude_md():
    p = CL / "CLAUDE.md"
    cur = p.read_text(encoding="utf-8") if p.exists() else ""
    if M1 in cur and M2 in cur:
        pre, rest = cur.split(M1, 1)
        _, post = rest.split(M2, 1)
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
            sys.exit("~/.claude/settings.json is not valid JSON; fix it first (nothing was changed there).")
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
    for r in ALLOW:
        if r not in allow:
            allow.append(r)
    write(p, json.dumps(data, indent=2))


def launchers():
    win = SA / "bin" / "sa.cmd"
    write(win, '@echo off\r\n"%s" "%s" %%*\r\n' % (PY, SA / "sa.py"))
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
            write(SA / ".gitignore", "logs/\n")
        subprocess.run(["git", "add", "-A"], cwd=SA)
        subprocess.run(["git", "-c", "user.name=superagent", "-c", "user.email=local@localhost",
                        "commit", "-qm", "install " + time.strftime("%F %T")], cwd=SA)
    except Exception:
        pass


def uninstall():
    p = CL / "settings.json"
    if p.exists():
        d = json.loads(p.read_text(encoding="utf-8"))
        for ev in list(d.get("hooks", {})):
            d["hooks"][ev] = [e for e in d["hooks"][ev]
                              if not any(str(SA) in h.get("command", "") for h in e.get("hooks", []))]
        write(p, json.dumps(d, indent=2))
    c = CL / "CLAUDE.md"
    if c.exists() and M1 in c.read_text(encoding="utf-8"):
        t = c.read_text(encoding="utf-8")
        pre, rest = t.split(M1, 1)
        write(c, pre.rstrip() + "\n" + rest.split(M2, 1)[1])
    for s in SKILLS:
        shutil.rmtree(CL / "skills" / s, ignore_errors=True)
    print("Hooks, CLAUDE.md block and skills removed. ~/.superagent kept (delete manually if you want).")


def main():
    if "--uninstall" in sys.argv:
        return uninstall()
    for rel, text in F.items():
        write(SA / rel, text)
    (SA / "logs").mkdir(exist_ok=True)
    for name, body in SKILLS.items():
        write(CL / "skills" / name / "SKILL.md", body)
    merge_claude_md()
    merge_settings()
    launchers()
    git_snapshot()
    print("Installed to", SA)
    print(ALLOW_MSG)
    print("\nNext steps:")
    print(" 1. Add this folder to your PATH:", SA / "bin")
    print(" 2. Open a NEW terminal and run:  sa doctor")
    print(' 3. In any project:  sa new "your goal" --check "your test command"   then   sa run')
    print("Your model/provider/router settings were not touched.")


if __name__ == "__main__":
    main()
