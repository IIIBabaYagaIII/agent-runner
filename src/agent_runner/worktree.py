"""Git worktrees: one per task, on branch task/<name>; and the agent prompt."""

from __future__ import annotations

import subprocess
from pathlib import Path

from .config import Config
from .task import NAME_RE, Task


class WorktreeError(RuntimeError):
    pass


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8"
    )
    if result.returncode != 0:
        raise WorktreeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def tree_path(config: Config, name: str) -> Path:
    if not NAME_RE.match(name):
        raise WorktreeError(f"bad task name: {name!r}")
    return config.worktrees_dir / name


def branch_exists(repo: Path, branch: str) -> bool:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
        cwd=repo,
        capture_output=True,
    )
    return result.returncode == 0


def ensure_worktree(config: Config, task: Task) -> Path:
    """Create the task worktree on branch task/<name> from the base branch, or reuse it."""
    path = tree_path(config, task.name)
    if path.exists():
        current = git(path, "rev-parse", "--abbrev-ref", "HEAD").strip()
        if current != task.branch:
            raise WorktreeError(f"{path} is on branch {current!r}, expected {task.branch!r}")
        return path
    config.worktrees_dir.mkdir(parents=True, exist_ok=True)
    if branch_exists(config.repo, task.branch):
        git(config.repo, "worktree", "add", str(path), task.branch)
    else:
        git(config.repo, "worktree", "add", "-b", task.branch, str(path), config.base_branch)
    return path


def remove_worktree(config: Config, name: str) -> None:
    """Remove the worktree directory; the branch and its commits stay."""
    path = tree_path(config, name)
    if path.exists():
        git(config.repo, "worktree", "remove", "--force", str(path))


def task_copy(config: Config, task: Task, tree: Path) -> Path:
    """Path of the task file inside the worktree; copied there if the branch lacks it."""
    target = tree / task.path.resolve().relative_to(config.repo)
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(task.path.read_text(encoding="utf-8"), encoding="utf-8", newline="")
    return target


def build_prompt(task: Task, task_file: Path) -> str:
    """Prompt for the agent, built from the task text."""
    s = task.sections
    return (
        f"You are working on the task '{task.name}' in the current git worktree "
        f"(branch {task.branch}). Work only inside this directory.\n\n"
        f"## Goal\n{s.get('Goal', '')}\n\n"
        f"## Rules\n{s.get('Rules', '')}\n\n"
        f"## Plan\n{s.get('Plan', '')}\n\n"
        f"## Done when\n{s.get('Done when', '')}\n\n"
        "Do the plan items in order. After finishing each item, mark it in the task file "
        f"`{task_file.name}` (change `- [ ]` to `- [x]`) and commit your work. "
        "Do not push and do not switch branches.\n"
    )
