"""Project tests on a temporary merge of a task branch with the base, and the final merge."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .config import Config
from .task import write_atomic
from .worktree import WorktreeError, git


@dataclass
class MergeReport:
    conflict: bool  # the branch does not merge with the base cleanly
    passed: bool  # tests ran and exited with 0 (False on conflict)
    output: str  # tail of the test output, or the conflict note

    def summary(self) -> str:
        if self.conflict:
            return "merge conflict with the base branch; tests were not run"
        return ("tests passed" if self.passed else "tests FAILED") + "\n" + self.output


def run_tests(config: Config, cwd: Path) -> tuple[bool, str]:
    """Run test_command in `cwd`; (passed, last 40 lines of output)."""
    if not config.test_command:
        return True, "(no test_command configured)"
    try:
        proc = subprocess.run(
            config.test_command,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=config.time_limit_minutes * 60,
        )
    except subprocess.TimeoutExpired:
        return False, "test command timed out"
    except OSError as exc:
        return False, f"test command did not start: {exc}"
    tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-40:])
    return proc.returncode == 0, tail


def check_merged_with_base(config: Config, branch: str) -> MergeReport:
    """Merge the base into a throw-away tree of `branch` (no commit), run the tests there.

    The temporary tree is always removed. A conflict gives conflict=True without running tests.
    """
    parent = Path(tempfile.mkdtemp(prefix="merge-check-", dir=_scratch_dir(config)))
    tree = parent / "tree"
    try:
        git(config.repo, "worktree", "add", "--detach", str(tree), branch)
        merge = subprocess.run(
            ["git", "merge", "--no-commit", "--no-ff", config.base_branch],
            cwd=tree,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if merge.returncode != 0:
            return MergeReport(True, False, "conflict")
        passed, output = run_tests(config, tree)
        return MergeReport(False, passed, output)
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(tree)],
            cwd=config.repo,
            capture_output=True,
            check=False,
        )
        shutil.rmtree(parent, ignore_errors=True)
        subprocess.run(["git", "worktree", "prune"], cwd=config.repo, capture_output=True, check=False)


def _scratch_dir(config: Config) -> Path:
    path = config.state_dir / "scratch"
    path.mkdir(parents=True, exist_ok=True)
    return path


def merge_into_base(config: Config, branch: str, message: str, task_file: Path) -> tuple[bool, str]:
    """Merge `branch` into the base branch with --no-ff, then run the tests on the result.

    Red tests (or a failed merge) roll the base back to where it was. Nothing is pushed.
    Returns (merged, note). The base branch must be checked out in the main repository.

    The task file is the runner's own working file (status and log lines are edited in it
    while the branch also commits it), so its text is saved, the file is moved out of the
    way for the merge, and the saved text is written back afterwards.
    Any other modified tracked file refuses the merge: the rollback uses `reset --hard`.
    """
    current = git(config.repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
    if current != config.base_branch:
        raise WorktreeError(f"{config.base_branch!r} is not checked out in {config.repo} (found {current!r})")
    rel = task_file.resolve().relative_to(config.repo).as_posix()
    dirty = [
        line for line in git(config.repo, "status", "--porcelain", "--untracked-files=no").splitlines()
        if line[3:].strip('"') != rel
    ]
    if dirty:
        return False, "merge refused: the repository has uncommitted changes in tracked files"
    saved = task_file.read_text(encoding="utf-8")
    tracked = bool(git(config.repo, "ls-files", "--", rel).strip())
    if tracked:
        git(config.repo, "checkout", "--", rel)
    else:
        task_file.unlink()
    try:
        return _merge_and_test(config, branch, message)
    finally:
        task_file.parent.mkdir(parents=True, exist_ok=True)  # a rollback may remove an emptied folder
        write_atomic(task_file, saved)


def _merge_and_test(config: Config, branch: str, message: str) -> tuple[bool, str]:
    before = git(config.repo, "rev-parse", "HEAD").strip()
    merge = subprocess.run(
        ["git", "merge", "--no-ff", "-m", message, branch],
        cwd=config.repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if merge.returncode != 0:
        subprocess.run(["git", "merge", "--abort"], cwd=config.repo, capture_output=True, check=False)
        git(config.repo, "reset", "--hard", before)
        return False, "merge failed, base branch restored"
    passed, output = run_tests(config, config.repo)
    if not passed:
        git(config.repo, "reset", "--hard", before)
        return False, "tests failed after the merge, base branch restored\n" + output
    return True, "merged"
