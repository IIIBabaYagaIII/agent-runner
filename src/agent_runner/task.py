"""Task file: YAML header, named sections, checkbox plan items, depends_on."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
ITEM_RE = re.compile(r"^- \[( |x)\] (\d+)\. ", re.MULTILINE)
SECTIONS = ("Goal", "Rules", "Plan", "Done when", "Log")


class TaskError(ValueError):
    pass


@dataclass
class Task:
    name: str
    path: Path
    header: dict
    sections: dict[str, str] = field(default_factory=dict)

    @property
    def status(self) -> str:
        return str(self.header.get("status", "todo"))

    @property
    def executor(self) -> str:
        return str(self.header.get("executor", "generic"))

    @property
    def depends_on(self) -> list[str]:
        deps = self.header.get("depends_on") or []
        return [str(d) for d in deps]

    @property
    def branch(self) -> str:
        return f"task/{self.name}"

    def progress(self) -> tuple[int, int]:
        """(done, total) by plan checkboxes."""
        return plan_progress(self.sections.get("Plan", ""))


def plan_progress(plan_text: str) -> tuple[int, int]:
    marks = [m.group(1) for m in ITEM_RE.finditer(plan_text)]
    return marks.count("x"), len(marks)


def split_document(text: str) -> tuple[dict, str]:
    """Split the file into header dict and body."""
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        raise TaskError("missing header: file must start with '---'")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise TaskError("header is not closed with '---'")
    header = yaml.safe_load(text[4:end]) or {}
    if not isinstance(header, dict):
        raise TaskError("header must be a mapping")
    return header, text[end + 5 :]


def parse_sections(body: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    current = None
    for line in body.split("\n"):
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = ""
        elif current is not None:
            sections[current] += line + "\n"
    return {k: v.strip("\n") for k, v in sections.items()}


def parse_task(path: Path) -> Task:
    name = path.stem
    if not NAME_RE.match(name):
        raise TaskError(f"bad task name {name!r}: use lowercase letters, digits, dashes")
    header, body = split_document(path.read_text(encoding="utf-8"))
    sections = parse_sections(body)
    if "Plan" not in sections or not ITEM_RE.search(sections["Plan"]):
        raise TaskError("task has no '## Plan' with '- [ ] 1.' items")
    return Task(name=name, path=path, header=header, sections=sections)


def load_tasks(tasks_dir: Path) -> dict[str, Task]:
    return {p.stem: parse_task(p) for p in sorted(tasks_dir.glob("*.md"))}


def is_ready(task: Task, tasks: dict[str, Task]) -> bool:
    """Ready: status todo and every dependency is done."""
    if task.status != "todo":
        return False
    return all(d in tasks and tasks[d].status == "done" for d in task.depends_on)


def set_status(path: Path, status: str) -> None:
    """Rewrite the `status:` line in the header, keep the rest byte-for-byte."""
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(r"(?m)^status:.*$", f"status: {status}", text, count=1)
    if n == 0:
        new = text.replace("---\n", f"---\nstatus: {status}\n", 1)
    path.write_text(new, encoding="utf-8", newline="")


def append_log(path: Path, line: str) -> None:
    """Append a line under '## Log' (create the section if missing)."""
    text = path.read_text(encoding="utf-8")
    if not text.endswith("\n"):
        text += "\n"
    if not re.search(r"(?m)^## Log\s*$", text):
        text += "\n## Log\n"
    path.write_text(text + f"- {line}\n", encoding="utf-8", newline="")
