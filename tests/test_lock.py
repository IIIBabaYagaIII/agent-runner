import json
import os
import time

import pytest

from agent_runner.lock import TaskBusy, TaskLock, live_lock, live_locks, lock_alive, lock_path


def test_acquire_release(tmp_path):
    with TaskLock(tmp_path, "a"):
        assert live_lock(tmp_path, "a")["pid"] == os.getpid()
        with pytest.raises(TaskBusy):
            TaskLock(tmp_path, "a").acquire()
        assert [h["task"] for h in live_locks(tmp_path)] == ["a"]
    assert live_lock(tmp_path, "a") is None


def write_lock(tmp_path, name, pid, created):
    path = lock_path(tmp_path, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"task": name, "pid": pid, "created": created}), encoding="utf-8")


def test_dead_pid_is_stale(tmp_path):
    write_lock(tmp_path, "a", 2_000_000_000, time.time())
    assert live_lock(tmp_path, "a") is None
    with TaskLock(tmp_path, "a"):  # a stale lock is taken over
        assert live_lock(tmp_path, "a")["pid"] == os.getpid()


def test_recycled_pid_is_stale(tmp_path):
    """The pid is alive (this process), but it started after the lock was written."""
    write_lock(tmp_path, "a", os.getpid(), 1000.0)
    assert not lock_alive(json.loads(lock_path(tmp_path, "a").read_text(encoding="utf-8")))
    with TaskLock(tmp_path, "a"):
        pass


def test_garbage_lock_is_stale(tmp_path):
    path = lock_path(tmp_path, "a")
    path.parent.mkdir(parents=True)
    path.write_text("not json", encoding="utf-8")
    with TaskLock(tmp_path, "a"):
        pass
