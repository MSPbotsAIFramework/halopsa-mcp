# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""PRD-22108: date_from on the users, clients and sites lists (incremental contact sync)."""

import httpx
import pytest

from conftest import API, TOKEN_URL

pytestmark = pytest.mark.usefixtures("creds")

CURSOR = "2026-12-02T06:00:00Z"
ROUTES = (
    ("halopsa_users_search", "/Users", "users", {"include_inactive": True, "include_details": True}),
    ("halopsa_clients_list", "/Client", "clients", {"inactive": True}),
    ("halopsa_sites_list", "/Site", "sites", {}),
)


@pytest.fixture(autouse=True)
def token_route(respx_mock):
    return respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "t"}))


@pytest.mark.parametrize(("tool", "path", "key", "extra"), ROUTES)
async def test_date_from_becomes_the_halopsa_date_filter(respx_mock, call, tool, path, key, extra):
    route = respx_mock.get(f"{API}{path}").mock(
        return_value=httpx.Response(200, json={"record_count": 1, key: [{"id": 1, "lastmodified": CURSOR}]})
    )
    out = await call(tool, date_from=CURSOR, **extra)
    params = route.calls.last.request.url.params
    assert params["datesearch"] == "lastmodified"
    assert params["startdate"] == CURSOR
    assert out["items"][0]["last_modified"] == CURSOR


@pytest.mark.parametrize(("tool", "path", "key", "extra"), ROUTES)
async def test_without_date_from_the_request_is_unchanged(respx_mock, call, tool, path, key, extra):
    route = respx_mock.get(f"{API}{path}").mock(return_value=httpx.Response(200, json={"record_count": 0, key: []}))
    await call(tool, **extra)
    params = route.calls.last.request.url.params
    assert "datesearch" not in params
    assert "startdate" not in params


@pytest.mark.parametrize(("tool", "path", "key", "extra"), ROUTES)
async def test_a_bad_date_from_is_an_input_error_and_sends_nothing(respx_mock, call, tool, path, key, extra):
    route = respx_mock.get(f"{API}{path}").mock(return_value=httpx.Response(200, json={key: []}))
    out = await call(tool, date_from="yesterday", **extra)
    assert not route.called
    assert "date_from" in str(out)
