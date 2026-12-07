import pytest

from agent_runner.task import parse_task
from agent_runner.worktree import (
    WorktreeError,
    branch_exists,
    build_prompt,
    ensure_worktree,
    remove_worktree,
    task_copy,
    tree_path,
)


def test_create_reuse_remove(repo, make_task, make_config):
    config = make_config()
    task = parse_task(make_task("alpha"))
    path = ensure_worktree(config, task)
    assert path == tree_path(config, "alpha") and (path / "README.md").exists()
    assert branch_exists(repo, "task/alpha")
    assert ensure_worktree(config, task) == path  # reuse
    remove_worktree(config, "alpha")
    assert not path.exists() and branch_exists(repo, "task/alpha")
    assert ensure_worktree(config, task) == path  # re-attach the existing branch


def test_wrong_branch_is_refused(repo, make_task, make_config):
    config = make_config()
    task = parse_task(make_task("alpha"))
    path = ensure_worktree(config, task)
    import subprocess

    subprocess.run(["git", "checkout", "-q", "-b", "other"], cwd=path, check=True)
    with pytest.raises(WorktreeError):
        ensure_worktree(config, task)


def test_bad_name_rejected(make_config):
    config = make_config()
    with pytest.raises(WorktreeError):
        tree_path(config, "../evil")


def test_prompt_and_task_copy(repo, make_task, make_config):
    config = make_config()
    task = parse_task(make_task("alpha"))
    tree = ensure_worktree(config, task)
    copy = task_copy(config, task, tree)
    assert copy == tree / "tasks" / "alpha.md" and copy.exists()
    prompt = build_prompt(task, copy)
    assert "Do something." in prompt and "- [ ] 1. First." in prompt and "task/alpha" in prompt
