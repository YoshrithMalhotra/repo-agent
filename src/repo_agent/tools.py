"""Tool definitions sent to Claude, and the executor that runs them."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .editor import EditorError, TextEditor
from .sandbox import DockerSandbox
from .util import truncate_middle

BASH_TOOL_NAME = "bash"
EDITOR_TOOL_NAME = "str_replace_based_edit_tool"
SUBMIT_TOOL_NAME = "submit_fix"
EDITOR_MAX_CHARS = 20000

TOOL_DEFINITIONS: list[dict] = [
    # Anthropic-defined tools: schema is built into the model; we only execute them.
    {"type": "bash_20250124", "name": BASH_TOOL_NAME},
    {"type": "text_editor_20250728", "name": EDITOR_TOOL_NAME, "max_characters": EDITOR_MAX_CHARS},
    {
        "name": SUBMIT_TOOL_NAME,
        "description": (
            "Finish the task. Call this exactly once, after you have verified your change by running "
            "the relevant tests. Your working-tree changes become the pull request; the summary becomes "
            "its description. If you could not resolve the issue, call it with status 'could_not_fix' "
            "and explain what you found."
        ),
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["fixed", "could_not_fix"]},
                "title": {
                    "type": "string",
                    "description": "Pull request title: imperative mood, under 70 characters.",
                },
                "summary": {
                    "type": "string",
                    "description": "Markdown PR description: root cause, what changed and why, tests added.",
                },
                "verification": {
                    "type": "string",
                    "description": "The exact test command(s) you ran and their outcome.",
                },
            },
            "required": ["status", "title", "summary", "verification"],
            "additionalProperties": False,
        },
    },
]


@dataclass
class ToolOutput:
    content: str
    is_error: bool = False


class ToolExecutor:
    def __init__(self, workspace: Path, sandbox: DockerSandbox, command_timeout: int = 300):
        self.editor = TextEditor(workspace, max_chars=EDITOR_MAX_CHARS)
        self.sandbox = sandbox
        self.command_timeout = command_timeout

    def execute(self, name: str, tool_input: dict) -> ToolOutput:
        if name == BASH_TOOL_NAME:
            return self._bash(tool_input)
        if name == EDITOR_TOOL_NAME:
            try:
                return ToolOutput(self.editor.run(tool_input))
            except EditorError as e:
                return ToolOutput(f"Error: {e}", is_error=True)
            except OSError as e:
                return ToolOutput(f"Error: {e.strerror or e}", is_error=True)
        return ToolOutput(f"Error: unknown tool {name!r}", is_error=True)

    def _bash(self, tool_input: dict) -> ToolOutput:
        if tool_input.get("restart"):
            return ToolOutput("Shell restarted. (Every command already runs in a fresh shell.)")
        command = tool_input.get("command")
        if not isinstance(command, str) or not command.strip():
            return ToolOutput("Error: `command` is required", is_error=True)
        result = self.sandbox.exec(command, timeout=self.command_timeout)
        if result.timed_out:
            status = f"[killed: exceeded the {self.command_timeout}s time limit or the memory limit]"
        else:
            status = f"[exit code {result.exit_code}]"
        body = truncate_middle(result.output.rstrip())
        # A non-zero exit is information for the model, not a tool failure.
        return ToolOutput(f"{body}\n{status}" if body else status)
