"""Host-side implementation of Anthropic's text editor tool (text_editor_20250728).

The model sees the repo at /workspace (the container path). Every path it sends is untrusted:
it is mapped onto the host workspace, resolved (following symlinks), and rejected if it lands
outside the workspace.
"""

from __future__ import annotations

from pathlib import Path

CONTAINER_ROOT = "/workspace"
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache", ".mypy_cache"}


class EditorError(Exception):
    pass


class TextEditor:
    def __init__(self, root: Path, max_chars: int = 20000):
        self.root = root.resolve()
        self.max_chars = max_chars

    # -- paths ---------------------------------------------------------------

    def resolve(self, raw: object) -> Path:
        if not isinstance(raw, str) or not raw.strip():
            raise EditorError("`path` is required")
        p = raw.strip()
        if p == CONTAINER_ROOT or p.startswith(CONTAINER_ROOT + "/"):
            p = p[len(CONTAINER_ROOT):].lstrip("/")
        elif p.startswith("/"):
            raise EditorError(f"Absolute paths must be under {CONTAINER_ROOT}: {raw}")
        target = (self.root / p).resolve()  # follows symlinks, so a link can't smuggle us out
        if not target.is_relative_to(self.root):
            raise EditorError(f"Path is outside the workspace: {raw}")
        if ".git" in target.relative_to(self.root).parts:
            # Hooks/config written here would run on the host at commit time.
            raise EditorError("The .git directory is off-limits")
        return target

    def display(self, path: Path) -> str:
        rel = path.relative_to(self.root).as_posix()
        return CONTAINER_ROOT if rel == "." else f"{CONTAINER_ROOT}/{rel}"

    # -- commands ------------------------------------------------------------

    def run(self, inp: dict) -> str:
        handlers = {
            "view": self.view,
            "create": self.create,
            "str_replace": self.str_replace,
            "insert": self.insert,
        }
        handler = handlers.get(inp.get("command"))
        if handler is None:
            raise EditorError(f"Unsupported command: {inp.get('command')!r}")
        return handler(inp)

    def view(self, inp: dict) -> str:
        path = self.resolve(inp.get("path"))
        if not path.exists():
            raise EditorError(f"No such file or directory: {self.display(path)}")
        if path.is_dir():
            return self._list_dir(path)

        lines = self._read(path).splitlines()
        start, end = 1, len(lines)
        view_range = inp.get("view_range")
        if view_range:
            if (not isinstance(view_range, list) or len(view_range) != 2
                    or not all(isinstance(n, int) for n in view_range)):
                raise EditorError("`view_range` must be [start_line, end_line]")
            start, end = view_range
            if end == -1:
                end = len(lines)
            if start < 1 or start > max(len(lines), 1) or end < start:
                raise EditorError(f"Invalid view_range {view_range}; file has {len(lines)} lines")
            end = min(end, len(lines))
        numbered = "\n".join(f"{i:6}\t{lines[i - 1]}" for i in range(start, end + 1))
        if len(numbered) > self.max_chars:
            numbered = numbered[: self.max_chars] + (
                f"\n[... truncated at {self.max_chars} characters; use view_range to see more ...]"
            )
        return numbered or "(empty file)"

    def create(self, inp: dict) -> str:
        path = self.resolve(inp.get("path"))
        text = inp.get("file_text")
        if not isinstance(text, str):
            raise EditorError("`file_text` is required")
        if path.is_dir():
            raise EditorError(f"{self.display(path)} is a directory")
        existed = path.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return f"{'Overwrote' if existed else 'Created'} {self.display(path)}"

    def str_replace(self, inp: dict) -> str:
        path = self._existing_file(inp.get("path"))
        old, new = inp.get("old_str"), inp.get("new_str", "")
        if not isinstance(old, str) or old == "":
            raise EditorError("`old_str` is required and must be non-empty")
        if not isinstance(new, str):
            raise EditorError("`new_str` must be a string")
        text = self._read(path)
        count = text.count(old)
        if count == 0:
            raise EditorError(f"No match for `old_str` in {self.display(path)}. It must match exactly, including whitespace.")
        if count > 1:
            raise EditorError(f"`old_str` matches {count} times in {self.display(path)}; include more surrounding lines to make it unique.")
        idx = text.index(old)
        updated = text[:idx] + new + text[idx + len(old):]
        path.write_text(updated, encoding="utf-8")
        first_line = text[:idx].count("\n") + 1
        return f"Edited {self.display(path)}.\n" + self._snippet(updated, first_line, first_line + new.count("\n"))

    def insert(self, inp: dict) -> str:
        path = self._existing_file(inp.get("path"))
        line = inp.get("insert_line")
        new = inp.get("insert_text", inp.get("new_str"))
        if not isinstance(line, int):
            raise EditorError("`insert_line` must be an integer")
        if not isinstance(new, str):
            raise EditorError("`insert_text` is required")
        lines = self._read(path).splitlines(keepends=True)
        if line < 0 or line > len(lines):
            raise EditorError(f"`insert_line` must be between 0 and {len(lines)}")
        if lines and line == len(lines) and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        if not new.endswith("\n"):
            new += "\n"
        lines[line:line] = [new]
        updated = "".join(lines)
        path.write_text(updated, encoding="utf-8")
        return f"Inserted after line {line} of {self.display(path)}.\n" + self._snippet(updated, line + 1, line + new.count("\n"))

    # -- helpers -------------------------------------------------------------

    def _existing_file(self, raw: object) -> Path:
        path = self.resolve(raw)
        if not path.is_file():
            raise EditorError(f"No such file: {self.display(path)}")
        return path

    def _read(self, path: Path) -> str:
        data = path.read_bytes()
        if b"\0" in data[:8192]:
            raise EditorError(f"{self.display(path)} looks like a binary file")
        return data.decode("utf-8", errors="replace")

    def _list_dir(self, root: Path, max_depth: int = 2, max_entries: int = 500) -> str:
        entries: list[str] = []

        def walk(d: Path, depth: int) -> None:
            for child in sorted(d.iterdir(), key=lambda p: (not p.is_dir(), p.name)):
                if len(entries) >= max_entries:
                    return
                if child.name in SKIP_DIRS or child.name.endswith(".egg-info"):
                    continue
                entries.append(self.display(child) + ("/" if child.is_dir() else ""))
                if child.is_dir() and not child.is_symlink() and depth < max_depth:
                    walk(child, depth + 1)

        walk(root, 1)
        suffix = f"\n[... listing capped at {max_entries} entries ...]" if len(entries) >= max_entries else ""
        return "\n".join(entries) + suffix

    @staticmethod
    def _snippet(text: str, first: int, last: int, context: int = 4) -> str:
        lines = text.splitlines()
        lo, hi = max(1, first - context), min(len(lines), last + context)
        return "\n".join(f"{i:6}\t{lines[i - 1]}" for i in range(lo, hi + 1))
