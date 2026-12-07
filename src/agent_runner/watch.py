"""Queue: start ready tasks (status todo, dependencies done) up to max_parallel."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from .config import Config
from .lock import live_locks
from .runner import RunResult, run_task
from .task import is_ready, load_tasks


def ready_tasks(config: Config, skip: set[str]) -> list[str]:
    """Names of ready tasks, in name order, without those in `skip` or locked by another process."""
    tasks = load_tasks(config.tasks_dir)
    locked = {h["task"] for h in live_locks(config.state_dir)}
    return [n for n, t in tasks.items() if is_ready(t, tasks) and n not in skip | locked]


def watch(
    config: Config,
    poll: float = 2.0,
    follow: bool = False,
    run: Callable[..., RunResult] = run_task,
    on_event: Callable[..., None] = print,
) -> list[RunResult]:
    """Run the queue until it is drained (or forever with follow=True)."""
    results: list[RunResult] = []
    started: set[str] = set()
    threads: dict[str, threading.Thread] = {}

    def work(name: str) -> None:
        try:
            result = run(config, name)
            results.append(result)
            on_event(f"{name}: {result.outcome} ({result.done}/{result.total})")
        except Exception as exc:  # noqa: BLE001 - one broken task must not stop the queue
            on_event(f"{name}: error: {exc}")

    while True:
        for name in [n for n, t in threads.items() if not t.is_alive()]:
            del threads[name]
        # tasks of other processes count against max_parallel too
        foreign = {h["task"] for h in live_locks(config.state_dir)} - set(threads)
        free = config.max_parallel - len(threads) - len(foreign)
        for name in ready_tasks(config, started)[: max(free, 0)]:
            started.add(name)
            threads[name] = threading.Thread(target=work, args=(name,), daemon=True)
            on_event(f"{name}: starting")
            threads[name].start()
        if not threads and not foreign and not ready_tasks(config, started) and not follow:
            return results
        time.sleep(poll)
