#!/usr/bin/env python3
"""Tests block-dangerous-git.sh over a socket, the way Claude Code feeds it.

The commands below are only text sent to the hook; none is executed.
Run: python3 /root/.agents/hooks/test_git_guard.py
"""
import json
import socket
import subprocess
import sys
import time
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "skills/git-guardrails-claude-code/scripts/block-dangerous-git.sh"
RESET = "git reset --hard"


def run(payload, delay=0.0):
    ours, theirs = socket.socketpair()
    proc = subprocess.Popen(["bash", str(HOOK)], stdin=theirs, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    theirs.close()
    time.sleep(delay)
    start = time.time()
    ours.sendall(payload)
    ours.shutdown(socket.SHUT_WR)
    out, _ = proc.communicate(timeout=10)
    return proc.returncode, out.decode().strip(), time.time() - start


def claude(command):
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}).encode()


def agy(command):
    return json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": command}}}).encode()


failures = 0


def check(name, passed):
    global failures
    failures += not passed
    print("ok  " if passed else "FAIL", name)


for name, payload, expected, delay in [
    ("safe command", claude("ls -la"), 0, 0),
    ("normal push", claude("git push origin feature"), 0, 0),
    ("thai text", claude("echo ไทย"), 0, 0),
    ("reset", claude(RESET), 2, 0),
    ("force push", claude("git push origin x --force"), 2, 0),
    ("second line", claude("ls\n" + RESET), 2, 0),
    ("300 KB command", claude("echo " + "a" * 300_000 + "; " + RESET), 2, 0),
    ("late input", claude(RESET), 2, 2),
    ("bad json", b"xx", 0, 0),
    ("empty input", b"", 0, 0),
]:
    check(name, run(payload, delay)[0] == expected)
for name, command, expected in [("agy safe", "ls", "allow"), ("agy reset", RESET, "deny")]:
    check(name, json.loads(run(agy(command))[1])["decision"] == expected)

results = [run(claude("ls"), 0.05 * (i % 3)) for i in range(40)]
check(f"40 repeated runs, slowest {max(r[2] for r in results):.2f}s", all(r[0] == 0 for r in results))
sys.exit(1 if failures else 0)
