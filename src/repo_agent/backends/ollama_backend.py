"""Local open-weight models via Ollama's native chat API (http://localhost:11434/api/chat).

Small local models need extra care that frontier models don't:
- Context budget: Ollama silently drops the *start* of an over-long prompt (the system prompt and the
  issue!), so we elide old tool outputs ourselves before that can happen.
- Tool-call parsing: when a model writes its tool call as JSON text instead of a structured call,
  we recover it rather than wasting the turn.
"""

from __future__ import annotations

import json
import os
import re

import httpx

from ..config import DEFAULT_LOCAL_MODEL
from ..prompts import LOCAL_SYSTEM_PROMPT
from ..tools import LOCAL_TOOL_NAMES, LOCAL_TOOLS
from .base import BackendError, Limits, ModelTurn, ToolCall, ToolResult, TurnUsage

ELIDED = "[older output removed to save context]"
CHARS_PER_TOKEN = 3.5  # rough estimate for code-heavy text
TOOL_SCHEMA_TOKENS = 900  # approximate cost of the tool definitions in the prompt


def default_host() -> str:
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
    return host if host.startswith("http") else f"http://{host}"


class OllamaBackend:
    name = "ollama"
    limits = Limits(output_head=1500, output_tail=3500, editor_chars=6000, file_listing=150)

    def __init__(self, model: str = DEFAULT_LOCAL_MODEL, *, host: str | None = None, num_ctx: int = 16384,
                 max_output: int = 2048, think: bool | None = None, http: httpx.Client | None = None):
        self.model = model
        self.num_ctx = num_ctx
        self.max_output = max_output
        self.think = think
        self.host = host or default_host()
        # Generous timeout: prompt processing on a laptop can take a while.
        self.http = http or httpx.Client(base_url=self.host, timeout=httpx.Timeout(900, connect=5))
        self.messages: list[dict] = []
        self._turn = 0

    def start(self, first_message: str) -> None:
        self.messages = [
            {"role": "system", "content": LOCAL_SYSTEM_PROMPT},
            {"role": "user", "content": first_message},
        ]

    # -- request -------------------------------------------------------------

    def step(self) -> ModelTurn:
        self._turn += 1
        self._fit_context()
        payload: dict = {
            "model": self.model,
            "messages": self.messages,
            "tools": LOCAL_TOOLS,
            "stream": False,
            "options": {"num_ctx": self.num_ctx, "num_predict": self.max_output, "temperature": 0.2},
        }
        if self.think is not None:  # only send for models that support thinking
            payload["think"] = self.think
        data = self._post(payload)

        msg = data.get("message") or {}
        msg.setdefault("role", "assistant")
        msg.setdefault("content", "")
        calls = self._structured_calls(msg) or self._calls_from_text(msg.get("content", ""))
        if calls and not msg.get("tool_calls"):
            # Store the recovered calls as real tool calls so the history stays consistent.
            msg["tool_calls"] = [{"function": {"name": c.name, "arguments": c.input}} for c in calls]
        self.messages.append(msg)

        if calls:
            stop = "tool_use"
        elif data.get("done_reason") == "length":
            stop = "max_tokens"
        else:
            stop = "end_turn"
        return ModelTurn(
            stop=stop, model=self.model, tool_calls=calls,
            text=msg.get("content", ""), thinking=msg.get("thinking", "") or "",
            usage=TurnUsage(input_tokens=data.get("prompt_eval_count", 0) or 0,
                            output_tokens=data.get("eval_count", 0) or 0),
            raw={k: v for k, v in data.items() if k != "context"},
        )

    def _post(self, payload: dict) -> dict:
        try:
            resp = self.http.post("/api/chat", json=payload)
        except httpx.ConnectError as e:
            raise BackendError(f"Can't reach Ollama at {self.host}. Is it running? Start it with "
                               f"`docker compose up -d` in the repo-agent folder.") from e
        except httpx.TimeoutException as e:
            raise BackendError("Ollama timed out. Try a smaller --num-ctx or a smaller model.") from e
        if resp.status_code >= 400:
            try:
                err = resp.json().get("error", resp.text)
            except ValueError:
                err = resp.text
            if resp.status_code == 404 or "not found" in err:
                raise BackendError(f"Model {self.model!r} isn't downloaded. Run: "
                                   f"docker compose exec ollama ollama pull {self.model}")
            if "does not support tools" in err:
                raise BackendError(f"{self.model!r} doesn't support tool calling in Ollama. Pick a model "
                                   f"tagged 'tools' at https://ollama.com/search?c=tools")
            raise BackendError(f"Ollama error {resp.status_code}: {err}")
        return resp.json()

    # -- tool-call parsing ---------------------------------------------------

    def _structured_calls(self, msg: dict) -> list[ToolCall]:
        calls = []
        for i, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            calls.append(ToolCall(tc.get("id") or f"call_{self._turn}_{i}", fn.get("name", ""), args))
        return calls

    def _calls_from_text(self, text: str) -> list[ToolCall]:
        """Recover tool calls a model wrote as JSON in its reply text (common with small models)."""
        calls = []
        decoder = json.JSONDecoder()
        for m in re.finditer(r"\{", text):
            try:
                obj, _ = decoder.raw_decode(text, m.start())
            except json.JSONDecodeError:
                continue
            if not isinstance(obj, dict):
                continue
            name = obj.get("name") or (obj.get("function") or {}).get("name")
            args = obj.get("arguments", obj.get("parameters", (obj.get("function") or {}).get("arguments", {})))
            if name in LOCAL_TOOL_NAMES and isinstance(args, dict):
                calls.append(ToolCall(f"call_{self._turn}_{len(calls)}", name, args))
                break  # one call per turn is what we asked for; ignore anything after
        return calls

    # -- history -------------------------------------------------------------

    def add_tool_results(self, results: list[ToolResult]) -> None:
        for r in results:
            content = f"ERROR: {r.content}" if r.is_error else r.content
            self.messages.append({"role": "tool", "content": content, "tool_name": r.call.name})

    def add_user_message(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def _estimate_tokens(self) -> int:
        chars = sum(len(m.get("content") or "") + len(json.dumps(m.get("tool_calls") or "")) for m in self.messages)
        return int(chars / CHARS_PER_TOKEN) + TOOL_SCHEMA_TOKENS

    def _fit_context(self, keep_recent: int = 4) -> None:
        """Elide the oldest tool outputs until the prompt fits, never touching the system prompt,
        the issue, or the most recent exchanges."""
        budget = self.num_ctx - self.max_output - 512
        candidates = [m for m in self.messages[2:-keep_recent] if m["role"] == "tool" and m["content"] != ELIDED]
        for m in candidates:
            if self._estimate_tokens() <= budget:
                return
            m["content"] = ELIDED
