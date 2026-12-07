from pathlib import Path

import pytest

from agent_runner.task import (
    TaskError,
    append_log,
    is_ready,
    load_tasks,
    parse_task,
    set_status,
)

EXAMPLES = Path(__file__).resolve().parent.parent / "examples" / "tasks"


def write(tmp_path, name, text):
    p = tmp_path / f"{name}.md"
    p.write_text(text, encoding="utf-8")
    return p


def test_parse_example():
    t = parse_task(EXAMPLES / "add-greeting.md")
    assert t.status == "todo" and t.branch == "task/add-greeting"
    assert t.progress() == (0, 2)
    assert {"Goal", "Rules", "Plan", "Done when", "Log"} <= set(t.sections)


def test_progress_counts_checked(tmp_path):
    p = write(tmp_path, "a", "---\nstatus: todo\n---\n## Plan\n\n- [x] 1. one\n- [ ] 2. two\n")
    assert parse_task(p).progress() == (1, 2)


def test_missing_header_and_plan(tmp_path):
    with pytest.raises(TaskError):
        parse_task(write(tmp_path, "a", "## Plan\n- [ ] 1. x\n"))
    with pytest.raises(TaskError):
        parse_task(write(tmp_path, "b", "---\nstatus: todo\n---\n## Goal\nx\n"))


def test_bad_name(tmp_path):
    with pytest.raises(TaskError):
        parse_task(write(tmp_path, "Bad_Name", "---\n---\n## Plan\n- [ ] 1. x\n"))


def test_depends_on_readiness():
    tasks = load_tasks(EXAMPLES)
    assert is_ready(tasks["add-greeting"], tasks)
    assert not is_ready(tasks["add-farewell"], tasks)
    tasks["add-greeting"].header["status"] = "done"
    assert is_ready(tasks["add-farewell"], tasks)


def test_set_status_and_log_keep_lf(tmp_path):
    p = write(tmp_path, "a", "---\nstatus: todo\n---\n## Plan\n- [ ] 1. x\n")
    set_status(p, "running")
    append_log(p, "started")
    raw = p.read_bytes()
    assert b"\r" not in raw
    t = parse_task(p)
    assert t.status == "running" and "- started" in t.sections["Log"]


def test_concurrent_reader_never_sees_partial_file(tmp_path):
    import threading

    p = write(tmp_path, "a", "---\nstatus: todo\n---\n## Plan\n- [ ] 1. x\n")
    stop = threading.Event()
    errors: list[Exception] = []

    def reader():
        while not stop.is_set():
            try:
                load_tasks(tmp_path)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
                return

    thread = threading.Thread(target=reader)
    thread.start()
    try:
        for i in range(300):
            set_status(p, "running" if i % 2 else "todo")
            append_log(p, f"line {i}")
    finally:
        stop.set()
        thread.join()
    assert errors == []
    assert sorted(x.name for x in tmp_path.iterdir()) == ["a.md"]
