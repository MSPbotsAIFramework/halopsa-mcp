# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""How a long list answer is cut so that the caller can go on.

Lists without an upstream page parameter carry local ``limit``/``offset`` params (never sent on the wire) and are
sliced here. Lists with ``page_size`` are capped upstream (see ``generated_client``) and told how to get the next page.
"""

import json
from typing import Any

from . import generated as g

MAX_ROWS = g.MAX_ITEMS  # rows per call, also the cap for the upstream page_size
BUDGET = g.MAX_CHARS - 1000  # room for the paging note


def _fit(rows: list[Any], other: dict[str, Any], reveal: bool = False) -> list[Any]:
    """The first rows that fit in one answer (at least one)."""
    out: list[Any] = []
    size = len(json.dumps(other, ensure_ascii=False))
    for row in rows:
        row = g.slim(row, 1, strict=not reveal, cap=not reveal)
        if row is None:
            row = {}
        length = len(json.dumps(row, ensure_ascii=False, separators=(",", ":"))) + 1
        if not out and size + length > BUDGET:  # one row alone is too long: keep a short form so that paging goes on
            row = {"_too_long": "This row is too long to show."} if isinstance(row, dict) else str(row)[: g.MAX_STR]
            length = len(json.dumps(row, ensure_ascii=False)) + 1
        size += length
        if size > BUDGET:
            break
        out.append(row)
    return out


def _int(v: Any, default: int) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else default


def _held(key: Any, reveal: bool = False) -> bool:
    low = str(key).lower()
    if reveal:  # secret-returning tools show everything
        return False
    return low in g.DROP_FIELDS or bool(g.DROP_PATTERN.search(low))


def _keep_fx(o: Any) -> Any:
    """Rename the ``rate`` of CurrencyHistory rows ({id, cid, enddate, rate}) to ``exchange_rate``, which slim keeps.

    Other ``rate`` fields (charge, expense, budget rates) stay dropped.
    """
    if isinstance(o, list):
        return [_keep_fx(x) for x in o]
    if isinstance(o, dict):
        out = {k: _keep_fx(v) for k, v in o.items()}
        if "rate" in out and "cid" in out and "enddate" in out and "exchange_rate" not in out:
            out["exchange_rate"] = out.pop("rate")
        return out
    return o


def shape(op: dict[str, Any], kw: dict[str, Any], data: Any) -> str | None:
    """The answer of a list tool with the way to the next page; ``None`` leaves it to the default."""
    reveal = op.get("name") in g.SECRET_TOOLS
    if "/Currency" in op["path"]:
        data = _keep_fx(data)
    names = {p["py"] for p in op["params"]}
    local = any(p["py"] == "offset" and p.get("local") for p in op["params"])
    upstream = "page_size" in names
    if not (local or upstream):
        return g.render(data, strict=not reveal, cap=not reveal) if "/Currency" in op["path"] or reveal else None
    if isinstance(data, list):
        key, rows, other = None, data, {}
    elif isinstance(data, dict):
        key = max((k for k, v in data.items() if isinstance(v, list) and not _held(k, reveal)), key=lambda k: len(data[k]), default=None)
        if key is None:
            return None
        rows = data[key]
        other = {k: g.slim(v, 1, strict=not reveal, cap=not reveal) for k, v in data.items() if k != key and not _held(k, reveal)}
    else:
        return None
    other = {k: v for k, v in other.items() if v not in (None, "", [], {})}
    page: dict[str, Any] = {}
    if local:
        limit = min(max(_int(kw.get("limit"), MAX_ROWS), 1), MAX_ROWS)
        start = max(_int(kw.get("offset"), 0), 0)
        total = len(rows)
        kept = _fit(rows[start : start + limit], other, reveal)
        page = {"returned": len(kept), "total": total}
        if start + len(kept) < total:
            page["next"] = f"Call again with offset={start + len(kept)}."
    else:
        size = min(_int(kw.get("page_size"), MAX_ROWS), MAX_ROWS)
        pn = "pageno" if "pageno" in names and "page_no" not in names else "page_no"
        number = max(_int(kw.get(pn), 1), 1)
        paged = kw.get("pageinate") is True or kw.get("page_size") is not None
        total = other.get("record_count")
        total = total if isinstance(total, int) and not isinstance(total, bool) else None
        ignored = paged and len(rows) > size  # HaloPSA sent more rows than the page: slice the page here
        everything = rows
        if ignored:
            total = len(rows)
            rows = rows[(number - 1) * size : number * size]
        else:
            rows = rows[:MAX_ROWS]
        kept = _fit(rows, other, reveal)
        page = {"returned": len(kept)}
        if total is not None:
            page["total"] = total
        if len(kept) < len(rows):
            page["next"] = (
                f"Some rows were cut for length. Call again with pageinate=true, page_size={max(len(kept), 1)} and "
                f"{pn}={number if paged else 1}, then {pn}+1 for the rest."
            )
        elif paged and (len(rows) >= size or (total is not None and (number - 1) * size + len(rows) < total)):
            page["next"] = f"Call again with {pn}={number + 1} and the same page_size (at most {MAX_ROWS})."
        elif not paged and (total is None or total > len(rows)) and len(everything) > MAX_ROWS:
            page["next"] = f"Call again with pageinate=true, page_size={MAX_ROWS} and {pn}=2."
    body = {key or "items": kept, **other, "page": page}
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))
