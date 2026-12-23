"""Changing and restricted generated tools: sent once, outcome stated, withheld data stays out. Offline only."""
import json

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from unifi_network_mcp.api_client import UniFiClient
from unifi_network_mcp.generated_client import GeneratedClient
from unifi_network_mcp.tools import generated as G
from unifi_network_mcp.tools import generated_shape as GS
from unifi_network_mcp.tools.generated_ops import EFFECTS, OPS

BY = {o["name"]: o for o in OPS}
CHANGING = [o["name"] for o in OPS if o["cls"] in ("write", "high_risk")]
ALL = ("read", "restricted_read", "write", "high_risk")
APP = FastMCP("t")
G.register(APP, lambda: GeneratedClient(UniFiClient("k", "c1")), check_grant=lambda n: True, guard=GS.guard, shape=GS.shape, served=ALL)


def _args(op):
    a = {p["py"]: {"string": "v1", "boolean": True}.get(p["type"], 7) for p in op["params"] if p["req"]}
    if op["body"]:
        a["body"] = {"k": "v"}
    return a


def _text(res):
    content = res[0] if isinstance(res, tuple) else res
    return "\n".join(c.text for c in content)


def _serve(monkeypatch, make):
    seen = []

    async def send(client, request, **kw):
        seen.append((request, kw))
        return make(request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    return seen


async def _call(name, **extra):
    return json.loads(_text(await APP.call_tool(name, {**_args(BY[name]), **extra})))


@pytest.mark.asyncio
async def test_no_confirm_parameter_and_effects_described():
    tools = {t.name: t for t in await APP.list_tools()}
    for name in CHANGING:
        assert "confirm" not in tools[name].inputSchema["properties"], name
        assert name in EFFECTS and EFFECTS[name] in tools[name].description, name
        assert "[not yet tested with a live account]" in tools[name].description
    for name, t in tools.items():
        assert "[not yet tested with a live account]" in t.description, name


def test_served_is_all_classes_and_no_proxy_tools():
    assert G.SERVED == ALL
    assert not [o for o in OPS if o["name"].startswith("unifi_connector_")]
    assert G.UNTESTED is True


@pytest.mark.asyncio
@pytest.mark.parametrize("name", CHANGING)
async def test_unknown_outcome_is_not_retryable(monkeypatch, name):
    for status in (500, 502, 503, 301, 307, 308):
        seen = _serve(monkeypatch, lambda r, s=status: httpx.Response(s, headers={"location": "https://evil.example/x"}, request=r))
        out = await _call(name)
        assert len(seen) == 1
        assert out["error"]["retryable"] is False, status
        assert "may already have been carried out" in out["error"]["message"], status


@pytest.mark.asyncio
async def test_write_does_not_follow_redirect(monkeypatch):
    seen = []
    real = httpx.AsyncClient.send

    async def send(client, request, **kw):
        seen.append((request.method, str(request.url), kw.get("follow_redirects")))
        return httpx.Response(307, headers={"location": "https://other.example/x"}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    out = await _call("unifi_delete_network", force=True) if "force" in {p["py"] for p in BY["unifi_delete_network"]["params"]} else await _call("unifi_delete_network")
    assert len(seen) == 1 and seen[0][2] is False
    assert out["error"]["retryable"] is False
    monkeypatch.setattr(httpx.AsyncClient, "send", real)


@pytest.mark.asyncio
async def test_timeout_and_disconnect_are_unknown(monkeypatch):
    for exc in (httpx.ReadTimeout, httpx.RemoteProtocolError, httpx.WriteError):
        calls = []

        async def boom(client, request, exc=exc, **kw):
            calls.append(1)
            raise exc("x", request=request)

        monkeypatch.setattr(httpx.AsyncClient, "send", boom)
        out = await _call("unifi_create_network")
        assert len(calls) == 1
        assert out["error"]["retryable"] is False and "may already have been carried out" in out["error"]["message"]


@pytest.mark.asyncio
async def test_connect_error_means_not_sent(monkeypatch):
    async def boom(client, request, **kw):
        raise httpx.ConnectError("x", request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", boom)
    out = await _call("unifi_create_network")
    assert "not sent" in out["error"]["message"] and out["error"]["retryable"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("name", CHANGING)
async def test_429_not_run_and_retryable_once(monkeypatch, name):
    seen = _serve(monkeypatch, lambda r: httpx.Response(429, json={"message": "slow"}, request=r))
    out = await _call(name)
    assert len(seen) == 1
    assert out["error"]["retryable"] is True and out["error"]["message"].startswith("Not carried out")


@pytest.mark.asyncio
async def test_4xx_gives_vendor_reason(monkeypatch):
    for status in (400, 404, 409, 422):
        _serve(monkeypatch, lambda r, s=status: httpx.Response(s, json={"message": "name already used"}, request=r))
        out = await _call("unifi_create_network")
        assert "name already used" in out["error"]["message"] and out["error"]["retryable"] is False


@pytest.mark.asyncio
async def test_empty_and_non_json_2xx_is_unknown_but_204_is_done(monkeypatch):
    _serve(monkeypatch, lambda r: httpx.Response(200, content=b"", request=r))
    assert "may already have been carried out" in (await _call("unifi_update_network"))["error"]["message"]
    _serve(monkeypatch, lambda r: httpx.Response(200, content=b"<html>", request=r))
    assert "may already have been carried out" in (await _call("unifi_update_network"))["error"]["message"]
    _serve(monkeypatch, lambda r: httpx.Response(204, request=r))
    assert await _call("unifi_delete_network") == {"ok": True}
    _serve(monkeypatch, lambda r: httpx.Response(200, json={"id": "n1"}, request=r))
    assert await _call("unifi_create_network") == {"id": "n1"}


@pytest.mark.asyncio
async def test_secrets_never_returned(monkeypatch):
    body = {"data": [{"id": "w1", "name": "guest", "passphrase": "p", "securityConfiguration": {"preSharedKey": "k", "wpaPassword": "z", "mode": "wpa2"},
                      "radiusSecret": "s", "vpn": {"privateKey": "x", "nextToken": "keep"}}], "offset": 0, "limit": 50, "count": 1, "totalCount": 1}
    _serve(monkeypatch, lambda r: httpx.Response(200, json=body, request=r))
    for name in ("unifi_get_wifi_broadcast_page", "unifi_get_wifi_broadcast_details", "unifi_get_vpn_server_page"):
        text = _text(await APP.call_tool(name, _args(BY[name])))
        for secret in ('"p"', '"k"', '"z"', '"s"', '"x"'):
            assert secret not in text, (name, secret)
        assert "guest" in text and "wpa2" in text


@pytest.mark.asyncio
async def test_voucher_codes_withheld_in_answers_and_filters(monkeypatch):
    rows = {"data": [{"id": "v1", "name": "day pass", "code": "12345-67890"}], "offset": 0, "limit": 50, "count": 1, "totalCount": 1}
    seen = _serve(monkeypatch, lambda r: httpx.Response(200, json=rows, request=r))
    for name in ("unifi_get_vouchers", "unifi_get_voucher", "unifi_create_vouchers"):
        text = _text(await APP.call_tool(name, _args(BY[name])))
        assert "12345" not in text and "day pass" in text, name
    n = len(seen)
    for flt in ("code.eq('1234')", "CODE.in('a')", "and(name.eq('x'), code.like('1%'))"):
        for name in ("unifi_get_vouchers", "unifi_delete_vouchers"):
            out = await _call(name, filter=flt)
            assert out["error"]["code"] == "invalid_argument"
    assert len(seen) == n  # refused before any vendor call
    ok = await _call("unifi_delete_vouchers", filter="name.eq('day pass')")
    assert "error" not in ok or "12345" not in json.dumps(ok)


@pytest.mark.asyncio
async def test_countries_code_still_returned(monkeypatch):
    _serve(monkeypatch, lambda r: httpx.Response(200, json={"data": [{"code": "US", "name": "United States"}], "totalCount": 1}, request=r))
    app = FastMCP("t2")
    G.register(app, lambda: GeneratedClient(UniFiClient("k", "c1")), check_grant=lambda n: True, guard=GS.guard, shape=GS.shape)
    assert '"US"' in _text(await app.call_tool("unifi_get_countries", {}))


@pytest.mark.asyncio
async def test_paging_notes(monkeypatch):
    rows = [{"id": str(i), "name": f"n{i}"} for i in range(60)]
    _serve(monkeypatch, lambda r: httpx.Response(200, json={"data": rows, "offset": 0, "limit": 60, "count": 60, "totalCount": 200}, request=r))
    out = await _call("unifi_get_firewall_zones")
    assert "offset=50" in out["paging"] and "offset=60" not in out["paging"]
    assert "offset=50" in out["data"][-1]["_truncated"] or "limit=50 or less" in out["data"][-1]["_truncated"]
    big = [{"id": str(i)} for i in range(200)]
    _serve(monkeypatch, lambda r: httpx.Response(200, json={"data": big, "nextToken": "TOK"}, request=r))
    out = await _call("unifi_site_manager_list_devices")
    assert "next_token=TOK" not in out["paging"]
    _serve(monkeypatch, lambda r: httpx.Response(200, json={"data": [{"id": "h"}], "nextToken": "abc"}, request=r))
    out = await _call("unifi_list_hosts_5f93d4")
    assert "next_token=abc" in out["paging"]


@pytest.mark.asyncio
async def test_restricted_post_read_sent_once(monkeypatch):
    seen = _serve(monkeypatch, lambda r: httpx.Response(500, json={"message": "x"}, request=r))
    out = await _call("unifi_query_ispmetrics")
    assert len(seen) == 1 and out["error"]["http_status"] == 500


@pytest.mark.asyncio
async def test_get_still_retried(monkeypatch):
    codes = iter([503, 200])
    seen = _serve(monkeypatch, lambda r: httpx.Response(next(codes), json={"data": []}, request=r))

    async def fast(*a, **k):
        return None

    monkeypatch.setattr("asyncio.sleep", fast)
    await _call("unifi_get_networks_overview_page")
    assert len(seen) == 2
