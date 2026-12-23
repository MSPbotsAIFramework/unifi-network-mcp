"""Generated client: console routing, no write retry, GET retry, redaction."""
import httpx
import pytest

from unifi_network_mcp.api_client import UniFiClient, UniFiError
from unifi_network_mcp.generated_client import GeneratedClient, redact


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    async def fast(*a, **k):
        return None
    monkeypatch.setattr("asyncio.sleep", fast)


def _patch(monkeypatch, codes, calls):
    async def send(self, request, **kw):
        calls.append(request)
        return httpx.Response(codes[min(len(calls), len(codes)) - 1], json={"passphrase": "x", "n": 1}, request=request)
    monkeypatch.setattr(httpx.AsyncClient, "send", send)


@pytest.mark.asyncio
async def test_network_path_goes_through_console(monkeypatch):
    calls = []
    _patch(monkeypatch, [200], calls)
    out = await GeneratedClient(UniFiClient("k", "c1")).request("GET", "/proxy/network/integration/v1/sites")
    assert str(calls[0].url) == "https://api.ui.com/v1/connector/consoles/c1/proxy/network/integration/v1/sites"
    assert calls[0].headers["x-api-key"] == "k" and out == {"passphrase": "[redacted]", "n": 1}


@pytest.mark.asyncio
async def test_site_manager_path_is_direct(monkeypatch):
    calls = []
    _patch(monkeypatch, [200], calls)
    await GeneratedClient(UniFiClient("k", "c1")).request("GET", "/v1/hosts")
    assert str(calls[0].url) == "https://api.ui.com/v1/hosts"


@pytest.mark.asyncio
async def test_get_retried_write_not(monkeypatch):
    calls = []
    _patch(monkeypatch, [503, 200], calls)
    await GeneratedClient(UniFiClient("k", "c1")).request("GET", "/v1/hosts")
    assert len(calls) == 2
    calls.clear()
    _patch(monkeypatch, [503, 200], calls)
    with pytest.raises(UniFiError):
        await GeneratedClient(UniFiClient("k", "c1")).request("POST", "/proxy/network/integration/v1/sites/s/devices", json_body={})
    assert len(calls) == 1


def test_redact():
    assert redact([{"psk": "a", "ok": 1}]) == [{"psk": "[redacted]", "ok": 1}]


def test_redact_substring_secret_keys():
    from unifi_network_mcp.generated_client import redact

    out = redact({"userPassword": "p", "presharedKey": "k", "wpaPsk": "z", "name": "ok", "n": [{"clientSecret": "s"}]})
    assert out == {"userPassword": "[redacted]", "presharedKey": "[redacted]", "wpaPsk": "[redacted]", "name": "ok", "n": [{"clientSecret": "[redacted]"}]}


def test_redact_keeps_pagination_and_id_lists():
    from unifi_network_mcp.generated_client import redact

    out = redact({"nextToken": "n", "presharedKeyNetworkIds": ["a"], "accessToken": "t", "token": "t2"})
    assert out == {"nextToken": "n", "presharedKeyNetworkIds": ["a"], "accessToken": "[redacted]", "token": "[redacted]"}
