"""Run one task: worktree, executor process, time limit, progress, outcome."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .checks import check_merged_with_base, merge_into_base
from .config import Config
from .lock import TaskLock
from .review import ACCEPT, INVALID, REWORK, Verdict, review_task
from .task import append_log, load_tasks, plan_progress, set_status
from .worktree import build_prompt, ensure_worktree, task_copy

DONE, STOPPED, FAILED, NEEDS_HUMAN = "done", "stopped", "failed", "needs-human"


class RunError(RuntimeError):
    pass


@dataclass
class RunResult:
    task: str
    outcome: str
    detail: str
    done: int
    total: int


class Journal:
    """JSONL journal of one task run: .agent-runner/runs/<task>.jsonl."""

    def __init__(self, state_dir: Path, name: str) -> None:
        self.path = state_dir / "runs" / f"{name}.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, event: str, **data: object) -> None:
        record = {"ts": datetime.now().isoformat(timespec="seconds"), "event": event, **data}
        with self.path.open("a", encoding="utf-8", newline="") as f:
            f.write(json.dumps(record) + "\n")


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop the executor and everything it started."""
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False
        )
    else:
        import signal

        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
    proc.wait()


def read_plan_progress(task_file: Path) -> tuple[int, int]:
    from .task import parse_sections, split_document

    try:
        _, body = split_document(task_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0, 0
    return plan_progress(parse_sections(body).get("Plan", ""))


def run_task(config: Config, name: str, poll: float = 0.5) -> RunResult:
    tasks = load_tasks(config.tasks_dir)
    if name not in tasks:
        raise RunError(f"no such task: {name}")
    task = tasks[name]
    executor = config.executors.get(task.executor)
    if executor is None:
        raise RunError(f"task {name}: executor {task.executor!r} is not in the config")

    with TaskLock(config.state_dir, name):
        journal = Journal(config.state_dir, name)
        set_status(task.path, "running")
        try:
            tree = ensure_worktree(config, task)
            copy = task_copy(config, task, tree)
            base_prompt = build_prompt(task, copy)

            def agent_round(prompt: str) -> tuple[str, str]:
                prompt_file = config.state_dir / "runs" / f"{name}.prompt.md"
                prompt_file.write_text(prompt, encoding="utf-8", newline="")
                subst = {
                    "task": name,
                    "task_file": str(copy),
                    "prompt_file": str(prompt_file),
                    "worktree": str(tree),
                }
                command = [part.format(**subst) for part in executor.command]
                journal.write("start", executor=task.executor, branch=task.branch, command=command[0])
                return _execute(config, executor.prompt_via, command, prompt, tree, copy, journal, poll)

            outcome, detail = agent_round(base_prompt)
            if outcome == DONE and config.reviewer:
                outcome, detail = _review_loop(config, task, tree, base_prompt, agent_round, journal)
        except Exception as exc:  # noqa: BLE001 - any failure ends the run as "failed"
            outcome, detail = FAILED, f"{type(exc).__name__}: {exc}"
            copy = None
        done, total = read_plan_progress(copy) if copy else (0, 0)
        journal.write("finish", outcome=outcome, detail=detail, done=done, total=total)
        set_status(task.path, outcome)
        append_log(
            task.path,
            f"{datetime.now():%Y-%m-%d %H:%M}: {outcome}, {done}/{total} items, branch {task.branch}"
            + (f" ({detail})" if detail else ""),
        )
    return RunResult(name, outcome, detail, done, total)


def _review_loop(config, task, tree, base_prompt, agent_round, journal) -> tuple[str, str]:
    """Tests on the merge with the base, review, up to max_rework reworks, then the merge."""
    notes: list[str] = []
    for round_no in range(1, config.max_rework + 2):
        report = check_merged_with_base(config, task.branch)
        journal.write("tests", round=round_no, conflict=report.conflict, passed=report.passed)
        if report.conflict:
            verdict = Verdict(
                REWORK,
                f"the branch conflicts with {config.base_branch}: merge it into your branch and resolve the conflicts",
            )
            append_log(task.path, f"{datetime.now():%Y-%m-%d %H:%M}: review round {round_no}: rework: conflict")
        else:
            verdict = review_task(config, task, tree, report, round_no, notes)
        journal.write("verdict", round=round_no, kind=verdict.kind)
        if verdict.kind == INVALID:
            return NEEDS_HUMAN, f"reviewer verdict is invalid, not accepted: {verdict.notes}"
        if verdict.kind == ACCEPT:
            merged, note = merge_into_base(config, task.branch, f"Merge {task.branch}", task.path)
            journal.write("merge", merged=merged)
            return (DONE, "merged into " + config.base_branch) if merged else (NEEDS_HUMAN, note.splitlines()[0])
        notes.append(verdict.notes)
        if round_no > config.max_rework:
            return NEEDS_HUMAN, f"no accept after {config.max_rework} rework rounds"
        prompt = (
            base_prompt
            + f"\n## Reviewer remarks (round {round_no})\n{verdict.notes}\n\n"
            "Fix these remarks, commit, and keep every plan item ticked.\n"
        )
        outcome, detail = agent_round(prompt)
        if outcome != DONE:
            return outcome, detail
    return NEEDS_HUMAN, "review ended without a decision"  # unreachable, keeps the type checker calm


def _execute(config, via, command, prompt, tree, copy, journal, poll) -> tuple[str, str]:
    out = config.state_dir / "runs" / f"{tree.name}.out.log"
    flags: dict = {}
    if sys.platform == "win32":
        flags["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        flags["start_new_session"] = True
    deadline = time.monotonic() + config.time_limit_minutes * 60
    with out.open("wb") as log:
        proc = subprocess.Popen(
            command,
            cwd=tree,
            stdin=subprocess.PIPE if via == "stdin" else subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            **flags,
        )
        if via == "stdin":
            try:
                proc.stdin.write(prompt.encode("utf-8"))
                proc.stdin.close()
            except OSError:
                pass  # the executor exited before reading the prompt
        seen = (-1, -1)
        while proc.poll() is None:
            if time.monotonic() > deadline:
                kill_tree(proc)
                return STOPPED, f"time limit of {config.time_limit_minutes:g} min reached"
            now = read_plan_progress(copy)
            if now != seen:
                seen = now
                journal.write("progress", done=now[0], total=now[1])
            time.sleep(poll)
    if proc.returncode != 0:
        return FAILED, f"executor exited with code {proc.returncode}"
    done, total = read_plan_progress(copy)
    if total == 0 or done < total:
        return FAILED, "executor exited but the plan is not fully ticked"
    return DONE, ""
