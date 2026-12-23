# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""Generated tools shipped switched off, over HTTP as a gateway or the Context Engine calls this server."""
import json
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from halopsa_mcp.config import Settings
from halopsa_mcp.server import create_app
from halopsa_mcp.tools import explicit
from halopsa_mcp.tools.generated_ops import OPS

OPEN = {explicit.HEADER: "1"}
CREDS = {
    "X-Halo-Client-Id": "id",
    "X-Halo-Client-Secret": "secret",
    "X-Halo-Tenant": "example",
    "Accept": "application/json, text/event-stream",
}
# tools/list of the server as committed before the switch (4117822, generated tools not registered), captured from that source
BEFORE = json.loads((Path(__file__).parent / "fixtures" / "tools_list_before_explicit.json").read_text())
READS = {op["name"] for op in OPS if op["cls"] == "read"}
ALL = {op["name"] for op in OPS}


def _rpc_client(app, sent):
    def call(method, params=None, headers=None):
        r = app.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
            headers={**CREDS, **(headers or {})},
        )
        assert r.status_code == 200, r.text
        return r.json()["result"]

    call.sent = sent
    return call


@pytest.fixture
def rpc(monkeypatch):
    sent = []

    async def send(client, request, **kw):
        sent.append(request)
        if request.url.path.endswith("/auth/token"):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600}, request=request)
        return httpx.Response(200, json={"id": 1}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    with TestClient(create_app(Settings(max_retries=0, call_budget_seconds=10), check_grant=explicit.opened)) as app:
        yield _rpc_client(app, sent)


def tools(result):
    return {t["name"]: t for t in result["tools"]}


def test_listed_only_with_the_header(rpc):
    original = {t["name"]: t for t in BEFORE}
    plain = tools(rpc("tools/list"))
    assert plain == original  # without the header the list is exactly what it was
    after = tools(rpc("tools/list", headers=OPEN))
    new = set(after) - set(plain)
    assert new == ALL
    assert READS < ALL
    assert all(after[n]["_meta"][explicit.MARK] is True for n in new)
    assert {n: after[n] for n in plain} == plain  # the tools in use are listed exactly as before


def test_a_generated_tool_is_refused_without_the_header(rpc):
    name = next(op["name"] for op in OPS if op["cls"] == "read" and op["method"] == "GET" and not any(p["req"] for p in op["params"]))
    refused = rpc("tools/call", {"name": name, "arguments": {}})
    assert refused["isError"] and "Unknown tool" in refused["content"][0]["text"]
    assert not rpc.sent  # nothing reached the vendor, not even the token request
    ok = rpc("tools/call", {"name": name, "arguments": {}}, OPEN)
    assert not ok.get("isError")
    assert any(r.url.path.endswith("/auth/token") for r in rpc.sent) and len(rpc.sent) == 2


@pytest.mark.parametrize("cls", ["read", "write", "high_risk", "restricted_read"])
def test_every_class_is_closed_without_the_header_and_open_with_it(rpc, cls):
    ops = [op for op in OPS if op["cls"] == cls]
    assert ops
    assert not {op["name"] for op in ops} & set(tools(rpc("tools/list")))
    listed = tools(rpc("tools/list", headers=OPEN))
    assert {op["name"] for op in ops} <= set(listed)
    for op in ops[:30]:
        assert rpc("tools/call", {"name": op["name"], "arguments": {}})["isError"]
    assert not rpc.sent  # nothing reached the vendor, not even the token request
    op = next(o for o in ops if not any(p["req"] for p in o["params"]) and not (o["body"] or {}).get("req"))
    ok = rpc("tools/call", {"name": op["name"], "arguments": {}}, OPEN)
    assert not ok.get("isError")
    assert rpc.sent


def test_no_tool_has_a_second_switch():
    for op in OPS:
        assert "confirm" not in {p["py"] for p in op["params"]}, op["name"]


def test_the_list_with_the_header_stays_under_one_megabyte(rpc):
    result = rpc("tools/list", headers=OPEN)
    assert len(result["tools"]) == len(BEFORE) + len(OPS)
    assert len(json.dumps(result, separators=(",", ":"))) < 1_048_576
