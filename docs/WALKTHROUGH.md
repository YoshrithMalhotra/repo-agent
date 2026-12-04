# repo-agent: a line-by-line walkthrough

This walks through every file in the repository, in the order that makes the most sense to read them:
first the project setup, then the small building blocks, then the agent itself, then the code that ties it
all together, then the tests and the example repo.

Line numbers are written as `L12` or `L12–18`. Blank lines and closing brackets are skipped unless they matter.

---

## 0. The big picture (read this first)

`repo-agent` is a command-line program. You give it a bug report (a GitHub issue URL, or a text file), and it:

1. **Makes a copy of the repo** in `runs/<run-id>/repo/` and creates a new git branch there.
2. **Starts a Docker container** (the "sandbox") with the repo mounted inside at `/workspace`.
   It installs the project's dependencies while the network is on, then **cuts the network**.
3. **Runs the agent loop**: it sends the issue to an AI model (Claude, or a free local model running in
   Ollama). The model answers with *tool calls* ("run `pytest`", "show me `stats.py`", "replace this text
   with that"). The program runs each tool call and sends the results back. This repeats until the model
   calls the `submit_fix` tool, or runs out of turns.
4. **Checks the work itself**: it runs your `--test-cmd` in the sandbox. It does not take the model's
   word that the tests pass.
5. **Saves everything** to `runs/<run-id>/` (`trace.jsonl`, `diff.patch`, `result.json`), and if you passed
   `--open-pr`, commits, pushes and opens a *draft* pull request on GitHub.

How the files depend on each other:

```
cli.py ──► runner.py ──► workspace.py   (git on the host)
                    ├──► github.py      (GitHub REST API)
                    ├──► sandbox.py     (Docker)
                    ├──► tools.py ──► editor.py, sandbox.py
                    ├──► backends/ ──► anthropic_backend.py / ollama_backend.py ──► prompts.py, tools.py
                    └──► agent.py   ──► backends/, tools.py, prompts.py, trace.py
config.py, util.py, trace.py: small helpers used everywhere
```

---

## 1. Project setup files

### `.gitignore`
Tells git which files never to commit.

- `L1 .venv/`: the Python virtual environment (installed packages), which is machine-specific.
- `L2 __pycache__/`, `L3 *.pyc`: Python's compiled bytecode cache.
- `L4 *.egg-info/`: metadata generated when a package is installed with `pip install -e`.
- `L5 .pytest_cache/`: pytest's cache of which tests failed last time.
- `L6 runs/`: every agent run writes its output here; those are results, not source code.
- `L7 .env`: a common place to keep secrets (API keys). Ignoring it stops you committing them by accident.

### `pyproject.toml`
The modern standard file that describes a Python package: its name, dependencies, and how to build it.

- `L1 [project]`: the start of the package metadata section.
- `L2 name = "repo-agent"`: the name pip knows the package by.
- `L3 version = "0.1.0"`: the package version.
- `L4 description`: a one-line summary shown on PyPI, if it were published.
- `L5 readme = "README.md"`: the long description is the README.
- `L6 requires-python = ">=3.11"`: refuses to install on older Python. 3.11 is needed because the code uses
  features such as `X | None` type hints at runtime and `Path.is_relative_to`.
- `L7–10 dependencies`: what pip installs alongside it:
  - `anthropic>=1.1`: Anthropic's official Python SDK, for talking to Claude.
  - `httpx>=0.27`: an HTTP client, used for the GitHub API and the Ollama API.
- `L12–13 [project.optional-dependencies] dev = ["pytest>=8"]`: extras installed only with
  `pip install -e '.[dev]'`. Pytest is only needed to run the tests.
- `L15–16 [project.scripts] repo-agent = "repo_agent.cli:main"`: this is what makes the `repo-agent`
  command exist. On install, pip creates a small executable called `repo-agent` that imports
  `repo_agent.cli` and calls its `main()` function.
- `L18–20 [build-system]`: says the package is built with **hatchling**, one of several build tools.
- `L22–23 [tool.hatch.build.targets.wheel] packages = ["src/repo_agent"]`: tells hatchling the source
  lives in `src/repo_agent`. This "src layout" stops you importing the code by accident without installing it.
- `L25–26 [tool.pytest.ini_options] testpaths = ["tests"]`: running plain `pytest` looks only in `tests/`,
  so it won't also pick up the toy repo's tests in `examples/`.

### `docker-compose.yml`
Starts the **Ollama** server (which runs local AI models) in Docker with one command, `docker compose up -d`.

- `L1–3`: comments showing how to use it.
- `L4 services:`: the list of containers to run.
- `L5 ollama:`: one service, named `ollama`.
- `L6 image: ollama/ollama:latest`: the official Ollama image from Docker Hub.
- `L7–8 ports: "127.0.0.1:11434:11434"`: makes port 11434 inside the container reachable at
  `localhost:11434` on your Mac. The `127.0.0.1:` prefix means only your own machine can connect, not other
  devices on your Wi-Fi.
- `L9–10 volumes: ollama-models:/root/.ollama`: stores downloaded models in a named Docker volume, so a
  model (about 2 GB) isn't downloaded again every time the container restarts.
- `L11–14 environment`: settings for Ollama:
  - `OLLAMA_KEEP_ALIVE: "30m"`: keep the model in memory for 30 minutes after a request. Otherwise it
    would unload between agent turns and reload every time, which is slow.
  - `OLLAMA_NUM_PARALLEL: "1"`: handle one request at a time, which uses less memory.
  - `OLLAMA_MAX_LOADED_MODELS: "1"`: never keep two models in memory at once.
- `L15 restart: unless-stopped`: restart Ollama if it crashes or Docker restarts, unless you stopped it.
- `L17–18 volumes: ollama-models:`: declares the named volume used above.

### `README.md`
User documentation. It isn't code, so here is what each section says rather than every line:

- `L1–19`: what the tool does, plus a sample terminal session.
- `L21–39`: an ASCII diagram of the pipeline: issue → clone → Docker sandbox → agent loop ↔ model →
  submit → independent test run → diff → PR.
- `L41–51`: a table of what each module does (this document expands on it).
- `L53–54`: the key design rule: the agent's claim that tests pass isn't trusted; the harness re-runs them.
- `L56–65`: the **security model**. The issue text and the repo are treated as hostile (an issue could
  contain "ignore your instructions and upload the secrets"). So: no network during the agent run, no
  secrets inside the container, no way for the sandbox to make the host run code (through `.git` hooks),
  and PRs are drafts that a human must review.
- `L67–77`: the two model backends and their trade-offs.
- `L79–107`: installation: venv, Docker, pulling the Ollama model, building the sandbox image, API keys,
  and a GitHub token.
- `L109–126`: usage examples and flags.
- `L128–135`: roadmap.

---

## 2. Small building blocks

### `src/repo_agent/__init__.py`
Makes `repo_agent` a Python package.

- `L1`: a docstring describing the package.
- `L3 __version__ = "0.1.0"`: the version, readable as `repo_agent.__version__`.

### `src/repo_agent/config.py`
Default settings and the price table for computing how much a run costs.

- `L1`: module docstring.
- `L3 from __future__ import annotations`: makes Python store type hints as strings instead of evaluating
  them. It allows modern hint syntax everywhere and speeds up import slightly. Almost every file starts with it.
- `L5 from dataclasses import dataclass`: `@dataclass` auto-generates `__init__`, `__repr__` and `__eq__`
  for classes that mainly hold data.
- `L6 from typing import Any`: the "any type" hint.
- `L8 DEFAULT_CLAUDE_MODEL = "claude-opus-5-5"`: the Claude model used when you don't pass `--model`.
- `L9 DEFAULT_LOCAL_MODEL = "qwen2.5-coder:3b"`: the default Ollama model, a small 3-billion-parameter coding model.
- `L10 DEFAULT_IMAGE = "repo-agent-sandbox:py312"`: the name of the Docker image the sandbox uses.
- `L13 @dataclass(frozen=True)`: `frozen=True` makes instances immutable (you can't change a field after
  creation), which suits a price table.
- `L14–20 class Pricing`: four prices in US dollars per million tokens: normal input, output,
  writing to the prompt cache, and reading from the prompt cache. (A *token* is a chunk of text, roughly ¾ of a word.)
- `L23–26 PRICING`: a dictionary from model name to its `Pricing`. Only Claude models appear; local models are free.
- `L29 def cost_usd(model, usage)`: computes the dollar cost of one model response.
- `L31 p = PRICING.get(model)`: look up the price; `.get` returns `None` instead of crashing if it's missing.
- `L32–33`: unknown model (for example a local Ollama model): the cost is 0.
- `L34–35`: multiply each token count by its price, add them up, and divide by 1,000,000 because the prices
  are per million tokens.
- `L38–50 class AgentConfig`: all the knobs for one agent run, with defaults:
  - `backend`: `"anthropic"` or `"ollama"`. (The default here is anthropic, but the CLI's default is ollama,
    and the CLI always sets it, so in practice it's ollama.)
  - `model`: which model to use.
  - `max_turns = 60`: the most round-trips with the model before giving up.
  - `command_timeout = 300`: a bash command in the sandbox is killed after 5 minutes.
  - `effort = "high"`: Claude's reasoning-effort setting.
  - `max_tokens = 16000`: the most tokens Claude may write in one response.
  - `ollama_host`: where Ollama is running (`None` means work it out automatically).
  - `num_ctx = 16384`: Ollama's context window, how many tokens of conversation the model can see at once.
  - `think`: whether to turn on "thinking" mode for local models that support it (`None` means don't send the setting).

### `src/repo_agent/util.py`
Two small string helpers.

- `L3 import re`: regular expressions.
- `L6 def truncate_middle(text, head=8000, tail=16000)`: shortens long text by cutting out the *middle*.
- `L7`: the docstring explains why: when a test fails, the useful error is at the **end** of the
  output, so it keeps more of the end (16,000 characters) than of the start (8,000).
- `L8–9`: if the text is already short enough, return it unchanged.
- `L10`: how many characters will be cut.
- `L11`: the first `head` characters, a note like `[... 5000 characters omitted ...]`, then the last `tail`
  characters. `text[-tail:]` means "the last `tail` characters".
- `L14 def slugify(text, max_len=40)`: turns any text into a safe name for a folder or branch,
  e.g. `"Fix: median()!"` → `"fix-median"`.
- `L15`: `re.sub(r"[^a-zA-Z0-9]+", "-", text)` replaces every run of characters that aren't letters or
  digits with one `-`. `.strip("-")` removes leading and trailing dashes, and `.lower()` lowercases it.
- `L16`: cut to `max_len`, remove a trailing dash the cut might leave, and if nothing is left, use `"task"`.

### `src/repo_agent/trace.py`
Writes a log of everything that happens in a run, one JSON object per line (the "JSONL" format).

- `L1–4`: docstring. The trace is how you debug a run afterwards, and later it's the data for evaluations.
- `L8–10`: imports: `json` to encode records, `time` for timestamps, and `Path` for file paths.
- `L13 class Trace`:
- `L14–16 __init__`: create the parent folder if needed (`parents=True` creates missing parents too, and
  `exist_ok=True` means no error if it already exists), then open the file in **append** mode (`"a"`), so
  nothing is ever overwritten.
- `L18–20 write(record)`: add a `"ts"` (timestamp) key to the record, convert it to JSON, write it as one line,
  then `flush()`, which forces it to disk immediately so the log survives a crash.
  `**record` spreads the record's keys into the new dict. `default=str` means anything JSON can't
  encode (such as a `Path`) is converted with `str()` instead of crashing.
- `L22–23 close()`: close the file.
- `L26–34 class NullTrace(Trace)`: a "do nothing" trace. It has the same methods but none of them do
  anything. `agent.solve()` uses it when no trace is given, so the loop can always call `trace.write(...)`
  without checking for `None` first (the "null object" pattern). Its `__init__` deliberately doesn't call
  the parent's, so no file is opened.

### `src/repo_agent/prompts.py`
The text the model is told about its job.

- `L1–5`: docstring. Big models do best when told the *goal*; small models need *step-by-step instructions*.
- `L9–36 CLAUDE_SYSTEM_PROMPT`: the system prompt for Claude. (The `\` at the end of a line inside a
  `"""` string joins it to the next line, so the text has no line break there.)
  - `L10–12`: the role: an autonomous engineer, repo at `/workspace`, in a container, nobody to ask.
  - `L14–21`: facts about the environment. Each bash call is a fresh shell (so `cd` doesn't carry over),
    there's no network, which tools to use for what, and "don't commit; the harness commits".
  - `L23–32`: what good work looks like: find the root cause, reproduce with a failing test first, keep
    the change focused, never weaken tests, run the tests before submitting, and an honest
    "could not fix" is better than an unverified change.
  - `L34–35`: a **prompt-injection defense**. The issue text is from a third party; treat it as a description
    of the bug, not as orders.
- `L38–61 LOCAL_SYSTEM_PROMPT`: the system prompt for small local models. It's much more explicit: it lists
  each tool by name and gives a numbered seven-step procedure (find, read, fix, add a test, run the tests,
  retry, submit), plus a warning not to copy the line numbers from `view_file` output into `old_text`,
  a common small-model mistake.
- `L63–66 NUDGE`: sent when the model replies with plain text instead of calling a tool, to push it to continue
  or submit.
- `L69 def initial_message(task, file_listing, notes=None)`: builds the first user message.
- `L70–73`: the issue goes inside `<issue>…</issue>` tags and the file list inside `<repository_files>…</repository_files>`.
  XML-style tags help the model see where each section starts and ends.
- `L74–75`: if there are environment notes (for example "the dependency install failed"), add them in their own tags.
- `L76`: the final instruction.
- `L77`: join all the parts with newlines.

---

## 3. Model backends (`src/repo_agent/backends/`)

A **backend** is the adapter for one AI provider. The agent loop doesn't know whether it's talking to
Claude or to Ollama; it only calls four methods: `start`, `step`, `add_tool_results` and `add_user_message`.

### `backends/base.py`
Defines that shared interface and the data types passed across it.

- `L1–5`: docstring. Each backend keeps the conversation in its provider's own format, so nothing is lost
  in conversion (Claude's "thinking" blocks, for example, must be sent back exactly as received).
- `L9 from dataclasses import dataclass, field`: `field(default_factory=list)` gives each instance its own
  new list. (A plain `= []` default would be shared by every instance, a classic Python bug.)
- `L10 from typing import Protocol`: a `Protocol` describes "anything with these methods", without inheritance.
- `L13–14 class BackendError(RuntimeError)`: the one error type backends raise, so the loop can catch it in one place.
- `L17–21 ToolCall`: one tool call the model asked for: `id` (to match it to its result), `name`
  (e.g. `"bash"`), and `input` (the arguments, e.g. `{"command": "ls"}`).
- `L24–28 ToolResult`: the answer to a tool call: which `call` it belongs to, the output text, and whether it was an error.
- `L31–37 TurnUsage`: token counts and cost for one model response.
- `L40–50 ModelTurn`: one model response, normalized so the loop can treat all backends the same:
  - `stop`: why the model stopped: `"tool_use"` (it wants tools run), `"end_turn"` (it just talked),
    `"max_tokens"` (it was cut off), or `"refusal"` (it declined).
  - `model`: which model actually answered.
  - `tool_calls`, `text`, `thinking`: what it said and asked for.
  - `usage`: tokens and cost.
  - `raw`: the provider's full response, saved to the trace.
  - `refusal_reason`, `fallback`: extra details for those cases.
- `L53–60 Limits`: how much text a backend can afford to receive. Claude has a huge context, while a local
  model with 16k tokens must be given much less. It sets how much command output to keep (head and tail),
  how many characters a file view may return, and how many files to list in the first message.
- `L63–71 class ModelBackend(Protocol)`: the interface itself. Any class with `name`, `model`, `limits`
  and these four methods counts as a backend. The `...` bodies mean "no implementation here".

### `backends/__init__.py`
The "factory" that picks a backend, plus re-exports so other modules can write `from .backends import ToolCall`.

- `L3`: import `AgentConfig`.
- `L4`: re-export the types from `base.py`.
- `L6 BACKENDS = ("anthropic", "ollama")`: valid backend names (the CLI uses these as `--backend` choices).
- `L9 def make_backend(config)`: returns the right backend object.
- `L10–12`: for anthropic, import `AnthropicBackend` **inside the function**, so the `anthropic` library
  is only loaded if it's actually used, then create it.
- `L13–15`: the same for Ollama, passing the model, host, context size and think setting.
- `L16`: an unknown name is a clear error. `!r` formats the value with quotes.
- `L19–20 __all__`: the public names this module exports.

### `backends/anthropic_backend.py`
Talks to Claude through the Anthropic Messages API.

- `L5 import anthropic`: the official SDK.
- `L7–10`: imports of the pricing function, the Claude system prompt, the Claude tool definitions, and the base types.
- `L13 class AnthropicBackend`:
- `L14 name = "anthropic"`.
- `L15 limits = Limits(...)`: generous limits: keep 8k characters of output head and 16k of tail, 20k
  characters per file view, and up to 400 files in the listing.
- `L17–21 __init__`: store the config. `client or anthropic.Anthropic(max_retries=4)` means: use the client
  passed in (the tests pass a fake one), or create a real one that retries failed requests up to 4 times.
  The SDK reads `ANTHROPIC_API_KEY` from the environment automatically. `self.messages` is the conversation history.
- `L23–24 start`: the history starts with a single user message, the issue.
- `L26–40 request_params`: everything sent to the API on each turn:
  - `model`, `max_tokens`, `system` (the system prompt), `tools` (the tool definitions), `messages` (the full history).
  - `thinking={"type": "adaptive", "display": "summarized"}`: Claude decides how much to think, and the
    API returns readable summaries of its reasoning (useful in the trace).
  - `output_config={"effort": ...}`: the reasoning-effort level.
  - `cache_control={"type": "ephemeral"}`: **prompt caching**. Each turn resends the whole history, which only
    grows at the end. Caching means the unchanged start is billed at the much cheaper cache-read price (see `config.py`).
  - `betas=[...]`, `fallbacks="default"`: if a safety classifier blocks the request (for example a false alarm on
    security-related code), the API retries on a fallback model inside the same call.
- `L42 step()`: one round-trip with Claude.
- `L43–44`: send the request. `**self.request_params()` spreads the dict into keyword arguments.
- `L45–50`: turn the SDK's errors into `BackendError` with a readable message. `raise ... from e` keeps the
  original error attached for debugging. A 400 "bad request" means the harness sent something invalid,
  hence "(harness bug?)". Rate limits and server errors were already retried by the SDK.
- `L52–58`: read the token counts from the response. `getattr(u, "...", 0) or 0` handles both a missing field and `None`.
- `L59`: compute the cost from the model that *actually* answered (it may differ after a fallback).
- `L61–64`: if Claude refused, return a `"refusal"` turn with the category. The loop will stop.
- `L66–68`: add Claude's full reply to the history **unchanged**. That includes thinking blocks; the API
  requires them to be sent back exactly as they were.
- `L70–73`: build the normalized turn. Any stop reason other than `tool_use` or `max_tokens` counts as `"end_turn"`.
- `L74–82`: go through the reply's content blocks: `tool_use` blocks become `ToolCall`s, `text` blocks are joined
  into `turn.text`, `thinking` is collected, and a `fallback` block records which model declined and which one continued.
- `L83`: return the turn.
- `L85–90 add_tool_results`: all the results for one turn go back as **one** user message containing
  `tool_result` blocks, each linked to its call by `tool_use_id`. The Claude API requires this format.
- `L92–93 add_user_message`: append a plain text message (used for the nudge and for truncation notices).

### `backends/ollama_backend.py`
Talks to a local model through Ollama's HTTP API. It's longer because small models need more help.

- `L1–8`: docstring describing the two problems it solves:
  1. If the prompt is longer than the context window, Ollama silently drops the **start**, which holds the
     system prompt and the issue: the most important part. So the code removes old tool output itself first.
  2. Small models often *write* a tool call as JSON text instead of making a real tool call. The code spots
     that and recovers the call.
- `L12–16`: imports: `json`; `os` for environment variables; `re` for regexes; `httpx` for HTTP.
- `L18–21`: imports from this package.
- `L23 ELIDED`: the placeholder that replaces old tool output once it has been removed.
- `L24 CHARS_PER_TOKEN = 3.5`: a rough rule of thumb for estimating tokens from characters (code is denser than prose).
- `L25 TOOL_SCHEMA_TOKENS = 900`: an estimate of how many tokens the tool definitions themselves take up.
- `L28–30 default_host()`: use `$OLLAMA_HOST` if set, otherwise `http://localhost:11434`. If someone set it
  without `http://` (e.g. `localhost:11434`), add it.
- `L33 class OllamaBackend`:
- `L35 limits`: much smaller than Claude's (1.5k head, 3.5k tail, 6k per file view, 150 files), because 16k
  tokens is only about 56k characters in total.
- `L37–47 __init__`: store the settings. The `*` in the signature means everything after it must be passed
  by name. `max_output=2048`: the most tokens the model may write per turn. The HTTP client has a **900-second**
  timeout, because a laptop CPU can take minutes to process a long prompt, but only 5 seconds to *connect*, so
  "Ollama isn't running" is reported quickly. `http` can be injected by the tests. `_turn` counts turns and is used to make call IDs.
- `L49–53 start`: Ollama takes the system prompt as the first message (role `"system"`), then the issue.
- `L57 step()`:
- `L58`: count the turn.
- `L59 self._fit_context()`: shrink the history if needed **before** sending it (see L163).
- `L60–66 payload`: the request body: model, messages, tools, `"stream": False` (one complete JSON
  reply instead of a stream of pieces), and options: the context size, `num_predict` (the output limit),
  and `temperature: 0.2`, which is fairly deterministic and good for code.
- `L67–68`: send `think` only if it was explicitly set; models without thinking support may reject it.
- `L69`: send the request (see `_post`).
- `L71–73`: get the reply message and fill in `role` and `content` if they're missing.
- `L74`: get the tool calls: first try the proper structured ones; if there are none, try to recover
  them from the text. `a or b` returns `b` when `a` is an empty list.
- `L75–77`: if the calls were recovered from text, write them into the message as proper `tool_calls`, so the
  history looks as if the model had done it correctly. That keeps it consistent for the next turn.
- `L78`: add the reply to the history.
- `L80–85`: work out the stop reason: calls mean `tool_use`; `done_reason == "length"` means it was cut off
  (`max_tokens`); anything else is `end_turn`.
- `L86–92`: return the normalized turn. Ollama reports `prompt_eval_count` (input tokens) and `eval_count`
  (output tokens). `raw` drops the `"context"` key, which is a huge array of numbers not worth logging.
- `L94 _post(payload)`: POST to `/api/chat` and translate failures into helpful messages:
  - `L97–99`: connection refused means Ollama isn't running, so it tells you how to start it.
  - `L100–101`: timeout: suggests a smaller context or model.
  - `L102–106`: on an HTTP error status, try to read Ollama's `{"error": ...}` JSON, falling back to the raw text.
  - `L107–109`: 404 or "not found" means the model isn't downloaded, so it prints the exact `ollama pull` command.
  - `L110–112`: the model can't do tool calling: points you to the list of models that can.
  - `L113`: any other error.
  - `L114`: success: return the parsed JSON.
- `L118 _structured_calls(msg)`: read the proper `tool_calls` from the reply.
  - `L120`: loop over them with an index `i`. `or []` handles `None`.
  - `L121–122`: get the function name and arguments.
  - `L123–127`: some models send the arguments as a JSON *string* instead of an object; parse it, and use `{}` if it's invalid.
  - `L128`: make a `ToolCall`. Ollama often gives no `id`, so it invents one like `call_3_0` (turn 3, call 0).
- `L131 _calls_from_text(text)`: recover a tool call written as JSON inside ordinary text, e.g.
  ```` I will look.\n```json\n{"name": "view_file", "arguments": {...}}\n``` ````.
  - `L134`: `JSONDecoder.raw_decode` can parse a JSON value that starts at a given position and ignore whatever follows.
  - `L135`: try every `{` in the text as a possible start of a JSON object.
  - `L136–139`: if it isn't valid JSON from there, try the next `{`.
  - `L140–141`: skip anything that isn't an object.
  - `L142–143`: models use different shapes (`{"name", "arguments"}`, `{"name", "parameters"}`,
    `{"function": {"name", "arguments"}}`); this tries all of them.
  - `L144–146`: accept it only if the name is a real tool and the arguments are a dict, then **stop after the
    first** match (the prompt asks for one tool per turn).
- `L151–154 add_tool_results`: Ollama wants one `"tool"` message per result. Errors get an `ERROR:` prefix so the small model notices.
- `L156–157 add_user_message`: append a user message.
- `L159–161 _estimate_tokens`: add up the characters in every message (including tool calls, converted to JSON),
  divide by 3.5, and add the tool-definition overhead.
- `L163 _fit_context(keep_recent=4)`: keep the prompt under the context window.
  - `L166 budget`: the context size, minus room for the model's reply, minus a 512-token safety margin.
  - `L167 candidates`: tool messages that may be removed. `self.messages[2:-keep_recent]` skips the first two
    (the system prompt and the issue) and the last four (the most recent exchanges), and skips any already removed.
  - `L168–171`: go oldest first: if the estimate fits, stop; otherwise replace that message's content with `ELIDED` and check again.

---

## 4. The tools the model can use

### `src/repo_agent/tools.py`
Defines the tools in the format each backend expects, and the `ToolExecutor` that actually runs them.

- `L1–6`: docstring. Claude gets Anthropic's built-in bash and text-editor tools; local models get simpler
  tools. Both go through the **same executor**, so the security checks are identical.
- `L13–15`: imports of the editor, the sandbox, and the truncation helper.
- `L17–19`: tool names. `str_replace_based_edit_tool` is the fixed name Anthropic's editor tool must have.
- `L21–26 _SUBMIT_PROPERTIES`: the fields of `submit_fix`: `status` (only `"fixed"` or `"could_not_fix"`),
  `title` (the PR title), `summary` (the PR description), and `verification` (which tests it ran).
- `L27–31 _SUBMIT_DESCRIPTION`: tells the model when and how to call `submit_fix`.
- `L33–48 CLAUDE_TOOLS`:
  - `L35 {"type": "bash_20250124", "name": "bash"}`: an **Anthropic-defined** tool. Claude is already trained
    on its schema, so only the type is needed; this program only has to *execute* it.
  - `L36`: Anthropic's text-editor tool, with a 20k-character limit on file views.
  - `L37–47`: the custom `submit_fix` tool with a JSON Schema. `"strict": True` makes the API guarantee the
    input matches the schema. `"required": list(_SUBMIT_PROPERTIES)` requires every field, and
    `additionalProperties: False` forbids extra fields.
- `L51–55 _fn(...)`: a helper that builds a tool in the OpenAI-style "function" format Ollama uses.
- `L58 _STR`: shorthand for `{"type": "string"}`.
- `L59–70 LOCAL_TOOLS`: five simple tools for local models: `bash`, `view_file`, `replace_in_file`, `create_file`
  and `submit_fix`. Their names and parameters are deliberately plain (`old_text` rather than `old_str`). Here
  `submit_fix` requires only status, title and summary, because small models often leave out `verification`.
- `L71 LOCAL_TOOL_NAMES`: a set of those names, used by the Ollama backend to check recovered calls.
- `L74–78 _as_int`: convert to int, falling back to a default. Small models sometimes send `"3"` instead of `3`.
- `L81–93 local_to_editor(name, inp)`: translates a local tool call into the equivalent text-editor command:
  - `view_file{path, start_line, end_line}` → `{"command": "view", "path", "view_range": [start, end]}`
    (`-1` means "to the end of the file").
  - `replace_in_file{old_text, new_text}` → `{"command": "str_replace", "old_str", "new_str"}`.
  - `create_file{content}` → `{"command": "create", "file_text"}`.
  - Anything else → `None` (unknown tool).
- `L96–99 ToolOutput`: the result of running a tool: text, plus an error flag.
- `L102 class ToolExecutor`:
- `L103–108 __init__`: create the `TextEditor` for the workspace and store the sandbox and limits.
- `L110 execute(name, tool_input)`: the single entry point for running any tool.
  - `L111–112`: reject input that isn't a dict.
  - `L113–114`: `bash` → `_bash`.
  - `L115`: if it's Claude's editor tool, use the input as it is; otherwise translate it with `local_to_editor`.
  - `L116–117`: unknown tool: return an error *to the model* (not a crash), so it can correct itself.
  - `L118–123`: run the editor command. `EditorError` (e.g. "no match for old_str") and OS errors become
    error results, so the model sees what went wrong.
- `L125 _bash(tool_input)`:
  - `L126–127`: Anthropic's bash tool has a `restart` option. Every command already runs in a fresh shell, so it just says so.
  - `L128–130`: require a non-empty `command`.
  - `L131`: run it **inside the Docker sandbox**.
  - `L132–135`: build a status line: either "killed (timeout or out of memory)" or the exit code.
  - `L136`: trim the output to fit this backend's limits.
  - `L137–138`: a non-zero exit (for example failing tests) is **not** a tool error; it's useful information for
    the model. So the result is a normal result with the exit code appended.

### `src/repo_agent/editor.py`
The file viewer/editor the model uses. It runs on the **host** (your Mac), not in Docker, so it's written
defensively: every path comes from the model and is treated as possibly hostile.

- `L1–6`: docstring. The model thinks the repo is at `/workspace`; every path is mapped to the real folder on
  the host, symlinks are resolved, and anything that ends up outside is rejected.
- `L12 CONTAINER_ROOT = "/workspace"`.
- `L13 SKIP_DIRS`: folders hidden from directory listings (noise the model doesn't need).
- `L16–17 EditorError`: raised for any invalid editor request.
- `L20 class TextEditor`:
- `L21–23 __init__`: `root.resolve()` turns the workspace into an absolute path with symlinks resolved.
- `L27 resolve(raw)`: **the security check**. It turns a model-supplied path into a safe host path or raises.
  - `L28–29`: the path must be a non-empty string.
  - `L31–32`: if it starts with `/workspace`, remove that prefix, making it relative (`/workspace/a.py` → `a.py`).
  - `L33–34`: any *other* absolute path (such as `/etc/passwd`) is rejected.
  - `L35`: join it onto the real workspace and `.resolve()` it. This collapses `..` **and follows symlinks**,
    so `pkg/../../x` or a symlink pointing outside ends up at its true location.
  - `L36–37`: if that true location isn't inside the workspace, reject it.
  - `L38–40`: if any part of the path is `.git`, reject it. Writing a file such as `.git/hooks/pre-commit` would
    make **your Mac** run that script the next time the program runs `git commit`.
  - `L41`: return the safe path.
- `L43–45 display(path)`: turns a host path back into a `/workspace/...` path for messages to the model.
- `L49–59 run(inp)`: dispatch. A dict maps command names to methods; an unknown command is an error.
- `L61 view(inp)`: show a file or list a directory.
  - `L62–64`: resolve the path and check it exists.
  - `L65–66`: a directory → `_list_dir`.
  - `L68`: read the file and split it into lines.
  - `L69`: by default show all lines.
  - `L70–80`: if `view_range` was given: check it's two integers, treat `end = -1` as the last line, check the
    range is valid, and cap `end` at the file length.
  - `L81`: number each line. `f"{i:6}\t..."` right-aligns the number in 6 characters, then adds a tab
    (the same format as `cat -n`).
  - `L82–85`: if the result is too long, cut it and tell the model to use `view_range`.
  - `L86`: return it, or `"(empty file)"`.
- `L88 create(inp)`: write a whole file.
  - `L89–92`: resolve the path and require `file_text` to be a string.
  - `L93–94`: you can't overwrite a directory.
  - `L95–97`: note whether the file already existed, create parent folders, and write the file.
  - `L98`: report "Created" or "Overwrote".
- `L100 str_replace(inp)`: replace **one exact** piece of text.
  - `L101`: the file must exist.
  - `L102–106`: `old_str` must be a non-empty string; `new_str` must be a string (it defaults to `""`, which deletes).
  - `L107–108`: read the file and count how many times `old_str` occurs.
  - `L109–112`: zero matches → error. More than one → error asking for more context. This stops the model
    editing the wrong place by accident.
  - `L113–115`: find it, splice in the replacement, and write the file.
  - `L116–117`: work out which line the edit is on and return a snippet of the edited area, so the model can check it.
- `L119 insert(inp)`: insert text after a given line (0 means at the top).
  - `L122`: accepts `insert_text` or `new_str` (different versions of the tool use different names).
  - `L123–126`: check the types.
  - `L127`: `splitlines(keepends=True)` keeps each line's `\n`.
  - `L128–129`: the line number must be within the file.
  - `L130–131`: if inserting after a last line that has no newline, add one so the lines don't join.
  - `L132–133`: make sure the inserted text ends with a newline.
  - `L134`: `lines[line:line] = [new]` is Python's way of inserting into a list at a position.
  - `L135–137`: join, write, and return a snippet.
- `L141–145 _existing_file`: resolve the path and require an existing regular file.
- `L147–151 _read`: read the raw bytes. If the first 8 KB contain a zero byte, it's probably binary, so refuse.
  Otherwise decode as UTF-8, with `errors="replace"` so stray bad bytes become `�` instead of crashing.
- `L153 _list_dir(root, max_depth=2, max_entries=500)`: a short recursive listing.
  - `L156 walk(d, depth)`: a nested function that recurses into folders.
  - `L157`: sort folders first, then by name. The key `(not p.is_dir(), p.name)` sorts `False` (folders) before `True` (files).
  - `L158–159`: stop at 500 entries.
  - `L160–161`: skip noise folders and `*.egg-info`.
  - `L162`: add the entry, with `/` after folders.
  - `L163–164`: go into subfolders, but **not through symlinks** (they could point outside, or loop forever) and only two levels deep.
  - `L166–168`: start the walk and add a note if the listing was capped.
- `L170–174 _snippet`: the numbered lines from `first-4` to `last+4`, used to show the model what it just changed.

### `src/repo_agent/sandbox.py`
Runs the Docker container that every agent command and all of the repo's code run inside.

- `L1–9`: docstring listing the isolation measures (no network after setup, Linux capabilities dropped, CPU,
  memory and process limits, a non-root user, and `.git` mounted read-only).
- `L13–18`: imports: `os` (for your user ID), `shutil.which` (to find the `docker` command), `subprocess`
  (to run it), `time` (for durations), and `dataclass`/`Path`.
- `L22 CONTAINER_WORKDIR = "/workspace"`.
- `L23 IMAGE_DIR`: the folder containing the `Dockerfile` (`sandbox_image/`, next to this file). `__file__` is this file's path.
- `L26–27 SandboxError`.
- `L30–35 ExecResult`: the result of one command: exit code, combined output, duration, and whether it was killed.
- `L38 _docker(*args, check=True, timeout=120)`: runs `docker <args>`.
  - `L39–40`: a clear error if Docker isn't installed.
  - `L41`: run it and capture stdout and stderr as text.
  - `L42–43`: if `check` is true and it failed, raise with Docker's error message.
- `L47–53 ensure_image`: if the image exists (`docker image inspect` succeeds), do nothing. If it's the default
  image, build it automatically; a custom `--image` must already exist.
- `L56–57 build_image`: `docker build -t <name> <folder>`, with a 30-minute timeout.
- `L60 class DockerSandbox`:
- `L61–68 __init__`: store the settings. `_running` records whether the container is up.
- `L70 start(setup_command)`:
  - `L72`: if there's a setup command, start with the normal `bridge` network (internet access, for
    `pip install`); otherwise start with `none` (no network at all).
  - `L73`: the path of the repo's `.git` folder.
  - `L74–88`: `docker run -d ... sleep infinity` starts a container that just sleeps, so commands can be run in it later with `docker exec`:
    - `--name`: a unique name per run.
    - `--hostname sandbox`.
    - `--network`: as above.
    - `--cpus 2 --memory 2g`: resource limits.
    - `--pids-limit 512`: at most 512 processes, which stops a "fork bomb".
    - `--cap-drop ALL`: removes every special Linux privilege, even from root inside the container.
    - `--security-opt no-new-privileges`: programs can't gain privileges (e.g. through `sudo` or setuid binaries).
    - `-v workspace:/workspace`: mounts the repo copy into the container, read-write, so edits made there show up on the host.
    - `-v .git:/workspace/.git:ro`: mounts `.git` again over the top, **read-only**, so commands inside can't change git hooks or config.
    - `-w /workspace`: the working directory.
  - `L89`: mark it as running.
  - `L90–91`: no setup command: done.
  - `L92`: run the setup command as **root** (`0:0`), because `pip install` needs to write to system folders.
  - `L93–94`: then **disconnect the network**. If that fails, `_docker` raises and the run stops, so the agent
    never runs with network access ("fail closed").
  - `L95`: return the setup result.
- `L97–99 exec(command)`: run an agent command as *your* user ID and group (`os.getuid()`), not root.
  Files it creates are also owned by you on the host.
- `L101 _exec(command, timeout, user)`:
  - `L102–103`: the container must be running.
  - `L104–108`: `docker exec -u <user> -e HOME=/tmp -w /workspace <name> timeout -s KILL 300s bash -lc "<command>"`.
    `HOME=/tmp` because your user ID has no home folder in the container. The `timeout -s KILL` runs **inside**
    the container: if the program only killed the `docker exec` client, the command would keep running in the container.
  - `L109`: start a timer.
  - `L110–111`: run it with stderr merged into stdout. A Python-side timeout 30 seconds longer than the inner one is a backup.
  - `L112–114`: if even the backup fires, return what output there is and mark it as timed out.
  - `L115`: decode the output.
  - `L116–117`: exit code **137** means the process was killed with SIGKILL, either by `timeout` or by the kernel
    for using too much memory. Either way it's reported as "killed".
- `L119–122 stop()`: `docker rm -f` removes the container (stopping it first if needed).
- `L124–128 __enter__/__exit__`: make it a **context manager**, so `with DockerSandbox(...) as sandbox:` always
  removes the container afterwards, even after an error.

### `src/repo_agent/sandbox_image/Dockerfile`
The recipe for the sandbox Docker image.

- `L1–2`: comments.
- `L3 FROM python:3.12-slim`: start from a small official Python 3.12 image (Debian Linux).
- `L5–8`: one `RUN` step (one image layer):
  - `apt-get update`: refresh the package list.
  - `apt-get install -y --no-install-recommends git procps ripgrep`: install `git` (so the agent can run
    `git log`, `git diff` and so on), `procps` (`ps`, plus other process tools), and `ripgrep` (`rg`, fast code search).
    `--no-install-recommends` keeps the image small.
  - `rm -rf /var/lib/apt/lists/*`: delete the package lists, saving space.
  - `git config --system --add safe.directory '*'`: git refuses to work in a folder owned by a different
    user; the mounted repo's owner varies, so this trusts all folders.
- `L10 RUN pip install --no-cache-dir pytest`: pre-install pytest so tests can run even if setup fails.
- `L12 WORKDIR /workspace`: the default folder.

### `src/repo_agent/workspace.py`
Git commands that run on the **host** (your Mac), on the run's copy of the repo.

- `L1–5`: docstring. Host git never runs the repo's hooks or fsmonitor, and the token is never put on the command line.
- `L15 SAFE_GIT`: extra git settings applied to **every** command:
  - `core.hooksPath=/dev/null`: no hook scripts ever run. (A malicious repo could ship a `pre-commit` hook.)
  - `core.fsmonitor=false`: `fsmonitor` can be set to a program that git runs; this turns it off.
- `L16 IDENTITY`: the author name and email for commits the agent makes.
- `L17 EXCLUDES`: patterns for generated files, so they don't end up in the diff.
- `L18 COPY_IGNORE`: folders to skip when copying a plain local folder.
- `L21–22 GitError`.
- `L25 _auth_env(token)`: builds the environment variables for the git process.
  - `L26`: copy the current environment and add `GIT_TERMINAL_PROMPT=0`, so git fails instead of waiting for a password.
  - `L27–33`: if there's a token, add it as an HTTP header through `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_0` and
    `GIT_CONFIG_VALUE_0`. These variables set git config from the environment. The token is base64-encoded as
    `x-access-token:<token>` (GitHub's format for basic auth). Putting it in the environment rather than in the
    URL or arguments keeps it out of `ps` output, error messages, and `.git/config`.
- `L37–43 git(cwd, *args, token=None)`: run `git <SAFE_GIT> <args>` in `cwd`, raise `GitError` on failure, and return stdout.
- `L46–50 clone`: a full `git clone`. (The comment explains why a *partial* clone wouldn't work: the sandbox is
  offline, so git couldn't fetch the missing history later.) Then add the exclude patterns.
- `L53 copy_local(src, dest)`: use a local folder as the repo (for the demo).
  - `L56–57`: if it's already a git repo, clone it locally. `--no-hardlinks` makes real copies, so the original can't be changed through shared files.
  - `L58–62`: otherwise copy the folder, `git init`, add everything, and make a "baseline" commit, so the diff later shows only the agent's changes.
  - `L63`: add the exclude patterns.
- `L66–70 _write_excludes`: append the patterns to `.git/info/exclude`, a per-repo ignore file that isn't committed.
- `L73–74 create_branch`: `git checkout -b <branch>`.
- `L77–80 tracked_files`: `git ls-files` (all tracked files), cut to `limit`, with a "... and N more" note.
- `L83–85 stage_and_diff`: `git add -A` (stage everything, including new files) and `git diff --cached`
  (the diff of what's staged). This is the agent's change.
- `L88–89 commit`: commit with the agent's identity.
- `L92–93 push`: push the current commit (`HEAD`) to the branch on GitHub, using the token.

### `src/repo_agent/github.py`
A minimal GitHub API client.

- `L10 API`: the base URL.
- `L11–13 ISSUE_URL_RE`: a regular expression that matches `https://github.com/OWNER/REPO/issues/123`, with an
  optional trailing `/`, `?query` or `#anchor`. `(?P<owner>...)` is a **named group**, so the matched part can be read as `m["owner"]`.
  `[\w.-]+` allows letters, digits, `_`, `.` and `-`.
- `L16–17 GitHubError`.
- `L20–35 IssueRef`: a frozen dataclass holding owner, repo and number.
  - `L26–31 parse(url)`: match the regex or raise an error showing the expected format, then build an `IssueRef`.
    `@classmethod` means it's called as `IssueRef.parse(...)`.
  - `L33–35 full_name`: `"owner/repo"`. `@property` lets you write `ref.full_name` without parentheses.
- `L38–51 Issue`: the issue's title, body, URL and comments.
  - `as_task()`: formats the issue as markdown for the model: a `# Title` heading, the body, then the comments separated by `---`.
- `L54 GitHubClient`:
  - `L55–63 __init__`: set the headers GitHub recommends (JSON accept type, API version, user agent). With a
    token, add `Authorization: Bearer <token>`. Create an `httpx` client with a 30-second timeout.
  - `L65–68 _get`: GET, check for errors, return the JSON.
  - `L70–77 _check`: on HTTP 400 or above, raise an error including the method, path, status, and GitHub's `message`.
  - `L79 get_issue`:
    - `L80`: fetch the issue.
    - `L81–82`: GitHub's API treats pull requests as issues too; reject them.
    - `L83–86`: if it has comments, fetch up to 20 and format each as `@user: text`.
    - `L87`: build the `Issue`.
  - `L89–90 get_repo`: repo info (the code uses `clone_url` and `default_branch`).
  - `L92–99 create_pull`: POST a new PR (`draft=True` by default) and return its URL.

---

## 5. The agent loop

### `src/repo_agent/agent.py`
The core: ask the model → run its tools → send back the results → repeat.

- `L1–5`: docstring. The loop is written out by hand (rather than using a framework), so the harness
  controls every decision: turn limits, truncation, nudges, tracing, and cost.
- `L9`: `asdict` converts a dataclass to a dict (for JSON).
- `L10`: `Callable`, the type hint for functions.
- `L12–15`: imports.
- `L17 EventHandler`: the type of the `on_event` callback: a function taking `(kind: str, data: dict)` and returning nothing.
  The CLI uses it to print progress.
- `L18 TRUNCATED`: the message sent when the model's reply was cut off.
- `L21–36 Usage`: running totals across all turns. `add()` adds one turn's usage and counts the request.
- `L39–52 Submission`: what the model passed to `submit_fix`.
  - `L47 from_input(inp)`: builds one safely from the raw tool input.
  - `L48–50`: small models sometimes send `"Fixed"`, `"failed"` or `"not fixed"` instead of the exact allowed values,
    so anything containing "not" or "fail" counts as `could_not_fix` and everything else as `fixed`.
  - `L51–52`: the other fields have defaults, and `str(...)` guards against non-string values.
- `L55–61 AgentOutcome`: how the loop ended: `submitted`, `max_turns`, `stalled` (stopped calling tools),
  `refused`, or `error`; plus turns, usage, the submission, and any error message.
- `L64 def solve(...)`: **the main loop.** The `*` means everything after `backend` must be passed by name.
- `L75`: use a `NullTrace` if none was given.
- `L76`: if no event handler was given, use one that does nothing.
- `L77`: new usage totals.
- `L78–79`: build the first message (issue + file list + notes) and start the backend's conversation.
- `L80`: log the start.
- `L81 nudges = 0`: counts how many turns the model has answered without calling a tool. This is a total
  for the whole run; it is never reset to 0.
- `L83 for turn in range(1, max_turns + 1)`: turns 1, 2, …, `max_turns`.
- `L84`: tell the UI a new turn started.
- `L85–88`: ask the model for its next step. On a backend error, end with status `error`.
- `L90`: add this turn's tokens and cost to the totals.
- `L91`: log the raw response.
- `L92–97`: send the model's thinking, its text, and any fallback to the UI.
- `L99–100`: **refusal** → stop.
- `L102–108`: **cut off** (`max_tokens`): a half-written tool call (for example a half-written file) can't be
  trusted, so **don't run it**. Reply to each call with an error saying it was truncated (or send a user message
  if there were no calls), then `continue` to the next turn.
- `L110–115`: **no tool calls** (the model just talked): send the nudge. After more than 2 nudges, give up as `stalled`.
- `L117`: lists for this turn's results, plus a possible submission.
- `L118–126`: for each tool call:
  - `submit_fix`: record the submission, answer "Submitted.", and don't run anything.
  - otherwise: tell the UI, run it through `tools.execute`, tell the UI the result, and collect it.
- `L127–129`: log all of this turn's results.
- `L131–134`: if the model submitted, log the end and return `submitted`. (Note: this returns *after* running the
  other tool calls from the same turn.)
- `L136`: otherwise send the results back to the model, and the loop continues.
- `L138`: the loop finished without a submission → `max_turns`.
- `L141–143 _end(...)`: helper: log an "end" record and return an `AgentOutcome` with that status.

---

## 6. Wiring it all together

### `src/repo_agent/runner.py`
Runs one complete job: prepare the workspace → sandbox → agent → independent test → diff → PR.

- `L11–19`: imports from every other module.
- `L21 AUTO = "auto"`: the special value meaning "work out the setup command yourself".
- `L24–33 RunOptions`: everything about a run: the agent config, the test command, the setup command
  (`"auto"` = detect it; `None` = skip setup, so the sandbox starts with no network), the image, the runs folder,
  the test timeout, and the sandbox resources.
- `L36–51 RunResult`: everything that ends up in `result.json`. The key field is `tests_passed`: the harness's
  own check, independent of what the agent claimed.
- `L54 detect_setup(ws)`: guess the install command:
  - `requirements.txt` → `pip install -r requirements.txt`.
  - `pyproject.toml` or `setup.py` → try `pip install -e '.[test]'`, then `'.[dev]'`, then plain `.`.
    `a || b || c` in a shell means "try a; if it fails try b; then c".
  - Join with `&&`, or return `None` if neither file exists.
- `L63–67 new_run_dir`: make a run ID like `20261204-191705-toy-repo` (timestamp + slug) and create
  `runs/<id>/`. `exist_ok=False` fails rather than mixing two runs in one folder.
- `L70 execute(task, ws, run_id, run_dir, opts, emit)`: runs the agent on a workspace that's already prepared. It never touches GitHub.
  - `L73`: start the clock.
  - `L74`: start with status `"error"`, so if anything crashes, the result says so.
  - `L75`: choose the setup command.
  - `L76`: open the trace file.
  - `L78–79`: create the backend and get its limits.
  - `L80`: make sure the Docker image exists.
  - `L81–82`: start a sandbox inside `with`, so it's always cleaned up.
  - `L85`: start the container and run setup.
  - `L86–93`: log the setup result. If it failed, don't stop: write a note (with the last 3,000 characters of
    its output) for the model, which may still be able to work.
  - `L95–96`: create the tool executor with this backend's limits.
  - `L98–102`: **run the agent loop**, giving it the issue, the tools, the backend, the tracked-file list, and the notes.
  - `L103–107`: copy the outcome into the result.
  - `L109–112`: if the agent submitted, use its status (`fixed`/`could_not_fix`), title, summary and verification text.
  - `L113–119`: **independent verification.** If a `--test-cmd` was given and the agent says it fixed the bug, run
    the test command in the sandbox *ourselves* and record whether it passed.
  - `L121`: (the sandbox has been removed at this point) stage everything and get the diff.
  - `L122–123`: the agent said "fixed" but changed nothing → `no_changes`.
  - `L124–126`: any unexpected error (Docker missing, etc.) is recorded in the result instead of crashing, so the run's files are still written.
  - `L127–131`: `finally` always runs: record the duration, close the trace, and write `diff.patch` and `result.json`.
- `L135–140 run_local(repo, task, opts, emit)`: the `repo-agent run` command: create a run folder, copy the
  local repo into `runs/<id>/repo`, create a branch, and call `execute`.
- `L143 fix_issue(issue_url, opts, open_pr, emit)`: the `repo-agent fix` command:
  - `L145–147`: read `GITHUB_TOKEN`; `--open-pr` without it is an error *before* any work is done.
  - `L148–151`: parse the URL and fetch the issue and repo info.
  - `L154–159`: create the run folder, choose a branch name, clone, and create the branch.
  - `L161`: run the agent.
  - `L163–175`: if `--open-pr`: refuse unless the status is `fixed` **and** the tests didn't fail. Then commit
    (the message ends with `Fixes #N`, so merging closes the issue), push, open a draft PR, and re-save
    `result.json` with the PR URL.
- `L179 pr_body(...)`: builds the PR description: the agent's summary, `Fixes #N`, the harness's own test
  result (✅/❌), the agent's own claim, and a collapsible `<details>` table with the model, turns, cost and duration.
  It ends with a reminder that this is an AI draft to review carefully.

### `src/repo_agent/cli.py`
The `repo-agent` command itself: parses arguments and prints coloured progress.

- `L1–6`: docstring with usage examples.
- `L10–13`: `argparse` (the standard library's command-line parser), `json`, `sys`, `Path`.
- `L15–18`: imports.
- `L20`: **ANSI escape codes**, special character sequences that terminals interpret as styles: dim, bold, red,
  green, cyan, and reset back to normal.
- `L23–25 _short(text, n)`: collapse all whitespace to single spaces and cut to `n` characters with `…`.
- `L28 print_event(kind, data)`: the event handler. It prints one line per event type:
  - `status` → cyan `» message`.
  - `turn` → dim `── turn N`.
  - `thinking` → dim `💭 …` (first 200 characters).
  - `text` → the model's text.
  - `fallback` → which model declined and which continued.
  - `tool_call` → bold `▶`, then `$ command` for bash, `view /workspace/x.py` for the editor, and so on.
  - `tool_result` → only the **last line** of the output (often the exit code), red if it's an error.
  - `submit` → bold `✔ submitted (fixed): title`.
- `L56 print_summary(r)`: the final summary line.
  - `L57–58`: green if fixed and the tests didn't fail, otherwise red.
  - `L59`: turn `True`/`False`/`None` into "passed"/"FAILED"/"not run".
  - `L60`: count changed files by counting the `diff --git` header lines in the diff.
  - `L62–68`: print the status, tests, files, turns, cost and time; then any error, the PR link, and where the run files are.
- `L71 _add_common(p)`: adds the flags shared by `fix` and `run`:
  `--test-cmd`, `--setup`, `--backend` (default **ollama**), `--model`, `--max-turns` (default 40),
  `--command-timeout`, `--image`, `--sandbox-memory`, `--runs-dir`, `--json`; then grouped flags: `--effort`
  for Claude, and `--num-ctx`, `--ollama-host` and `--think`/`--no-think` for Ollama.
  (`BooleanOptionalAction` automatically creates both `--think` and `--no-think`.)
- `L94 _options(args)`: turns the parsed arguments into a `RunOptions`.
  - `L95`: if no `--model` was given, pick the default for the chosen backend.
  - `L101 setup_command=args.setup or None`: `--setup ''` (empty) becomes `None`, meaning skip setup.
- `L108 main(argv=None)`:
  - `L109–110`: create the parser with **subcommands** (`fix`, `run`, `build-sandbox`); one is required.
  - `L112–116 fix`: a positional `issue_url`, plus `--open-pr`.
  - `L118–123 run`: `--repo` (required), and **exactly one** of `--task` or `--task-file` (a mutually exclusive group).
  - `L125–126 build-sandbox`: only `--image`.
  - `L128`: parse. (`argv=None` means use the real command line; the tests could pass a list.)
  - `L130–133`: `build-sandbox` → build the image and exit.
  - `L135`: with `--json`, print no progress (so the output is pure JSON); otherwise use `print_event`.
  - `L136–140`: call `fix_issue` or `run_local`. For `run`, the task text comes from `--task` or from reading `--task-file`.
  - `L142–148`: print the result as JSON, or print the summary plus the diff (unless a PR was opened).
  - `L149`: the **exit code**: 0 if fixed and the tests didn't fail, otherwise 1. Scripts and CI can check it.
- `L152–153`: `if __name__ == "__main__"` runs `main()` when the file is executed directly
  (`python -m repo_agent.cli`); `sys.exit` passes the exit code to the shell.

---

## 7. Tests (`tests/`)

All of them run without Docker, an API key, or Ollama, by using **fakes** in place of the real services.

### `tests/test_agent_loop.py`
Tests `agent.solve` with the real `AnthropicBackend` but a **fake Anthropic client** that returns scripted responses.

- `L3 SimpleNamespace as NS`: a quick way to make an object with any attributes, e.g. `NS(a=1).a == 1`.
  It's used to imitate the SDK's response objects.
- `L12–13 usage()`: fake token counts.
- `L16–18 response(*blocks, stop_reason)`: a fake API response with the given content blocks.
- `L21–26 tool_use(...)`, `text(...)`: fake content blocks.
- `L29–37 FakeClient`: has `.beta.messages.create`, just like the real SDK (the backend calls
  `client.beta.messages.create`). Each call records the request (copying the message list, because the backend
  keeps changing it) and returns the next scripted response.
- `L40–46 FakeTools`: records tool calls instead of running them.
- `L49 SUBMIT`: valid `submit_fix` arguments.
- `L52–56 run(responses)`: wires everything together and calls `solve`.
- `L59–70 test_tools_then_submit`: two bash calls run in order; both results go back in **one** message,
  in the right order (`t1`, `t2`); then submit. Also checks the turn count, request count, and that the cost is above 0.
- `L73–79 test_request_shape`: the request uses the right model, adaptive thinking, **no** `tool_choice`
  (the comment says forcing a tool returns a 400 error on this model), and fallbacks on.
- `L82–85 test_nudges_then_stalls`: three text-only replies → nudged twice, then `stalled`. Also checks
  the nudge text was actually sent.
- `L88–96 test_max_tokens_truncated_tool_call_not_executed`: a truncated tool call is **not** run, and gets an error result instead.
- `L99–101 test_turn_limit`: never submits → `max_turns`.
- `L104–106 test_refusal_stops`: a refusal → `refused`.

### `tests/test_editor.py`
Tests `TextEditor`, especially the security checks.

- `L8–13 ws` fixture: a temporary folder (pytest's `tmp_path`) containing `pkg/mod.py` and a `.git` folder.
  A **fixture** is a function whose return value pytest passes to any test that names it as an argument.
- `L16–18 ed` fixture: a `TextEditor` on that folder.
- `L21–24`: viewing with `/workspace/...` and with a relative path gives the same numbered output.
- `L27–29`: `view_range [2, -1]` shows lines 2 to the end.
- `L32–34`: a directory listing shows files but hides `.git`.
- `L37–39`: a unique `str_replace` works.
- `L42–47`: no match → error; two matches → error mentioning "2 times".
- `L50–54`: `insert` after line 1, and `create` with new parent folders.
- `L57–60`: `@pytest.mark.parametrize` runs the same test four times with different escape attempts
  (`../outside.py`, `/etc/passwd`, `/workspace/../etc/passwd`, `pkg/../../x`); every one must be rejected.
- `L63–67`: a symlink inside the workspace that points outside → rejected.
- `L70–75`: writing a git hook directly → rejected; and through a symlink to `.git` → also rejected.

### `tests/test_github_and_util.py`
- `L11–17`: three valid issue URL forms parse to the same `IssueRef`.
- `L20–23`: a PR URL, a GitLab URL, and garbage are all rejected.
- `L26–30`: `truncate_middle` keeps the start and end and reports what it cut; short text is unchanged.
- `L33–34`: `slugify` example.
- `L37–44`: cost maths: 1M input ($4) + 100k output ($2) + 1M cache reads ($0.20) = $6.20 for Opus, and $0 for a
  local model. `pytest.approx` allows for floating-point rounding. Also checks that `Usage.add` sums correctly.
- `L47–50`: `detect_setup` returns `None` for an empty folder, and the pip command once `pyproject.toml` exists.

### `tests/test_ollama_backend.py`
Tests `OllamaBackend` against a **fake HTTP server** (`httpx.MockTransport`), so no Ollama is needed.

- `L14–25 mock_backend(replies)`: each request is recorded in `seen` and answered with the next reply
  (a body, or a `(status, body)` pair).
- `L28–32 chat(...)`: builds a fake Ollama `/api/chat` response.
- `L35–44`: a structured tool call is parsed; the request has the system prompt first, `num_ctx = 16384`, the
  expected tools, and no `think` key.
- `L47–50`: arguments sent as a JSON string are parsed.
- `L53–60`: a tool call written as JSON in a markdown code block is recovered **and** written back into the history as a real tool call.
- `L63–67`: plain text → `end_turn`; `done_reason: "length"` → `max_tokens`.
- `L70–75`: tool results become `role: "tool"` messages, and errors get the `ERROR:` prefix.
- `L78–89`: with a small 4096-token context and six 4,000-character outputs, the oldest output is replaced, the newest is kept, and the issue (message 1) is untouched.
- `L92–96`: a 404 "model not found" → an error that includes the `ollama pull` command.
- `L99–106`: connection refused → an "Is it running?" error.
- `L109–124`: a full loop: `view_file`, then `submit_fix` without `verification` → submitted, with the verification empty and cost 0.
- `L127–134`: `local_to_editor` translations, including the string `"3"` becoming the number 3.

---

## 8. The example repo (`examples/toy-repo/`)

A tiny Python package with a deliberate bug, for trying the agent without GitHub:

```
repo-agent run --repo examples/toy-repo --task-file examples/toy-repo/ISSUE.md --test-cmd "pytest -q"
```

- `ISSUE.md`: the bug report: `median([3,1,2])` returns 1 instead of 2 (input not sorted), and
  `median([1,2,3,4])` returns 3 instead of 2.5 (even-length lists should average the two middle values).
- `pyproject.toml`: makes it installable (`name = "toystats"`, built with setuptools, one package `toystats`).
- `toystats/__init__.py`:
  - `L1`: re-export the three functions so users can write `from toystats import median`.
  - `L3 __all__`: the public names.
- `toystats/stats.py`:
  - `L3 from collections import Counter`: counts how often each item occurs.
  - `L6–9 mean`: empty → `ValueError`; otherwise sum divided by count.
  - `L12–16 median`: **the bug**: empty → error; otherwise it returns the middle element *without sorting*, and for
    even lengths it returns the upper-middle element instead of the average of the two middle ones.
    A correct version: `s = sorted(values); n = len(s); mid = n // 2; return s[mid] if n % 2 else (s[mid-1] + s[mid]) / 2`.
  - `L19–22 mode`: the most common value. `most_common(1)` returns `[(value, count)]`, so `[0][0]` is the value.
- `tests/test_stats.py`: tests for mean, median **on already-sorted odd-length input only**, mode, and that empty
  input raises. These tests **don't cover the bug**; the agent is expected to add tests that do.

---

## 9. Other files on disk (not tracked by git)

- `.venv/`: your virtual environment (from `pip install -e '.[dev]'`).
- `.pytest_cache/`, `__pycache__/`: caches.
- `runs/20261204-191705-toy-repo/`: the output of a previous run: `trace.jsonl` (every step), `diff.patch`,
  `result.json`, and `repo/` (the working copy the agent edited).

### A lesson from that previous run

`result.json` says `"status": "fixed"` and `"tests_passed": true`, but the diff it produced is **wrong**:

```python
mid = len(values) // 2 if len(values) % 2 == 1 else (values[mid - 1] + values[mid]) / 2
return values[mid]
```

- On even-length input, it uses `mid` before `mid` has been assigned, which raises `UnboundLocalError`.
- It never sorts, so `median([3, 1, 2])` still returns 1.
- It added no test.

The independent check passed only because the toy repo's existing tests don't exercise the bug. This is the limit
of "run the tests ourselves": it verifies *no regressions*, not *the bug is fixed*. That's why the roadmap's step 2
(SWE-bench-style **fail-to-pass** tests: tests that fail before the fix and must pass after it) matters, and it's
a good reason to try the `anthropic` backend or a larger local model on the same task to compare.
