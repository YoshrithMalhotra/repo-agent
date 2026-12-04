from __future__ import annotations

from ..config import AgentConfig
from .base import BackendError, Limits, ModelBackend, ModelTurn, ToolCall, ToolResult, TurnUsage

BACKENDS = ("anthropic", "ollama")


def make_backend(config: AgentConfig) -> ModelBackend:
    if config.backend == "anthropic":
        from .anthropic_backend import AnthropicBackend
        return AnthropicBackend(config)
    if config.backend == "ollama":
        from .ollama_backend import OllamaBackend
        return OllamaBackend(config.model, host=config.ollama_host, num_ctx=config.num_ctx, think=config.think)
    raise ValueError(f"unknown backend {config.backend!r}; choose from {BACKENDS}")


__all__ = ["BACKENDS", "BackendError", "Limits", "ModelBackend", "ModelTurn", "ToolCall", "ToolResult",
           "TurnUsage", "make_backend"]
