# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""PRD-22108: HaloPSA ignores date filters on the list calls, so the list tools take no ``date_from``;
users echo ``lastupdate`` as ``last_updated`` for the platform's 15-minute contact sync."""

import httpx
import pytest

from conftest import API, TOKEN_URL

pytestmark = pytest.mark.usefixtures("creds")

TOOLS = (
    ("halopsa_users_search", "/Users", "users", {"include_inactive": True, "include_details": True}),
    ("halopsa_clients_list", "/Client", "clients", {"inactive": True}),
    ("halopsa_sites_list", "/Site", "sites", {}),
)


@pytest.fixture(autouse=True)
def token_route(respx_mock):
    return respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "t"}))


@pytest.mark.parametrize(("tool", "path", "key", "extra"), TOOLS)
async def test_list_tools_have_no_date_from_and_send_no_date_filter(respx_mock, mcp, call, tool, path, key, extra):
    listed = {t.name: t for t in await mcp.list_tools()}
    assert "date_from" not in listed[tool].inputSchema["properties"]
    route = respx_mock.get(f"{API}{path}").mock(
        return_value=httpx.Response(200, json={"record_count": 1, key: [{"id": 1}]})
    )
    await call(tool, **extra)
    params = route.calls.last.request.url.params
    assert "datesearch" not in params
    assert "startdate" not in params


async def test_users_echo_lastupdate_as_last_updated(respx_mock, call):
    respx_mock.get(f"{API}/Users").mock(
        return_value=httpx.Response(
            200,
            json={"record_count": 2, "users": [{"id": 1, "lastupdate": "2026-12-03T09:15:00"}, {"id": 2}]},
        )
    )
    out = await call("halopsa_users_search", include_details=True)
    assert out["items"][0]["last_updated"] == "2026-12-03T09:15:00"
    assert "last_updated" not in out["items"][1]
