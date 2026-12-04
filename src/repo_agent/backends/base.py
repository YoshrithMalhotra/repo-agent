"""The interface between the agent loop and a model provider.

Each backend owns its conversation history in its provider's native format (so nothing is lost
in translation, e.g. Claude's thinking blocks), and exposes one normalized step at a time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class BackendError(RuntimeError):
    pass


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class ToolResult:
    call: ToolCall
    content: str
    is_error: bool = False


@dataclass
class TurnUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0


@dataclass
class ModelTurn:
    stop: str  # "tool_use" | "end_turn" | "max_tokens" | "refusal"
    model: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    text: str = ""
    thinking: str = ""
    usage: TurnUsage = field(default_factory=TurnUsage)
    raw: dict = field(default_factory=dict)  # provider response, for the trace
    refusal_reason: str | None = None
    fallback: tuple[str, str] | None = None  # (declined model, model that continued)


@dataclass(frozen=True)
class Limits:
    """How much context a backend can afford per tool result."""

    output_head: int  # chars kept from the start of long command output
    output_tail: int  # chars kept from the end
    editor_chars: int  # max chars returned by a file view
    file_listing: int  # max files listed in the first message


class ModelBackend(Protocol):
    name: str
    model: str
    limits: Limits

    def start(self, first_message: str) -> None: ...
    def step(self) -> ModelTurn: ...
    def add_tool_results(self, results: list[ToolResult]) -> None: ...
    def add_user_message(self, text: str) -> None: ...
