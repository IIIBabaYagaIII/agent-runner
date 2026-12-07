"""The README example is real: the same commands run here, the output must match the README."""

from pathlib import Path

from agent_runner.cli import main
from agent_runner.config import load_config

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_example_config_loads(tmp_path):
    (tmp_path / "agent-runner.yaml").write_text(
        (ROOT / "config.example.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    config = load_config(tmp_path)
    assert set(config.executors) == {"claude-code", "claude-reviewer", "generic"}
    assert config.executors["claude-code"].prompt_via == "stdin"


def test_readme_session_matches_real_output(repo, make_task, make_config, capsys):
    make_config("ok")
    make_task("add-greeting")
    make_task("add-farewell", deps="[add-greeting]")
    base = ["--repo", str(repo)]
    transcript = []
    for command in (["status"], ["run", "add-greeting"], ["status"]):
        assert main(base + command) == 0
        transcript.append(capsys.readouterr().out.rstrip("\n"))
    for block in transcript:
        for line in block.splitlines():
            assert line.strip() in README, f"README is missing the real output line: {line!r}"
