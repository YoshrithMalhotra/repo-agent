"""Host-side git operations on the agent's working copy.

Host git never runs hooks or fsmonitor from the repo, and credentials are passed through
environment config (never argv, never the sandbox).
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
from pathlib import Path

SAFE_GIT = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]
IDENTITY = ["-c", "user.name=repo-agent", "-c", "user.email=repo-agent@users.noreply.github.com"]
EXCLUDES = "__pycache__/\n*.pyc\n.pytest_cache/\n*.egg-info/\n.mypy_cache/\n.ruff_cache/\n"
COPY_IGNORE = shutil.ignore_patterns(".venv", "venv", "__pycache__", "*.pyc", ".pytest_cache", "*.egg-info", "node_modules")


class GitError(RuntimeError):
    pass


def _auth_env(token: str | None) -> dict[str, str]:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env.update({
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
        })
    return env


def git(cwd: Path | None, *args: str, token: str | None = None) -> str:
    proc = subprocess.run(
        ["git", *SAFE_GIT, *args], cwd=cwd, capture_output=True, text=True, env=_auth_env(token)
    )
    if proc.returncode != 0:
        raise GitError(f"git {args[0]} failed: {proc.stderr.strip()}")
    return proc.stdout


def clone(url: str, dest: Path, token: str | None = None) -> None:
    # Full clone: the sandbox is offline, so lazily-fetched blobs (partial clones) would break
    # `git log -p` / `git blame`, which the agent uses to understand history.
    git(None, "clone", url, str(dest), token=token)
    _write_excludes(dest)


def copy_local(src: Path, dest: Path) -> None:
    """Use a local directory as the repo (for demos and offline evals)."""
    src = src.resolve()
    if (src / ".git").exists():
        git(None, "clone", "--no-hardlinks", str(src), str(dest))
    else:
        shutil.copytree(src, dest, ignore=COPY_IGNORE)
        git(dest, "init", "-q")
        git(dest, "add", "-A")
        git(dest, *IDENTITY, "commit", "-q", "-m", "baseline")
    _write_excludes(dest)


def _write_excludes(ws: Path) -> None:
    exclude = ws / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    with exclude.open("a", encoding="utf-8") as f:
        f.write("\n# repo-agent\n" + EXCLUDES)


def create_branch(ws: Path, branch: str) -> None:
    git(ws, "checkout", "-q", "-b", branch)


def tracked_files(ws: Path, limit: int = 400) -> str:
    files = git(ws, "ls-files").splitlines()
    shown = "\n".join(files[:limit])
    return shown + (f"\n[... and {len(files) - limit} more files ...]" if len(files) > limit else "")


def stage_and_diff(ws: Path) -> str:
    git(ws, "add", "-A")
    return git(ws, "diff", "--cached")


def commit(ws: Path, message: str) -> None:
    git(ws, *IDENTITY, "commit", "-q", "-m", message)


def push(ws: Path, owner: str, repo: str, branch: str, token: str) -> None:
    git(ws, "push", f"https://github.com/{owner}/{repo}.git", f"HEAD:refs/heads/{branch}", token=token)
