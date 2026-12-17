"""Open WebUI chat client (ported from ccais-email-service).

Handles both plain JSON and SSE-streamed responses. Used by the classify and
summarize nodes in the dry-run engine.
"""
from __future__ import annotations

import json
import logging
from typing import Any

import urllib3

logger = logging.getLogger(__name__)


class OwuiCompletions:
    def __init__(self, api_key: str, base_url: str):
        self._token = api_key
        self._base = base_url.rstrip("/")
        self._http = urllib3.PoolManager()

    def _post(self, endpoint: str, body: str) -> urllib3.response.HTTPResponse:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }
        return self._http.request("POST", f"{self._base}{endpoint}", headers=headers, body=body)

    def chat_model(self, model_name: str, prompt: str) -> str:
        logger.info(
            "OWUI: POST %s/api/chat/completions model=%r (~%d prompt chars)",
            self._base, model_name, len(prompt),
        )
        payload = {
            "model": model_name,
            "stream": True,
            "messages": [{"role": "user", "content": [{"type": "text", "text": prompt}]}],
        }
        resp = self._post("/api/chat/completions", json.dumps(payload))
        text = resp.data.decode("utf-8", errors="replace")
        if resp.status < 200 or resp.status >= 300:
            logger.error("OWUI HTTP %s: %s", resp.status, text[:1000])
            raise RuntimeError(f"OWUI request failed with status {resp.status}")
        if text.strip().startswith("data:"):
            return self._parse_sse_stream(text)
        content: dict[str, Any] = json.loads(text)
        if "error" in content:
            err = content["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise RuntimeError(f"OWUI API error: {msg}")
        choices = content.get("choices") or []
        if not choices:
            raise RuntimeError("OWUI response missing 'choices'")
        return (choices[0].get("message") or {}).get("content") or ""

    @staticmethod
    def _parse_sse_stream(body: str) -> str:
        parts: list[str] = []
        for line in body.splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if chunk in ("", "[DONE]"):
                continue
            try:
                payload = json.loads(chunk)
            except json.JSONDecodeError:
                continue
            choices = payload.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            if delta.get("content"):
                parts.append(delta["content"])
        return "".join(parts)
