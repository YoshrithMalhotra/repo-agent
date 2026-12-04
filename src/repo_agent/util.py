from __future__ import annotations

import re


def truncate_middle(text: str, head: int = 8000, tail: int = 16000) -> str:
    """Keep the start and (longer) end of long output — test failures live at the end."""
    if len(text) <= head + tail:
        return text
    omitted = len(text) - head - tail
    return f"{text[:head]}\n\n[... {omitted} characters omitted ...]\n\n{text[-tail:]}"


def slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return slug[:max_len].rstrip("-") or "task"
