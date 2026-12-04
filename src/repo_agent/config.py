"""Settings and model pricing."""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_MODEL = "claude-opus-5-5"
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


def price_for(model: str) -> Pricing | None:
    return PRICING.get(model)


@dataclass
class AgentConfig:
    model: str = DEFAULT_MODEL
    effort: str = "high"  # low | medium | high | xhigh | max
    max_turns: int = 60
    max_tokens: int = 16000
    command_timeout: int = 300  # seconds per bash command in the sandbox
