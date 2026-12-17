from __future__ import annotations

import json
import logging
from typing import Any

import urllib3

logger = logging.getLogger(__name__)


def normalize_usage(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    prompt = int(
        raw.get("prompt_tokens")
        or raw.get("input_tokens")
        or raw.get("promptTokens")
        or 0
    )
    completion = int(
        raw.get("completion_tokens")
        or raw.get("output_tokens")
        or raw.get("completionTokens")
        or 0
    )
    total = int(
        raw.get("total_tokens")
        or raw.get("totalTokens")
        or (prompt + completion)
    )
    usage: dict[str, Any] = {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
    }
    cost = raw.get("cost")
    if cost is None and isinstance(raw.get("total_cost"), (int, float)):
        cost = raw.get("total_cost")
    if cost is not None:
        try:
            usage["cost"] = float(cost)
        except (TypeError, ValueError):
            pass
    return usage


def add_usage(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, Any]:
    left = a or {}
    right = b or {}
    usage: dict[str, Any] = {
        "prompt_tokens": int(left.get("prompt_tokens") or 0) + int(right.get("prompt_tokens") or 0),
        "completion_tokens": int(left.get("completion_tokens") or 0) + int(right.get("completion_tokens") or 0),
        "total_tokens": int(left.get("total_tokens") or 0) + int(right.get("total_tokens") or 0),
    }
    cost_a = left.get("cost")
    cost_b = right.get("cost")
    if cost_a is not None or cost_b is not None:
        try:
            usage["cost"] = float(cost_a or 0) + float(cost_b or 0)
        except (TypeError, ValueError):
            pass
    return usage


class LiteLLMClient:
    def __init__(self, api_key: str, base_url: str):
        self._token = api_key
        self._base = base_url.rstrip("/")
        self._http = urllib3.PoolManager()

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }

    def list_models(self) -> list[str]:
        resp = self._http.request("GET", f"{self._base}/v1/models", headers=self._headers())
        text = resp.data.decode("utf-8", errors="replace")
        if resp.status < 200 or resp.status >= 300:
            logger.error("LiteLLM HTTP %s: %s", resp.status, text[:1000])
            raise RuntimeError(f"LiteLLM model list failed with status {resp.status}")
        payload: dict[str, Any] = json.loads(text)
        rows = payload.get("data") or []
        models = sorted({str(r.get("id")) for r in rows if r.get("id")})
        return models

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | None = "auto",
    ) -> dict[str, Any]:
        """Return {"message": assistant message, "usage": token usage dict}."""
        logger.info(
            "LiteLLM: POST %s/v1/chat/completions model=%r (%d message(s)) tools=%s",
            self._base, model, len(messages), bool(tools),
        )
        payload: dict[str, Any] = {"model": model, "stream": False, "messages": messages}
        if tools:
            payload["tools"] = tools
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
        resp = self._http.request(
            "POST",
            f"{self._base}/v1/chat/completions",
            headers=self._headers(),
            body=json.dumps(payload),
        )
        text = resp.data.decode("utf-8", errors="replace")
        if resp.status < 200 or resp.status >= 300:
            logger.error("LiteLLM HTTP %s: %s", resp.status, text[:1000])
            raise RuntimeError(f"LiteLLM request failed with status {resp.status}")
        content: dict[str, Any] = json.loads(text)
        if "error" in content:
            err = content["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise RuntimeError(f"LiteLLM API error: {msg}")
        choices = content.get("choices") or []
        if not choices:
            raise RuntimeError("LiteLLM response missing 'choices'")
        message = choices[0].get("message") or {}
        return {"message": message, "usage": normalize_usage(content.get("usage"))}

    def chat_text(self, model: str, messages: list[dict[str, Any]]) -> str:
        text, _usage = self.chat_text_usage(model, messages)
        return text

    def chat_text_usage(self, model: str, messages: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
        result = self.chat(model, messages)
        message = result.get("message") or {}
        text = (message.get("content") or "") if isinstance(message, dict) else ""
        return text, result.get("usage") or normalize_usage(None)

    def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        logger.info(
            "LiteLLM: POST %s/v1/embeddings model=%r (%d text(s))",
            self._base, model, len(texts),
        )
        payload = {"model": model, "input": texts}
        resp = self._http.request(
            "POST",
            f"{self._base}/v1/embeddings",
            headers=self._headers(),
            body=json.dumps(payload),
        )
        text = resp.data.decode("utf-8", errors="replace")
        if resp.status < 200 or resp.status >= 300:
            logger.error("LiteLLM embeddings HTTP %s: %s", resp.status, text[:1000])
            raise RuntimeError(f"LiteLLM embeddings failed with status {resp.status}")
        content: dict[str, Any] = json.loads(text)
        if "error" in content:
            err = content["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise RuntimeError(f"LiteLLM embeddings error: {msg}")
        rows = content.get("data") or []
        rows = sorted(rows, key=lambda r: int(r.get("index") or 0))
        return [list(r.get("embedding") or []) for r in rows]
