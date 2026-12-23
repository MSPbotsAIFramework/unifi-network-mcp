"""Vendor rules for the generated tools: voucher codes stay out, and list answers say how to fetch the next page."""
import json
import re
from typing import Any

from . import generated as G

_VOUCHER_OPS = frozenset(o["name"] for o in G.OPS if "voucher" in o["name"])
_CODE = re.compile(r"(?<![A-Za-z0-9_])code(?![A-Za-z0-9_])", re.IGNORECASE)
_FILTER_BLOCK = "Voucher codes are withheld by this server, so a filter may not use the voucher code. Filter on id, createdAt or name."


def _strip_code(o: Any) -> Any:
    if isinstance(o, dict):
        return {k: _strip_code(v) for k, v in o.items() if str(k).lower() != "code"}
    if isinstance(o, list):
        return [_strip_code(v) for v in o]
    return o


async def guard(op: dict, args: dict, client: Any) -> str | None:
    """Runs before any vendor call (ops marked g): a voucher filter may not name the code."""
    if op["name"] in _VOUCHER_OPS:
        text = args.get("filter")
        if isinstance(text, str) and _CODE.search(text):
            return G.error_envelope("invalid_argument", _FILTER_BLOCK)
    return None


def shape(op: dict, kw: dict, data: Any) -> str | None:
    if op["name"] in _VOUCHER_OPS:
        data = _strip_code(data)
    if op["method"] != "GET" and op["cls"] != "restricted_read":
        return G.render(data) if op["name"] in _VOUCHER_OPS else None
    if not isinstance(data, dict):
        return G.render(data) if op["name"] in _VOUCHER_OPS else None
    out = json.loads(G.render(data))
    rows = data.get("data")
    cut = (out.get("truncated") is True and "partial" in out) or (isinstance(rows, list) and len(rows) > G.MAX_ITEMS)
    notes = []
    if cut:
        notes.append("This page was cut to fit. Repeat the same call with a smaller limit (for example 25) to see every row.")
    total, off = data.get("totalCount"), data.get("offset")
    got = data.get("count", len(rows) if isinstance(rows, list) else 0)
    if isinstance(total, int) and isinstance(off, int) and isinstance(got, int) and off + got < total:
        notes.append(f"More rows exist ({total} in all). For the next page repeat the same call with offset={off + got}.")
    token = data.get("nextToken")
    if isinstance(token, str) and token:
        notes.append(f"More rows exist. For the next page repeat the same call with next_token={token}.")
    if notes and isinstance(out, dict):
        out["paging"] = " ".join(notes)
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))
