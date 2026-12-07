"""Acceptance by a second agent: prompt, strict verdict parsing, read-only run."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .checks import MergeReport
from .config import Config
from .task import Task, append_log
from .worktree import git

MAX_DIFF_CHARS = 60_000

ACCEPT, REWORK, INVALID = "accept", "rework", "invalid"


@dataclass
class Verdict:
    kind: str  # accept | rework | invalid
    notes: str = ""  # remarks for rework, or the reason a verdict is invalid


def parse_verdict(text: str) -> Verdict:
    """Strict: the first non-empty line is `ACCEPT` or `REWORK: <remarks>`; anything else is invalid."""
    lines = [line.strip() for line in text.replace("\r\n", "\n").split("\n") if line.strip()]
    if not lines:
        return Verdict(INVALID, "the reviewer printed nothing")
    first = lines[0]
    if first == "ACCEPT":
        return Verdict(ACCEPT)
    if first.startswith("REWORK:"):
        notes = "\n".join([first[len("REWORK:") :].strip(), *lines[1:]]).strip()
        if notes:
            return Verdict(REWORK, notes)
        return Verdict(INVALID, "REWORK without remarks")
    return Verdict(INVALID, f"first line is neither ACCEPT nor REWORK: {first[:80]!r}")


def build_review_prompt(
    task: Task, diff: str, report: MergeReport, round_no: int, max_rounds: int, previous: list[str]
) -> str:
    s = task.sections
    if len(diff) > MAX_DIFF_CHARS:
        diff = diff[:MAX_DIFF_CHARS] + "\n[diff truncated]\n"
    earlier = "\n".join(f"- round {i}: {n}" for i, n in enumerate(previous, 1)) or "(none)"
    return (
        f"You are the reviewer of the task '{task.name}'. You may only read files; "
        "do not change anything.\n\n"
        f"## Goal\n{s.get('Goal', '')}\n\n"
        f"## Rules\n{s.get('Rules', '')}\n\n"
        f"## Plan\n{s.get('Plan', '')}\n\n"
        f"## Done when\n{s.get('Done when', '')}\n\n"
        f"## Review round\n{round_no} of {max_rounds + 1}\n\n"
        f"## Earlier remarks\n{earlier}\n\n"
        f"## Test result on the branch merged with the base\n{report.summary()}\n\n"
        f"## Diff (base...branch)\n```diff\n{diff}\n```\n\n"
        "Answer with exactly one of these as the FIRST line of your reply:\n"
        "ACCEPT\n"
        "REWORK: <what must be fixed>\n"
        "Remarks may continue on the following lines. Any other first line counts as no verdict.\n"
    )


def review_task(
    config: Config,
    task: Task,
    tree: Path,
    report: MergeReport,
    round_no: int,
    previous: list[str],
) -> Verdict:
    """Run the reviewer executor (read-only by its own settings) and parse its verdict."""
    executor = config.executors[config.reviewer]
    diff = git(config.repo, "diff", f"{config.base_branch}...{task.branch}")
    prompt = build_review_prompt(task, diff, report, round_no, config.max_rework, previous)
    prompt_file = config.state_dir / "runs" / f"{task.name}.review.prompt.md"
    prompt_file.parent.mkdir(parents=True, exist_ok=True)
    prompt_file.write_text(prompt, encoding="utf-8", newline="")
    subst = {
        "task": task.name,
        "task_file": str(task.path),
        "prompt_file": str(prompt_file),
        "worktree": str(tree),
    }
    command = [part.format(**subst) for part in executor.command]
    try:
        proc = subprocess.run(
            command,
            cwd=tree,
            input=prompt if executor.prompt_via == "stdin" else None,
            stdin=None if executor.prompt_via == "stdin" else subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=config.time_limit_minutes * 60,
        )
        verdict = parse_verdict(proc.stdout) if proc.returncode == 0 else Verdict(
            INVALID, f"reviewer exited with code {proc.returncode}"
        )
    except subprocess.TimeoutExpired:
        verdict = Verdict(INVALID, "reviewer timed out")
    except OSError as exc:
        verdict = Verdict(INVALID, f"reviewer did not start: {exc}")
    label = {ACCEPT: "accept", REWORK: "rework", INVALID: "verdict invalid"}[verdict.kind]
    detail = f": {verdict.notes[:200]}" if verdict.notes else ""
    append_log(task.path, f"{datetime.now():%Y-%m-%d %H:%M}: review round {round_no}: {label}{detail}")
    return verdict
