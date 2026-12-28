#!/usr/bin/env python3
"""Tests tier_harness.py in throwaway repos. Run: python3 -B /root/.agents/hooks/test_tier_harness.py"""
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path

HOOK = Path(__file__).with_name("tier_harness.py")
AGY_RUN = Path.home() / ".local/bin/agy-run"
KIT = Path.home() / "agent-kit/kit"
PLAN = "# t\n## Scope lock\n- src/\n\n## Verify\n```bash\ntest -f src/ok.py\n```\n"


class Harness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / "repo"
        home = Path(tmp.name).resolve() / "home"  # own markers and agy switch, never the user's
        (home / ".local/bin").mkdir(parents=True)
        (home / ".local/bin/agy-run").symlink_to(AGY_RUN)
        self.env = {**os.environ, "HOME": str(home)}
        self.markers = home / ".cache/agy-run/takeover"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / ".git").mkdir()
        os.environ["TIER_MAX_PROCS"] = "999"  # results must not depend on how busy the phone is
        self.addCleanup(os.environ.pop, "TIER_MAX_PROCS", None)
        self.session = "test-" + uuid.uuid4().hex
        self.marker = self.markers / hashlib.sha256(str(self.repo).encode()).hexdigest()[:16]
        self.addCleanup(lambda: Path(tempfile.gettempdir(), f"tier-harness-{self.session}.json").unlink(missing_ok=True))

    def mark(self, code):
        self.markers.mkdir(parents=True, exist_ok=True)
        self.marker.write_text(code)

    def hook(self, mode, **payload):
        payload = {"session_id": self.session, "cwd": "/root", **payload}
        done = subprocess.run(["python3", "-I", "-S", str(HOOK), mode], input=json.dumps(payload),
                              capture_output=True, text=True, timeout=60,
                              env={**self.env, "TIER_MAX_PROCS": os.environ["TIER_MAX_PROCS"]})
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return json.loads(done.stdout) if done.stdout.strip() else {}

    def denied(self, tool, agent="", **tool_input):
        out = self.hook("pre-tool", tool_name=tool, tool_input=tool_input, agent_type=agent)
        return out.get("hookSpecificOutput", {}).get("permissionDecisionReason", "")

    def write(self, name, agent="", text="x = 1\n"):
        return self.denied("Write", agent, file_path=str(self.repo / name), content=text)

    def edit(self, lines, agent="", name="src/a.py"):
        return self.denied("Edit", agent, file_path=str(self.repo / name), old_string="a", new_string="b\n" * lines)

    def test_phone_guard(self):
        def bash(cmd):
            return self.denied("Bash", command=cmd)
        for cmd in ("npm test", "cd web && npm run build", "CI=1 npx tsc", "node --import tsx --test a.ts", "timeout 60 npm ci",
                    "agy-run -C a & agy-run -C b", "taskset -c 5-7 npm test & taskset -c 5-7 npx eslint ."):
            self.assertIn("phone guard", bash(cmd), cmd)
        for cmd in ("taskset -c 5-7 npm test", "cd web && taskset -c 5-7 npm run build 2>&1 | tail", "agy-run -C a", "npm -v",
                    "node -v", "ls & wait", "grep 'x; npm test' README.md", "ls ~/.cache/agy-run"):
            self.assertEqual(bash(cmd), "", cmd)
        os.environ["TIER_MAX_PROCS"] = "1"
        self.assertIn("processes are open", bash("agy-run -C a"))
        self.assertEqual(bash("ls"), "")

    def test_agy_first(self):
        for agent in ("", "coder", "general-purpose"):
            self.assertIn("agy guard", self.write("src/a.py", agent))
        self.assertEqual(self.write("PLAN.md"), "")
        self.assertEqual(self.edit(30), "")
        self.assertIn("agy guard", self.edit(31))
        self.assertIn("agy guard", self.edit(6, "coder"))

    def edited(self, name, agent=""):
        self.hook("post-tool", tool_name="Edit", agent_type=agent, tool_input={"file_path": str(self.repo / name)})

    def test_small_job_is_two_files(self):
        for name, agent in (("src/c.py", "coder"), ("notes.md", ""), ("src/a.py", ""), ("src/b.py", "")):
            self.assertEqual(self.edit(30, name="src/b.py"), "")
            self.edited(name, agent)
        for name in ("src/a.py", "src/b.py"):
            self.assertEqual(self.edit(30, name=name), "")
        self.assertIn("agy guard", self.edit(6, name="src/c.py"))
        self.assertEqual(self.edit(5, name="src/c.py"), "")
        self.hook("stop")  # no checks in this repo: the turn is over, count again
        self.assertEqual(self.edit(30, name="src/c.py"), "")

    def test_small_job_count_waits_for_passing_checks(self):
        (self.repo / ".claude").mkdir()
        cfg = self.repo / ".claude/harness-checks.json"
        for name in ("src/a.py", "src/b.py"):
            self.edited(name)
        cfg.write_text(json.dumps({"lint": "echo error bad; exit 1"}))
        self.assertEqual(self.hook("stop").get("decision"), "block")
        self.assertIn("agy guard", self.edit(6, name="src/c.py"))
        cfg.write_text(json.dumps({"lint": "true"}))
        self.assertEqual(self.hook("stop"), {})
        self.assertEqual(self.edit(30, name="src/c.py"), "")

    def test_shell_writes(self):
        repo = self.repo
        for cmd in (f"echo x > {repo}/src/a.py", f"cd {repo} && sed -i s/a/b/ src/a.py", f"cat > {repo}/a.ts <<'E'\nx\nE",
                    f"python3 - <<'E'\nopen('{repo}/src/a.py','w').write('x')\nE"):
            self.assertIn("agy guard", self.denied("Bash", command=cmd), cmd)
        for cmd in (f"cat {repo}/src/a.py", f"cd {repo} && git status", f"echo x > {repo.parent}/a.py", "taskset -c 5-7 npm test > /dev/null",
                    f"agy-run -C {repo}"):
            self.assertEqual(self.denied("Bash", command=cmd), "", cmd)

    def test_agy_unavailable(self):
        self.mark("5")
        self.assertIn("`coder` subagent", self.write("src/a.py"))
        self.assertEqual(self.write("src/a.py", "coder"), "")
        self.assertEqual(self.edit(30), "")
        self.assertIn("coder", self.edit(31))

    def test_agy_switch(self):
        def kit(*argv):
            return subprocess.run(["python3", str(KIT), "agy", *argv], env=self.env, capture_output=True, text=True)
        def start(kind):
            return self.denied("Agent", subagent_type=kind, prompt="x")
        for kind in ("coder", "scanner"):
            self.assertIn("agy guard", start(kind))
        self.assertEqual(start("general-purpose"), "")
        self.assertIn("off", kit("off").stdout)
        for kind in ("coder", "scanner"):
            self.assertEqual(start(kind), "")
        self.assertEqual(self.write("src/a.py", "coder"), "")
        self.assertIn("`coder` subagent", self.write("src/a.py"))
        run = subprocess.run([str(AGY_RUN), "-C", str(self.repo)], env=self.env, capture_output=True, text=True)
        self.assertEqual(run.returncode, 5, run.stdout + run.stderr)
        self.mark("5")
        self.assertIn("on", kit("on").stdout)
        self.assertIn("agy guard", start("coder"))
        self.assertIn("agy guard", self.write("src/a.py", "coder"))
        self.assertNotEqual(kit("maybe").returncode, 0)

    def test_subagents_after_agy_fails(self):
        for code, scanner_ok in (("5", True), ("4", False)):
            self.mark(code)
            self.assertEqual(self.denied("Agent", subagent_type="coder"), "")
            self.assertEqual(self.denied("Agent", subagent_type="scanner") == "", scanner_ok)

    def test_scan_is_read_only(self):
        bin_dir = Path(self.env["HOME"]) / "bin"
        bin_dir.mkdir()
        fake, brief = bin_dir / "agy", bin_dir / "brief.md"
        brief.write_text("find x")
        env = {**self.env, "AGY_RUN_TUI": "0", "AGY_RUN_PANE": "0", "PATH": f"{bin_dir}:{os.environ['PATH']}"}
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        (self.repo / "PLAN.md").write_text("not a valid plan")  # a scan must not need or read it
        done = json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "STATUS: DONE\n" + "a:1\n" * 30}})
        def scan(extra=""):
            fake.write_text(f"#!/bin/sh\n{extra}\ncat <<'E'\n{done}\nE\n")
            fake.chmod(0o755)
            return subprocess.run([str(AGY_RUN), "--scan", "-C", str(self.repo), str(brief)], env=env,
                                  capture_output=True, text=True, timeout=60)
        ok = scan()
        self.assertEqual((ok.returncode, ok.stdout.count("a:1")), (0, 30), ok.stdout + ok.stderr)
        self.assertEqual(scan("echo x > new.py").returncode, 3)
        self.assertFalse(self.marker.exists())
        self.assertEqual(scan("exit 1").returncode, 5)
        self.assertEqual(self.marker.read_text(), "5")

    def test_agy_gave_up_or_user_takeover(self):
        for code in ("1", "4", "user", ""):
            self.mark(code)
            self.assertEqual(self.write("src/a.py"), "")
        os.utime(self.marker, (1, 1))
        self.assertIn("agy guard", self.write("src/a.py"))

    def test_coder_limits(self):
        self.mark("5")
        (self.repo / "PLAN.md").write_text(PLAN)
        self.assertEqual(self.write("src/a.py", "coder"), "")
        self.assertIn("Scope lock", self.write("other.py", "coder"))
        self.assertIn("PLAN.md", self.write("PLAN.md", "coder"))
        self.assertIn("lockfiles", self.write("package-lock.json", "coder"))
        self.assertIn("Anti-cheat", self.write("src/a.ts", "coder", "const a = b as any\n"))

    def test_scanner_and_secrets(self):
        self.assertIn("read-only", self.write("src/a.py", "scanner"))
        self.assertEqual(self.denied("Bash", "scanner", command="git --no-pager status"), "")
        self.assertIn("allowlist", self.denied("Bash", "scanner", command="rm -r x"))
        self.assertIn("Secret guard", self.denied("Read", file_path=str(self.repo / ".env")))
        self.assertEqual(self.denied("Read", file_path=str(self.repo / ".env.example")), "")

    def coder_edits(self, agent_id):
        self.hook("subagent-start", agent_type="coder", agent_id=agent_id)
        self.hook("post-tool", tool_name="Write", agent_type="coder", tool_input={"file_path": str(self.repo / "src/a.py")})

    def result(self):
        out = self.hook("post-tool", tool_name="Agent", tool_input={"subagent_type": "coder"}, tool_response={})
        return out.get("hookSpecificOutput", {}).get("additionalContext", "")

    def test_coder_checks_from_plan(self):
        (self.repo / "PLAN.md").write_text(PLAN)
        self.coder_edits("c1")
        for _ in range(2):
            self.assertEqual(self.hook("subagent-stop", agent_type="coder", agent_id="c1").get("decision"), "block")
        self.assertEqual(self.hook("subagent-stop", agent_type="coder", agent_id="c1"), {})
        self.assertIn("still FAIL", self.result())
        (self.repo / "src/ok.py").write_text("")
        self.assertEqual(self.hook("subagent-stop", agent_type="coder", agent_id="c1"), {})
        self.assertIn("PASSED", self.result())

    def test_no_checks_is_not_a_pass(self):
        self.coder_edits("c2")
        self.assertEqual(self.hook("subagent-stop", agent_type="coder", agent_id="c2"), {})
        self.assertIn("NOT RUN", self.result())

    def test_stop_runs_project_checks(self):
        (self.repo / ".claude").mkdir()
        cfg = self.repo / ".claude/harness-checks.json"
        cfg.write_text(json.dumps({"lint": "echo error bad; exit 1"}))
        self.hook("post-tool", tool_name="Edit", tool_input={"file_path": str(self.repo / "src/a.py")})
        self.assertEqual(self.hook("stop").get("decision"), "block")
        cfg.write_text(json.dumps({"lint": "true"}))
        self.assertEqual(self.hook("stop"), {})

    def test_context_limit(self):
        log = self.repo / "t.jsonl"
        for name in (f"{self.session}-ctx", self.session):
            self.addCleanup(Path(tempfile.gettempdir(), f"tier-harness-{name}.json").unlink, missing_ok=True)

        def used(n, **extra):
            with log.open("a") as f:
                f.write(json.dumps({"type": "assistant", "message": {"model": "m", "usage": {
                    "input_tokens": 2, "cache_read_input_tokens": n}}, **extra}) + "\n")

        def call(tool, agent="", **ti):
            out = self.hook("pre-tool", tool_name=tool, tool_input=ti, agent_type=agent, transcript_path=str(log))
            return out.get("hookSpecificOutput", {})

        def blocked(tool, agent="", **ti):
            return "context limit" in call(tool, agent, **ti).get("permissionDecisionReason", "")

        used(160_000)
        used(500_000, isSidechain=True)  # a subagent's size does not count
        self.assertIn("160k", call("Read", file_path="/x/a.md").get("additionalContext", ""))
        self.assertEqual(call("Read", file_path="/x/a.md"), {})  # one note per step
        self.assertEqual(self.hook("stop", transcript_path=str(log)), {})
        used(201_000)
        self.assertIn("Finish only the step", call("Read", file_path="/x/a.md").get("additionalContext", ""))
        used(251_000)
        handoff = str(self.repo / ".agents/HANDOFF.md")
        commit = "git add -- .agents/HANDOFF.md && git commit -m \"$(cat <<'EOF'\nsave; npm test\nEOF\n)\" | tail -3"
        self.assertTrue(blocked("Read", file_path="/x/a.md"))
        self.assertTrue(blocked("WebSearch", query="x"))
        self.assertTrue(blocked("Bash", command="git status && npm test"))
        self.assertFalse(blocked("Read", "scanner", file_path="/x/a.md"))
        self.assertFalse(blocked("Bash", command=commit))
        self.assertFalse(blocked("Skill", skill="handoff"))
        self.assertEqual(self.hook("stop", transcript_path=str(log)).get("decision"), "block")
        self.assertIn("ยังไม่พบ", self.hook("stop", transcript_path=str(log)).get("systemMessage", ""))
        self.assertFalse(blocked("Write", file_path=handoff, content="# Handoff"))
        self.assertIn("/clear", self.hook("stop", transcript_path=str(log)).get("systemMessage", ""))
        with log.open("a") as f:
            f.write(json.dumps({"type": "system", "subtype": "compact_boundary"}) + "\n")
        self.assertFalse(blocked("Read", file_path="/x/a.md"))
        self.assertEqual(self.hook("stop", transcript_path=str(log)), {})

    def test_scan_guard(self):
        self.addCleanup(Path(tempfile.gettempdir(), f"tier-harness-{self.session}-scan.json").unlink, missing_ok=True)
        subprocess.run("rm -r .git; git init -q; echo x >src/a.py; echo y >src/b.ts; echo d >doc.md; git add .; "
                       "git -c user.name=t -c user.email=t@t commit -qm x; echo n >src/new.py", shell=True, cwd=self.repo, check=True)

        def sh(cmd, out="", agent=""):
            ti = {"command": cmd}
            why = self.hook("pre-tool", tool_name="Bash", tool_input=ti, agent_type=agent, cwd=str(self.repo))
            why = why.get("hookSpecificOutput", {}).get("permissionDecisionReason", "")
            if not why:
                self.hook("post-tool", tool_name="Bash", tool_input=ti, agent_type=agent, cwd=str(self.repo),
                          tool_response={"stdout": out})
            return "scan guard" in why

        big = "x" * 25_000
        for free in ("git diff", "cat doc.md", "npm test | tail -5", "git grep -n foo >> /tmp/brief", "git grep -l foo"):
            self.assertFalse(sh(free, big))
        self.assertFalse(sh("cat src/a.py", big, agent="scanner"))
        self.assertFalse(sh("sed -n 1,99p src/a.py", big))
        self.assertFalse(sh("cd src && cat *.ts | head -50", big))
        for cmd in ("cat src/a.py", "git grep -n 'a|b' | head -30", "for f in src/a.py; do sed -n 1,9p src/a.py; done",
                    "echo hi; git show HEAD:src/b.ts", "cat src/{a,b}.ts", "f=src/b.ts; sed -n 1,9p $f", "grep -rn foo src 2>/dev/null", f"cat {self.repo}/src/b.ts"):
            self.assertTrue(sh(cmd), cmd)
        self.assertIn("scan guard", self.denied("Read", file_path=str(self.repo / "src/a.py")))
        for cmd in ("cat src/new.py", "git diff -- src/a.py", "git grep -n foo > brief", "git grep -c foo", "cat doc.md"):
            self.assertFalse(sh(cmd), cmd)
        self.assertFalse(sh("agy-run --scan --help"))
        self.assertTrue(sh("cat src/a.py"))
        self.assertFalse(sh("agy-run --scan -C . brief"))
        self.assertFalse(sh("cat src/a.py", big))
        self.assertTrue(sh("cat src/a.py"))
        self.mark("5")
        self.assertIn("scanner", self.denied("Read", file_path=str(self.repo / "src/a.py")))
        self.mark("4")
        self.assertFalse(sh("cat src/a.py"))

    def test_explore_is_agy_work(self):
        self.assertIn("--scan", self.denied("Agent", subagent_type="Explore"))


if __name__ == "__main__":
    unittest.main()
