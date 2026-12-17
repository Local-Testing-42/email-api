"""Thin Microsoft Graph HTTP wrapper.

Ported from ccais-email-service (global_utils/graph_http.py). Keeps the same
request/request_json surface so the mailbox helpers port cleanly.
"""
from __future__ import annotations

import json
import logging
from typing import Any

import urllib3

logger = logging.getLogger(__name__)

GRAPH_HOST_PREFIX = "https://graph.microsoft.com/"
_UNAUTHORIZED = 401


class GraphHttpError(RuntimeError):
    def __init__(self, status: int, body: str):
        self.status = status
        self.body = body
        super().__init__(f"Graph HTTP {status}: {body[:500]}")


class GraphClient:
    def __init__(self, access_token: str):
        self._token = access_token
        self._http = urllib3.PoolManager()

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }

    def request(
        self,
        method: str,
        endpoint: str,
        *,
        base_url: str = GRAPH_HOST_PREFIX,
        body: str | None = None,
    ) -> urllib3.response.HTTPResponse:
        url = f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}"
        logger.debug("Graph %s %s", method, url)
        return self._http.request(method, url, headers=self._headers(), body=body)

    def request_json(self, method: str, endpoint: str, **kwargs: Any) -> dict[str, Any]:
        resp = self.request(method, endpoint, **kwargs)
        data = resp.data.decode("utf-8", errors="replace")
        if resp.status < 200 or resp.status >= 300:
            raise GraphHttpError(resp.status, data)
        if not data:
            return {}
        try:
            return json.loads(data)
        except json.JSONDecodeError as e:
            snippet = data[max(0, e.pos - 80): e.pos + 80]
            raise RuntimeError(
                f"Graph returned invalid JSON ({len(data)} bytes, {method} {endpoint}): {e}; "
                f"near: {snippet!r}"
            ) from e
