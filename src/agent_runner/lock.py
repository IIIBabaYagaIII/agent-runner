"""Per-task lock files with pid and process start time.

A lock is alive only if its process is running AND was started no later than
the lock was created. A recycled pid belongs to a newer process, so such a
lock is recognised as stale.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

TOLERANCE = 2.0  # seconds of clock slack when comparing start times


class TaskBusy(RuntimeError):
    pass


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            return bool(k32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
        finally:
            k32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def process_start(pid: int) -> float | None:
    """Unix time when the process started; None if it cannot be determined."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.OpenProcess(0x1000, False, pid)
        if not handle:
            return None
        try:
            times = [wintypes.FILETIME() for _ in range(4)]
            if not k32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
                return None
            ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
            return (ticks - 116_444_736_000_000_000) / 10_000_000 if ticks > 0 else None
        finally:
            k32.CloseHandle(handle)
    try:  # Linux
        stat = Path(f"/proc/{pid}/stat").read_text()
        started_ticks = int(stat.rsplit(")", 1)[1].split()[19])
        boot = next(
            int(line.split()[1])
            for line in Path("/proc/stat").read_text().splitlines()
            if line.startswith("btime")
        )
        return boot + started_ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def lock_alive(holder: dict | None) -> bool:
    if not holder:
        return False
    pid, created = holder.get("pid"), holder.get("created")
    if not isinstance(pid, int) or not isinstance(created, (int, float)) or not pid_alive(pid):
        return False
    started = process_start(pid)
    return started is None or started <= created + TOLERANCE


def lock_path(state_dir: Path, name: str) -> Path:
    return state_dir / "locks" / f"{name}.lock"


def read_lock(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def live_lock(state_dir: Path, name: str) -> dict | None:
    holder = read_lock(lock_path(state_dir, name))
    return holder if lock_alive(holder) else None


def live_locks(state_dir: Path) -> list[dict]:
    found = []
    for path in sorted((state_dir / "locks").glob("*.lock")):
        holder = read_lock(path)
        if lock_alive(holder):
            found.append(holder)
    return found


class TaskLock:
    def __init__(self, state_dir: Path, name: str) -> None:
        self.name = name
        self.path = lock_path(state_dir, name)
        self._held = False

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(3):
            if self._create():
                self._held = True
                return
            holder = read_lock(self.path)
            if lock_alive(holder):
                raise TaskBusy(f"task {self.name} is already running (pid {holder['pid']})")
            try:  # stale lock: remove it and try again
                self.path.unlink()
            except OSError:
                pass
        raise TaskBusy(f"could not take the lock of task {self.name}")

    def _create(self) -> bool:
        """Write a temp file and hard-link it: readers never see a half-written lock."""
        payload = {"task": self.name, "pid": os.getpid(), "created": time.time()}
        tmp = self.path.with_name(f"{self.name}.{os.getpid()}.{id(self):x}.tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        try:
            os.link(tmp, self.path)
            return True
        except FileExistsError:
            return False
        finally:
            tmp.unlink(missing_ok=True)

    def release(self) -> None:
        if self._held:
            self._held = False
            self.path.unlink(missing_ok=True)

    def __enter__(self) -> "TaskLock":
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
