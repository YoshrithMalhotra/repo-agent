"""Docker sandbox: every command the agent runs (and all repo code) executes here, never on the host.

Isolation:
- network: on only during the dependency-install setup step, then disconnected before the agent runs
- capabilities dropped, no-new-privileges, CPU / memory / PID limits
- agent commands run as the host user's uid (not root)
- the repo's .git directory is mounted read-only, so the agent can't plant git hooks or
  config that would later execute on the host when we commit
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .config import DEFAULT_IMAGE

CONTAINER_WORKDIR = "/workspace"
IMAGE_DIR = Path(__file__).parent / "sandbox_image"


class SandboxError(RuntimeError):
    pass


@dataclass
class ExecResult:
    exit_code: int
    output: str  # stdout and stderr, interleaved
    duration: float
    timed_out: bool


def _docker(*args: str, check: bool = True, timeout: float = 120) -> subprocess.CompletedProcess:
    if shutil.which("docker") is None:
        raise SandboxError("Docker not found. Install Docker Desktop and make sure `docker` is on PATH.")
    proc = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if check and proc.returncode != 0:
        raise SandboxError(f"`docker {args[0]}` failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc


def ensure_image(image: str = DEFAULT_IMAGE) -> None:
    """Build the default sandbox image on first use."""
    if _docker("image", "inspect", image, check=False).returncode == 0:
        return
    if image != DEFAULT_IMAGE:
        raise SandboxError(f"Docker image {image!r} not found. Build or pull it first.")
    build_image(image)


def build_image(image: str = DEFAULT_IMAGE) -> None:
    _docker("build", "-t", image, str(IMAGE_DIR), timeout=1800)


class DockerSandbox:
    def __init__(self, workspace: Path, name: str, image: str = DEFAULT_IMAGE,
                 cpus: str = "2", memory: str = "4g"):
        self.workspace = workspace.resolve()
        self.name = name
        self.image = image
        self.cpus = cpus
        self.memory = memory
        self._running = False

    def start(self, setup_command: str | None = None, setup_timeout: int = 900) -> ExecResult | None:
        """Start the container, run `setup_command` (as root, with network), then cut the network."""
        network = "bridge" if setup_command else "none"
        git_dir = self.workspace / ".git"
        _docker(
            "run", "-d",
            "--name", self.name,
            "--hostname", "sandbox",
            "--network", network,
            "--cpus", self.cpus,
            "--memory", self.memory,
            "--pids-limit", "512",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "-v", f"{self.workspace}:{CONTAINER_WORKDIR}",
            "-v", f"{git_dir}:{CONTAINER_WORKDIR}/.git:ro",
            "-w", CONTAINER_WORKDIR,
            self.image, "sleep", "infinity",
        )
        self._running = True
        if not setup_command:
            return None
        result = self._exec(setup_command, timeout=setup_timeout, user="0:0")
        # Fail closed: never let the agent run with network access.
        _docker("network", "disconnect", "bridge", self.name)
        return result

    def exec(self, command: str, timeout: int = 300) -> ExecResult:
        """Run a shell command as the unprivileged agent user."""
        return self._exec(command, timeout=timeout, user=f"{os.getuid()}:{os.getgid()}")

    def _exec(self, command: str, timeout: int, user: str) -> ExecResult:
        if not self._running:
            raise SandboxError("sandbox is not running")
        args = [
            "docker", "exec", "-u", user, "-e", "HOME=/tmp", "-w", CONTAINER_WORKDIR, self.name,
            # Kill inside the container too; killing `docker exec` alone leaves the process running.
            "timeout", "-s", "KILL", f"{timeout}s", "bash", "-lc", command,
        ]
        start = time.monotonic()
        try:
            proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout + 30)
        except subprocess.TimeoutExpired as e:
            output = (e.output or b"").decode("utf-8", errors="replace")
            return ExecResult(-1, output, time.monotonic() - start, timed_out=True)
        output = proc.stdout.decode("utf-8", errors="replace")
        # 137 = SIGKILL: from `timeout`, or the kernel OOM killer hitting the memory limit.
        return ExecResult(proc.returncode, output, time.monotonic() - start, timed_out=proc.returncode == 137)

    def stop(self) -> None:
        if self._running:
            _docker("rm", "-f", self.name, check=False)
            self._running = False

    def __enter__(self) -> "DockerSandbox":
        return self

    def __exit__(self, *exc) -> None:
        self.stop()
