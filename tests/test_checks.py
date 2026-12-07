import dataclasses
import subprocess
import sys

from agent_runner.checks import check_merged_with_base

from conftest import run

NEEDS_BOTH = [
    sys.executable,
    "-c",
    "import pathlib, sys; sys.exit(0 if pathlib.Path('a.txt').exists() and pathlib.Path('b.txt').exists() else 1)",
]


def commit_file(repo, name, text, message):
    (repo / name).write_text(text, encoding="utf-8")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", message)


def make_branch(repo, name="task/x"):
    run(repo, "checkout", "-q", "-b", name)
    commit_file(repo, "a.txt", "a\n", "branch work")
    run(repo, "checkout", "-q", "main")


def worktree_list(repo):
    out = subprocess.run(["git", "worktree", "list"], cwd=repo, capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


def test_tests_run_on_branch_merged_with_current_base(repo, make_config):
    make_branch(repo)
    commit_file(repo, "b.txt", "b\n", "base moved on")  # appears only after merging with the base
    config = dataclasses.replace(make_config(), test_command=NEEDS_BOTH)
    report = check_merged_with_base(config, "task/x")
    assert (report.conflict, report.passed) == (False, True)
    assert not (repo / "a.txt").exists()  # the main working tree is untouched
    assert len(worktree_list(repo)) == 1  # temporary tree removed


def test_failing_tests_are_reported(repo, make_config):
    make_branch(repo)  # b.txt never appears
    config = dataclasses.replace(make_config(), test_command=NEEDS_BOTH)
    report = check_merged_with_base(config, "task/x")
    assert (report.conflict, report.passed) == (False, False)
    assert "FAILED" in report.summary()
    assert len(worktree_list(repo)) == 1


def test_conflict_means_rework_without_tests(repo, make_config):
    run(repo, "checkout", "-q", "-b", "task/x")
    commit_file(repo, "README.md", "branch\n", "branch edit")
    run(repo, "checkout", "-q", "main")
    commit_file(repo, "README.md", "base\n", "base edit")
    marker = [sys.executable, "-c", "raise SystemExit(0)"]
    config = dataclasses.replace(make_config(), test_command=marker)
    report = check_merged_with_base(config, "task/x")
    assert report.conflict and not report.passed
    assert "not run" in report.summary()
    assert len(worktree_list(repo)) == 1
