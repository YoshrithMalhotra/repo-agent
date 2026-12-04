"""Ollama backend against a mocked HTTP server: no Ollama needed."""

import json

import httpx
import pytest

from repo_agent.agent import solve
from repo_agent.backends import BackendError, ToolCall, ToolResult
from repo_agent.backends.ollama_backend import ELIDED, OllamaBackend
from repo_agent.tools import ToolOutput, local_to_editor


def mock_backend(replies, **kw):
    """replies: list of dicts (JSON bodies) or (status, body) tuples, served in order."""
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        reply = replies.pop(0)
        status, body = reply if isinstance(reply, tuple) else (200, reply)
        return httpx.Response(status, json=body)

    http = httpx.Client(base_url="http://ollama", transport=httpx.MockTransport(handler))
    return OllamaBackend("qwen2.5-coder:3b", http=http, **kw), seen


def chat(content="", tool_calls=None, done_reason="stop"):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = [{"function": {"name": n, "arguments": a}} for n, a in tool_calls]
    return {"message": msg, "done_reason": done_reason, "prompt_eval_count": 100, "eval_count": 20}


def test_structured_tool_call_and_request_shape():
    backend, seen = mock_backend([chat(tool_calls=[("bash", {"command": "ls"})])])
    backend.start("fix it")
    turn = backend.step()
    assert turn.stop == "tool_use" and turn.tool_calls[0].name == "bash"
    assert turn.tool_calls[0].input == {"command": "ls"}
    req = seen[0]
    assert req["messages"][0]["role"] == "system" and req["options"]["num_ctx"] == 16384
    assert {t["function"]["name"] for t in req["tools"]} >= {"bash", "view_file", "submit_fix"}
    assert "think" not in req


def test_string_arguments_are_parsed():
    backend, _ = mock_backend([chat(tool_calls=[("view_file", json.dumps({"path": "a.py"}))])])
    backend.start("x")
    assert backend.step().tool_calls[0].input == {"path": "a.py"}


def test_recovers_tool_call_written_as_text():
    text = 'I will look.\n```json\n{"name": "view_file", "arguments": {"path": "toystats/stats.py"}}\n```'
    backend, _ = mock_backend([chat(content=text)])
    backend.start("x")
    turn = backend.step()
    assert turn.stop == "tool_use"
    assert turn.tool_calls == [ToolCall("call_1_0", "view_file", {"path": "toystats/stats.py"})]
    assert backend.messages[-1]["tool_calls"][0]["function"]["name"] == "view_file"


def test_plain_text_is_end_turn_and_length_is_max_tokens():
    backend, _ = mock_backend([chat(content="done?"), chat(content="cut off", done_reason="length")])
    backend.start("x")
    assert backend.step().stop == "end_turn"
    assert backend.step().stop == "max_tokens"


def test_tool_results_appended_as_tool_messages():
    backend, _ = mock_backend([])
    backend.start("x")
    call = ToolCall("c1", "bash", {"command": "false"})
    backend.add_tool_results([ToolResult(call, "boom", is_error=True)])
    assert backend.messages[-1] == {"role": "tool", "content": "ERROR: boom", "tool_name": "bash"}


def test_context_elides_oldest_tool_output_but_keeps_issue():
    backend, _ = mock_backend([], num_ctx=4096)
    backend.start("THE ISSUE")
    call = ToolCall("c", "bash", {"command": "cat big"})
    for _ in range(6):
        backend.messages.append({"role": "assistant", "content": "", "tool_calls": []})
        backend.add_tool_results([ToolResult(call, "x" * 4000)])
    backend._fit_context()
    tool_msgs = [m for m in backend.messages if m["role"] == "tool"]
    assert tool_msgs[0]["content"] == ELIDED
    assert tool_msgs[-1]["content"] != ELIDED  # recent output kept
    assert backend.messages[1]["content"] == "THE ISSUE"


def test_missing_model_gives_pull_hint():
    backend, _ = mock_backend([(404, {"error": 'model "qwen2.5-coder:3b" not found, try pulling it first'})])
    backend.start("x")
    with pytest.raises(BackendError, match="ollama pull qwen2.5-coder:3b"):
        backend.step()


def test_unreachable_server():
    def refuse(request):
        raise httpx.ConnectError("refused")
    http = httpx.Client(base_url="http://ollama", transport=httpx.MockTransport(refuse))
    backend = OllamaBackend(http=http)
    backend.start("x")
    with pytest.raises(BackendError, match="Is it running"):
        backend.step()


def test_full_loop_with_local_tools():
    class Tools:
        calls = []

        def execute(self, name, inp):
            self.calls.append(name)
            return ToolOutput("ok")

    backend, _ = mock_backend([
        chat(tool_calls=[("view_file", {"path": "a.py"})]),
        chat(tool_calls=[("submit_fix", {"status": "fixed", "title": "Fix", "summary": "s"})]),
    ])
    tools = Tools()
    outcome = solve("issue", tools, backend, max_turns=5, file_listing="a.py")
    assert outcome.status == "submitted" and tools.calls == ["view_file"]
    assert outcome.submission.verification == "" and outcome.usage.cost_usd == 0


def test_local_tool_translation():
    assert local_to_editor("view_file", {"path": "a", "start_line": "3"}) == \
        {"command": "view", "path": "a", "view_range": [3, -1]}
    assert local_to_editor("replace_in_file", {"path": "a", "old_text": "x", "new_text": "y"}) == \
        {"command": "str_replace", "path": "a", "old_str": "x", "new_str": "y"}
    assert local_to_editor("create_file", {"path": "a", "content": "c"}) == \
        {"command": "create", "path": "a", "file_text": "c"}
    assert local_to_editor("bogus", {}) is None
