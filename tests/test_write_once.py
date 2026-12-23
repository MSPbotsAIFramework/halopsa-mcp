"""A change is sent to the vendor once, and an unclear outcome is reported as such (T-862, T-866)."""

import httpx
import pytest

from halopsa_mcp import api
from halopsa_mcp.config import get_settings
from halopsa_mcp.credentials import Credentials

WRITES = ["POST", "DELETE"]
SENT = [httpx.ReadTimeout, httpx.WriteTimeout, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError]
NOT_SENT = [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout]
HTML = {"content-type": "text/html"}


@pytest.fixture
def upstream(monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(api.asyncio, "sleep", no_sleep)
    seen = []

    def client(outcome):
        def handler(request):
            if request.url.path.endswith("/auth/token"):
                return httpx.Response(200, json={"access_token": "t"})
            seen.append(request)
            if isinstance(outcome, httpx.Response):
                return outcome
            if isinstance(outcome, int):
                headers = {"Retry-After": "0", "Location": "https://elsewhere.example/x"}
                return httpx.Response(outcome, text="vendor says no", headers=headers)
            raise outcome("boom", request=request)

        return api.HaloClient(Credentials("id", "s", "acme"), get_settings(), httpx.MockTransport(handler))

    client.seen = seen
    return client


async def failure(client, method, path="/Tickets", **kw):
    async with client:
        with pytest.raises(api.ApiError) as caught:
            await client.request(method, path, **kw)
    return caught.value


@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("outcome", [301, 302, 307, 308, 408, 500, 502, 503, 504, *SENT])
async def test_unclear_write_is_sent_once_and_says_so(upstream, outcome, write):
    error = await failure(upstream(outcome), write, body={"a": 1})
    assert len(upstream.seen) == 1
    assert error.retryable is False
    assert "may already have been carried out" in error.message and "do not run it again" in error.message


@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("answer", [(b"", {}), (b"  ", {}), (b"<html>login</html>", HTML), (b"OK", {})])
async def test_write_answered_without_a_record_is_not_a_success(upstream, answer, write):
    content, headers = answer
    error = await failure(upstream(httpx.Response(200, content=content, headers=headers)), write, body={"a": 1})
    assert len(upstream.seen) == 1
    assert error.retryable is False and "may already have been carried out" in error.message


@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("outcome", [400, 401, 403, 404, 409, 422, 429, *NOT_SENT])
async def test_refused_or_never_sent_is_not_called_unclear(upstream, outcome, write):
    error = await failure(upstream(outcome), write, body={"a": 1})
    assert len(upstream.seen) == 1
    assert error.retryable is (outcome == 429)  # 429: not carried out, can be sent again
    assert "may already" not in error.message


@pytest.mark.parametrize("outcome", [429, 503, httpx.ReadTimeout])
async def test_reads_are_still_retried(upstream, outcome):
    error = await failure(upstream(outcome), "GET")
    assert len(upstream.seen) == get_settings().max_retries + 1
    assert error.retryable is True


async def test_redirected_read_is_an_error(upstream):
    error = await failure(upstream(302), "GET")
    assert len(upstream.seen) == 1 and error.retryable is False


async def test_no_content_is_a_success(upstream):
    async with upstream(httpx.Response(204)) as client:
        assert await client.request(WRITES[-1], "/Tickets") is None


async def test_get_that_changes_state_is_sent_once(upstream):
    error = await failure(upstream(503), "GET", idempotent=False)
    assert len(upstream.seen) == 1 and "may already have been carried out" in error.message


@pytest.mark.asyncio
async def test_null_200_and_text_file_write_are_unknown(upstream):
    for resp in (httpx.Response(200, text="null", headers={"content-type": "application/json"}),
                 httpx.Response(200, text="<html>", headers=HTML)):
        err = await failure(upstream(resp), "POST", "/Attachment", raw=True, body={"a": 1})
        assert "may already have been carried out" in str(err) and err.retryable is False


@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("headers", [{}, {"content-type": "application/octet-stream"}, {"content-type": "text/plain"}])
@pytest.mark.parametrize("path", ["/Attachment/1", "/Report/print", "/Report/createpdf", "/Invoice/PDF/1"])
async def test_write_to_file_path_with_unclear_answer_is_unknown(upstream, write, headers, path):
    error = await failure(
        upstream(httpx.Response(200, content=b"garbage", headers=headers)), write, path=path, body={"a": 1}, raw=True
    )
    assert len(upstream.seen) == 1
    assert error.retryable is False and "may already have been carried out" in error.message


async def test_write_to_file_path_answered_with_a_pdf_is_a_success(upstream):
    client = upstream(httpx.Response(200, content=b"%PDF-1", headers={"content-type": "application/pdf"}))
    async with client:
        result = await client.request("POST", "/Report/print", body={"a": 1}, raw=True)
    assert result["size_bytes"] == 6
