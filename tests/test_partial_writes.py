# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""Two-step writes that fail half way, empty 200 answers to updates, and 429 on writes."""

import base64

import httpx
import pytest

from conftest import API, TOKEN_URL
from halopsa_mcp import api

pytestmark = pytest.mark.usefixtures("creds")

FAILURES = {
    "429": httpx.Response(429, text="slow down"),
    "400": httpx.Response(400, json={"message": "Email is not valid for this site"}),
    "503": httpx.Response(503, text="down"),
    "302": httpx.Response(302, headers={"Location": "https://elsewhere.example/x"}),
    "timeout": httpx.ReadTimeout("boom"),
    "empty": httpx.Response(200, content=b""),
}


@pytest.fixture(autouse=True)
def token_route(respx_mock):
    return respx_mock.post(TOKEN_URL).mock(return_value=httpx.Response(200, json={"access_token": "t"}))


def mock(route, outcome):
    if isinstance(outcome, httpx.Response):
        return route.mock(return_value=outcome)
    return route.mock(side_effect=outcome)


# ---- clients_create ----------------------------------------------------------------------------------


def client_routes(respx_mock, *, read=None):
    create = respx_mock.post(f"{API}/Client").mock(return_value=httpx.Response(201, json={"id": 7, "name": "Acme"}))
    reads = respx_mock.get(f"{API}/Client/7").mock(
        return_value=read or httpx.Response(200, json={"id": 7, "name": "Acme", "main_site_id": 3})
    )
    users = respx_mock.post(f"{API}/Users")
    return create, reads, users


async def test_clients_create_success_unchanged(respx_mock, call):
    create, reads, users = client_routes(respx_mock)
    users.mock(return_value=httpx.Response(201, json=[{"id": 9}]))
    reads.side_effect = [
        httpx.Response(200, json={"id": 7, "name": "Acme", "main_site_id": 3}),
        httpx.Response(200, json={"id": 7, "name": "Acme", "main_site_id": 3, "main_contact_email": "a@b.example"}),
    ]
    out = await call("halopsa_clients_create", name="Acme", email="a@b.example")
    assert out["id"] == 7 and "warning" not in out
    assert (create.call_count, reads.call_count, users.call_count) == (1, 2, 1)


@pytest.mark.parametrize("kind", FAILURES)
async def test_clients_create_contact_failure_keeps_client_id(respx_mock, call, kind):
    create, reads, users = client_routes(respx_mock)
    mock(users, FAILURES[kind])
    out = await call("halopsa_clients_create", name="Acme", email="a@b.example")
    assert "error" not in out and out["id"] == 7
    warning = out["warning"]
    assert "client was created" in warning and "do not create it again" in warning
    assert "halopsa_users_create" in warning
    assert (create.call_count, reads.call_count, users.call_count) == (1, 1, 1)
    if kind == "429":
        assert "NOT created" in warning
    elif kind == "400":
        assert "Email is not valid for this site" in warning
    else:
        assert "unknown" in warning and "may already exist" in warning


async def test_clients_create_reread_failure_keeps_client_id(respx_mock, call):
    create, reads, users = client_routes(respx_mock, read=httpx.Response(500, text="oops"))
    out = await call("halopsa_clients_create", name="Acme", email="a@b.example")
    assert out["id"] == 7 and "client was created" in out["warning"] and "not known" in out["warning"]
    assert (create.call_count, reads.call_count, users.call_count) == (1, 3, 0)  # GET is retried, POST never


async def test_clients_create_reread_after_contact_failure_keeps_result(respx_mock, call):
    create, reads, users = client_routes(respx_mock)
    users.mock(return_value=httpx.Response(201, json=[{"id": 9}]))
    reads.side_effect = [
        httpx.Response(200, json={"id": 7, "main_site_id": 3}),
        *[httpx.Response(500, text="oops")] * 5,
    ]
    out = await call("halopsa_clients_create", name="Acme", email="a@b.example")
    assert out["id"] == 7 and "contact was created" in out["warning"]
    assert (create.call_count, users.call_count) == (1, 1)


async def test_clients_create_first_step_429_is_plain_error(respx_mock, call):
    create = respx_mock.post(f"{API}/Client").mock(return_value=httpx.Response(429))
    out = await call("halopsa_clients_create", name="Acme", email="a@b.example")
    assert out["error"]["retryable"] is True and "NOT carried out" in out["error"]["message"]
    assert create.call_count == 1


# ---- tickets_update ------------------------------------------------------------------------------------


def ticket_routes(respx_mock):
    update = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(200, json={"id": 5, "summary": "S"}))
    action = respx_mock.post(f"{API}/Actions")
    read = respx_mock.get(f"{API}/Tickets/5").mock(return_value=httpx.Response(200, json={"id": 5, "tickettype_id": 8}))
    return update, action, read


async def test_tickets_update_both_steps_success_unchanged(respx_mock, call):
    update, action, read = ticket_routes(respx_mock)
    action.mock(return_value=httpx.Response(201, json={"id": 1}))
    out = await call("halopsa_tickets_update", ticket_id=5, summary="S", tickettype_id=8)
    assert out["tickettype_id"] == 8 and "error" not in out
    assert (update.call_count, action.call_count, read.call_count) == (1, 1, 1)


@pytest.mark.parametrize("kind", FAILURES)
async def test_tickets_update_type_step_failure_names_first_step(respx_mock, call, kind):
    update, action, read = ticket_routes(respx_mock)
    mock(action, FAILURES[kind])
    out = await call("halopsa_tickets_update", ticket_id=5, summary="S", tickettype_id=8)
    message = out["error"]["message"]
    assert "field update of ticket 5 was already saved" in message
    assert "tickettype_id=8" in message and "do not resend the other fields" in message
    assert (update.call_count, action.call_count, read.call_count) == (1, 1, 0)
    if kind == "429":
        assert out["error"]["retryable"] is False and "NOT carried out" in message
    elif kind == "400":
        assert "Email is not valid" in message
    else:
        assert "unknown" in message and out["error"]["retryable"] is False


async def test_tickets_update_type_only_failure_has_no_first_step_text(respx_mock, call):
    update, action, read = ticket_routes(respx_mock)
    mock(action, FAILURES["400"])
    out = await call("halopsa_tickets_update", ticket_id=5, tickettype_id=8)
    assert "already saved" not in out["error"]["message"] and update.call_count == 0


async def test_tickets_update_readback_failure_says_changes_saved(respx_mock, call):
    update, action, read = ticket_routes(respx_mock)
    action.mock(return_value=httpx.Response(201, json={"id": 1}))
    read.mock(return_value=httpx.Response(404, text="gone"))
    out = await call("halopsa_tickets_update", ticket_id=5, summary="S", tickettype_id=8)
    assert "sent and accepted" in out["error"]["message"] and "do not resend" in out["error"]["message"]
    assert (update.call_count, action.call_count) == (1, 1)


@pytest.mark.parametrize("answer", [httpx.Response(200, content=b""), httpx.Response(200, content=b"  ")])
async def test_tickets_update_empty_200_rereads_ticket(respx_mock, call, answer):
    update, _, read = ticket_routes(respx_mock)
    update.mock(return_value=answer)
    out = await call("halopsa_tickets_update", ticket_id=5, summary="S")
    assert out["id"] == 5 and "error" not in out
    assert (update.call_count, read.call_count) == (1, 1)


@pytest.mark.parametrize("kind", ["503", "302", "timeout"])
async def test_tickets_update_unclear_first_step_is_still_unknown(respx_mock, call, kind):
    update, action, read = ticket_routes(respx_mock)
    mock(update, FAILURES[kind])
    out = await call("halopsa_tickets_update", ticket_id=5, summary="S")
    assert "may already have been carried out" in out["error"]["message"]
    assert (update.call_count, read.call_count) == (1, 0)


async def test_tickets_update_429_first_step(respx_mock, call):
    update, _, _ = ticket_routes(respx_mock)
    update.mock(return_value=httpx.Response(429))
    out = await call("halopsa_tickets_update", ticket_id=5, summary="S")
    assert out["error"]["retryable"] is True and "NOT carried out" in out["error"]["message"]
    assert update.call_count == 1


# ---- users_update ------------------------------------------------------------------------------------


def user_routes(respx_mock, post):
    read = respx_mock.get(f"{API}/Users/4").mock(
        return_value=httpx.Response(200, json={"id": 4, "name": "Ann", "emailaddress": "a@b.example"})
    )
    return read, respx_mock.post(f"{API}/Users").mock(return_value=post)


async def test_users_update_success_unchanged(respx_mock, call):
    read, post = user_routes(respx_mock, httpx.Response(200, json={"id": 4, "name": "Bo"}))
    out = await call("halopsa_users_update", contact_id=4, name="Bo")
    assert out["updated"] is True and out["contact"]["id"] == 4
    assert (read.call_count, post.call_count) == (1, 1)


async def test_users_update_empty_200_rereads(respx_mock, call):
    read, post = user_routes(respx_mock, httpx.Response(200, content=b""))
    out = await call("halopsa_users_update", contact_id=4, name="Bo")
    assert out["updated"] is True and out["contact"]["id"] == 4
    assert (read.call_count, post.call_count) == (2, 1)


@pytest.mark.parametrize("kind", ["503", "302", "timeout"])
async def test_users_update_unclear_is_unknown(respx_mock, call, kind):
    read, post = user_routes(respx_mock, httpx.Response(200))
    mock(post, FAILURES[kind])
    out = await call("halopsa_users_update", contact_id=4, name="Bo")
    assert "may already have been carried out" in out["error"]["message"]
    assert (read.call_count, post.call_count) == (1, 1)


async def test_create_with_empty_200_stays_unknown(respx_mock, call):
    respx_mock.get(f"{API}/Users").mock(return_value=httpx.Response(200, json={"users": []}))
    respx_mock.get(f"{API}/Site/2").mock(return_value=httpx.Response(200, json={"id": 2, "client_id": 1}))
    respx_mock.get(f"{API}/Client/1").mock(return_value=httpx.Response(200, json={"id": 1}))
    post = respx_mock.post(f"{API}/Users").mock(return_value=httpx.Response(200, content=b""))
    out = await call("halopsa_users_create", name="Bo", email="b@c.example", client_id=1, site_id=2)
    assert "Result unknown" in out["error"]["message"]
    assert post.call_count == 1


# ---- tickets_add_attachment ---------------------------------------------------------------------------


def attach_routes(respx_mock):
    respx_mock.get(f"{API}/Tickets/5").mock(return_value=httpx.Response(200, json={"id": 5}))
    note = respx_mock.post(f"{API}/Actions").mock(return_value=httpx.Response(201, json={"id": 31}))
    upload = respx_mock.post(f"{API}/Attachment")
    return note, upload


ATTACH = {"ticket_id": 5, "filename": "r.csv", "content": base64.b64encode(b"a,b").decode(), "note": "report"}


async def test_attachment_success_unchanged(respx_mock, call):
    note, upload = attach_routes(respx_mock)
    upload.mock(return_value=httpx.Response(201, json={"id": 77, "filename": "r.csv"}))
    out = await call("halopsa_tickets_add_attachment", **ATTACH)
    assert out["attachment_id"] == 77 and out["action_id"] == 31 and "warning" not in out
    assert (note.call_count, upload.call_count) == (1, 1)


@pytest.mark.parametrize("kind", FAILURES)
async def test_attachment_failure_after_note_says_note_is_added(respx_mock, call, kind):
    note, upload = attach_routes(respx_mock)
    mock(upload, FAILURES[kind])
    out = await call("halopsa_tickets_add_attachment", **ATTACH)
    message = out["error"]["message"]
    assert "note was added to ticket 5 (action 31)" in message
    assert "do NOT pass note" in message and "only the file" in message
    assert (note.call_count, upload.call_count) == (1, 1)
    if kind == "429":
        assert "NOT carried out" in message
    elif kind == "400":
        assert "Email is not valid" in message
    else:
        assert "unknown" in message and "Check in HaloPSA first" in message
        assert "file was not attached" not in message and "not attached" not in message


async def test_attachment_failure_without_note_is_plain(respx_mock, call):
    _, upload = attach_routes(respx_mock)
    mock(upload, FAILURES["400"])
    out = await call("halopsa_tickets_add_attachment", **{**ATTACH, "note": None})
    assert "note" not in out["error"]["message"].lower().replace("email is not valid", "")
    assert upload.call_count == 1


# ---- api.py ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(("status", "refused"), [(400, True), (404, True), (409, True), (429, True), (408, False)])
async def test_refused_flag_on_write(respx_mock, status, refused):
    from halopsa_mcp.config import get_settings
    from halopsa_mcp.credentials import Credentials

    respx_mock.post(f"{API}/Thing").mock(return_value=httpx.Response(status, text="no"))
    async with api.HaloClient(Credentials("id", "s", "example"), get_settings()) as client:
        with pytest.raises(api.ApiError) as caught:
            await client.post("/Thing", [{}])
    assert caught.value.refused is refused
    assert caught.value.unknown is (status == 408)


async def test_write_429_error_is_retryable_and_says_not_carried_out(respx_mock):
    from halopsa_mcp.config import get_settings
    from halopsa_mcp.credentials import Credentials

    route = respx_mock.post(f"{API}/Thing").mock(return_value=httpx.Response(429))
    async with api.HaloClient(Credentials("id", "s", "example"), get_settings()) as client:
        with pytest.raises(api.ApiError) as caught:
            await client.post("/Thing", [{}])
    error = caught.value
    assert (error.code, error.retryable, error.status) == ("rate_limited", True, 429)
    assert "NOT carried out" in error.message and "may already" not in error.message
    assert route.call_count == 1


# ---- review fixes -------------------------------------------------------------------------------------


async def test_users_update_empty_200_readback_failure_says_accepted(respx_mock, call):
    read, post = user_routes(respx_mock, httpx.Response(200, content=b""))
    read.side_effect = [httpx.Response(200, json={"id": 4})] + [httpx.Response(500, text="oops")] * 5
    out = await call("halopsa_users_update", contact_id=4, name="Bo")
    assert "sent and accepted" in out["error"]["message"] and "do not resend" in out["error"]["message"]
    assert out["error"]["retryable"] is False and post.call_count == 1


async def test_second_step_429_is_not_retryable(respx_mock, call):
    note, upload = attach_routes(respx_mock)
    mock(upload, FAILURES["429"])
    out = await call("halopsa_tickets_add_attachment", **ATTACH)
    assert out["error"]["retryable"] is False and "NOT carried out" in out["error"]["message"]
    update, action, _ = ticket_routes(respx_mock)
    mock(action, FAILURES["429"])
    out = await call("halopsa_tickets_update", ticket_id=5, summary="S", tickettype_id=8)
    assert out["error"]["retryable"] is False and "tickettype_id=8" in out["error"]["message"]


async def test_vendor_reason_is_a_separate_sentence(respx_mock, call):
    _, upload = attach_routes(respx_mock)
    mock(upload, httpx.Response(400, json={"message": "bad site"}))
    out = await call("halopsa_tickets_add_attachment", **ATTACH)
    assert "bad site. Then send only the file" in out["error"]["message"]
    _, _, users = client_routes(respx_mock)
    mock(users, httpx.Response(400, json={"message": "bad site"}))
    out = await call("halopsa_clients_create", name="Acme", email="a@b.example")
    assert "bad site. Add it with" in out["warning"]


@pytest.mark.parametrize("answer", [{}, [], {"name": "Acme"}])
async def test_clients_create_without_id_is_unknown(respx_mock, call, answer):
    create = respx_mock.post(f"{API}/Client").mock(return_value=httpx.Response(200, json=answer))
    out = await call("halopsa_clients_create", name="Acme")
    assert "Result unknown" in out["error"]["message"] and create.call_count == 1


@pytest.mark.parametrize("answer", [{}, []])
async def test_clients_create_contact_without_id_is_unknown(respx_mock, call, answer):
    create, reads, users = client_routes(respx_mock)
    users.mock(return_value=httpx.Response(200, json=answer))
    out = await call("halopsa_clients_create", name="Acme", email="a@b.example")
    assert out["id"] == 7 and "halopsa_users_search" in out["warning"] and "unknown" in out["warning"]
    assert users.call_count == 1


async def test_clients_create_missing_field_text_names_only_missing(respx_mock, call):
    create, reads, users = client_routes(
        respx_mock,
        read=httpx.Response(200, json={"id": 7, "main_phonenumber": "1", "main_contact_email": "a@b.example"}),
    )
    out = await call("halopsa_clients_create", name="Acme", email="a@b.example", phonenumber="1")
    assert "warning" not in out
    reads.mock(return_value=httpx.Response(200, json={"id": 7, "main_phonenumber": "1", "main_site_id": 3}))
    users.mock(return_value=httpx.Response(201, json=[{"id": 9}]))
    out = await call("halopsa_clients_create", name="Acme", email="a@b.example", phonenumber="1")
    assert "not save email." in out["warning"] and "Set email on the client's main contact." in out["warning"]
    assert "phonenumber" not in out["warning"]


# ---- 200 with [] / {} is the same as an empty body ----------------------------------------------------

BLANK = [[], {}, [{}]]


@pytest.mark.parametrize("blank", BLANK)
async def test_tickets_create_blank_200_is_unknown(respx_mock, call, blank):
    respx_mock.get(f"{API}/Client/3").mock(return_value=httpx.Response(200, json={"id": 3}))
    post = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(200, json=blank))
    out = await call("halopsa_tickets_create", summary="S", client_id=3, tickettype_id=1)
    assert "Result unknown" in out["error"]["message"] and out["error"]["retryable"] is False
    assert post.call_count == 1


@pytest.mark.parametrize("blank", BLANK)
async def test_add_action_blank_200_is_unknown(respx_mock, call, blank):
    post = respx_mock.post(f"{API}/Actions").mock(return_value=httpx.Response(200, json=blank))
    out = await call("halopsa_tickets_add_action", ticket_id=5, note="n")
    assert "Result unknown" in out["error"]["message"] and out["error"]["retryable"] is False
    assert post.call_count == 1


@pytest.mark.parametrize("blank", BLANK)
async def test_users_create_blank_200_is_unknown(respx_mock, call, blank):
    respx_mock.get(f"{API}/Users").mock(return_value=httpx.Response(200, json={"users": []}))
    respx_mock.get(f"{API}/Site/2").mock(return_value=httpx.Response(200, json={"id": 2, "client_id": 1}))
    respx_mock.get(f"{API}/Client/1").mock(return_value=httpx.Response(200, json={"id": 1}))
    post = respx_mock.post(f"{API}/Users").mock(return_value=httpx.Response(200, json=blank))
    out = await call("halopsa_users_create", name="Bo", email="b@c.example", client_id=1, site_id=2)
    assert "Result unknown" in out["error"]["message"] and post.call_count == 1


@pytest.mark.parametrize("blank", BLANK)
async def test_users_update_blank_200_still_rereads(respx_mock, call, blank):
    read, post = user_routes(respx_mock, httpx.Response(200, json=blank))
    out = await call("halopsa_users_update", contact_id=4, name="Bo")
    assert out["updated"] is True and out["contact"]["id"] == 4
    assert (read.call_count, post.call_count) == (2, 1)


@pytest.mark.parametrize("blank", BLANK)
async def test_tickets_update_blank_200_still_rereads(respx_mock, call, blank):
    update, action, read = ticket_routes(respx_mock)
    update.mock(return_value=httpx.Response(200, json=blank))
    out = await call("halopsa_tickets_update", ticket_id=5, summary="S")
    assert "error" not in out and out["id"] == 5
    assert update.call_count == 1 and read.call_count >= 1
