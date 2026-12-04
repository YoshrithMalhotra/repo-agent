"""Settings and model pricing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DEFAULT_CLAUDE_MODEL = "claude-opus-5-5"
DEFAULT_LOCAL_MODEL = "qwen2.5-coder:3b"
DEFAULT_IMAGE = "repo-agent-sandbox:py312"


@dataclass(frozen=True)
class Pricing:
    """USD per million tokens."""

    input: float
    output: float
    cache_write: float  # 5-minute cache writes cost 1.25x input
    cache_read: float


PRICING: dict[str, Pricing] = {
    "claude-opus-5-5": Pricing(input=4.00, output=20.00, cache_write=5.00, cache_read=0.20),
    "claude-sonnet-5-5": Pricing(input=2.00, output=10.00, cache_write=2.50, cache_read=0.10),
}


def cost_usd(model: str, usage: Any) -> float:
    """Cost of one response; 0 for models without known pricing (e.g. local models)."""
    p = PRICING.get(model)
    if p is None:
        return 0.0
    return (usage.input_tokens * p.input + usage.output_tokens * p.output
            + usage.cache_write_tokens * p.cache_write + usage.cache_read_tokens * p.cache_read) / 1e6


@dataclass
class AgentConfig:
    backend: str = "anthropic"  # "anthropic" | "ollama"
    model: str = DEFAULT_CLAUDE_MODEL
    max_turns: int = 60
    command_timeout: int = 300  # seconds per bash command in the sandbox
    # anthropic
    effort: str = "high"  # low | medium | high | xhigh | max
    max_tokens: int = 16000
    # ollama
    ollama_host: str | None = None
    num_ctx: int = 16384
    think: bool | None = None
