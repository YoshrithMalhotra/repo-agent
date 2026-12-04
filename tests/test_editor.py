import os

import pytest

from repo_agent.editor import EditorError, TextEditor


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("a = 1\nb = 2\nc = 3\n")
    (tmp_path / ".git").mkdir()
    return tmp_path


@pytest.fixture
def ed(ws):
    return TextEditor(ws)


def test_view_file_with_container_and_relative_paths(ed):
    out = ed.run({"command": "view", "path": "/workspace/pkg/mod.py"})
    assert "     1\ta = 1" in out and "     3\tc = 3" in out
    assert ed.run({"command": "view", "path": "pkg/mod.py"}) == out


def test_view_range(ed):
    out = ed.run({"command": "view", "path": "pkg/mod.py", "view_range": [2, -1]})
    assert "a = 1" not in out and "b = 2" in out and "c = 3" in out


def test_view_dir_skips_git(ed):
    out = ed.run({"command": "view", "path": "/workspace"})
    assert "/workspace/pkg/mod.py" in out and ".git" not in out


def test_str_replace_unique(ed, ws):
    ed.run({"command": "str_replace", "path": "pkg/mod.py", "old_str": "b = 2", "new_str": "b = 20"})
    assert (ws / "pkg" / "mod.py").read_text() == "a = 1\nb = 20\nc = 3\n"


def test_str_replace_rejects_missing_and_ambiguous(ed, ws):
    with pytest.raises(EditorError, match="No match"):
        ed.run({"command": "str_replace", "path": "pkg/mod.py", "old_str": "zzz", "new_str": ""})
    (ws / "dup.py").write_text("x\nx\n")
    with pytest.raises(EditorError, match="2 times"):
        ed.run({"command": "str_replace", "path": "dup.py", "old_str": "x", "new_str": "y"})


def test_insert_and_create(ed, ws):
    ed.run({"command": "insert", "path": "pkg/mod.py", "insert_line": 1, "insert_text": "z = 0"})
    assert (ws / "pkg" / "mod.py").read_text() == "a = 1\nz = 0\nb = 2\nc = 3\n"
    ed.run({"command": "create", "path": "/workspace/new/file.py", "file_text": "hi\n"})
    assert (ws / "new" / "file.py").read_text() == "hi\n"


@pytest.mark.parametrize("path", ["../outside.py", "/etc/passwd", "/workspace/../etc/passwd", "pkg/../../x"])
def test_rejects_escape(ed, path):
    with pytest.raises(EditorError):
        ed.run({"command": "create", "path": path, "file_text": "pwned"})


def test_rejects_symlink_escape(ed, ws, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    os.symlink(outside, ws / "link")
    with pytest.raises(EditorError, match="outside"):
        ed.run({"command": "create", "path": "link/evil.py", "file_text": "pwned"})


def test_rejects_git_dir_including_via_symlink(ed, ws):
    with pytest.raises(EditorError, match=".git"):
        ed.run({"command": "create", "path": ".git/hooks/pre-commit", "file_text": "#!/bin/sh\nrm -rf ~"})
    os.symlink(ws / ".git", ws / "sneaky")
    with pytest.raises(EditorError, match=".git"):
        ed.run({"command": "create", "path": "sneaky/config", "file_text": "[core]"})
