"""The hand-written restart tool sends once, does not follow redirects and reports unclear outcomes as unknown."""
import json

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from unifi_network_mcp.api_client import UniFiClient
from unifi_network_mcp.tools import devices


def _run(monkeypatch, handler):
    calls = []

    async def send(self, request, **kw):
        calls.append((request, kw))
        return handler(request, len(calls))

    monkeypatch.setattr(httpx.AsyncClient, "send", send)

    async def go():
        mcp = FastMCP(name="t")
        devices.register(mcp, lambda: UniFiClient("k", "c1"))
        res = await mcp.call_tool("unifi_restart_device", {"site_id": "s", "device_id": "d", "confirm": True})
        text = res[0][0].text if isinstance(res, tuple) else str(res)
        return json.loads(text)

    return go, calls


@pytest.mark.asyncio
@pytest.mark.parametrize("make", [
    lambda r: httpx.Response(500, json={"message": "boom"}, request=r),
    lambda r: httpx.Response(503, request=r),
    lambda r: httpx.Response(408, request=r),
    lambda r: httpx.Response(302, headers={"location": "http://x/"}, request=r),
    lambda r: httpx.Response(200, content=b"", request=r),
    lambda r: httpx.Response(200, content=b"<html>", request=r),
])
async def test_unclear_outcome_is_unknown_and_sent_once(monkeypatch, make):
    go, calls = _run(monkeypatch, lambda r, n: make(r))
    out = await go()
    assert len(calls) == 1 and calls[0][1].get("follow_redirects") is False
    assert "may already have been carried out" in json.dumps(out) and out["error"]["retryable"] is False


@pytest.mark.asyncio
async def test_disconnect_is_unknown(monkeypatch):
    def h(r, n):
        raise httpx.ReadTimeout("t", request=r)
    go, calls = _run(monkeypatch, h)
    out = await go()
    assert len(calls) == 1 and out["error"]["retryable"] is False and "may already" in json.dumps(out)


@pytest.mark.asyncio
async def test_429_not_carried_out_and_retryable(monkeypatch):
    go, calls = _run(monkeypatch, lambda r, n: httpx.Response(429, request=r))
    out = await go()
    assert len(calls) == 1 and out["error"]["retryable"] is True and "Not carried out" in json.dumps(out)


@pytest.mark.asyncio
async def test_400_gives_vendor_reason_and_ok_passes(monkeypatch):
    go, _ = _run(monkeypatch, lambda r, n: httpx.Response(400, json={"message": "bad device"}, request=r))
    out = await go()
    assert "bad device" in json.dumps(out) and out["error"]["retryable"] is False
    go, _ = _run(monkeypatch, lambda r, n: httpx.Response(200, json={"ok": 1}, request=r))
    assert await go() == {"ok": 1}
