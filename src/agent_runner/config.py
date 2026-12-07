"""Configuration: agent-runner.yaml in the repository root."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

CONFIG_NAME = "agent-runner.yaml"


class ConfigError(ValueError):
    pass


@dataclass
class Executor:
    command: list[str]
    prompt_via: str = "stdin"  # "stdin" or "file"


@dataclass
class Config:
    repo: Path
    tasks_dir: Path
    worktrees_dir: Path
    base_branch: str = "main"
    max_parallel: int = 2
    time_limit_minutes: float = 30
    executors: dict[str, Executor] = field(default_factory=dict)
    reviewer: str | None = None  # executor name; None = no review stage
    test_command: list[str] = field(default_factory=list)
    max_rework: int = 2

    @property
    def state_dir(self) -> Path:
        """Locks and run journals; ignored by git."""
        return self.repo / ".agent-runner"


def load_config(repo: Path, path: Path | None = None) -> Config:
    repo = repo.resolve()
    path = path or repo / CONFIG_NAME
    if not path.exists():
        raise ConfigError(f"config not found: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ConfigError("config must be a mapping")
    executors = {}
    for name, spec in (raw.get("executors") or {}).items():
        command = spec.get("command") if isinstance(spec, dict) else None
        if not isinstance(command, list) or not command:
            raise ConfigError(f"executor {name!r}: 'command' must be a non-empty list")
        via = spec.get("prompt_via", "stdin")
        if via not in ("stdin", "file"):
            raise ConfigError(f"executor {name!r}: prompt_via must be 'stdin' or 'file'")
        executors[name] = Executor([str(c) for c in command], via)
    reviewer = raw.get("reviewer")
    if reviewer is not None and reviewer not in executors:
        raise ConfigError(f"reviewer {reviewer!r} is not in 'executors'")
    test_command = raw.get("test_command") or []
    if not isinstance(test_command, list):
        raise ConfigError("test_command must be a list")
    return Config(
        reviewer=reviewer,
        test_command=[str(c) for c in test_command],
        max_rework=int(raw.get("max_rework", 2)),
        repo=repo,
        tasks_dir=(repo / raw.get("tasks_dir", "tasks")).resolve(),
        worktrees_dir=(repo / raw.get("worktrees_dir", "../worktrees")).resolve(),
        base_branch=str(raw.get("base_branch", "main")),
        max_parallel=int(raw.get("max_parallel", 2)),
        time_limit_minutes=float(raw.get("time_limit_minutes", 30)),
        executors=executors,
    )
