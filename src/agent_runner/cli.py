"""Command line: agent-runner run | watch | status."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import Config, ConfigError, load_config
from .lock import live_lock
from .runner import RunError, read_plan_progress, run_task
from .task import TaskError, load_tasks
from .lock import TaskBusy
from .watch import watch
from .worktree import WorktreeError, tree_path


def status_lines(config: Config) -> list[str]:
    tasks = load_tasks(config.tasks_dir)
    lines = [f"{'TASK':<24} {'STATUS':<9} {'PLAN':<7} NOTE"]
    for name, task in tasks.items():
        done, total = task.progress()
        copy = tree_path(config, name) / task.path.resolve().relative_to(config.repo)
        if copy.exists():  # the agent ticks items in its worktree copy
            done, total = read_plan_progress(copy)
        holder = live_lock(config.state_dir, name)
        note = f"running, pid {holder['pid']}" if holder else ""
        if task.status == "running" and not holder:
            note = "stale: no live process"
        elif task.status == "todo" and task.depends_on:
            waiting = [d for d in task.depends_on if d not in tasks or tasks[d].status != "done"]
            note = f"waiting for {', '.join(waiting)}" if waiting else "ready"
        lines.append(f"{name:<24} {task.status:<9} {f'{done}/{total}':<7} {note}".rstrip())
    return lines


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-runner", description="Run AI coding agents on Markdown tasks in git worktrees."
    )
    parser.add_argument("--repo", type=Path, default=Path("."), help="repository root (default: .)")
    parser.add_argument("--config", type=Path, help="config file (default: <repo>/agent-runner.yaml)")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run one task")
    run.add_argument("task")
    w = sub.add_parser("watch", help="run all ready tasks, honouring depends_on and max_parallel")
    w.add_argument("--follow", action="store_true", help="keep waiting for new tasks")
    w.add_argument("--poll", type=float, default=2.0, help="seconds between queue checks")
    sub.add_parser("status", help="show tasks, progress and running processes")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.repo, args.config)
        if args.command == "status":
            print("\n".join(status_lines(config)))
            return 0
        if args.command == "run":
            result = run_task(config, args.task)
            print(f"{result.task}: {result.outcome} ({result.done}/{result.total})"
                  + (f" - {result.detail}" if result.detail else ""))
            return 0 if result.outcome == "done" else 1
        results = watch(config, poll=args.poll, follow=args.follow)
        return 0 if all(r.outcome == "done" for r in results) else 1
    except (ConfigError, TaskError, RunError, TaskBusy, WorktreeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
