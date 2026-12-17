"""Parse a single JSON object from an LLM response (ported)."""
from __future__ import annotations

import json
import re
from typing import Any

_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?```\s*$", re.DOTALL | re.IGNORECASE)


def parse_llm_json_object(raw: str) -> dict[str, Any]:
    s = (raw or "").strip()
    if not s:
        raise ValueError("empty LLM response")
    m = _JSON_FENCE_RE.match(s)
    if m:
        s = m.group(1).strip()
    try:
        out = json.loads(s)
    except json.JSONDecodeError:
        start, end = s.find("{"), s.rfind("}")
        if start < 0 or end <= start:
            raise
        out = json.loads(s[start:end + 1])
    if not isinstance(out, dict):
        raise ValueError("LLM JSON root must be an object")
    return out
