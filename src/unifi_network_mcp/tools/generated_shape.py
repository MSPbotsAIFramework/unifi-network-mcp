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
        return {k: _strip_code(v) for k, v in o.items() if not re.fullmatch(r"(voucher_?)?code", str(k), re.I)}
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
    voucher = op["name"] in _VOUCHER_OPS
    params = frozenset(p["py"] for p in op["params"])
    if op["method"] != "GET" and op["cls"] != "restricted_read":
        return G.render(data, params) if voucher else None
    if not isinstance(data, dict):
        return G.render(data, params) if voucher else None
    out = json.loads(G.render(data, params))
    rows = data.get("data")
    by_size = out.get("truncated") is True and "partial" in out
    by_count = isinstance(rows, list) and len(rows) > G.MAX_ITEMS
    notes = []
    total, off = data.get("totalCount"), data.get("offset")
    got = data.get("count", len(rows) if isinstance(rows, list) else 0)
    if by_count and isinstance(off, int):
        notes.append(f"Only the first {G.MAX_ITEMS} rows of this page are shown. For the rest repeat the call with offset={off + G.MAX_ITEMS} (keep the same limit, or use limit={G.MAX_ITEMS} or less).")
    elif by_size or by_count:
        notes.append("This page was cut to fit; repeat the call with a smaller limit (for example 25) and step through it with offset.")
    elif isinstance(total, int) and isinstance(off, int) and isinstance(got, int) and off + got < total:
        notes.append(f"More rows exist ({total} in all). For the next page repeat the same call with offset={off + got}.")
    token = data.get("nextToken")
    if isinstance(token, str) and token and not (by_size or by_count):
        notes.append(f"More rows exist. For the next page repeat the same call with next_token={token}.")
    elif isinstance(token, str) and token:
        notes.append("Rows beyond this page exist; narrow the query or use a smaller page size to see this page in full first.")
    if notes and isinstance(out, dict):
        out["paging"] = " ".join(notes)
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))
