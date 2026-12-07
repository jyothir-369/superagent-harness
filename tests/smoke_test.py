"""Cross-platform smoke test: installs into a throwaway home and checks the parts that matter. No network, no real Claude needed."""
import json, os, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install_superagent.py"


def run(args, env, stdin=None):
    return subprocess.run([sys.executable] + args, env=env, input=stdin, text=True, capture_output=True)


def main():
    with tempfile.TemporaryDirectory() as td:
        cfg = Path(td) / ".claude" / "profiles" / "ci"
        env = dict(os.environ, HOME=td, USERPROFILE=td, CLAUDE_CONFIG_DIR=str(cfg))
        r = run([str(INSTALLER)], env)
        assert r.returncode == 0, "installer failed:\n" + r.stdout + r.stderr
        sa = Path(td) / ".superagent"
        for f in ("toolkit.py", "run.py", "sa.py", "web.py", "hooks/guard.py", "hooks/stop_gate.py",
                  "hooks/session_start.py", "hooks/prompt_context.py", "cli_registry.default.json"):
            assert (sa / f).exists(), "missing " + f
        assert (cfg / "SUPERAGENT.md").exists() and "@SUPERAGENT.md" in (cfg / "CLAUDE.md").read_text(encoding="utf-8")
        hooks = json.dumps(json.loads((cfg / "settings.json").read_text(encoding="utf-8")).get("hooks", {}))
        for h in ("guard.py", "stop_gate.py", "session_start.py", "prompt_context.py"):
            assert h in hooks, "hook not registered: " + h

        # guard blocks edits to the harness, allows normal commands
        p = run([str(sa / "hooks" / "guard.py")], env, json.dumps({"tool_name": "Write", "tool_input": {"file_path": str(sa / "run.py")}}))
        assert p.returncode == 2, "guard should block harness edits"
        p = run([str(sa / "hooks" / "guard.py")], env, json.dumps({"tool_name": "Bash", "tool_input": {"command": "npm test"}}))
        assert p.returncode == 0, "guard should allow normal commands"

        # per-prompt hook is silent on trivial prompts, speaks on research prompts
        p = run([str(sa / "hooks" / "prompt_context.py")], env, json.dumps({"prompt": "hi", "cwd": td}))
        assert p.returncode == 0 and not p.stdout.strip(), "prompt hook should be silent for 'hi'"
        p = run([str(sa / "hooks" / "prompt_context.py")], env, json.dumps({"prompt": "research the latest pricing for steel pipes", "cwd": td}))
        assert "Web access" in p.stdout, "research prompt should trigger the web nudge"

        # stop gate is idle when no task exists
        p = run([str(sa / "hooks" / "stop_gate.py")], env, json.dumps({"cwd": td}))
        assert p.returncode == 0

        # Windows shell fluency: POSIX env-prefix chains translate to cmd.exe (pure function, runs everywhere)
        sys.path.insert(0, str(sa))
        import toolkit
        got = toolkit.to_cmd_exe("cd apps/backend && FOO=bar npm test -- --runInBand")
        assert got == 'cd apps/backend && set "FOO=bar" && npm test -- --runInBand', got

        # sa exec runs a command in the right dialect for this OS
        p = run([str(sa / "sa.py"), "exec", "echo hello-superagent"], env)
        assert "hello-superagent" in p.stdout, p.stdout + p.stderr

        # uninstall removes hooks
        r = run([str(INSTALLER), "--uninstall"], env)
        assert r.returncode == 0, r.stdout + r.stderr
        left = json.loads((cfg / "settings.json").read_text(encoding="utf-8")).get("hooks", {})
        assert not any(left.values()), "hooks should be gone after uninstall"
    print("SMOKE TEST PASSED")


if __name__ == "__main__":
    main()
