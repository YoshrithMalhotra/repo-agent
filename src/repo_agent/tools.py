"""Tool definitions for each backend, and the executor that runs them.

Claude gets Anthropic's built-in bash and text-editor tools. Local models get simpler,
explicitly-described function tools, which small models call far more reliably. Both map onto
the same executor, so behavior and security checks are identical.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .editor import EditorError, TextEditor
from .sandbox import DockerSandbox
from .util import truncate_middle

BASH_TOOL_NAME = "bash"
EDITOR_TOOL_NAME = "str_replace_based_edit_tool"
SUBMIT_TOOL_NAME = "submit_fix"

_SUBMIT_PROPERTIES = {
    "status": {"type": "string", "enum": ["fixed", "could_not_fix"]},
    "title": {"type": "string", "description": "Pull request title: imperative mood, under 70 characters."},
    "summary": {"type": "string", "description": "Markdown PR description: root cause, what changed and why, tests added."},
    "verification": {"type": "string", "description": "The exact test command(s) you ran and their outcome."},
}
_SUBMIT_DESCRIPTION = (
    "Finish the task. Call this exactly once, after you have verified your change by running the relevant "
    "tests. Your working-tree changes become the pull request; the summary becomes its description. If you "
    "could not resolve the issue, call it with status 'could_not_fix' and explain what you found."
)

CLAUDE_TOOLS: list[dict] = [
    # Anthropic-defined tools: schema is built into the model; we only execute them.
    {"type": "bash_20250124", "name": BASH_TOOL_NAME},
    {"type": "text_editor_20250728", "name": EDITOR_TOOL_NAME, "max_characters": 20000},
    {
        "name": SUBMIT_TOOL_NAME,
        "description": _SUBMIT_DESCRIPTION,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": _SUBMIT_PROPERTIES,
            "required": list(_SUBMIT_PROPERTIES),
            "additionalProperties": False,
        },
    },
]


def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required},
    }}


_STR = {"type": "string"}
LOCAL_TOOLS: list[dict] = [
    _fn("bash", "Run a shell command in /workspace and return its output and exit code. Each call is a "
        "fresh shell; there is no network.", {"command": _STR}, ["command"]),
    _fn("view_file", "Show a file with line numbers (optionally only start_line..end_line), or list a "
        "directory.", {"path": _STR, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, ["path"]),
    _fn("replace_in_file", "Replace one exact occurrence of old_text with new_text in a file. old_text must "
        "match the file exactly and appear only once.",
        {"path": _STR, "old_text": _STR, "new_text": _STR}, ["path", "old_text", "new_text"]),
    _fn("create_file", "Create a file with the given content, or overwrite it.",
        {"path": _STR, "content": _STR}, ["path", "content"]),
    _fn(SUBMIT_TOOL_NAME, _SUBMIT_DESCRIPTION, _SUBMIT_PROPERTIES, ["status", "title", "summary"]),
]
LOCAL_TOOL_NAMES = {t["function"]["name"] for t in LOCAL_TOOLS}


def _as_int(value: object, default: int) -> int:
    try:
        return int(value)  # small models sometimes send numbers as strings
    except (TypeError, ValueError):
        return default


def local_to_editor(name: str, inp: dict) -> dict | None:
    """Translate a local-model file tool call into a text-editor command."""
    if name == "view_file":
        cmd = {"command": "view", "path": inp.get("path")}
        if "start_line" in inp or "end_line" in inp:
            cmd["view_range"] = [_as_int(inp.get("start_line"), 1), _as_int(inp.get("end_line"), -1)]
        return cmd
    if name == "replace_in_file":
        return {"command": "str_replace", "path": inp.get("path"),
                "old_str": inp.get("old_text"), "new_str": inp.get("new_text", "")}
    if name == "create_file":
        return {"command": "create", "path": inp.get("path"), "file_text": inp.get("content")}
    return None


@dataclass
class ToolOutput:
    content: str
    is_error: bool = False


class ToolExecutor:
    def __init__(self, workspace: Path, sandbox: DockerSandbox, command_timeout: int = 300,
                 output_head: int = 8000, output_tail: int = 16000, editor_chars: int = 20000):
        self.editor = TextEditor(workspace, max_chars=editor_chars)
        self.sandbox = sandbox
        self.command_timeout = command_timeout
        self.output_head, self.output_tail = output_head, output_tail

    def execute(self, name: str, tool_input: dict) -> ToolOutput:
        if not isinstance(tool_input, dict):
            return ToolOutput("Error: tool input must be a JSON object", is_error=True)
        if name == BASH_TOOL_NAME:
            return self._bash(tool_input)
        editor_input = tool_input if name == EDITOR_TOOL_NAME else local_to_editor(name, tool_input)
        if editor_input is None:
            return ToolOutput(f"Error: unknown tool {name!r}", is_error=True)
        try:
            return ToolOutput(self.editor.run(editor_input))
        except EditorError as e:
            return ToolOutput(f"Error: {e}", is_error=True)
        except OSError as e:
            return ToolOutput(f"Error: {e.strerror or e}", is_error=True)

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
        body = truncate_middle(result.output.rstrip(), self.output_head, self.output_tail)
        # A non-zero exit is information for the model, not a tool failure.
        return ToolOutput(f"{body}\n{status}" if body else status)
