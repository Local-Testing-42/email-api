"""Prompt assembly + dict chunking (ported from ccais-email-service)."""
from __future__ import annotations

import json
from typing import Any


def chunk_dict_items(d: dict[str, Any], chunk_size: int) -> list[dict[str, Any]]:
    if chunk_size < 1:
        raise ValueError("chunk_size must be >= 1")
    items = list(d.items())
    return [dict(items[i:i + chunk_size]) for i in range(0, len(items), chunk_size)]


def build_rules_and_json_payload_prompt(
    rules_block: str,
    batch: dict[str, Any],
    *,
    extra_instructions: str = "",
    input_preamble: str = "Input JSON:\n",
) -> str:
    payload = json.dumps(batch, indent=2)
    core = f"{rules_block.rstrip()}\n\n{input_preamble}{payload}"
    if extra_instructions.strip():
        return f"{extra_instructions.strip()}\n\n{core}"
    return core
