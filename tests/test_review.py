import pytest

from agent_runner.checks import MergeReport
from agent_runner.review import ACCEPT, INVALID, REWORK, build_review_prompt, parse_verdict, review_task
from agent_runner.runner import run_task
from agent_runner.task import parse_task
from agent_runner.worktree import tree_path


@pytest.mark.parametrize(
    "text, kind",
    [
        ("ACCEPT\n", ACCEPT),
        ("\n  ACCEPT  \nlooks fine", ACCEPT),
        ("REWORK: add a test", REWORK),
        ("REWORK: first\nsecond", REWORK),
        ("REWORK:", INVALID),
        ("accept", INVALID),
        ("ACCEPTED", INVALID),
        ("I think so.\nACCEPT", INVALID),
        ("", INVALID),
    ],
)
def test_parse_verdict_is_strict(text, kind):
    assert parse_verdict(text).kind == kind


def test_rework_notes_keep_following_lines():
    assert parse_verdict("REWORK: first\nsecond").notes == "first\nsecond"


def prepared(repo, make_task, make_config, replies):
    make_task("alpha")
    assert run_task(make_config("ok"), "alpha", poll=0.05).outcome == "done"  # no review stage yet
    config = make_config("ok", replies=replies)
    return config, parse_task(repo / "tasks" / "alpha.md"), tree_path(config, "alpha")


def test_prompt_has_everything_the_reviewer_needs(repo, make_task, make_config):
    task = parse_task(make_task("alpha"))
    report = MergeReport(False, True, "all green")
    prompt = build_review_prompt(task, "+new line", report, 2, 2, ["add a test"])
    for part in ("Do something.", "+new line", "tests passed", "all green", "2 of 3", "round 1: add a test"):
        assert part in prompt
    assert "only read" in prompt


def test_review_task_reads_verdict_and_logs_it(repo, make_task, make_config, tmp_path):
    config, task, tree = prepared(repo, make_task, make_config, ["REWORK: cover the error case"])
    verdict = review_task(config, task, tree, MergeReport(False, True, "ok"), 1, [])
    assert (verdict.kind, verdict.notes) == (REWORK, "cover the error case")
    assert "review round 1: rework: cover the error case" in parse_task(task.path).sections["Log"]
    prompt = (tmp_path / "review_prompts.txt").read_text(encoding="utf-8")
    assert "+work" in prompt  # the diff base...branch reached the reviewer


def test_example_config_is_valid(repo):
    from pathlib import Path

    from agent_runner.config import load_config

    example = Path(__file__).resolve().parent.parent / "config.example.yaml"
    config = load_config(repo, example)
    assert config.reviewer == "claude-reviewer" and config.max_rework == 2 and config.test_command


def test_garbage_reply_is_an_invalid_verdict(repo, make_task, make_config):
    config, task, tree = prepared(repo, make_task, make_config, ["Sure, looks great!"])
    verdict = review_task(config, task, tree, MergeReport(False, True, "ok"), 1, [])
    assert verdict.kind == INVALID
    assert "verdict invalid" in parse_task(task.path).sections["Log"]
