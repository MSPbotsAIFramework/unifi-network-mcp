"""Adapter for the spec-generated tools (tools/generated.py): one generic request.

Network Integration API operations (paths starting /proxy/network/integration) go through the
Site Manager connector of the configured console; Site Manager operations go to api.ui.com directly.
Only GET is retried; any other method is sent exactly once. Secret-like response fields are redacted.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx

from .api_client import UniFiClient, UniFiError, _CONNECTOR_BASE, _get_http_client

_SECRET_KEY = re.compile(r"pre_?shared(?!\w*ids?$)|passw|passphrase|secret|psk|private_?key|api_?key|(access|refresh|auth|api)_?token|^token$", re.I)
_NETWORK_PREFIX = "/proxy/network/integration"


def redact(o: Any) -> Any:
    if isinstance(o, dict):
        return {k: ("[redacted]" if _SECRET_KEY.search(k) and v not in (None, "") else redact(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [redact(x) for x in o]
    return o


class GeneratedClient:
    def __init__(self, client: UniFiClient) -> None:
        self._client = client
        m = re.search(r"/consoles/([^/]+)/", client._base_url)  # noqa: SLF001 - same package
        self._console = m.group(1) if m else ""

    async def request(self, method: str, path: str, *, params=None, json_body=None, headers=None, **_unused: Any) -> Any:
        if not path.startswith("/"):
            raise UniFiError(400, "Invalid path")
        if path.startswith(_NETWORK_PREFIX):
            if not self._console:
                raise UniFiError(400, "No console configured")
            url = f"{_CONNECTOR_BASE}/v1/connector/consoles/{self._console}{path}"
        else:
            url = f"{_CONNECTOR_BASE}{path}"
        query = {k: v for k, v in (params or {}).items() if v is not None}
        hdrs = {"X-API-Key": self._client._api_key, "Accept": "application/json", **(headers or {})}  # noqa: SLF001
        http = _get_http_client()
        attempts = 3 if method == "GET" else 1
        resp = None
        for attempt in range(attempts):
            try:
                resp = await http.request(method, url, headers=hdrs, params=query or None, json=json_body)
            except httpx.HTTPError:
                if attempt + 1 < attempts:
                    await asyncio.sleep(min(2**attempt, 5))
                    continue
                raise
            if resp.status_code in (429, 500, 502, 503, 504) and attempt + 1 < attempts:
                await asyncio.sleep(min(2**attempt, 5))
                continue
            break
        assert resp is not None
        if resp.status_code >= 400:
            raise UniFiError(resp.status_code, self._client._extract_error(resp)[:300])  # noqa: SLF001
        if not resp.content or not resp.content.strip():
            return None
        try:
            return redact(resp.json())
        except ValueError:
            return {"raw_response": resp.text[:2000]}
