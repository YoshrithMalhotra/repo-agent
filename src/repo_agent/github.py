"""Minimal GitHub REST client: read issues, open pull requests."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import httpx

API = "https://api.github.com"
ISSUE_URL_RE = re.compile(
    r"^https?://github\.com/(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)/issues/(?P<number>\d+)/?(?:[?#].*)?$"
)


class GitHubError(RuntimeError):
    pass


@dataclass(frozen=True)
class IssueRef:
    owner: str
    repo: str
    number: int

    @classmethod
    def parse(cls, url: str) -> "IssueRef":
        m = ISSUE_URL_RE.match(url.strip())
        if not m:
            raise GitHubError(f"Not a GitHub issue URL: {url}  (expected https://github.com/OWNER/REPO/issues/N)")
        return cls(m["owner"], m["repo"], int(m["number"]))

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repo}"


@dataclass
class Issue:
    ref: IssueRef
    title: str
    body: str
    url: str
    comments: list[str] = field(default_factory=list)

    def as_task(self) -> str:
        parts = [f"# {self.title}", "", self.body.strip() or "(no description)"]
        if self.comments:
            parts += ["", "## Comments"]
            parts += [f"\n---\n{c.strip()}" for c in self.comments]
        return "\n".join(parts)


class GitHubClient:
    def __init__(self, token: str | None = None):
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "repo-agent",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(base_url=API, headers=headers, timeout=30)

    def _get(self, path: str, **params) -> object:
        resp = self._http.get(path, params=params)
        self._check(resp)
        return resp.json()

    @staticmethod
    def _check(resp: httpx.Response) -> None:
        if resp.status_code >= 400:
            try:
                msg = resp.json().get("message", resp.text)
            except ValueError:
                msg = resp.text
            raise GitHubError(f"GitHub API {resp.request.method} {resp.request.url.path} -> {resp.status_code}: {msg}")

    def get_issue(self, ref: IssueRef, max_comments: int = 20) -> Issue:
        data = self._get(f"/repos/{ref.full_name}/issues/{ref.number}")
        if "pull_request" in data:
            raise GitHubError(f"{ref.full_name}#{ref.number} is a pull request, not an issue")
        comments = []
        if data.get("comments"):
            raw = self._get(f"/repos/{ref.full_name}/issues/{ref.number}/comments", per_page=max_comments)
            comments = [f"@{c['user']['login']}: {c.get('body') or ''}" for c in raw]
        return Issue(ref, data["title"], data.get("body") or "", data["html_url"], comments)

    def get_repo(self, owner: str, repo: str) -> dict:
        return self._get(f"/repos/{owner}/{repo}")

    def create_pull(self, owner: str, repo: str, *, title: str, body: str, head: str, base: str,
                    draft: bool = True) -> str:
        resp = self._http.post(
            f"/repos/{owner}/{repo}/pulls",
            json={"title": title, "body": body, "head": head, "base": base, "draft": draft},
        )
        self._check(resp)
        return resp.json()["html_url"]
