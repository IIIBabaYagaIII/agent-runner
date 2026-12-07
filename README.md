# agent-runner

Run AI coding agents on tasks written as Markdown files. Each task gets its own
git worktree on its own branch, so several agents can work in parallel without
touching each other or your main branch.

- A task is one `.md` file: goal, rules, a plan with checkboxes, a log.
- The agent is any command-line program (headless Claude Code, or anything that
  can read a prompt). It runs inside the task's worktree on branch `task/<name>`.
- Progress is the number of ticked plan items. A time limit stops runaway agents.
- A lock per task, with the process id and start time, prevents double runs and
  recognises stale locks.
- `watch` starts ready tasks (status `todo`, all `depends_on` tasks `done`), at
  most `max_parallel` at a time.

Requires Python 3.11+, git, and `pyyaml`.

## How it works

```mermaid
flowchart LR
    T[tasks/name.md] --> W[agent-runner watch / run]
    W -->|lock + git worktree add| B[worktree on branch task/name]
    W -->|prompt from the task text| A[agent process]
    A -->|ticks plan items, commits| B
    W -->|polls checkboxes, enforces time limit| A
    W -->|status + one log line| T
    W --> J[.agent-runner/runs/name.jsonl]
    A -->|done| M[temporary tree: branch + base, run test_command]
    M --> R[reviewer agent, read-only: ACCEPT or REWORK]
    R -->|REWORK, up to max_rework times| A
    R -->|ACCEPT| G[merge --no-ff into base, tests again]
    R -->|no accept / red tests| H[status needs-human]
```

## Task format

```markdown
---
status: todo            # todo | running | done | stopped | failed | needs-human
executor: generic       # a key under `executors:` in the config
depends_on: [other-task]
---
# Title

## Goal
## Rules
## Plan

- [ ] 1. First step.
- [ ] 2. Second step.

## Done when
## Log
```

The file name (without `.md`) is the task name: lowercase letters, digits and
dashes. The `## Plan` section must contain items written as `- [ ] 1. text`.
Two examples are in [`examples/tasks/`](examples/tasks/).

The agent receives the Goal, Rules, Plan and Done-when sections as a prompt and
is asked to tick each item in its copy of the task file and commit. When the
process ends, the runner decides the outcome:

| Outcome   | When                                                                   |
|-----------|------------------------------------------------------------------------|
| `done`    | exit code 0 and every plan item ticked                                 |
| `failed`  | non-zero exit code, or exit code 0 with unticked items                 |
| `stopped` | the time limit was reached; the agent and its child processes are killed |

The runner then sets `status` in the original task file and appends one line to
its `## Log`.

## Review and merge

Set `reviewer` (the name of an executor in the same config) to turn the review
stage on. Without it nothing below happens and the task ends as described above.
After the agent finishes with `done`:

1. **Tests.** The base branch is merged, without committing, into a temporary
   tree of the task branch and `test_command` runs there. The tree is removed
   afterwards, also on errors. If the merge conflicts, the tests are skipped,
   the reviewer is not asked, and the agent is sent back to fix the conflict.
2. **Review.** The reviewer gets the task text, the diff `base...branch`, the test
   result, the round number and earlier remarks. Its first non-empty output line
   must be `ACCEPT` or `REWORK: <remarks>`. Anything else is an invalid verdict:
   the task is not accepted and gets `needs-human`. The reviewer is any executor;
   read-only access is a property of its own settings (for Claude Code, a
   settings file without Edit and Write), and the prompt also tells it not to
   change files.
3. **Rework.** On `REWORK` the agent runs again in the same worktree with the
   remarks added to its prompt. After `max_rework` (default 2) reworks without
   an accept the task gets `needs-human`.
4. **Merge.** On `ACCEPT` the branch is merged into the base branch with
   `--no-ff` in the main repository (the base branch must be checked out there
   and tracked files must be unmodified, except the task file) and
   `test_command` runs on the result. Red tests roll the base branch back to
   where it was and the task gets `needs-human`. Nothing is pushed.

Each round writes one line to the task's `## Log`, and `tests` and `verdict`
events to the journal.

## Configuration

Copy [`config.example.yaml`](config.example.yaml) to `agent-runner.yaml` in the
repository root. Keys: `tasks_dir`, `worktrees_dir`, `base_branch`,
`max_parallel`, `time_limit_minutes`, `executors`, and for the review stage
`reviewer`, `test_command` (a list) and `max_rework`. An executor is a command
list; `{task}`, `{task_file}`, `{prompt_file}` and `{worktree}` are replaced
before it runs, and `prompt_via` chooses whether the prompt is also sent on
standard input (`stdin`) or only written to `{prompt_file}` (`file`).

Add `.agent-runner/` to the repository's `.gitignore`: it holds locks, prompts,
agent output and the JSONL journals.

## Example session

The commands below are run by `tests/test_demo.py` with a fake agent (a script
that ticks every item and commits), and the test fails if this output differs.

```text
$ agent-runner status
TASK                     STATUS    PLAN    NOTE
add-farewell             todo      0/2     waiting for add-greeting
add-greeting             todo      0/2

$ agent-runner run add-greeting
add-greeting: done (2/2)

$ agent-runner status
TASK                     STATUS    PLAN    NOTE
add-farewell             todo      0/2     ready
add-greeting             done      2/2
```

The agent ticks items in its copy of the task file inside the worktree, on
branch `task/<name>`, together with its commits; `status` reads the plan column
from there.

`agent-runner watch` runs the whole queue; `--follow` keeps it waiting for new
tasks.

## Safety and limits

- The agent process starts with the task's worktree as its working directory and
  gets no other path from the runner. This is not a sandbox: a program can still
  open any file its user can open. Restrict the agent itself (for Claude Code,
  with a permissions settings file) and run it as a user with limited rights.
- The runner never pushes. Without a `reviewer` it never touches the base
  branch; with one, only an accepted task is merged into it, and a failed merge
  is rolled back with `git reset --hard`. Task branches and their commits stay
  after a run; remove a worktree with `git worktree remove`.
- Locks are plain files. Two runners started at the very same moment on the same
  stale lock can race; locks are not designed for network file systems.
- Process start time for stale-lock detection is read on Windows and Linux.
  Elsewhere only the process id is checked.
- The reviewer is only as independent as the executor you configure: use a
  different model for it. The runner does not retry failed or stopped agents.

## Tests

```text
uv run pytest
uv run agent-runner --help
```

Tests use temporary git repositories and a fake agent script. A real agent is
never started.

## License

MIT, see [LICENSE](LICENSE).
