import subprocess
import sys

import pytest

from agent_runner import runner
from agent_runner.checks import MergeReport
from agent_runner.runner import DONE, NEEDS_HUMAN, run_task
from agent_runner.task import parse_task

PY = sys.executable.replace("\\", "/")

PASS_SCRIPT = "raise SystemExit(0)\n"
# Green on the first call, red afterwards: the first call is the check before review,
# the second one is the run on the merge result.
GREEN_THEN_RED = """
import pathlib, sys
counter = pathlib.Path(sys.argv[1])
n = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(n + 1))
sys.exit(0 if n == 0 else 1)
"""


@pytest.fixture
def setup(repo, make_task, make_config, tmp_path):
    def _setup(replies, script=PASS_SCRIPT, **extra):
        script_file = tmp_path / "tests_script.py"
        script_file.write_text(script, encoding="utf-8")
        args = [PY, script_file.as_posix()]
        if script is GREEN_THEN_RED:
            args.append((tmp_path / "test_counter.txt").as_posix())
        config = make_config("ok", replies=replies, test_command=args, **extra)
        path = make_task("alpha")
        return config, path

    return _setup


def main_files(repo):
    out = subprocess.run(["git", "ls-files"], cwd=repo, capture_output=True, text=True, check=True)
    return out.stdout.split()


def main_head(repo):
    out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def reviewer_calls(tmp_path):
    return (tmp_path / "review_prompts.txt").read_text(encoding="utf-8").count("\n=====\n")


def agent_runs(tmp_path):
    return (tmp_path / "agent_prompts.txt").read_text(encoding="utf-8").count("\n=====\n")


def test_accept_at_once_merges_with_no_ff(repo, setup):
    config, path = setup(["ACCEPT"])
    result = run_task(config, "alpha", poll=0.05)
    assert (result.outcome, "merged" in result.detail) == (DONE, True)
    assert "work.txt" in main_files(repo)
    parents = subprocess.run(
        ["git", "log", "-1", "--format=%p"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.split()
    assert len(parents) == 2  # a merge commit, not a fast-forward
    task = parse_task(path)
    assert task.status == "done" and "review round 1: accept" in task.sections["Log"]


def test_rework_then_accept(repo, setup, tmp_path):
    config, path = setup(["REWORK: add the missing docs", "ACCEPT"])
    result = run_task(config, "alpha", poll=0.05)
    assert result.outcome == DONE
    assert agent_runs(tmp_path) == 2 and reviewer_calls(tmp_path) == 2
    prompts = (tmp_path / "agent_prompts.txt").read_text(encoding="utf-8").split("\n=====\n")
    assert "add the missing docs" not in prompts[0] and "add the missing docs" in prompts[1]
    assert "work.txt" in main_files(repo)


def test_two_reworks_without_accept_need_a_human(repo, setup, tmp_path):
    config, path = setup(["REWORK: one", "REWORK: two", "REWORK: three"])
    before = main_head(repo)
    result = run_task(config, "alpha", poll=0.05)
    assert result.outcome == NEEDS_HUMAN and "2 rework" in result.detail
    assert agent_runs(tmp_path) == 3 and reviewer_calls(tmp_path) == 3  # first run + 2 reworks
    assert main_head(repo) == before and "work.txt" not in main_files(repo)
    assert parse_task(path).status == "needs-human"


def test_conflict_is_rework_without_the_reviewer(repo, setup, tmp_path, monkeypatch):
    config, path = setup(["ACCEPT"])
    real = runner.check_merged_with_base
    calls = []

    def fake(cfg, branch):
        calls.append(branch)
        return MergeReport(True, False, "conflict") if len(calls) == 1 else real(cfg, branch)

    monkeypatch.setattr(runner, "check_merged_with_base", fake)
    result = run_task(config, "alpha", poll=0.05)
    assert result.outcome == DONE
    assert reviewer_calls(tmp_path) == 1  # asked only after the conflict was "fixed"
    prompts = (tmp_path / "agent_prompts.txt").read_text(encoding="utf-8").split("\n=====\n")
    assert "conflicts" in prompts[1]


def test_invalid_verdict_is_not_accepted(repo, setup):
    config, path = setup(["Looks good to me!"])
    before = main_head(repo)
    result = run_task(config, "alpha", poll=0.05)
    assert result.outcome == NEEDS_HUMAN and "invalid" in result.detail
    assert main_head(repo) == before


def test_red_tests_after_merge_roll_the_merge_back(repo, setup):
    config, path = setup(["ACCEPT"], script=GREEN_THEN_RED)
    before = main_head(repo)
    result = run_task(config, "alpha", poll=0.05)
    assert result.outcome == NEEDS_HUMAN and "tests failed after the merge" in result.detail
    assert main_head(repo) == before and "work.txt" not in main_files(repo)
    assert not (repo / "work.txt").exists()
    assert parse_task(path).status == "needs-human"


def test_no_reviewer_keeps_the_old_behaviour(repo, make_task, make_config):
    config = make_config("ok")
    make_task("alpha")
    result = run_task(config, "alpha", poll=0.05)
    assert result.outcome == DONE and result.detail == ""
    assert "work.txt" not in main_files(repo)
