# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""Single-row detail reads bounded by the original list page."""

from typing import Annotated

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from .. import _json, api
from ..config import Settings
from ._common import READ, Offset, ToolInputError, run, window
from .lookups import FIELDS, _active, _fit, _project

Id = Annotated[int, Field(strict=True, ge=1, le=2147483647, description="Numeric ID from the list.")]
Size = Annotated[int, Field(ge=1, le=50, description="Rows on the source page.")]


async def _get(settings, path, table, key, size, offset):
    async def handler(client: api.HaloClient):
        fields = ("id", "name")
        if table in FIELDS:
            params = {"type": "ticket"} if table == "statuses" else {}
            rows = api.rows(
                await client.get(path, params), {"statuses": "", "ticket_types": "tickettypes"}.get(table, table)
            )
            projected = [_project(table, r) for r in rows if _active(r)]
            first = offset or 0
            page = window(projected, size, first)
            page = _fit({table: page})[table]
            fields = FIELDS[table]
        else:
            page = window(api.rows(await client.get(path), table), size, offset)
        if len(_json.compact(page)) > _json.MAX_CHARS:
            raise ToolInputError("Reduce limit to obtain a complete page.")
        for row in page["items"]:
            if type(row.get("id")) is not int or row["id"] != key:
                continue
            detail = api.first(await client.get(f"{path}/{key}"))
            if type(detail.get("id")) is not int or detail["id"] != key or not _active(detail):
                break
            return {
                k: detail[k]
                for k in fields
                if k in detail
                and k in row
                and type(detail[k]) in (str, int)
                and type(row[k]) is type(detail[k])
                and row[k] == detail[k]
            }
        raise ToolInputError("Record unavailable on the specified page.")

    return await run(settings, handler)


def register(mcp: FastMCP, settings: Settings) -> None:

    @mcp.tool(
        name="halopsa_teams_get",
        description="Read a visible Team summary matching the selected list page.",
        annotations=READ,
        structured_output=False,
        meta={"category": "teams", "tags": ["summary"], "requiresExplicitGrant": False},
    )
    async def halopsa_teams_get(id: Id, limit: Size = 20, offset: Offset = None) -> str:
        return await _get(settings, "/Team", "teams", id, limit, offset)

    @mcp.tool(
        name="halopsa_asset_types_get",
        description="Read a visible AssetType summary matching the selected list page.",
        annotations=READ,
        structured_output=False,
        meta={"category": "asset_types", "tags": ["summary"], "requiresExplicitGrant": False},
    )
    async def halopsa_asset_types_get(id: Id, limit: Size = 20, offset: Offset = None) -> str:
        return await _get(settings, "/AssetType", "assettypes", id, limit, offset)

    @mcp.tool(
        name="halopsa_ticket_types_get",
        description="Read a visible TicketType summary matching the selected list page.",
        annotations=READ,
        structured_output=False,
        meta={"category": "ticket_types", "tags": ["summary"], "requiresExplicitGrant": False},
    )
    async def halopsa_ticket_types_get(id: Id, limit: Size = 20, offset: Offset = None) -> str:
        return await _get(settings, "/TicketType", "ticket_types", id, limit, offset)

    @mcp.tool(
        name="halopsa_statuses_get",
        description="Read a visible Status summary matching the selected list page.",
        annotations=READ,
        structured_output=False,
        meta={"category": "statuses", "tags": ["summary"], "requiresExplicitGrant": False},
    )
    async def halopsa_statuses_get(id: Id, limit: Size = 20, offset: Offset = None) -> str:
        return await _get(settings, "/Status", "statuses", id, limit, offset)

    @mcp.tool(
        name="halopsa_categories_get",
        description="Read a visible Category summary matching the selected list page.",
        annotations=READ,
        structured_output=False,
        meta={"category": "categories", "tags": ["summary"], "requiresExplicitGrant": False},
    )
    async def halopsa_categories_get(id: Id, limit: Size = 20, offset: Offset = None) -> str:
        return await _get(settings, "/Category", "categories", id, limit, offset)
