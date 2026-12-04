# repo-agent

Point it at a GitHub issue. It reads the codebase, writes a fix, runs the tests in an isolated
sandbox, and opens a draft pull request.

```
$ repo-agent fix https://github.com/you/project/issues/12 --test-cmd "pytest -q" --open-pr
» you/project#12: median() returns wrong results
» starting sandbox; setup: (pip install -e '.[test]' || ...)
── turn 1
  ▶ $ rg -n "def median" && sed -n 1,40p toystats/stats.py
── turn 2
  ▶ create /workspace/tests/test_median.py
  ...
✔ submitted (fixed): Sort input and average middle pair in median()
» verifying: pytest -q
FIXED  tests: passed  files changed: 2  turns: 7  cost: $0.31  time: 74s
PR: https://github.com/you/project/pull/13
```

## How it works

```
 GitHub issue ──► runner ──► clone + branch (host)
                    │
                    ▼
            ┌───────────────── Docker sandbox ─────────────────┐
            │ setup: pip install (network ON)                  │
            │ ── network disconnected ──                       │
            │ agent commands: bash as non-root, CPU/mem/PID    │
            │ limits, caps dropped, .git mounted read-only     │
            └──────────────────────────────────────────────────┘
                    ▲ bash tool          ▲ text editor tool (host-side, path-confined)
                    │                    │
              agent loop  ◄──►  Claude (claude-opus-5-5, adaptive thinking, prompt caching)
                    │
                    ▼
        submit_fix ─► independent test run ─► diff ─► commit/push (host) ─► draft PR
```

| Module | Role |
|---|---|
| `agent.py` | The agent loop, written by hand: turn limits, output-truncation recovery, nudges, cost accounting, tracing |
| `tools.py` | Tool definitions: Anthropic's `bash` and `text_editor` tools plus a strict-schema `submit_fix` |
| `sandbox.py` | Docker isolation; repo code only ever runs here |
| `editor.py` | Text-editor tool, confined to the workspace (symlink-safe, `.git` off-limits) |
| `workspace.py` | Host-side git. Repo hooks and fsmonitor are disabled; the token goes through env config, never argv |
| `github.py` | Read issues, open PRs |
| `runner.py` | Orchestration and run artifacts (`runs/<id>/trace.jsonl`, `diff.patch`, `result.json`) |

The agent's word isn't trusted. After it submits, the harness runs `--test-cmd` itself, and a PR is
opened only if that passes.

## Security model

The issue text and repository are untrusted input: an issue can contain prompt injection, and the repo's
code is arbitrary. The design limits what a compromised agent could do:

- **No network** while the agent runs, so there's nowhere to send data.
- **No credentials in the sandbox.** `GITHUB_TOKEN` and the Anthropic key stay in the host process.
- **No path from the sandbox to host code execution.** `.git` is read-only in the container, the editor
  refuses `.git` paths (including through symlinks), and host git runs with hooks and fsmonitor disabled.
- **Humans stay in the loop.** PRs are opened as drafts, and only with `--open-pr`; the default is a dry run that prints the diff.

## Setup

Requirements: Python 3.11+, git, and [Docker Desktop](https://www.docker.com/products/docker-desktop/) (running).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
export ANTHROPIC_API_KEY=...          # or: ant auth login
repo-agent build-sandbox              # one-time, ~1 min
```

To open PRs, create a [fine-grained token](https://github.com/settings/personal-access-tokens/new) scoped
to the target repo, with **Contents: read/write**, **Pull requests: read/write** and **Issues: read**,
then `export GITHUB_TOKEN=...`.

## Usage

```bash
# Local demo (no GitHub needed)
repo-agent run --repo examples/toy-repo --task-file examples/toy-repo/ISSUE.md --test-cmd "pytest -q"

# Dry run on a real issue: prints the diff, opens nothing
repo-agent fix https://github.com/OWNER/REPO/issues/N --test-cmd "pytest -q"

# The real thing
repo-agent fix https://github.com/OWNER/REPO/issues/N --test-cmd "pytest -q" --open-pr
```

Useful flags: `--effort {low,medium,high,xhigh,max}`, `--max-turns`, `--model`, `--setup "<cmd>"`
(the default auto-detects `requirements.txt` / `pyproject.toml`), `--image` (a per-repo sandbox image), `--json`.

Tests (no API calls, no Docker): `pytest`

## Roadmap

1. ✅ **Skeleton:** agent loop, Docker sandbox, issue → draft PR
2. **Benchmark + eval harness:** SWE-bench-style tasks mined from real merged fixes (fail-to-pass and
   pass-to-pass tests), resolve rate, cost and time per task, and a baseline number
3. **Retrieval:** tree-sitter symbol index, hybrid BM25 + embedding search, repo map; measure file-localization recall@k
4. **Fine-tuned reranker:** train an open model on (issue → changed files) pairs and serve it yourself; measure the gain
5. **Product:** codebase Q&A mode, a web UI that streams the agent's steps, a GitHub App triggered by an issue label
