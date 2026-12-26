"""Server-Sent Events helpers."""

from __future__ import annotations

import json
from typing import Any


def format_sse(event: str, data: Any) -> str:
    payload = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n"


def parse_sse_block(block: str) -> tuple[str | None, str]:
    event_name = None
    data_lines: list[str] = []
    for raw in block.splitlines():
        line = raw.rstrip("\r")
        if line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    return event_name, "\n".join(data_lines)


def parse_sse_events(raw: str) -> list[tuple[str | None, str]]:
    events: list[tuple[str | None, str]] = []
    for block in raw.split("\n\n"):
        if not block.strip():
            continue
        events.append(parse_sse_block(block))
    return events
