import json
import subprocess

import pytest

from agent_runner.lock import TaskBusy, TaskLock
from agent_runner.runner import DONE, FAILED, STOPPED, run_task
from agent_runner.task import parse_task


def journal_events(config, name):
    path = config.state_dir / "runs" / f"{name}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def branch_log(repo, branch):
    out = subprocess.run(
        ["git", "log", "--format=%s", branch], cwd=repo, capture_output=True, text=True, check=True
    )
    return out.stdout.split()


def test_fake_agent_goes_to_the_end(repo, make_task, make_config):
    config = make_config("ok")
    path = make_task("alpha")
    result = run_task(config, "alpha", poll=0.05)
    assert (result.outcome, result.done, result.total) == (DONE, 2, 2)
    task = parse_task(path)
    assert task.status == "done" and "done, 2/2 items" in task.sections["Log"]
    assert "agent" in branch_log(repo, "task/alpha")  # the agent's commit is on the task branch
    assert "agent" not in branch_log(repo, "main")  # main is untouched
    events = [e["event"] for e in journal_events(config, "alpha")]
    assert events[0] == "start" and events[-1] == "finish"
    assert not (config.state_dir / "locks" / "alpha.lock").exists()


def test_time_limit_stops_the_agent(repo, make_task, make_config):
    config = make_config("hang", time_limit_minutes=0.03)  # ~2 seconds
    path = make_task("alpha")
    result = run_task(config, "alpha", poll=0.05)
    assert result.outcome == STOPPED and "time limit" in result.detail
    assert parse_task(path).status == "stopped"


def test_crash_and_incomplete_plan_fail(repo, make_task, make_config):
    path = make_task("alpha")
    assert run_task(make_config("crash"), "alpha", poll=0.05).outcome == FAILED
    assert "code 3" in parse_task(path).sections["Log"]
    result = run_task(make_config("half"), "alpha", poll=0.05)
    assert result.outcome == FAILED and result.done == 1 and result.total == 2


def test_running_task_is_refused(repo, make_task, make_config):
    config = make_config("ok")
    make_task("alpha")
    with TaskLock(config.state_dir, "alpha"):
        with pytest.raises(TaskBusy):
            run_task(config, "alpha", poll=0.05)


def test_unknown_executor(repo, make_task, make_config):
    from agent_runner.runner import RunError

    config = make_config("ok")
    path = make_task("alpha")
    path.write_text(path.read_text(encoding="utf-8").replace("executor: fake", "executor: nope"), encoding="utf-8")
    with pytest.raises(RunError):
        run_task(config, "alpha")
