"""The agent loop: the model proposes tool calls, we execute them in the sandbox, repeat until it submits.

Written as an explicit loop over a pluggable backend, so the harness owns every decision point
(turn limits, truncation handling, nudges, tracing, cost accounting) regardless of which model runs.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .backends import BackendError, ModelBackend, ToolResult, TurnUsage
from .prompts import NUDGE, initial_message
from .tools import SUBMIT_TOOL_NAME, ToolExecutor
from .trace import NullTrace, Trace

EventHandler = Callable[[str, dict[str, Any]], None]
TRUNCATED = "Your response hit the output token limit, so this was not executed. Work in smaller steps."


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    requests: int = 0

    def add(self, u: TurnUsage) -> None:
        self.input_tokens += u.input_tokens
        self.output_tokens += u.output_tokens
        self.cache_write_tokens += u.cache_write_tokens
        self.cache_read_tokens += u.cache_read_tokens
        self.cost_usd += u.cost_usd
        self.requests += 1


@dataclass
class Submission:
    status: str  # "fixed" | "could_not_fix"
    title: str
    summary: str
    verification: str

    @classmethod
    def from_input(cls, inp: dict) -> "Submission":
        status = str(inp.get("status", "fixed")).lower()
        # Small models don't always respect the enum.
        status = "could_not_fix" if ("not" in status or "fail" in status) else "fixed"
        return cls(status, str(inp.get("title") or "Fix issue"), str(inp.get("summary") or ""),
                   str(inp.get("verification") or ""))


@dataclass
class AgentOutcome:
    status: str  # "submitted" | "max_turns" | "stalled" | "refused" | "error"
    turns: int
    usage: Usage = field(default_factory=Usage)
    submission: Submission | None = None
    error: str | None = None


def solve(
    task: str,
    tools: ToolExecutor,
    backend: ModelBackend,
    *,
    max_turns: int,
    file_listing: str,
    notes: str | None = None,
    trace: Trace | None = None,
    on_event: EventHandler | None = None,
) -> AgentOutcome:
    trace = trace or NullTrace()
    emit = on_event or (lambda kind, data: None)
    usage = Usage()
    first = initial_message(task, file_listing, notes)
    backend.start(first)
    trace.write({"type": "start", "backend": backend.name, "model": backend.model, "first_message": first})
    nudges = 0

    for turn in range(1, max_turns + 1):
        emit("turn", {"turn": turn})
        try:
            mt = backend.step()
        except BackendError as e:
            return _end(trace, turn, usage, "error", str(e))

        usage.add(mt.usage)
        trace.write({"type": "response", "turn": turn, "stop": mt.stop, "response": mt.raw})
        if mt.thinking.strip():
            emit("thinking", {"text": mt.thinking})
        if mt.text.strip():
            emit("text", {"text": mt.text})
        if mt.fallback:
            emit("fallback", {"from": mt.fallback[0], "to": mt.fallback[1]})

        if mt.stop == "refusal":
            return _end(trace, turn, usage, "refused", mt.refusal_reason)

        if mt.stop == "max_tokens":
            # A tool call cut off mid-generation can't be trusted; refuse it and ask for smaller steps.
            if mt.tool_calls:
                backend.add_tool_results([ToolResult(c, TRUNCATED, is_error=True) for c in mt.tool_calls])
            else:
                backend.add_user_message(TRUNCATED)
            continue

        if not mt.tool_calls:
            nudges += 1
            if nudges > 2:
                return _end(trace, turn, usage, "stalled", "agent stopped calling tools without submitting")
            backend.add_user_message(NUDGE)
            continue

        results, submission = [], None
        for call in mt.tool_calls:
            if call.name == SUBMIT_TOOL_NAME:
                submission = Submission.from_input(call.input)
                results.append(ToolResult(call, "Submitted."))
                continue
            emit("tool_call", {"name": call.name, "input": call.input})
            out = tools.execute(call.name, call.input)
            emit("tool_result", {"name": call.name, "content": out.content, "is_error": out.is_error})
            results.append(ToolResult(call, out.content, out.is_error))
        trace.write({"type": "tool_results", "turn": turn, "results": [
            {"tool": r.call.name, "input": r.call.input, "content": r.content, "is_error": r.is_error} for r in results
        ]})

        if submission is not None:
            emit("submit", asdict(submission))
            trace.write({"type": "end", "status": "submitted", "submission": asdict(submission), "usage": asdict(usage)})
            return AgentOutcome("submitted", turn, usage, submission)

        backend.add_tool_results(results)

    return _end(trace, max_turns, usage, "max_turns", f"hit the {max_turns}-turn limit")


def _end(trace: Trace, turn: int, usage: Usage, status: str, error: str | None) -> AgentOutcome:
    trace.write({"type": "end", "status": status, "error": error, "usage": asdict(usage)})
    return AgentOutcome(status, turn, usage, error=error)
