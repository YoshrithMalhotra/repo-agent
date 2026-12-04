"""Command-line entry point.

  repo-agent fix https://github.com/OWNER/REPO/issues/12 --test-cmd "pytest -q" [--open-pr]
  repo-agent run --repo examples/toy-repo --task-file examples/toy-repo/ISSUE.md --test-cmd "pytest -q"
  repo-agent build-sandbox
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .backends import BACKENDS
from .config import DEFAULT_CLAUDE_MODEL, DEFAULT_IMAGE, DEFAULT_LOCAL_MODEL, AgentConfig
from .runner import AUTO, RunOptions, RunResult, fix_issue, run_local
from .sandbox import build_image

DIM, BOLD, RED, GREEN, CYAN, RESET = "\033[2m", "\033[1m", "\033[31m", "\033[32m", "\033[36m", "\033[0m"


def _short(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def print_event(kind: str, data: dict) -> None:
    if kind == "status":
        print(f"{CYAN}» {data['message']}{RESET}")
    elif kind == "turn":
        print(f"{DIM}── turn {data['turn']}{RESET}")
    elif kind == "thinking":
        print(f"{DIM}  💭 {_short(data['text'], 200)}{RESET}")
    elif kind == "text":
        print(f"  {_short(data['text'], 300)}")
    elif kind == "fallback":
        print(f"{DIM}  ↪ {data['from']} declined; continued on {data['to']}{RESET}")
    elif kind == "tool_call":
        inp = data["input"]
        if data["name"] == "bash":
            desc = f"$ {inp.get('command', '(restart)')}"
        elif data["name"] == "str_replace_based_edit_tool":
            desc = f"{inp.get('command')} {inp.get('path', '')}"
        else:
            desc = f"{data['name']} {inp.get('path', '')}"
        print(f"  {BOLD}▶ {_short(desc, 160)}{RESET}")
    elif kind == "tool_result":
        last = data["content"].strip().splitlines()[-1:] or [""]
        color = RED if data["is_error"] else DIM
        print(f"{color}    {_short(last[0], 160)}{RESET}")
    elif kind == "submit":
        print(f"{BOLD}✔ submitted ({data['status']}): {data['title']}{RESET}")


def print_summary(r: RunResult) -> None:
    ok = r.status == "fixed" and r.tests_passed is not False
    color = GREEN if ok else RED
    tests = {True: "passed", False: "FAILED", None: "not run"}[r.tests_passed]
    files = sum(1 for line in r.diff.splitlines() if line.startswith("diff --git"))
    print()
    print(f"{color}{BOLD}{r.status.upper()}{RESET}  tests: {tests}  files changed: {files}  "
          f"turns: {r.turns}  cost: ${r.cost_usd:.2f}  time: {r.duration_s:.0f}s")
    if r.error:
        print(f"{RED}error: {r.error}{RESET}")
    if r.pr_url:
        print(f"{GREEN}PR: {r.pr_url}{RESET}")
    print(f"{DIM}run artifacts: runs/{r.run_id}/ (trace.jsonl, diff.patch, result.json){RESET}")


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--test-cmd", help="command that must pass for the fix to count, e.g. 'pytest -q'")
    p.add_argument("--setup", default=AUTO,
                   help="dependency install command run with network before the agent starts "
                        "(default: auto-detect; pass '' to skip)")
    p.add_argument("--backend", default="ollama", choices=BACKENDS,
                   help="ollama = free local model (default); anthropic = Claude API (needs ANTHROPIC_API_KEY)")
    p.add_argument("--model", help=f"default: {DEFAULT_LOCAL_MODEL} (ollama) / {DEFAULT_CLAUDE_MODEL} (anthropic)")
    p.add_argument("--max-turns", type=int, default=40)
    p.add_argument("--command-timeout", type=int, default=300, help="seconds per sandbox command")
    p.add_argument("--image", default=DEFAULT_IMAGE, help="sandbox Docker image")
    p.add_argument("--sandbox-memory", default="2g", help="memory limit for the sandbox container")
    p.add_argument("--runs-dir", type=Path, default=Path("runs"))
    p.add_argument("--json", action="store_true", help="print the result as JSON")
    claude = p.add_argument_group("anthropic backend")
    claude.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    local = p.add_argument_group("ollama backend")
    local.add_argument("--num-ctx", type=int, default=16384, help="context window in tokens (more = more RAM)")
    local.add_argument("--ollama-host", help="default: $OLLAMA_HOST or http://localhost:11434")
    local.add_argument("--think", action=argparse.BooleanOptionalAction, default=None,
                       help="turn reasoning on/off for models that support it")


def _options(args: argparse.Namespace) -> RunOptions:
    model = args.model or (DEFAULT_LOCAL_MODEL if args.backend == "ollama" else DEFAULT_CLAUDE_MODEL)
    return RunOptions(
        agent=AgentConfig(backend=args.backend, model=model, effort=args.effort, max_turns=args.max_turns,
                          command_timeout=args.command_timeout, num_ctx=args.num_ctx,
                          ollama_host=args.ollama_host, think=args.think),
        test_command=args.test_cmd,
        setup_command=args.setup or None,
        image=args.image,
        runs_dir=args.runs_dir,
        sandbox_memory=args.sandbox_memory,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="repo-agent", description="Autonomous issue-to-PR agent.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_fix = sub.add_parser("fix", help="resolve a GitHub issue")
    p_fix.add_argument("issue_url")
    p_fix.add_argument("--open-pr", action="store_true",
                       help="push a branch and open a draft PR (needs GITHUB_TOKEN). Default is a dry run.")
    _add_common(p_fix)

    p_run = sub.add_parser("run", help="resolve a task in a local directory (no GitHub)")
    p_run.add_argument("--repo", type=Path, required=True)
    task = p_run.add_mutually_exclusive_group(required=True)
    task.add_argument("--task", help="task / issue text")
    task.add_argument("--task-file", type=Path)
    _add_common(p_run)

    p_build = sub.add_parser("build-sandbox", help="build the default sandbox Docker image")
    p_build.add_argument("--image", default=DEFAULT_IMAGE)

    args = parser.parse_args(argv)

    if args.cmd == "build-sandbox":
        build_image(args.image)
        print(f"built {args.image}")
        return 0

    emit = (lambda k, d: None) if args.json else print_event
    if args.cmd == "fix":
        result = fix_issue(args.issue_url, _options(args), open_pr=args.open_pr, emit=emit)
    else:
        text = args.task if args.task is not None else args.task_file.read_text(encoding="utf-8")
        result = run_local(args.repo, text, _options(args), emit=emit)

    if args.json:
        from dataclasses import asdict
        print(json.dumps(asdict(result), indent=2))
    else:
        print_summary(result)
        if result.diff and not result.pr_url:
            print(f"\n{result.diff}")
    return 0 if result.status == "fixed" and result.tests_passed is not False else 1


if __name__ == "__main__":
    sys.exit(main())
