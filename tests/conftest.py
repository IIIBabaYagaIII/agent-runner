import subprocess
import sys
from pathlib import Path

import pytest

from agent_runner.config import load_config

TASK_TEXT = """---
status: todo
executor: fake
depends_on: {deps}
---
# {name}

## Goal

Do something.

## Rules

- Be careful.

## Plan

- [ ] 1. First.
- [ ] 2. Second.

## Done when

- Both items are ticked.

## Log
"""

# Fake agent: reads the prompt, ticks every plan item in the task file, commits.
FAKE_AGENT = """
import re, subprocess, sys, time
task_file = sys.argv[1]
mode = sys.argv[2] if len(sys.argv) > 2 else "ok"
prompt = sys.stdin.read()
if len(sys.argv) > 3:  # keep every prompt the agent received
    with open(sys.argv[3], "a", encoding="utf-8") as f:
        f.write(prompt + "\\n=====\\n")
if mode == "hang":
    time.sleep(60)
if mode == "crash":
    sys.exit(3)
text = open(task_file, encoding="utf-8").read()
if mode == "half":
    text = text.replace("- [ ] 1.", "- [x] 1.", 1)
else:
    text = text.replace("- [ ]", "- [x]")
open(task_file, "w", encoding="utf-8", newline="").write(text)
with open("work.txt", "a", encoding="utf-8") as f:  # every run changes something
    f.write("work\\n")
subprocess.run(["git", "add", "-A"], check=True)
subprocess.run(["git", "commit", "-q", "-m", "agent work"], check=True)
"""

# Fake reviewer: prints the n-th reply from a file (replies separated by a line "=====");
# the last reply repeats. Every prompt it receives is appended to a log.
FAKE_REVIEWER = """
import sys
replies_file, counter_file, log_file = sys.argv[1:4]
prompt = sys.stdin.read()
with open(log_file, "a", encoding="utf-8") as f:
    f.write(prompt + "\\n=====\\n")
replies = open(replies_file, encoding="utf-8").read().split("\\n=====\\n")
try:
    n = int(open(counter_file, encoding="utf-8").read())
except OSError:
    n = 0
open(counter_file, "w", encoding="utf-8").write(str(n + 1))
print(replies[min(n, len(replies) - 1)])
"""


def run(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    run(root, "init", "-q", "-b", "main")
    run(root, "config", "user.email", "t@example.com")
    run(root, "config", "user.name", "Tester")
    (root / "README.md").write_text("hello\n", encoding="utf-8")
    run(root, "add", "-A")
    run(root, "commit", "-q", "-m", "init")
    (root / "tasks").mkdir()
    (root / ".gitignore").write_text(".agent-runner/\n", encoding="utf-8")
    run(root, "add", "-A")
    run(root, "commit", "-q", "-m", "ignore state")
    return root


@pytest.fixture
def make_task(repo):
    def _make(name, deps="[]"):
        p = repo / "tasks" / f"{name}.md"
        p.write_text(TASK_TEXT.format(name=name, deps=deps), encoding="utf-8")
        return p

    return _make


@pytest.fixture
def make_config(repo, tmp_path):
    """Config whose executor is the fake agent; mode is chosen per test."""
    agent = tmp_path / "fake_agent.py"
    agent.write_text(FAKE_AGENT, encoding="utf-8")

    reviewer_script = tmp_path / "fake_reviewer.py"
    reviewer_script.write_text(FAKE_REVIEWER, encoding="utf-8")
    py = Path(sys.executable).as_posix()

    def _make(mode="ok", replies=None, test_command=None, **extra):
        """replies: reviewer answers in order (enables the review stage)."""
        top, judge = [], []
        if replies is not None:
            (tmp_path / "replies.txt").write_text("\n=====\n".join(replies), encoding="utf-8")
            top = ["reviewer: judge"]
            judge = [
                "  judge:",
                "    prompt_via: stdin",
                f'    command: ["{py}", "{reviewer_script.as_posix()}", "{(tmp_path / "replies.txt").as_posix()}",'
                f' "{(tmp_path / "counter.txt").as_posix()}", "{(tmp_path / "review_prompts.txt").as_posix()}"]',
            ]
        lines = [
            "tasks_dir: tasks",
            f"worktrees_dir: {(tmp_path / 'trees').as_posix()}",
            "base_branch: main",
            "max_parallel: %d" % extra.get("max_parallel", 2),
            "time_limit_minutes: %s" % extra.get("time_limit_minutes", 1),
            *top,
            "executors:",
            "  fake:",
            "    prompt_via: stdin",
            f'    command: ["{py}", "{agent.as_posix()}", "{{task_file}}", "{mode}",'
            f' "{(tmp_path / "agent_prompts.txt").as_posix()}"]',
            *judge,
        ]
        if test_command is not None:
            lines.append("test_command: [" + ", ".join(f'"{c}"' for c in test_command) + "]")
        if "max_rework" in extra:
            lines.append(f"max_rework: {extra['max_rework']}")
        (repo / "agent-runner.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return load_config(repo)

    return _make
