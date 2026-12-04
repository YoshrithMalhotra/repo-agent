"""Claude via the Anthropic Messages API."""

from __future__ import annotations

import anthropic

from ..config import AgentConfig, cost_usd
from ..prompts import CLAUDE_SYSTEM_PROMPT
from ..tools import CLAUDE_TOOLS
from .base import BackendError, Limits, ModelTurn, ToolCall, ToolResult, TurnUsage


class AnthropicBackend:
    name = "anthropic"
    limits = Limits(output_head=8000, output_tail=16000, editor_chars=20000, file_listing=400)

    def __init__(self, config: AgentConfig, client: anthropic.Anthropic | None = None):
        self.config = config
        self.model = config.model
        self.client = client or anthropic.Anthropic(max_retries=4)
        self.messages: list[dict] = []

    def start(self, first_message: str) -> None:
        self.messages = [{"role": "user", "content": first_message}]

    def request_params(self) -> dict:
        return dict(
            model=self.config.model,
            max_tokens=self.config.max_tokens,
            system=CLAUDE_SYSTEM_PROMPT,
            tools=CLAUDE_TOOLS,
            messages=self.messages,
            thinking={"type": "adaptive", "display": "summarized"},  # summaries make traces readable
            output_config={"effort": self.config.effort},
            cache_control={"type": "ephemeral"},  # caches the growing transcript prefix turn over turn
            # If a safety classifier declines (e.g. a false positive on security-related code),
            # the API retries on a fallback model within the same call.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )

    def step(self) -> ModelTurn:
        try:
            response = self.client.beta.messages.create(**self.request_params())
        except anthropic.BadRequestError as e:
            raise BackendError(f"bad request (harness bug?): {e.message}") from e
        except anthropic.APIStatusError as e:  # 429/5xx were already retried by the SDK
            raise BackendError(f"API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise BackendError(f"connection error: {e}") from e

        u = response.usage
        usage = TurnUsage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
        )
        usage.cost_usd = cost_usd(response.model, usage)

        if response.stop_reason == "refusal":
            category = getattr(response.stop_details, "category", None) if response.stop_details else None
            return ModelTurn("refusal", response.model, usage=usage, raw=response.to_dict(),
                             refusal_reason=f"model declined (category: {category})")

        if response.content:
            # Append the full content unchanged (thinking blocks included); history is append-only.
            self.messages.append({"role": "assistant", "content": response.content})

        turn = ModelTurn(
            stop=response.stop_reason if response.stop_reason in ("tool_use", "max_tokens") else "end_turn",
            model=response.model, usage=usage, raw=response.to_dict(),
        )
        for block in response.content:
            if block.type == "tool_use":
                turn.tool_calls.append(ToolCall(block.id, block.name, block.input))
            elif block.type == "text":
                turn.text += block.text
            elif block.type == "thinking" and block.thinking:
                turn.thinking += block.thinking
            elif block.type == "fallback":
                turn.fallback = (block.from_.model, block.to.model)
        return turn

    def add_tool_results(self, results: list[ToolResult]) -> None:
        # All results for one assistant turn go back in a single user message, matched by id.
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": r.call.id, "content": r.content, "is_error": r.is_error}
            for r in results
        ]})

    def add_user_message(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})
