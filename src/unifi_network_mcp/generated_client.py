"""Adapter for the spec-generated tools (tools/generated.py): one generic request.

Network Integration API operations (paths starting /proxy/network/integration) go through the
Site Manager connector of the configured console; Site Manager operations go to api.ui.com directly.
Only GET is retried; any other method is sent exactly once, without following redirects, and an answer that does
not clearly confirm the change is reported as an unknown result. Secret-like response fields are redacted.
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


class WriteError(UniFiError):
    """A failed change. refused: UniFi is known not to have changed anything; retryable only after a 429."""

    def __init__(self, status_code: int, message: str, *, refused: bool) -> None:
        super().__init__(status_code, message)
        self.refused = refused
        self.retryable = status_code == 429


def _unknown(status: int, detail: str = "") -> WriteError:
    what = f"UniFi answered HTTP {status}" if status else "UniFi did not answer"
    if detail:
        what += f" ({detail[:300]})"
    return WriteError(status or 502, f"Result unknown: {what}. The change may already have been carried out. "
                      "Check in UniFi first; do not run it again before that.", refused=False)


class GeneratedClient:
    def __init__(self, client: UniFiClient) -> None:
        self._client = client
        m = re.search(r"/consoles/([^/]+)/", client._base_url)  # noqa: SLF001 - same package
        self._console = m.group(1) if m else ""

    async def request(self, method: str, path: str, *, params=None, json_body=None, headers=None, strict_write: bool = False, **_unused: Any) -> Any:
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
        if method != "GET":  # a change is sent once and a redirect is not followed
            try:
                resp = await http.request(method, url, headers=hdrs, params=query or None, json=json_body, follow_redirects=False)
            except httpx.HTTPError as exc:
                if strict_write and isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
                    raise WriteError(0, "Could not connect to UniFi. The request was not sent.", refused=True) from exc
                if strict_write:
                    raise _unknown(0) from exc
                raise
            return self._answer(resp, strict_write)
        resp = None
        for attempt in range(3):
            try:
                resp = await http.request(method, url, headers=hdrs, params=query or None, json=json_body)
            except httpx.HTTPError:
                if attempt + 1 < 3:
                    await asyncio.sleep(min(2**attempt, 5))
                    continue
                raise
            if resp.status_code in (429, 500, 502, 503, 504) and attempt + 1 < 3:
                await asyncio.sleep(min(2**attempt, 5))
                continue
            break
        assert resp is not None
        return self._answer(resp, False)

    def _answer(self, resp: httpx.Response, strict_write: bool) -> Any:
        status = resp.status_code
        if strict_write and (status >= 500 or status in (408,) or 300 <= status < 400):
            raise _unknown(status, self._client._extract_error(resp) if status >= 400 else "")  # noqa: SLF001
        if status >= 400:
            msg = self._client._extract_error(resp)[:300]  # noqa: SLF001
            if strict_write:
                if status == 429:
                    raise WriteError(429, "Not carried out: UniFi is rate limiting. Wait a moment, then send it again.", refused=True)
                raise WriteError(status, msg, refused=True)
            raise UniFiError(status, msg)
        if strict_write:  # only a clear answer confirms a change
            if status == 204:
                return {"no_content": True}
            if not resp.content or not resp.content.strip():
                raise _unknown(status, "empty answer")
            try:
                resp.json()
            except ValueError:
                raise _unknown(status, "the answer was not JSON") from None
        if not resp.content or not resp.content.strip():
            return None
        try:
            return redact(resp.json())
        except ValueError:
            return {"raw_response": resp.text[:2000]}
