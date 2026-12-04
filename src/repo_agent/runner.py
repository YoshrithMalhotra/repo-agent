"""Orchestrates one run: workspace -> sandbox -> agent -> independent test check -> diff -> (PR)."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import workspace
from .agent import EventHandler, solve
from .backends import make_backend
from .config import DEFAULT_IMAGE, AgentConfig
from .github import GitHubClient, GitHubError, IssueRef
from .sandbox import DockerSandbox, ensure_image
from .tools import ToolExecutor
from .trace import Trace
from .util import slugify, truncate_middle

AUTO = "auto"


@dataclass
class RunOptions:
    agent: AgentConfig = field(default_factory=AgentConfig)
    test_command: str | None = None
    setup_command: str | None = AUTO  # "auto" detects; None skips setup (sandbox starts offline)
    image: str = DEFAULT_IMAGE
    runs_dir: Path = Path("runs")
    test_timeout: int = 900
    sandbox_memory: str = "2g"
    sandbox_cpus: str = "2"


@dataclass
class RunResult:
    run_id: str
    status: str  # fixed | could_not_fix | no_changes | max_turns | stalled | refused | error
    turns: int = 0
    title: str = ""
    summary: str = ""
    agent_verification: str = ""
    tests_passed: bool | None = None  # our own check, independent of what the agent claims
    test_output: str = ""
    diff: str = ""
    usage: dict = field(default_factory=dict)
    cost_usd: float = 0.0
    duration_s: float = 0.0
    pr_url: str | None = None
    error: str | None = None


def detect_setup(ws: Path) -> str | None:
    cmds = []
    if (ws / "requirements.txt").exists():
        cmds.append("pip install -r requirements.txt")
    if (ws / "pyproject.toml").exists() or (ws / "setup.py").exists():
        cmds.append("(pip install -e '.[test]' || pip install -e '.[dev]' || pip install -e .)")
    return " && ".join(cmds) or None


def new_run_dir(runs_dir: Path, label: str) -> tuple[str, Path]:
    run_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{slugify(label, 30)}"
    run_dir = (runs_dir / run_id).resolve()
    run_dir.mkdir(parents=True, exist_ok=False)
    return run_id, run_dir


def execute(task: str, ws: Path, run_id: str, run_dir: Path, opts: RunOptions,
            emit: EventHandler = lambda kind, data: None) -> RunResult:
    """Run the agent on a prepared workspace. Never touches GitHub."""
    started = time.monotonic()
    result = RunResult(run_id=run_id, status="error")
    setup = detect_setup(ws) if opts.setup_command == AUTO else opts.setup_command
    trace = Trace(run_dir / "trace.jsonl")
    try:
        backend = make_backend(opts.agent)
        limits = backend.limits
        ensure_image(opts.image)
        with DockerSandbox(ws, name=f"repo-agent-{run_id}", image=opts.image,
                           cpus=opts.sandbox_cpus, memory=opts.sandbox_memory) as sandbox:
            emit("status", {"message": f"starting sandbox; setup: {setup or '(none)'}"})
            notes = None
            setup_result = sandbox.start(setup)
            if setup_result is not None:
                trace.write({"type": "setup", "command": setup, "exit_code": setup_result.exit_code,
                             "output": truncate_middle(setup_result.output, 4000, 8000)})
                if setup_result.exit_code != 0:
                    emit("status", {"message": f"setup failed (exit {setup_result.exit_code}); continuing"})
                    notes = (f"The dependency setup command `{setup}` failed with exit code "
                             f"{setup_result.exit_code}. Tail of its output:\n"
                             f"{setup_result.output[-3000:]}")

            tools = ToolExecutor(ws, sandbox, opts.agent.command_timeout, output_head=limits.output_head,
                                 output_tail=limits.output_tail, editor_chars=limits.editor_chars)
            emit("status", {"message": f"agent: {backend.name} / {backend.model}"})
            outcome = solve(
                task, tools, backend, max_turns=opts.agent.max_turns,
                file_listing=workspace.tracked_files(ws, limit=limits.file_listing),
                notes=notes, trace=trace, on_event=emit,
            )
            result.turns = outcome.turns
            result.usage = asdict(outcome.usage)
            result.cost_usd = round(outcome.usage.cost_usd, 4)
            result.error = outcome.error
            result.status = outcome.status

            if outcome.submission is not None:
                sub = outcome.submission
                result.status = sub.status
                result.title, result.summary, result.agent_verification = sub.title, sub.summary, sub.verification
                if opts.test_command and sub.status == "fixed":
                    emit("status", {"message": f"verifying: {opts.test_command}"})
                    check = sandbox.exec(opts.test_command, timeout=opts.test_timeout)
                    result.tests_passed = check.exit_code == 0
                    result.test_output = truncate_middle(check.output, 2000, 6000)
                    trace.write({"type": "verify", "command": opts.test_command,
                                 "exit_code": check.exit_code, "output": result.test_output})

        result.diff = workspace.stage_and_diff(ws)
        if result.status == "fixed" and not result.diff.strip():
            result.status = "no_changes"
    except Exception as e:  # record infra failures in the result instead of losing the run
        result.status = "error"
        result.error = f"{type(e).__name__}: {e}"
    finally:
        result.duration_s = round(time.monotonic() - started, 1)
        trace.close()
        (run_dir / "diff.patch").write_text(result.diff, encoding="utf-8")
        (run_dir / "result.json").write_text(json.dumps(asdict(result), indent=2), encoding="utf-8")
    return result


def run_local(repo: Path, task: str, opts: RunOptions, emit: EventHandler = lambda k, d: None) -> RunResult:
    run_id, run_dir = new_run_dir(opts.runs_dir, repo.name)
    ws = run_dir / "repo"
    workspace.copy_local(repo, ws)
    workspace.create_branch(ws, f"repo-agent/{run_id}")
    return execute(task, ws, run_id, run_dir, opts, emit)


def fix_issue(issue_url: str, opts: RunOptions, *, open_pr: bool = False,
              emit: EventHandler = lambda k, d: None) -> RunResult:
    token = os.environ.get("GITHUB_TOKEN")
    if open_pr and not token:
        raise GitHubError("--open-pr needs GITHUB_TOKEN (contents + pull requests write access to the repo)")
    ref = IssueRef.parse(issue_url)
    gh = GitHubClient(token)
    issue = gh.get_issue(ref)
    repo_info = gh.get_repo(ref.owner, ref.repo)
    emit("status", {"message": f"{ref.full_name}#{ref.number}: {issue.title}"})

    run_id, run_dir = new_run_dir(opts.runs_dir, f"{ref.repo}-{ref.number}")
    ws = run_dir / "repo"
    branch = f"repo-agent/issue-{ref.number}-{run_id[:15]}"
    emit("status", {"message": f"cloning {repo_info['clone_url']}"})
    workspace.clone(repo_info["clone_url"], ws, token=token)
    workspace.create_branch(ws, branch)

    result = execute(issue.as_task(), ws, run_id, run_dir, opts, emit)

    if open_pr:
        if result.status != "fixed":
            emit("status", {"message": f"not opening a PR: status is {result.status}"})
        elif result.tests_passed is False:
            emit("status", {"message": "not opening a PR: the test command failed"})
        else:
            workspace.commit(ws, f"{result.title}\n\nFixes #{ref.number}")
            workspace.push(ws, ref.owner, ref.repo, branch, token)
            result.pr_url = gh.create_pull(
                ref.owner, ref.repo, title=result.title, head=branch,
                base=repo_info["default_branch"], body=pr_body(result, ref, opts),
            )
            (run_dir / "result.json").write_text(json.dumps(asdict(result), indent=2), encoding="utf-8")
    return result


def pr_body(result: RunResult, ref: IssueRef, opts: RunOptions) -> str:
    if result.tests_passed is None:
        check = "_No test command configured; not independently verified._"
    else:
        check = f"`{opts.test_command}` in the sandbox: {'✅ passed' if result.tests_passed else '❌ failed'}"
    return f"""{result.summary}

Fixes #{ref.number}

### Verification
{check}

Agent's own testing: {result.agent_verification}

<details><summary>Run details</summary>

| | |
|---|---|
| Model | `{opts.agent.model}` via {opts.agent.backend} |
| Turns | {result.turns} |
| Cost | ${result.cost_usd:.2f} |
| Duration | {result.duration_s:.0f}s |
| Run ID | `{result.run_id}` |
</details>

_Opened as a draft by repo-agent, an autonomous coding agent. Review carefully before merging._
"""
