"""Local paging of list tools, page_size cap, and write outcomes through the generated client."""

import json

import httpx
import pytest

from halopsa_mcp import api
from halopsa_mcp.config import get_settings
from halopsa_mcp.credentials import Credentials
from halopsa_mcp.generated_client import GeneratedApiError, GeneratedClient
from halopsa_mcp.tools import generated, generated_rows

LOCAL = [
    {"py": "limit", "wire": "limit", "loc": "query", "type": "integer", "req": False, "desc": "Rows", "local": True},
    {"py": "offset", "wire": "offset", "loc": "query", "type": "integer", "req": False, "desc": "Skip", "local": True},
]
SIZED = [
    {"py": n, "wire": n, "loc": "query", "type": t, "req": False, "desc": n}
    for n, t in (("page_size", "integer"), ("page_no", "integer"), ("pageinate", "boolean"))
]


def op(params, method="GET", cls="read"):
    return {"name": "halopsa_x", "method": method, "path": "/X", "cls": cls, "params": params, "body": None, "summary": "x"}


def rows(n):
    return [{"id": i, "name": f"n{i}", "empty": "", "password": "x"} for i in range(n)]


def page(text):
    return json.loads(text)


def test_local_slice_and_next():
    out = page(generated_rows.shape(op(LOCAL), {}, rows(120)))
    assert [r["id"] for r in out["items"]] == list(range(50))
    assert out["page"] == {"returned": 50, "total": 120, "next": "Call again with offset=50."}
    assert "empty" not in out["items"][0] and "password" not in out["items"][0]


def test_local_offset_and_last_page():
    out = page(generated_rows.shape(op(LOCAL), {"offset": 100}, rows(120)))
    assert out["items"][0]["id"] == 100 and out["page"] == {"returned": 20, "total": 120}


def test_local_limit_clamped_and_wrapped_list():
    data = {"record_count": 90, "things": rows(90)}
    out = page(generated_rows.shape(op(LOCAL), {"limit": 500, "offset": 10}, data))
    assert out["page"]["returned"] == 50 and out["page"]["next"] == "Call again with offset=60."
    assert out["record_count"] == 90 and out["things"][0]["id"] == 10
    assert len(page(generated_rows.shape(op(LOCAL), {"limit": 5}, data))["things"]) == 5


def test_budget_keeps_output_bounded():
    big = [{"id": i, "t": "y" * 590, "u": "z" * 590, "v": "w" * 590} for i in range(50)]
    text = generated_rows.shape(op(LOCAL), {}, big)
    out = page(text)
    assert len(text) <= generated.MAX_CHARS and out["page"]["returned"] < 50 and "offset=" in out["page"]["next"]


def test_page_size_next_note():
    data = {"record_count": 130, "clients": rows(50)}
    out = page(generated_rows.shape(op(SIZED), {"page_size": 50, "page_no": 2, "pageinate": True}, data))
    assert out["page"]["total"] == 130 and "page_no=3" in out["page"]["next"] and "same page_size" in out["page"]["next"]
    last = {"record_count": 130, "clients": rows(30)}
    assert "next" not in page(generated_rows.shape(op(SIZED), {"page_size": 50, "page_no": 3, "pageinate": True}, last))["page"]


def test_unpaged_big_answer_points_to_paging():
    out = page(generated_rows.shape(op(SIZED), {}, {"clients": rows(80)}))
    assert out["page"]["returned"] == 50 and "pageinate=true" in out["page"]["next"]


def test_other_ops_untouched():
    assert generated_rows.shape(op([]), {}, rows(5)) is None


async def _run(params, kw, data):
    seen = []

    class Client:
        async def request(self, method, path, **kwargs):
            seen.append(kwargs.get("params"))
            return data

    fn = generated._build_fn(op(params), lambda: Client(), lambda n: True, shape=generated_rows.shape)
    return await fn(**kw), seen


async def test_local_params_are_not_sent():
    text, seen = await _run(LOCAL, {"limit": 5, "offset": 2}, rows(20))
    assert seen == [None] and page(text)["page"]["returned"] == 5


async def test_page_size_sent_but_local_absent():
    _, seen = await _run(SIZED, {"page_size": 20}, {"clients": []})
    assert seen == [{"page_size": 20}]


def _client(outcome, seen):
    def handler(request):
        if request.url.path.endswith("/auth/token"):
            return httpx.Response(200, json={"access_token": "t"})
        seen.append(request)
        if isinstance(outcome, int):
            return httpx.Response(outcome, json={"message": "Name is required"}, headers={"Retry-After": "0"})
        raise outcome("boom", request=request)

    return GeneratedClient(Credentials("id", "s", "acme"), get_settings(), httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(api.asyncio, "sleep", no_sleep)


async def _fail(outcome, method="POST"):
    seen = []
    with pytest.raises(GeneratedApiError) as caught:
        await _client(outcome, seen).request(method, "/Tickets", json_body={"a": 1})
    assert len(seen) == 1
    return caught.value


async def test_write_429_not_carried_out_and_retryable():
    err = await _fail(429)
    body = json.loads(err.to_envelope())["error"]
    assert body["retryable"] is True and body["http_status"] == 429 and err.refused is True
    assert "Not carried out" in body["message"] and "send it again" in body["message"]


@pytest.mark.parametrize("status", [400, 404, 409, 422])
async def test_write_4xx_keeps_vendor_reason(status):
    err = await _fail(status)
    body = json.loads(err.to_envelope())["error"]
    assert "Name is required" in body["message"] and body["retryable"] is False and err.refused is True
    assert "Could not confirm" not in body["message"]


@pytest.mark.parametrize("outcome", [408, 500, 502, 503, 301, httpx.ReadTimeout, httpx.RemoteProtocolError])
async def test_write_unclear_says_check_first(outcome):
    err = await _fail(outcome)
    body = json.loads(err.to_envelope())["error"]
    assert "may already have been carried out" in body["message"] and body["retryable"] is False and err.refused is False


async def test_page_size_clamped_on_the_wire():
    seen = []

    def handler(request):
        if request.url.path.endswith("/auth/token"):
            return httpx.Response(200, json={"access_token": "t"})
        seen.append(request)
        return httpx.Response(200, json={"record_count": 0, "clients": []})

    client = GeneratedClient(Credentials("id", "s", "acme"), get_settings(), httpx.MockTransport(handler))
    await client.request("GET", "/Client", params={"page_size": 100, "page_no": 1})
    assert seen[0].url.params["page_size"] == "50"
    await client.request("GET", "/Client", params={"page_size": 20})
    assert seen[1].url.params["page_size"] == "20"


def test_withheld_list_key_is_never_the_rows_or_emitted():
    data = {"customfields": [{"v": 1}, {"v": 2}, {"v": 3}], "clients": [{"id": 1}], "unit_cost": 5}
    for params in (LOCAL, SIZED):
        out = page(generated_rows.shape(op(params), {}, data))
        assert out["clients"] == [{"id": 1}] and "customfields" not in out and "unit_cost" not in out


def test_single_object_without_list_is_left_to_default():
    assert generated_rows.shape(op(LOCAL), {}, {"id": 1, "name": "x"}) is None
    assert generated_rows.shape(op(LOCAL), {}, {"customfields": [{"v": 1}], "id": 1}) is None  # only a withheld list: default render drops it
    assert generated_rows.shape(op(LOCAL), {}, "text") is None


def test_dict_with_list_keeps_other_fields_and_empty_list_is_sane():
    out = page(generated_rows.shape(op(LOCAL), {}, {"record_count": 0, "things": []}))
    assert out["things"] == [] and out["record_count"] == 0 and out["page"]["returned"] == 0
