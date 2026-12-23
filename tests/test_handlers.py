# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""Tool behaviour against a mocked HaloPSA API."""

import base64
import json
from urllib.parse import parse_qs

import httpx
import pytest

from conftest import API, TOKEN_URL

pytestmark = pytest.mark.usefixtures("creds")


@pytest.fixture(autouse=True)
def token_route(respx_mock):
    return respx_mock.post(TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "test-token", "expires_in": 3600})
    )


def sent(route):
    return json.loads(route.calls.last.request.content)


async def test_token_request_and_bearer(respx_mock, call, token_route):
    route = respx_mock.get(f"{API}/Client").mock(return_value=httpx.Response(200, json={"clients": [{"id": 1}]}))
    await call("halopsa_clients_list")
    form = parse_qs(token_route.calls.last.request.content.decode())
    assert form == {
        "grant_type": ["client_credentials"],
        "client_id": ["YOUR_CLIENT_ID"],
        "client_secret": ["YOUR_CLIENT_SECRET"],
        "scope": ["all"],
    }
    assert route.calls.last.request.headers["authorization"] == "Bearer test-token"


async def test_token_is_fetched_per_call(respx_mock, call, token_route):
    respx_mock.get(f"{API}/Team").mock(return_value=httpx.Response(200, json=[]))
    await call("halopsa_teams_list")
    await call("halopsa_teams_list")
    assert token_route.call_count == 2


async def test_bad_secret_is_unauthorized(call, token_route):
    token_route.mock(return_value=httpx.Response(401, json={"error": "invalid_client"}))
    out = await call("halopsa_teams_list")
    assert out["error"]["code"] == "unauthorized" and "invalid_client" in out["error"]["message"]


async def test_missing_credentials_envelope(call):
    from halopsa_mcp import credentials

    token = credentials._current.set(None)
    try:
        out = await call("halopsa_clients_get", client_id=1)
    finally:
        credentials._current.reset(token)
    assert out["error"]["code"] == "not_configured"


async def test_placeholder_base_url_is_not_configured(call):
    from halopsa_mcp import credentials

    token = credentials._current.set(credentials.Credentials("a", "b", base_url="probe-placeholder"))
    try:
        out = await call("halopsa_clients_get", client_id=1)
    finally:
        credentials._current.reset(token)
    assert out["error"]["code"] == "not_configured"


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, "unauthorized", False),
        (403, "unauthorized", False),
        (404, "not_found", False),
        (400, "invalid_argument", False),
        (500, "upstream_error", True),
    ],
)
async def test_error_mapping_surfaces_body(respx_mock, call, status, code, retryable):
    respx_mock.get(f"{API}/Client/9").mock(
        return_value=httpx.Response(status, text="Halo says no", headers={"Retry-After": "0"})
    )
    out = await call("halopsa_clients_get", client_id=9)
    assert out["error"]["code"] == code
    assert out["error"]["retryable"] is retryable
    assert "Halo says no" in out["error"]["message"]


async def test_retries_rate_limit_then_succeeds(respx_mock, call):
    route = respx_mock.get(f"{API}/Team").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(200, json=[{"id": 1}])]
    )
    out = await call("halopsa_teams_list")
    assert out["count"] == 1 and route.call_count == 2


async def test_tickets_list_params_and_paging(respx_mock, call):
    route = respx_mock.get(f"{API}/Tickets").mock(
        return_value=httpx.Response(200, json={"record_count": 120, "tickets": [{"id": 5, "summary": "x"}]})
    )
    out = await call(
        "halopsa_tickets_list",
        client_id=3,
        halo_agent_id=7,
        open_only=True,
        dateoccurred_start="2026-04-06T00:00:00Z",
        limit=500,
        page_no=2,
    )
    p = route.calls.last.request.url.params
    assert p["agent_id"] == "7" and p["client_id"] == "3" and p["open_only"] == "true"
    assert p["page_size"] == "100" and p["page_no"] == "2" and p["pageinate"] == "true"
    assert p["datesearch"] == "dateoccurred" and p["startdate"] == "2026-04-06T00:00:00Z"
    assert out["total_count"] == 120 and out["has_more"] is True
    assert out["offset"] == 100 and out["next_offset"] == 101


async def test_tickets_list_rejects_bad_date(call):
    out = await call("halopsa_tickets_list", dateoccurred_start="last tuesday")
    assert out["error"]["code"] == "invalid_argument"


async def test_tickets_get_collapses_expanded_records(respx_mock, call):
    respx_mock.get(f"{API}/Tickets/5").mock(
        return_value=httpx.Response(
            200,
            json={"id": 5, "tickettype_id": 1, "tickettype": {"id": 1, "name": "Incident", "huge": "x" * 1000}},
        )
    )
    out = await call("halopsa_tickets_get", ticket_id=5)
    assert out["tickettype"] == {"id": 1, "name": "Incident"}
    full = await call("halopsa_tickets_get", ticket_id=5, full_response=True)
    assert "huge" in full["tickettype"]


async def test_tickets_get_with_actions(respx_mock, call):
    respx_mock.get(f"{API}/Tickets/5").mock(return_value=httpx.Response(200, json={"id": 5}))
    actions = respx_mock.get(f"{API}/Actions").mock(
        return_value=httpx.Response(200, json={"actions": [{"id": 1, "note": "hi", "who_colour": "red"}]})
    )
    out = await call("halopsa_tickets_get", ticket_id=5, include_actions=True)
    assert actions.calls.last.request.url.params["ticket_id"] == "5"
    assert out["actions"] == [{"id": 1, "note": "hi"}]


# ---- halopsa_tickets_list_actions (PRD-21575) ------------------------------


async def test_list_actions_returns_only_this_ticket_with_richer_fields(respx_mock, call):
    # TC1 (AC1)
    respx_mock.get(f"{API}/Tickets/456").mock(return_value=httpx.Response(200, json={"id": 456}))
    respx_mock.get(f"{API}/Actions").mock(
        return_value=httpx.Response(
            200,
            json={
                "record_count": 1,
                "actions": [
                    {
                        "id": 1,
                        "ticket_id": 456,
                        "who": "Jane",
                        "who_type": 1,
                        "who_agentid": 7,
                        "note": "Called back",
                        "outcome": "Note",
                        "datetime": "2026-10-28T00:00:00Z",
                        "new_status": 3,
                        "old_status": 2,
                        "hiddenfromuser": False,
                        "timetaken": 0.5,
                        "attachment_count": 1,
                        "replied_to_action_id": None,
                    }
                ],
            },
        )
    )
    out = await call("halopsa_tickets_list_actions", ticket_id=456)
    assert out["items"] == [
        {
            "id": 1,
            "ticket_id": 456,
            "who": "Jane",
            "who_type": 1,
            "who_agentid": 7,
            "note": "Called back",
            "outcome": "Note",
            "datetime": "2026-10-28T00:00:00Z",
            "new_status": 3,
            "old_status": 2,
            "hiddenfromuser": False,
            "timetaken": 0.5,
            "time_taken_minutes": 30.0,
            "attachment_count": 1,
            # replied_to_action_id was None -> absent, not null (pick() drops it)
        }
    ]


async def test_list_actions_zero_actions_is_empty_not_an_error(respx_mock, call):
    # TC2 (AC2)
    respx_mock.get(f"{API}/Tickets/789").mock(return_value=httpx.Response(200, json={"id": 789}))
    respx_mock.get(f"{API}/Actions").mock(return_value=httpx.Response(200, json={"record_count": 0, "actions": []}))
    out = await call("halopsa_tickets_list_actions", ticket_id=789)
    assert out["items"] == [] and "error" not in out


async def test_list_actions_missing_ticket_short_circuits(respx_mock, call):
    # TC3 (AC3)
    respx_mock.get(f"{API}/Tickets/99999999").mock(return_value=httpx.Response(404))
    actions = respx_mock.get(f"{API}/Actions")
    out = await call("halopsa_tickets_list_actions", ticket_id=99999999)
    assert out["error"]["code"] == "not_found" and "99999999" in out["error"]["message"]
    assert not actions.called


async def test_list_actions_sends_only_the_set_filters(respx_mock, call):
    # TC4 (AC4)
    respx_mock.get(f"{API}/Tickets/5").mock(return_value=httpx.Response(200, json={"id": 5}))
    route = respx_mock.get(f"{API}/Actions").mock(return_value=httpx.Response(200, json={"actions": []}))
    await call("halopsa_tickets_list_actions", ticket_id=5, exclude_system=True, important_only=True)
    p = route.calls.last.request.url.params
    assert p["excludesys"] == "true" and p["importantonly"] == "true"
    for key in (
        "excludeprivate",
        "agentonly",
        "supplieronly",
        "ischildnotes",
        "includehtmlnote",
        "includehtmlemail",
        "includeattachments",
        "slaonly",
        "conversationonly",
    ):
        assert key not in p


async def test_list_actions_sends_no_filters_when_none_set(respx_mock, call):
    # TC5 (AC4)
    respx_mock.get(f"{API}/Tickets/5").mock(return_value=httpx.Response(200, json={"id": 5}))
    route = respx_mock.get(f"{API}/Actions").mock(return_value=httpx.Response(200, json={"actions": []}))
    await call("halopsa_tickets_list_actions", ticket_id=5)
    p = route.calls.last.request.url.params
    assert set(p.keys()) == {"ticket_id", "count"}


async def test_list_actions_pages_by_offset(respx_mock, call):
    # TC7 (AC6)
    respx_mock.get(f"{API}/Tickets/5").mock(return_value=httpx.Response(200, json={"id": 5}))
    all_actions = [{"id": i, "ticket_id": 5} for i in range(25)]

    def reply(request):
        count = int(request.url.params["count"])
        return httpx.Response(200, json={"record_count": 25, "actions": all_actions[:count]})

    respx_mock.get(f"{API}/Actions").mock(side_effect=reply)

    out = await call("halopsa_tickets_list_actions", ticket_id=5, limit=20)
    assert [a["id"] for a in out["items"]] == list(range(20))
    assert out["has_more"] is True and out["next_offset"] == 20

    out = await call("halopsa_tickets_list_actions", ticket_id=5, limit=20, offset=20)
    assert [a["id"] for a in out["items"]] == list(range(20, 25))
    assert out["has_more"] is False and "next_offset" not in out


async def test_list_actions_not_configured_without_credentials(call):
    # TC8 (AC7)
    from halopsa_mcp import credentials

    token = credentials._current.set(None)
    try:
        out = await call("halopsa_tickets_list_actions", ticket_id=5)
    finally:
        credentials._current.reset(token)
    assert out["error"]["code"] == "not_configured"


async def test_list_actions_rejects_non_numeric_ticket_id(call):
    # TC9 (AC1, edge)
    out = await call("halopsa_tickets_list_actions", ticket_id="abc")
    assert out["error"]["code"] == "invalid_argument"


async def test_list_actions_full_response_is_unslimmed(respx_mock, call):
    respx_mock.get(f"{API}/Tickets/5").mock(return_value=httpx.Response(200, json={"id": 5}))
    respx_mock.get(f"{API}/Actions").mock(
        return_value=httpx.Response(200, json={"actions": [{"id": 1, "who_colour": "red"}]})
    )
    out = await call("halopsa_tickets_list_actions", ticket_id=5, full_response=True)
    assert out["items"] == [{"id": 1, "who_colour": "red"}]


async def test_list_actions_does_not_change_tickets_get_include_actions(respx_mock, call):
    # Non-goal: halopsa_tickets_get's include_actions path keeps its own (narrower) field set.
    respx_mock.get(f"{API}/Tickets/5").mock(return_value=httpx.Response(200, json={"id": 5}))
    respx_mock.get(f"{API}/Actions").mock(
        return_value=httpx.Response(200, json={"actions": [{"id": 1, "note": "hi", "who_type": 1, "old_status": 2}]})
    )
    out = await call("halopsa_tickets_get", ticket_id=5, include_actions=True)
    assert out["actions"] == [{"id": 1, "note": "hi"}]


async def test_tickets_create_maps_agent_and_team(respx_mock, call):
    respx_mock.get(f"{API}/Client/3").mock(return_value=httpx.Response(200, json={"id": 3}))
    respx_mock.get(f"{API}/Users/133").mock(return_value=httpx.Response(200, json={"id": 133}))
    respx_mock.get(f"{API}/Team/4").mock(return_value=httpx.Response(200, json={"id": 4, "name": "Service Desk"}))
    route = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(201, json={"id": 9, "summary": "S"}))
    out = await call(
        "halopsa_tickets_create",
        summary="S",
        client_id=3,
        tickettype_id=1,
        halo_agent_id=7,
        user_id=133,
        team_id=4,
        category_1="Hardware>Laptop",
    )
    assert sent(route) == [
        {
            "summary": "S",
            "client_id": 3,
            "tickettype_id": 1,
            "agent_id": 7,
            "user_id": 133,
            "category_1": "Hardware>Laptop",
            "team_id": 4,
            "team": "Service Desk",
        }
    ]
    assert out["id"] == 9


async def test_tickets_create_without_contact_omits_user_id(respx_mock, call):
    respx_mock.get(f"{API}/Client/3").mock(return_value=httpx.Response(200, json={"id": 3}))
    route = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(201, json={"id": 10, "summary": "S"}))
    out = await call("halopsa_tickets_create", summary="S", client_id=3, tickettype_id=1)
    assert sent(route) == [{"summary": "S", "client_id": 3, "tickettype_id": 1}]
    assert out["id"] == 10


@pytest.mark.parametrize("value", [False, True])
async def test_tickets_create_sends_acknowledgement_choice(respx_mock, call, value):
    respx_mock.get(f"{API}/Client/3").mock(return_value=httpx.Response(200, json={"id": 3}))
    route = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(201, json={"id": 10, "summary": "S"}))
    await call("halopsa_tickets_create", summary="S", client_id=3, tickettype_id=1, send_acknowledgement=value)
    assert sent(route) == [{"summary": "S", "client_id": 3, "tickettype_id": 1, "sendack": value}]


async def test_tickets_update_team_and_custom_fields(respx_mock, call):
    respx_mock.get(f"{API}/Team/4").mock(return_value=httpx.Response(200, json={"id": 4, "name": "Escalations"}))
    route = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(201, json={"id": 5, "team_id": 4}))
    out = await call(
        "halopsa_tickets_update",
        ticket_id=5,
        team_id=4,
        custom_fields=[{"id": 291, "value": True}, {"name": "CFNote", "value": None}],
    )
    assert sent(route) == [
        {
            "id": 5,
            "customfields": [{"id": 291, "value": True}, {"name": "CFNote", "value": None}],
            "team_id": 4,
            "team": "Escalations",
        }
    ]
    assert out["team_id"] == 4


async def test_tickets_update_unknown_team(respx_mock, call):
    respx_mock.get(f"{API}/Team/99").mock(return_value=httpx.Response(404))
    out = await call("halopsa_tickets_update", ticket_id=5, team_id=99)
    assert out["error"]["code"] == "invalid_argument"


async def test_tickets_update_custom_field_needs_id_or_name(call):
    out = await call("halopsa_tickets_update", ticket_id=5, custom_fields=[{"value": 1}])
    assert out["error"]["code"] == "invalid_argument"


async def test_tickets_update_needs_a_field(call):
    out = await call("halopsa_tickets_update", ticket_id=5)
    assert out["error"]["code"] == "invalid_argument"


async def test_tickets_update_type_goes_through_action_and_is_verified(respx_mock, call):
    action = respx_mock.post(f"{API}/Actions").mock(return_value=httpx.Response(201, json={"id": 1}))
    respx_mock.get(f"{API}/Tickets/5").mock(return_value=httpx.Response(200, json={"id": 5, "tickettype_id": 8}))
    out = await call("halopsa_tickets_update", ticket_id=5, tickettype_id=8)
    body = sent(action)[0]
    assert body["new_tickettype"] == 8 and body["hiddenfromuser"] is True and body["outcome"]
    assert out["tickettype_id"] == 8


async def test_tickets_update_type_that_does_not_stick_fails(respx_mock, call):
    respx_mock.post(f"{API}/Actions").mock(return_value=httpx.Response(201, json={"id": 1}))
    respx_mock.get(f"{API}/Tickets/5").mock(return_value=httpx.Response(200, json={"id": 5, "tickettype_id": 2}))
    out = await call("halopsa_tickets_update", ticket_id=5, tickettype_id=8)
    assert out["error"]["code"] == "upstream_error"


async def test_add_action_converts_minutes_to_hours(respx_mock, call):
    route = respx_mock.post(f"{API}/Actions").mock(return_value=httpx.Response(201, json={"id": 3, "ticket_id": 5}))
    await call("halopsa_tickets_add_action", ticket_id=5, note="Called user", timetaken=30, hidden_from_user=True)
    assert sent(route) == [
        {"ticket_id": 5, "note": "Called user", "outcome": "Note", "timetaken": 0.5, "hiddenfromuser": True}
    ]


async def test_add_action_time_taken_minutes_is_sent_as_hours(respx_mock, call):
    # PRD-21378: 11 minutes must reach HaloPSA as 0.1833 hours, not 11 hours.
    route = respx_mock.post(f"{API}/Actions").mock(
        return_value=httpx.Response(201, json={"id": 3, "ticket_id": 5, "timetaken": 0.1833})
    )
    out = await call("halopsa_tickets_add_action", ticket_id=5, note="Fixed printer", time_taken_minutes=11)
    assert sent(route)[0]["timetaken"] == 0.1833
    assert out["timetaken"] == 0.1833 and out["time_taken_minutes"] == 11.0


async def test_add_action_timetaken_is_minutes(respx_mock, call):
    route = respx_mock.post(f"{API}/Actions").mock(return_value=httpx.Response(201, json={"id": 3}))
    await call("halopsa_tickets_add_action", ticket_id=5, note="Fixed printer", timetaken=11)
    assert sent(route)[0]["timetaken"] == 0.1833


@pytest.mark.parametrize("args", [{"timetaken": 15, "time_taken_minutes": 15}, {"time_taken_minutes": -1}])
async def test_add_action_time_arguments_rejected(respx_mock, call, args):
    route = respx_mock.post(f"{API}/Actions").mock(return_value=httpx.Response(201, json={"id": 3}))
    out = await call("halopsa_tickets_add_action", ticket_id=5, note="x", **args)
    assert out["error"]["code"] == "invalid_argument" and not route.called


async def test_add_action_without_time_sends_none(respx_mock, call):
    route = respx_mock.post(f"{API}/Actions").mock(return_value=httpx.Response(201, json={"id": 3}))
    await call("halopsa_tickets_add_action", ticket_id=5, note="x")
    assert "timetaken" not in sent(route)[0]


async def test_add_action_describes_time_unit(mcp):
    tool = {t.name: t for t in await mcp.list_tools()}["halopsa_tickets_add_action"]
    props = tool.inputSchema["properties"]
    assert "MINUTES" in props["timetaken"]["description"] and "minutes" in props["time_taken_minutes"]["description"]
    assert "decimal hours" in tool.description


async def test_clients_search_pages_and_continues(respx_mock, call):
    route = respx_mock.get(f"{API}/Client").mock(
        return_value=httpx.Response(200, json={"record_count": 3, "clients": [{"id": i} for i in range(2)]})
    )
    out = await call("halopsa_clients_search", query="Example", limit=2)
    p = route.calls.last.request.url.params
    assert p["search"] == "Example" and p["pageinate"] == "true" and p["page_size"] == "2" and p["page_no"] == "1"
    assert out["count"] == 2 and out["has_more"] is True and out["next_offset"] == 2


async def test_agents_list_accepts_bare_or_wrapped_rows(respx_mock, call):
    route = respx_mock.get(f"{API}/Agent").mock(return_value=httpx.Response(200, json=[{"id": 1}, {"id": 2}]))
    out = await call("halopsa_agents_list", team_id=4, inactive=True)
    p = route.calls.last.request.url.params
    assert p["section_id"] == "4" and p["includedisabled"] == "true"
    assert out["count"] == 2
    route.mock(return_value=httpx.Response(200, json={"agents": [{"id": 3}]}))
    assert (await call("halopsa_agents_list"))["items"] == [{"id": 3}]


async def test_invoices_local_filters(respx_mock, call):
    respx_mock.get(f"{API}/Invoice").mock(
        return_value=httpx.Response(
            200,
            json={
                "invoices": [
                    {"id": 1, "invoice_date": "2026-04-10T00:00:00", "datepaid": "2026-04-20T00:00:00"},
                    {"id": 2, "invoice_date": "2026-04-11T00:00:00", "datepaid": "1899-12-30T00:00:00"},
                    {"id": 3, "invoice_date": "2026-03-01T00:00:00", "datepaid": "1899-12-30T00:00:00"},
                ]
            },
        )
    )
    out = await call("halopsa_invoices_list", paid=False, invoice_date_start="2026-04-01")
    assert [i["id"] for i in out["items"]] == [2]
    assert "note" in out


async def test_invoices_status_maps_to_posted(respx_mock, call):
    route = respx_mock.get(f"{API}/Invoice").mock(return_value=httpx.Response(200, json={"invoices": []}))
    await call("halopsa_invoices_list", status="posted")
    assert route.calls.last.request.url.params["postedonly"] == "true"
    out = await call("halopsa_invoices_list", status="overdue")
    assert out["error"]["code"] == "invalid_argument"


async def test_lookups_projection_and_partial_failure(respx_mock, call):
    respx_mock.get(f"{API}/Status").mock(
        return_value=httpx.Response(200, json=[{"id": 1, "name": "New", "colour": "x"}, {"id": 2, "inactive": True}])
    )
    respx_mock.get(f"{API}/Priority").mock(
        return_value=httpx.Response(200, json=[{"id": 10, "priorityid": 1, "name": "P1"}])
    )
    respx_mock.get(f"{API}/TicketType").mock(
        return_value=httpx.Response(500, text="boom", headers={"Retry-After": "0"})
    )
    cats = respx_mock.get(f"{API}/Category").mock(
        return_value=httpx.Response(200, json=[{"id": 4, "value": "Hardware>Laptop", "type_id": 1}])
    )
    out = await call("halopsa_lookups_get", category_type_id=1)
    assert out["statuses"]["items"] == [{"id": 1, "name": "New"}]
    assert out["priorities"]["items"][0]["ticket_priority_id"] == 1
    assert out["ticket_types"]["error"]["code"] == "upstream_error"
    assert out["categories"]["items"] == [{"id": 4, "value": "Hardware>Laptop", "type_id": 1}]
    assert cats.calls.last.request.url.params["type_id"] == "1"


async def test_lookups_large_result_is_trimmed(respx_mock, call):
    respx_mock.get(f"{API}/Category").mock(
        return_value=httpx.Response(200, json=[{"id": i, "value": "x" * 200, "type_id": 1} for i in range(200)])
    )
    out = await call("halopsa_lookups_get", kinds=["categories"])
    assert out["categories"]["truncated"] is True and out["categories"]["has_more"] is True
    assert len(json.dumps(out)) <= 21_000


async def test_sla_get_returns_id_name_and_priorities(respx_mock, call):
    route = respx_mock.get(f"{API}/SLA/7").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 7,
                "name": "Gold SLA",
                "priorities": [
                    {"id": 1, "name": "Critical", "responsetime": 15, "fixtime": 240, "colour": "#ff0000"},
                ],
            },
        )
    )
    out = await call("halopsa_sla_get", sla_id=7)
    assert out == {
        "id": 7,
        "name": "Gold SLA",
        "priorities": [{"id": 1, "name": "Critical", "responsetime": 15, "fixtime": 240, "colour": "#ff0000"}],
    }
    assert route.calls.last.request.url.params["includedetails"] == "true"


async def test_sla_get_drops_empty_priority_fields(respx_mock, call):
    respx_mock.get(f"{API}/SLA/8").mock(
        return_value=httpx.Response(
            200, json={"id": 8, "name": "Silver SLA", "priorities": [{"id": 2, "name": "Low", "colour": ""}]}
        )
    )
    out = await call("halopsa_sla_get", sla_id=8)
    assert out["priorities"] == [{"id": 2, "name": "Low"}]


async def test_sla_get_empty_priorities_list(respx_mock, call):
    respx_mock.get(f"{API}/SLA/9").mock(return_value=httpx.Response(200, json={"id": 9, "name": "No priorities"}))
    out = await call("halopsa_sla_get", sla_id=9)
    assert out == {"id": 9, "name": "No priorities", "priorities": []}


async def test_sla_get_unknown_id_returns_not_found(respx_mock, call):
    respx_mock.get(f"{API}/SLA/999").mock(
        return_value=httpx.Response(404, text="SLA not found", headers={"Retry-After": "0"})
    )
    out = await call("halopsa_sla_get", sla_id=999)
    assert out["error"]["code"] == "not_found"


async def test_sla_get_non_numeric_id_returns_invalid_argument_without_calling_halo(respx_mock, call):
    route = respx_mock.get(url__regex=rf"{API}/SLA/.*").mock(return_value=httpx.Response(200, json={"id": 1}))
    out = await call("halopsa_sla_get", sla_id="not-a-number")
    assert out["error"]["code"] == "invalid_argument"
    assert not route.called


async def test_users_create_refuses_duplicate_email(respx_mock, call):
    search = respx_mock.get(f"{API}/Users").mock(
        return_value=httpx.Response(
            200, json={"users": [{"id": 8, "name": "Jane", "emailaddress": "JANE@example.com", "inactive": True}]}
        )
    )
    post = respx_mock.post(f"{API}/Users")
    out = await call("halopsa_users_create", name="Jane", email="jane@example.com", client_id=3)
    assert search.calls.last.request.url.params["includeinactive"] == "true"
    assert out["created"] is False and out["existing"]["id"] == 8
    assert not post.called


async def test_users_create_defaults_to_main_site(respx_mock, call):
    respx_mock.get(f"{API}/Users").mock(return_value=httpx.Response(200, json={"users": []}))
    respx_mock.get(f"{API}/Client/3").mock(return_value=httpx.Response(200, json={"id": 3, "main_site_id": 12}))
    post = respx_mock.post(f"{API}/Users").mock(return_value=httpx.Response(201, json={"id": 20, "name": "Jane"}))
    out = await call("halopsa_users_create", name="Jane", email="jane@example.com", client_id=3)
    assert sent(post) == [{"name": "Jane", "emailaddress": "jane@example.com", "client_id": 3, "site_id": 12}]
    assert out == {"created": True, "contact": {"id": 20, "name": "Jane"}}


async def test_users_create_rejects_bad_email(call):
    out = await call("halopsa_users_create", name="Jane", email="not-an-email", client_id=3)
    assert out["error"]["code"] == "invalid_argument"


async def test_users_update_partial(respx_mock, call):
    respx_mock.get(f"{API}/Users/8").mock(return_value=httpx.Response(200, json={"id": 8}))
    post = respx_mock.post(f"{API}/Users").mock(return_value=httpx.Response(201, json={"id": 8, "inactive": True}))
    out = await call("halopsa_users_update", contact_id=8, inactive=True)
    assert sent(post) == [{"id": 8, "inactive": True}]
    assert out["updated"] is True


async def test_sites_list(respx_mock, call):
    route = respx_mock.get(f"{API}/Site").mock(return_value=httpx.Response(200, json={"sites": [{"id": 1}]}))
    out = await call("halopsa_sites_list", client_id=3)
    assert route.calls.last.request.url.params["client_id"] == "3" and out["count"] == 1


async def test_navigate_lists_teams_under_agents(call):
    out = await call("halopsa_navigate", domain="agents")
    assert [t["name"] for t in out["tools"]] == [
        "halopsa_agents_list",
        "halopsa_agents_get",
        "halopsa_teams_list",
        "halopsa_teams_get",
    ]


async def test_status_reports_connectivity(respx_mock, call):
    respx_mock.get(f"{API}/TicketType").mock(return_value=httpx.Response(200, json=[]))
    out = await call("halopsa_status")
    assert out["configured"] is True and out["connected"] is True
    assert out["instance_url"] == "https://example.halopsa.com"
    assert "YOUR_CLIENT_SECRET" not in json.dumps(out)


# ---- halopsa_test_connection (PRD-22582): the health probe must see failures as errors ----


async def test_test_connection_ok(respx_mock, call, token_route):
    respx_mock.get(f"{API}/TicketType").mock(return_value=httpx.Response(200, json=[]))
    out = await call("halopsa_test_connection")
    assert out == {"connected": True, "instance_url": "https://example.halopsa.com"}
    assert token_route.call_count == 1


@pytest.mark.parametrize("status", [400, 401, 403])
async def test_test_connection_rejected_app_is_error_envelope(call, token_route, status):
    # A disabled or deleted Halo application: the token endpoint refuses the client.
    token_route.mock(return_value=httpx.Response(status, json={"error": "invalid_client"}))
    out = await call("halopsa_test_connection")
    assert set(out) == {"error"} and out["error"]["code"] == "unauthorized"
    assert "YOUR_CLIENT_SECRET" not in json.dumps(out)


async def test_test_connection_api_rejects_token(respx_mock, call):
    respx_mock.get(f"{API}/TicketType").mock(return_value=httpx.Response(401, json={"error": "revoked"}))
    out = await call("halopsa_test_connection")
    assert set(out) == {"error"} and out["error"]["code"] == "unauthorized"


async def test_test_connection_without_credentials(call):
    from halopsa_mcp import credentials

    token = credentials._current.set(None)
    try:
        out = await call("halopsa_test_connection")
    finally:
        credentials._current.reset(token)
    assert set(out) == {"error"} and out["error"]["code"] == "not_configured"


async def test_large_results_are_truncated(respx_mock, call):
    rows = [{"id": i, "name": "x" * 500} for i in range(100)]
    respx_mock.get(f"{API}/Asset").mock(return_value=httpx.Response(200, json={"assets": rows}))
    out = await call("halopsa_assets_list", limit=100)
    # Shortening the long names is enough here: every record comes back, flagged.
    assert out["fields_truncated"] is True and out["count"] == 100
    assert len(json.dumps(out)) <= 20_500


# ---- halopsa_tickets_add_attachment (PRD-21372) ----------------------------

CSV = "client,tickets\r\nExample Co,12\r\nÜmlaut GmbH,3\r\n"
HTML = "<!doctype html><html><body><h1>Weekly report</h1><p>12 tickets &amp; 3 open</p></body></html>"


@pytest.fixture
def attach(respx_mock):
    respx_mock.get(f"{API}/Tickets/5").mock(return_value=httpx.Response(200, json={"id": 5}))
    return respx_mock.post(f"{API}/Attachment").mock(
        return_value=httpx.Response(201, json={"id": 77, "ticket_id": 5, "filename": "x", "data_base64": "Zm9v"})
    )


def b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def data_url(body: dict) -> tuple[str, str]:
    """(mime, decoded text) from the data URL HaloPSA expects in data_base64."""
    head, _, payload = body["data_base64"].partition(",")
    assert head.startswith("data:") and head.endswith(";base64"), head
    return head[5:-7], base64.b64decode(payload).decode("utf-8")


@pytest.mark.parametrize(
    ("filename", "text", "mime"), [("report.csv", CSV, "text/csv"), ("report.html", HTML, "text/html")]
)
async def test_add_attachment_base64_round_trips(call, attach, filename, text, mime):
    out = await call("halopsa_tickets_add_attachment", ticket_id=5, filename=filename, content=b64(text))
    body = sent(attach)
    assert len(body) == 1
    body = body[0]
    assert data_url(body) == (mime, text)
    # Only fields of HaloPSA's Attachment schema: no content_type / isimage (they made POST /Attachment fail).
    assert set(body) == {"ticket_id", "filename", "data_base64", "showforusers"}
    assert body["ticket_id"] == 5 and body["filename"] == filename and body["showforusers"] is False
    assert out == {
        "ticket_id": 5,
        "attachment_id": 77,
        "filename": "x",
        "content_type": mime,
        "size_bytes": len(text.encode("utf-8")),
        "hidden_from_user": True,
    }
    assert "data_base64" not in json.dumps(out)


async def test_add_attachment_text_encoding(call, attach):
    out = await call(
        "halopsa_tickets_add_attachment", ticket_id=5, filename="report.csv", content=CSV, content_encoding="text"
    )
    assert data_url(sent(attach)[0]) == ("text/csv", CSV)
    assert out["size_bytes"] == len(CSV.encode("utf-8"))


async def test_add_attachment_data_url_and_explicit_type(call, attach):
    await call(
        "halopsa_tickets_add_attachment", ticket_id=5, filename="r.bin", content="data:text/csv;base64," + b64(CSV)
    )
    assert data_url(sent(attach)[0]) == ("text/csv", CSV)
    out = await call(
        "halopsa_tickets_add_attachment", ticket_id=5, filename="r.png", content=b64("x"), content_type="image/png"
    )
    assert sent(attach)[0]["data_base64"].startswith("data:image/png;base64,") and out["content_type"] == "image/png"
    await call("halopsa_tickets_add_attachment", ticket_id=5, filename="dir/r.unknownext", content=b64("x"))
    body = sent(attach)[0]
    assert body["filename"] == "r.unknownext" and body["data_base64"].startswith("data:application/octet-stream;")


async def test_add_attachment_size_limit(call, attach):
    from halopsa_mcp.tools.tickets import MAX_ATTACHMENT_BYTES

    big = base64.b64encode(b"a" * (MAX_ATTACHMENT_BYTES + 1)).decode("ascii")
    out = await call("halopsa_tickets_add_attachment", ticket_id=5, filename="big.csv", content=big)
    assert out["error"]["code"] == "invalid_argument" and "10 MB" in out["error"]["message"]
    out = await call(
        "halopsa_tickets_add_attachment",
        ticket_id=5,
        filename="big.csv",
        content="a" * (MAX_ATTACHMENT_BYTES + 1),
        content_encoding="text",
    )
    assert out["error"]["code"] == "invalid_argument" and "10 MB" in out["error"]["message"]
    assert not attach.called
    exact = base64.b64encode(b"a" * MAX_ATTACHMENT_BYTES).decode("ascii")
    out = await call("halopsa_tickets_add_attachment", ticket_id=5, filename="max.csv", content=exact)
    assert out["size_bytes"] == MAX_ATTACHMENT_BYTES


@pytest.mark.parametrize("content", ["not base64!!", "abc", ""])
async def test_add_attachment_invalid_base64(call, attach, content):
    out = await call("halopsa_tickets_add_attachment", ticket_id=5, filename="r.csv", content=content)
    assert out["error"]["code"] == "invalid_argument" and not attach.called


async def test_add_attachment_bad_filename(call, attach):
    out = await call("halopsa_tickets_add_attachment", ticket_id=5, filename=" / ", content=b64("x"))
    assert out["error"]["code"] == "invalid_argument" and not attach.called


async def test_add_attachment_with_note_links_action(respx_mock, call, attach):
    action = respx_mock.post(f"{API}/Actions").mock(return_value=httpx.Response(201, json={"id": 31, "ticket_id": 5}))
    out = await call(
        "halopsa_tickets_add_attachment",
        ticket_id=5,
        filename="report.csv",
        content=b64(CSV),
        note="Weekly report attached",
    )
    assert sent(action) == [
        {"ticket_id": 5, "note": "Weekly report attached", "outcome": "Note", "hiddenfromuser": True}
    ]
    assert sent(attach)[0]["action_id"] == 31
    assert out["action_id"] == 31 and out["attachment_id"] == 77


async def test_add_attachment_visible_to_user(respx_mock, call, attach):
    action = respx_mock.post(f"{API}/Actions").mock(return_value=httpx.Response(201, json={"id": 31}))
    out = await call(
        "halopsa_tickets_add_attachment",
        ticket_id=5,
        filename="report.html",
        content=b64(HTML),
        note="Your report",
        hidden_from_user=False,
    )
    assert sent(action)[0]["hiddenfromuser"] is False
    assert sent(attach)[0]["showforusers"] is True
    assert out["hidden_from_user"] is False


async def test_add_attachment_missing_ticket(respx_mock, call):
    respx_mock.get(f"{API}/Tickets/9").mock(return_value=httpx.Response(404))
    upload = respx_mock.post(f"{API}/Attachment")
    out = await call("halopsa_tickets_add_attachment", ticket_id=9, filename="r.csv", content=b64("x"))
    assert out["error"]["code"] == "not_found" and "9" in out["error"]["message"] and not upload.called


async def test_add_attachment_server_error_is_not_resent(call, attach):
    # HaloPSA may have saved the file before failing; a resend could attach it twice.
    attach.mock(return_value=httpx.Response(500, text="boom", headers={"Retry-After": "0"}))
    out = await call("halopsa_tickets_add_attachment", ticket_id=5, filename="r.csv", content=b64("x"))
    assert out["error"]["code"] == "upstream_error" and attach.call_count == 1


async def test_add_attachment_failure_after_note_names_action(respx_mock, call, attach):
    respx_mock.post(f"{API}/Actions").mock(return_value=httpx.Response(201, json={"id": 31}))
    attach.mock(return_value=httpx.Response(400, json={"message": "Bad file"}))
    out = await call("halopsa_tickets_add_attachment", ticket_id=5, filename="r.csv", content=b64("x"), note="n")
    assert out["error"]["code"] == "invalid_argument" and "31" in out["error"]["message"]


def _assoc_routes(respx_mock, ticket_client=3, site_client=12, user_client=12, user_site=30):
    respx_mock.get(f"{API}/Client/12").mock(return_value=httpx.Response(200, json={"id": 12}))
    respx_mock.get(f"{API}/Site/30").mock(return_value=httpx.Response(200, json={"id": 30, "client_id": site_client}))
    respx_mock.get(f"{API}/Users/41").mock(
        return_value=httpx.Response(200, json={"id": 41, "client_id": user_client, "site_id": user_site})
    )
    return respx_mock.get(f"{API}/Tickets/900").mock(
        return_value=httpx.Response(200, json={"id": 900, "client_id": ticket_client, "site_id": 1, "user_id": 2})
    )


async def test_tickets_update_sets_client_site_and_user(respx_mock, call):
    ticket = _assoc_routes(respx_mock)
    post = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(201, json={"id": 900}))
    ticket.side_effect = [
        httpx.Response(200, json={"id": 900, "client_id": 3}),
        httpx.Response(
            200, json={"id": 900, "client_id": 12, "site_id": 30, "user_id": 41, "user_name": "General User"}
        ),
    ]
    out = await call("halopsa_tickets_update", ticket_id=900, client_id=12, site_id=30, user_id=41)
    assert sent(post) == [{"id": 900, "client_id": 12, "site_id": 30, "user_id": 41}]
    assert (out["client_id"], out["site_id"], out["user_id"]) == (12, 30, 41)


async def test_tickets_update_site_of_another_client_is_refused(respx_mock, call):
    _assoc_routes(respx_mock, site_client=7)
    post = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(201, json={"id": 900}))
    out = await call("halopsa_tickets_update", ticket_id=900, client_id=12, site_id=30)
    assert out["error"]["code"] == "invalid_argument"
    assert "Site 30" in out["error"]["message"] and "client 12" in out["error"]["message"]
    assert not post.called


async def test_tickets_update_user_of_another_client_is_refused(respx_mock, call):
    _assoc_routes(respx_mock, user_client=7)
    post = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(201, json={"id": 900}))
    out = await call("halopsa_tickets_update", ticket_id=900, client_id=12, site_id=30, user_id=41)
    assert out["error"]["code"] == "invalid_argument" and "Contact 41" in out["error"]["message"]
    assert not post.called


async def test_tickets_update_user_of_another_site_is_refused(respx_mock, call):
    _assoc_routes(respx_mock, user_site=31)
    post = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(201, json={"id": 900}))
    out = await call("halopsa_tickets_update", ticket_id=900, client_id=12, site_id=30, user_id=41)
    assert out["error"]["code"] == "invalid_argument" and "site 31" in out["error"]["message"]
    assert not post.called


async def test_tickets_update_client_change_needs_site(respx_mock, call):
    _assoc_routes(respx_mock)
    post = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(201, json={"id": 900}))
    out = await call("halopsa_tickets_update", ticket_id=900, client_id=12)
    assert out["error"]["code"] == "invalid_argument" and "site_id" in out["error"]["message"]
    assert not post.called


async def test_tickets_update_same_client_needs_no_site(respx_mock, call):
    _assoc_routes(respx_mock, ticket_client=12)
    post = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(201, json={"id": 900}))
    out = await call("halopsa_tickets_update", ticket_id=900, client_id=12)
    assert sent(post) == [{"id": 900, "client_id": 12}]
    assert "error" not in out


async def test_tickets_update_association_that_does_not_stick_fails(respx_mock, call):
    _assoc_routes(respx_mock)
    respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(201, json={"id": 900}))
    out = await call("halopsa_tickets_update", ticket_id=900, client_id=12, site_id=30)
    assert out["error"]["code"] == "upstream_error" and "client_id 3" in out["error"]["message"]


async def test_tickets_update_without_association_makes_no_extra_calls(respx_mock, call):
    post = respx_mock.post(f"{API}/Tickets").mock(return_value=httpx.Response(201, json={"id": 5, "summary": "S"}))
    out = await call("halopsa_tickets_update", ticket_id=5, summary="S")
    assert sent(post) == [{"id": 5, "summary": "S"}]
    assert out["id"] == 5 and len(respx_mock.calls) == 2  # token + POST only


# ---- halopsa_audit_list (PRD-22890) ------------------------------------------


async def test_audit_list_maps_rows(respx_mock, call):
    # TC1 (AC1)
    respx_mock.get(f"{API}/Audit").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 1,
                    "ticket_id": 8063,
                    "date": "2026-12-16T10:00:00Z",
                    "value": "tickettype_id",
                    "from": "1",
                    "to": "3",
                    "agent_id": 7,
                },
                {"date": "2026-12-16T10:01:00Z", "value": "category_1", "from": "A", "to": "B", "agent_id": 7, "x": 1},
            ],
        )
    )
    out = await call("halopsa_audit_list", ticket_id=8063)
    assert out["items"] == [
        {"id": 1, "date": "2026-12-16T10:00:00Z", "value": "tickettype_id", "from": "1", "to": "3", "agent_id": 7},
        {"date": "2026-12-16T10:01:00Z", "value": "category_1", "from": "A", "to": "B", "agent_id": 7},
    ]


async def test_audit_list_empty_is_not_an_error(respx_mock, call):
    # TC2 (AC2)
    respx_mock.get(f"{API}/Audit").mock(return_value=httpx.Response(200, json=[]))
    out = await call("halopsa_audit_list", ticket_id=5)
    assert out["items"] == [] and "error" not in out


async def test_audit_list_only_get_with_ticket_id(respx_mock, call):
    # TC3 (AC3)
    route = respx_mock.get(f"{API}/Audit").mock(return_value=httpx.Response(200, json={"audit": []}))
    await call("halopsa_audit_list", ticket_id=8063)
    assert route.call_count == 1
    assert dict(route.calls.last.request.url.params) == {"ticket_id": "8063"}
    # the OAuth token request is a POST; every call to the HaloPSA API itself is a GET
    assert all(c.request.method == "GET" for c in respx_mock.calls if str(c.request.url).startswith(API))


async def test_audit_list_foreign_ticket_returns_nothing(respx_mock, call):
    # TC4 (AC4)
    respx_mock.get(f"{API}/Audit").mock(return_value=httpx.Response(200, json=[]))
    out = await call("halopsa_audit_list", ticket_id=99999999)
    assert out["items"] == [] and out["has_more"] is False and "error" not in out


async def test_audit_list_rejects_bad_ticket_id(respx_mock, call):
    # TC5 (AC5)
    route = respx_mock.get(f"{API}/Audit")
    out = await call("halopsa_audit_list", ticket_id="abc")
    assert out["error"]["code"] == "invalid_argument" and not route.called


async def test_audit_list_not_configured(call):
    # TC6 (AC6)
    from halopsa_mcp import credentials

    token = credentials._current.set(None)
    try:
        out = await call("halopsa_audit_list", ticket_id=5)
    finally:
        credentials._current.reset(token)
    assert out["error"]["code"] == "not_configured"


async def test_audit_list_forbidden_is_unauthorized(respx_mock, call):
    # TC6 (AC6)
    respx_mock.get(f"{API}/Audit").mock(return_value=httpx.Response(403, json={"message": "no audit access"}))
    out = await call("halopsa_audit_list", ticket_id=5)
    assert out["error"]["code"] == "unauthorized"


async def test_audit_list_pages_by_offset(respx_mock, call):
    # TC7 (AC7)
    rows = [{"date": str(i), "value": "status_id", "from": "1", "to": "2", "agent_id": 1} for i in range(250)]
    respx_mock.get(f"{API}/Audit").mock(return_value=httpx.Response(200, json=rows))
    out = await call("halopsa_audit_list", ticket_id=5, limit=100)
    assert out["count"] == 100 and out["has_more"] is True and out["next_offset"] == 100
    out = await call("halopsa_audit_list", ticket_id=5, limit=100, offset=100)
    assert out["count"] == 100 and out["has_more"] is True and out["next_offset"] == 200
    out = await call("halopsa_audit_list", ticket_id=5, limit=100, offset=200)
    assert out["count"] == 50 and out["has_more"] is False


async def test_audit_list_full_response_is_unslimmed(respx_mock, call):
    respx_mock.get(f"{API}/Audit").mock(return_value=httpx.Response(200, json=[{"value": "team", "x": 1}]))
    out = await call("halopsa_audit_list", ticket_id=5, full_response=True)
    assert out["items"] == [{"value": "team", "x": 1}]


@pytest.mark.parametrize(
    ("kind", "route", "key"),
    [
        ("teams", "Team", "teams"),
        ("asset_types", "AssetType", "assettypes"),
        ("ticket_types", "TicketType", "tickettypes"),
        ("statuses", "Status", ""),
        ("categories", "Category", "categories"),
    ],
)
@pytest.mark.parametrize("case", ["ok", "missing", "wrong", "inactive", "changed"])
async def test_visible_summary(respx_mock, call, kind, route, key, case):
    row = {"id": 2, "name": "example", "client_id": 5, "value": "example"}
    fields = [] if case == "missing" else [row]
    data = {key: fields, "record_count": len(fields)} if key else fields
    respx_mock.get(f"{API}/{route}").mock(return_value=httpx.Response(200, json=data))
    if case != "missing":
        item = {**row, "id": 3 if case == "wrong" else 2, "inactive": case == "inactive", "extra": "omit"}
        if case == "changed":
            item.update(name="new", value="new")
        respx_mock.get(f"{API}/{route}/2").mock(return_value=httpx.Response(200, json=item))
    params = {}
    out = await call(f"halopsa_{kind}_get", id=2, **params)
    if case in ("ok", "changed"):
        expected = {"id": 2, **params}
        if case == "ok":
            expected["value" if kind == "categories" else "name"] = "example"
        assert out == expected
    else:
        assert out["error"]["code"] == "invalid_argument"
