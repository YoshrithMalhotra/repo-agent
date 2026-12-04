import pytest

from repo_agent.agent import Usage
from repo_agent.github import GitHubError, IssueRef
from repo_agent.runner import detect_setup
from repo_agent.util import slugify, truncate_middle


@pytest.mark.parametrize("url", [
    "https://github.com/octo/hello-world/issues/42",
    "https://github.com/octo/hello-world/issues/42/",
    "https://github.com/octo/hello-world/issues/42#issuecomment-1",
])
def test_issue_ref_parse(url):
    assert IssueRef.parse(url) == IssueRef("octo", "hello-world", 42)


@pytest.mark.parametrize("url", ["https://github.com/octo/repo/pull/3", "https://gitlab.com/a/b/issues/1", "nope"])
def test_issue_ref_rejects(url):
    with pytest.raises(GitHubError):
        IssueRef.parse(url)


def test_truncate_middle_keeps_ends():
    text = "H" * 100 + "M" * 1000 + "T" * 100
    out = truncate_middle(text, head=100, tail=100)
    assert out.startswith("H" * 100) and out.endswith("T" * 100) and "1000 characters omitted" in out
    assert truncate_middle("short") == "short"


def test_slugify():
    assert slugify("Fix: median() of EVEN lists!") == "fix-median-of-even-lists"


def test_usage_cost_opus():
    class U:
        input_tokens, output_tokens = 1_000_000, 100_000
        cache_creation_input_tokens, cache_read_input_tokens = 0, 1_000_000
    u = Usage()
    u.add(U(), "claude-opus-5-5")
    assert u.cost_usd == pytest.approx(4.00 + 2.00 + 0.20)


def test_detect_setup(tmp_path):
    assert detect_setup(tmp_path) is None
    (tmp_path / "pyproject.toml").write_text("")
    assert "pip install -e" in detect_setup(tmp_path)
