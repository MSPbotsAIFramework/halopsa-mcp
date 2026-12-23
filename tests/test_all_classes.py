"""Restricted reads, writes, deletes and secret-returning tools are registered, behind the same single switch."""

import json
import re

import httpx
import pytest

import test_generated as tg
from halopsa_mcp.tools import generated as G
from halopsa_mcp.tools import generated_notes as N
from halopsa_mcp.tools import generated_rows
from halopsa_mcp.tools.generated_ops import OPS

BY = {o["name"]: o for o in OPS}
_SHAPED = tg.FastMCP("shaped")  # as server.py registers them: with the paging shape
G.register(_SHAPED, tg.FACTORY, check_grant=lambda n: True, shape=generated_rows.shape)
SECRET_LINE = "Returns a password / secret in plain text"
WRITES = [o for o in OPS if o["cls"] in ("write", "high_risk")]


def _one(cls, method=None):
    return next(
        o
        for o in OPS
        if o["cls"] == cls
        and (method is None or o["method"] == method)
        and not any(p["req"] for p in o["params"])
        and not (o["body"] or {}).get("req")
    )


def test_missing_spec_operations_are_present():
    for n in (
        "halopsa_get_attachment_document_by_id",
        "halopsa_delete_attachment_image_by_id",
        "halopsa_save_login_token",
        "halopsa_list_device_flow",
        "halopsa_save_report_createpdf",
        "halopsa_save_invoice_pdf_by_id",
        "halopsa_get_health",
    ):
        assert n in BY, n
    assert len(OPS) == 1674 and len({o["name"] for o in OPS}) == 1674


def test_every_tool_has_a_summary_and_clean_text():
    for o in OPS:
        assert o["summary"].strip().endswith("."), o["name"]
        assert not re.search(r"<br|Use this to|Requires authentication", o["summary"]), o["name"]


def test_secret_tools_are_labelled_and_only_they():
    assert N.SECRET_TOOLS == {o["name"] for o in OPS if o["summary"].startswith(SECRET_LINE)}
    assert "halopsa_get_license_info_password" in N.SECRET_TOOLS and "halopsa_save_login_token" in N.SECRET_TOOLS
    assert not {n for n in N.SECRET_TOOLS if BY[n]["cls"] == "read"}


@pytest.mark.asyncio
async def test_password_only_in_the_secret_tool():
    payload = {
        "id": 3,
        "name": "n",
        "password": "PW-1",
        "client_secret": "SEC-2",
        "api_key": "KEY-3",
        "email": "a@b.c",
        "cost": 9,
        "customfields": [{"name": "x", "value": "CF"}],
    }
    secret = BY["halopsa_get_license_info_password"]
    plain = BY["halopsa_get_client_by_id"]
    assert plain["name"] not in N.SECRET_TOOLS
    app = tg._app()
    for op, shown in ((secret, True), (plain, False)):
        with tg.respx.mock(assert_all_called=True) as mock:
            mock.route(method="GET", path=tg._expected_path(op)).mock(return_value=httpx.Response(200, json=payload))
            out = tg._text(await app.call_tool(op["name"], tg._args(op)))
        assert ("PW-1" in out and "SEC-2" in out and "KEY-3" in out) is shown, op["name"]
        if not shown:
            assert "a@b.c" not in out and '"cost"' not in out and "CF" not in out  # plain tools withhold everything sensitive


@pytest.mark.asyncio
async def test_secret_tool_returns_long_token_whole():
    op = BY["halopsa_get_license_info_password"]
    token = "T" * 5000
    app = tg._app()
    with tg.respx.mock(assert_all_called=True) as mock:
        mock.route(method="GET", path=tg._expected_path(op)).mock(return_value=httpx.Response(200, json={"password": token}))
        out = tg._text(await app.call_tool(op["name"], tg._args(op)))
    assert token in out
    assert "Returns a password / secret in plain text" in app._tool_manager.get_tool(op["name"]).description.split(".")[0] + "."


@pytest.mark.asyncio
async def test_secret_list_pages_and_reveals():
    op = BY["halopsa_list_key_vault"]
    rows = [{"id": i, "secret": f"S{i}"} for i in range(60)]
    app = _SHAPED
    with tg.respx.mock(assert_all_called=True) as mock:
        mock.route(method="GET", path=tg._expected_path(op)).mock(return_value=httpx.Response(200, json=rows))
        out = json.loads(tg._text(await app.call_tool(op["name"], {"limit": 3, "offset": 1})))
    assert [r["secret"] for r in out["items"]] == ["S1", "S2", "S3"] and out["page"][
        "next"
    ] == "Call again with offset=4."


@pytest.mark.asyncio
async def test_plain_tool_withholds_secret_values_in_pairs():
    out = json.loads(G.render({"x": [{"name": "Admin Password", "value": "PW"}]}))
    assert out == {"x": [{"name": "Admin Password"}]}
    out = json.loads(G.render({"x": [{"name": "Admin Password", "value": "PW"}]}, strict=False, cap=False))
    assert out == {"x": [{"name": "Admin Password", "value": "PW"}]}


def test_descriptions_and_annotations_of_changing_tools():
    app = tg._app()
    for o in WRITES:
        tool = app._tool_manager.get_tool(o["name"])
        assert tool.meta["requiresExplicitGrant"] is True
        assert tool.annotations.readOnlyHint is False
        if o["method"] == "DELETE":
            assert tool.annotations.destructiveHint is True and tool.annotations.idempotentHint is True
            assert "cannot be undone" in tool.description
        if o["name"] in N.OVERWRITES:
            assert "overwrites" in tool.description
        assert "[not yet tested with a live account]" in tool.description
        assert "confirm" not in tool.parameters["properties"]


def test_restricted_reads_describe_sensitive_content():
    app = tg._app()
    for o in [x for x in OPS if x["cls"] == "restricted_read"][:40]:
        d = app._tool_manager.get_tool(o["name"]).description
        assert "[sensitive data:" in d and "[not yet tested" in d
        assert ("secrets withheld" in d) is (o["name"] not in N.SECRET_TOOLS)


def test_withheld_value_probes_are_not_offered():
    gone = re.compile(
        r"^(third_party_field|third_party_id|order(desc)?[2-5]?|includecriteriainfo|showcounts|getreporttoken|username|email"
        r"|include_custom_fields|token|passphrase|search_phonenumbers|search_oppemailaddress)$"
    )
    for o in OPS:
        if o["cls"] in ("read", "restricted_read"):
            assert not [p["py"] for p in o["params"] if gone.match(p["py"])], o["name"]


def test_restricted_lists_page_locally():
    lists = [
        o
        for o in OPS
        if o["cls"] == "restricted_read"
        and o["name"].startswith("halopsa_list_")
        and not any(p["loc"] == "path" for p in o["params"])
    ]
    for o in lists:
        names = {p["py"] for p in o["params"]}
        assert {"page_size", "page_no"} <= names or {"limit", "offset"} <= names, o["name"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,known", [(429, "not"), (400, "reason"), (500, "unknown"), (503, "unknown"), (301, "unknown")]
)
async def test_changes_are_sent_once_and_worded(status, known):
    op = _one("write", "POST")
    app = tg._app()
    with tg.respx.mock(assert_all_called=True) as mock:
        route = mock.route(method="POST", path=tg._expected_path(op)).mock(
            return_value=httpx.Response(status, json={"message": "bad field"})
        )
        env = json.loads(tg._text(await app.call_tool(op["name"], tg._args(op))))["error"]
        assert route.call_count == 1
    if known == "not":
        assert env["retryable"] is True and "Not carried out" in env["message"]
    elif known == "reason":
        assert env["retryable"] is False and "bad field" in env["message"]
    else:
        assert env["retryable"] is False and "may already have been carried out" in env["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("content", [b"", b"[]", b"{}", b"<html>"])
async def test_blank_or_odd_200_to_a_change_is_unknown(content):
    op = _one("high_risk", "POST")
    app = tg._app()
    with tg.respx.mock(assert_all_called=True) as mock:
        mock.route(method="POST", path=tg._expected_path(op)).mock(return_value=httpx.Response(200, content=content))
        env = json.loads(tg._text(await app.call_tool(op["name"], tg._args(op))))["error"]
    assert env["retryable"] is False and "may already have been carried out" in env["message"]


@pytest.mark.asyncio
async def test_delete_204_is_success():
    op = next(o for o in OPS if o["method"] == "DELETE")
    app = tg._app()
    with tg.respx.mock(assert_all_called=True) as mock:
        mock.route(method="DELETE", path=tg._expected_path(op)).mock(return_value=httpx.Response(204))
        assert json.loads(tg._text(await app.call_tool(op["name"], tg._args(op)))) == {"ok": True}


@pytest.mark.asyncio
async def test_file_answers_are_described_not_returned():
    op = BY["halopsa_get_attachment_document_by_id"]
    app = tg._app()
    with tg.respx.mock(assert_all_called=True) as mock:
        mock.route(method="GET", path=tg._expected_path(op)).mock(
            return_value=httpx.Response(
                200, content=b"%PDF-1.4 SECRETBYTES", headers={"content-type": "application/pdf"}
            )
        )
        out = json.loads(tg._text(await app.call_tool(op["name"], tg._args(op))))
    assert out["size_bytes"] == 20 and out["content_type"] == "application/pdf" and "SECRETBYTES" not in json.dumps(out)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    [
        "halopsa_list_dashboard_links_repository",
        "halopsa_list_meter_reading",
        "halopsa_list_release",
        "halopsa_list_service_status",
    ],
)
async def test_lists_that_ignore_paging_can_still_be_read_to_the_end(name):
    op = BY[name]
    rows = [{"id": i} for i in range(137)]
    app = _SHAPED
    seen = []
    page = 1
    while page:
        with tg.respx.mock(assert_all_called=True) as mock:
            mock.route(method="GET", path=tg._expected_path(op)).mock(return_value=httpx.Response(200, json=rows))
            out = json.loads(tg._text(await app.call_tool(name, {"pageinate": True, "page_size": 50, "page_no": page})))
        seen += [r["id"] for r in out["items"]]
        page = page + 1 if "next" in out["page"] else 0
    assert seen == list(range(137))
    with tg.respx.mock(assert_all_called=True) as mock:
        mock.route(method="GET", path=tg._expected_path(op)).mock(return_value=httpx.Response(200, json=rows))
        out = json.loads(tg._text(await app.call_tool(name, {})))
    assert len(out["items"]) == 50 and "page_no=2" in out["page"]["next"]


def test_every_get_without_paging_takes_limit_and_offset():
    for o in OPS:
        if o["cls"] in ("read", "restricted_read") and o["method"] == "GET" and not o["name"].startswith("halopsa_get_health"):
            names = {p["py"] for p in o["params"]}
            if not any(p["loc"] == "path" for p in o["params"]):
                assert "page_size" in names or {"limit", "offset"} <= names, o["name"]


@pytest.mark.asyncio
async def test_file_content_never_leaves_in_json_or_binary():
    op = BY["halopsa_get_attachment_document_by_id"]
    app = tg._app()
    with tg.respx.mock(assert_all_called=True) as mock:
        mock.route(method="GET", path=tg._expected_path(op)).mock(
            return_value=httpx.Response(200, json={"id": 1, "data_base64": "QUJD" * 400}))
        out = tg._text(await app.call_tool(op["name"], tg._args(op)))
    assert "QUJD" not in out
    op = BY["halopsa_get_attachment_by_id"]
    with tg.respx.mock(assert_all_called=True) as mock:
        mock.route(method="GET", path=tg._expected_path(op)).mock(
            return_value=httpx.Response(200, content=b"\x89PNG", headers={"content-type": "image/png"}))
        out = json.loads(tg._text(await app.call_tool(op["name"], tg._args(op))))
    assert out["size_bytes"] == 4 and out["content_type"] == "image/png"


def test_null_and_text_write_answers_are_unknown():
    from halopsa_mcp import api

    assert api._blank(None)
    assert api._blank([{}]) and not api._blank({"id": 1})
