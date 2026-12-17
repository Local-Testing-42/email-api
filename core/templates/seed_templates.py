"""Seed flow templates for the CCAIS gallery."""
from __future__ import annotations

from typing import Any


def _pos(x: int, y: int) -> dict[str, int]:
    return {"x": x, "y": y}


def _digest_flow() -> dict[str, Any]:
    return {
        "nodes": [
            {"id": "trigger", "type": "trigger", "position": _pos(40, 120),
             "data": {"label": "Inbox", "config": {"folder": "Inbox", "maxMessages": 20}}},
            {"id": "summarize", "type": "summarize", "position": _pos(360, 120),
             "data": {"label": "Daily digest", "config": {"style": "mobile"}}},
        ],
        "edges": [{"id": "e1", "source": "trigger", "target": "summarize"}],
    }


SEED_TEMPLATES: list[dict[str, Any]] = [
    {
        "key": "daily-digest",
        "name": "Daily digest",
        "description": "CCAIS starter flow: summarize a folder into a concise, mobile-friendly "
                       "daily digest. No mail is modified.",
        "flow": _digest_flow(),
    },
]
