import threading
import time

from agent_runner.cli import main, status_lines
from agent_runner.config import load_config
from agent_runner.runner import RunResult
from agent_runner.task import parse_task
from agent_runner.watch import ready_tasks, watch


def test_dependencies_order_and_results(repo, make_task, make_config):
    config = make_config("ok")
    make_task("first")
    make_task("second", deps="[first]")
    assert ready_tasks(config, set()) == ["first"]
    results = watch(config, poll=0.05, on_event=lambda _: None)
    assert [(r.task, r.outcome) for r in results] == [("first", "done"), ("second", "done")]
    assert parse_task(repo / "tasks" / "second.md").status == "done"


def test_failed_dependency_blocks_dependant(repo, make_task, make_config):
    config = make_config("crash")
    make_task("first")
    make_task("second", deps="[first]")
    results = watch(config, poll=0.05, on_event=lambda _: None)
    assert [r.task for r in results] == ["first"]
    assert parse_task(repo / "tasks" / "second.md").status == "todo"


def test_max_parallel_is_respected(repo, make_task, make_config):
    config = make_config("ok", max_parallel=2)
    for name in ("a", "b", "c", "d"):
        make_task(name)
    active, peak, lock = 0, 0, threading.Lock()

    def fake_run(cfg, name):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.3)
        with lock:
            active -= 1
        parse = parse_task(cfg.tasks_dir / f"{name}.md")
        from agent_runner.task import set_status

        set_status(parse.path, "done")
        return RunResult(name, "done", "", 2, 2)

    results = watch(config, poll=0.05, run=fake_run, on_event=lambda _: None)
    assert len(results) == 4 and peak == 2


def test_cli_run_status_and_errors(repo, make_task, make_config, capsys):
    make_config("ok")
    make_task("alpha")
    make_task("beta", deps="[alpha]")
    base = ["--repo", str(repo)]
    assert main(base + ["status"]) == 0
    assert "waiting for alpha" in capsys.readouterr().out
    assert main(base + ["run", "alpha"]) == 0
    assert "alpha: done (2/2)" in capsys.readouterr().out
    assert "ready" in "\n".join(status_lines(load_config(repo)))
    assert main(base + ["run", "missing"]) == 2
    assert "no such task" in capsys.readouterr().err
    assert main(["--repo", str(repo / "tasks"), "status"]) == 2  # no config there
