"""Drive the agent loop through the Anthropic backend with a scripted fake client: no API calls."""

from types import SimpleNamespace as NS

from repo_agent.agent import solve
from repo_agent.backends.anthropic_backend import AnthropicBackend
from repo_agent.config import AgentConfig
from repo_agent.prompts import NUDGE
from repo_agent.tools import ToolOutput


def usage():
    return NS(input_tokens=10, output_tokens=5, cache_creation_input_tokens=0, cache_read_input_tokens=0)


def response(*blocks, stop_reason="tool_use"):
    return NS(content=list(blocks), stop_reason=stop_reason, stop_details=None, usage=usage(),
              model="claude-opus-5-5", to_dict=lambda: {"stop_reason": stop_reason})


def tool_use(id_, name, **inp):
    return NS(type="tool_use", id=id_, name=name, input=inp)


def text(t):
    return NS(type="text", text=t)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **params):
        self.requests.append({**params, "messages": list(params["messages"])})
        return self.responses.pop(0)


class FakeTools:
    def __init__(self):
        self.calls = []

    def execute(self, name, inp):
        self.calls.append((name, inp))
        return ToolOutput(f"ran {inp.get('command')}")


SUBMIT = dict(status="fixed", title="Fix median", summary="Sorted input.", verification="pytest: 5 passed")


def run(responses, max_turns=10):
    client, tools = FakeClient(responses), FakeTools()
    backend = AnthropicBackend(AgentConfig(), client=client)
    outcome = solve("issue", tools, backend, max_turns=max_turns, file_listing="a.py")
    return outcome, client, tools


def test_tools_then_submit():
    outcome, client, tools = run([
        response(tool_use("t1", "bash", command="pytest"), tool_use("t2", "bash", command="ls")),
        response(tool_use("t3", "submit_fix", **SUBMIT)),
    ])
    assert outcome.status == "submitted" and outcome.submission.title == "Fix median"
    assert [c[1]["command"] for c in tools.calls] == ["pytest", "ls"]
    # Both results return together in ONE user message, matched by id.
    results = client.requests[1]["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["t1", "t2"]
    assert outcome.usage.requests == 2 and outcome.turns == 2
    assert outcome.usage.cost_usd > 0


def test_request_shape():
    _, client, _ = run([response(tool_use("t", "submit_fix", **SUBMIT))])
    req = client.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["thinking"]["type"] == "adaptive"
    assert "tool_choice" not in req  # forced tool choice 400s on this model
    assert req["fallbacks"] == "default"


def test_nudges_then_stalls():
    outcome, client, _ = run([response(text("thinking..."), stop_reason="end_turn")] * 3)
    assert outcome.status == "stalled"
    assert client.requests[1]["messages"][-1] == {"role": "user", "content": NUDGE}


def test_max_tokens_truncated_tool_call_not_executed():
    outcome, client, tools = run([
        response(tool_use("t1", "bash", command="half-writ"), stop_reason="max_tokens"),
        response(tool_use("t2", "submit_fix", **SUBMIT)),
    ])
    assert tools.calls == []
    err = client.requests[1]["messages"][-1]["content"][0]
    assert err["tool_use_id"] == "t1" and err["is_error"] is True
    assert outcome.status == "submitted"


def test_turn_limit():
    outcome, _, _ = run([response(tool_use(f"t{i}", "bash", command="ls")) for i in range(3)], max_turns=3)
    assert outcome.status == "max_turns"


def test_refusal_stops():
    outcome, _, _ = run([response(stop_reason="refusal")])
    assert outcome.status == "refused"
