"""Data-level checks of generated_ops.py: classes, removed parameters, local paging, descriptions, DROP_PATTERN."""
import json
import re
from collections import Counter

import pytest

from halopsa_mcp.tools import generated_ops as G
from halopsa_mcp.tools.generated import slim

BY = {o["name"]: o for o in G.OPS}
READS = [o for o in G.OPS if o["cls"] == "read"]
PAT = re.compile(G.DROP_PATTERN, re.IGNORECASE)

RESTRICTED = [
    "get_asset_child_by_entity", "get_asset_child_by_entity_by_id", "get_campaign_group_by_id", "list_change_calendar",
    "get_asset_get_all_software_versions", "get_to_do_by_id_seq_by_seq", "list_halo_field", "list_resource_type",
    "get_resource_type_by_id", "list_roadmap", "get_schedule_occurrence_by_id", "get_setup_tab_group_by_id",
    "list_version_info", "get_version_info_get_one_spotlight_by_id", "list_asset_type_mappings",
]

PAGING_INCOMPLETE = ["dashboard_links_repository", "meter_reading", "release", "service_status"]


def test_counts():
    c = Counter(o["cls"] for o in G.OPS)
    assert c["read"] == 137 + 3  # three health endpoints added from the spec
    assert c["restricted_read"] == 752
    assert c["write"] == 200 and c["high_risk"] == 582
    assert sum(c.values()) == 1674


def test_online_status_is_write():
    op = BY["halopsa_list_online_status"]
    assert op["cls"] == "write"
    assert "read" not in op["summary"].lower().replace("not treated as read-only", "")


@pytest.mark.parametrize("n", RESTRICTED)
def test_restricted(n):
    assert BY[f"halopsa_{n}"]["cls"] == "restricted_read"


def test_removed_params():
    gone = re.compile(r"^(getreporttoken|third_party_field|third_party_id|includecriteriainfo|include_devops_project"
                      r"|includeqbotaxrates|showcounts|order(desc)?[2-5]?)$")
    for o in READS:
        assert not [p["py"] for p in o["params"] if gone.match(p["py"])], o["name"]
    assert "getreporttoken" not in [p["py"] for p in BY["halopsa_get_dashboard_links_repository_by_id"]["params"]]
    # unrelated names stay
    assert "includedetails" in [p["py"] for p in BY["halopsa_get_dashboard_links_repository_by_id"]["params"]]


def test_local_paging_params():
    paging = {"page_size", "page_no", "pageinate"}
    local = [o for o in READS if any(p.get("local") for p in o["params"])]
    assert len(local) == 78
    for o in local:
        assert not any(p["loc"] == "path" for p in o["params"])
        names = [p["py"] for p in o["params"]]
        assert not paging & set(names) and names[-2:] == ["limit", "offset"]
        lim, off = o["params"][-2:]
        assert lim["local"] and lim["type"] == "integer" and lim["req"] is False and lim["loc"] == "query"
        assert off["local"] and off["desc"].startswith("Records to skip")
    for o in READS:  # every read without a path param is local-paged or has upstream paging
        if o not in local and not o["name"].startswith("halopsa_get_health"):
            names = [p["py"] for p in o["params"]]
            assert "page_size" in names or any(p["loc"] == "path" for p in o["params"])
    assert "count" in [p["py"] for p in BY["halopsa_get_version_info_spotlight"]["params"]]
    assert BY["halopsa_get_team_tree"] in local


def test_page_size_note():
    ops = [BY[f"halopsa_list_{n}"] for n in PAGING_INCOMPLETE]
    assert all(any(p["py"] == "page_size" for p in o["params"]) for o in ops)
    assert not [o for o in READS if any(p["py"] == "page_size" for p in o["params"])]
    for o in ops:
        d = {p["py"]: p["desc"] for p in o["params"]}
        assert "50" in d["page_size"] and "page_no" in d["page_size"]
        assert "page" in d["page_no"].lower()


def test_version_note():
    noted = sorted(o["name"] for o in READS if "Some HaloPSA versions may not have this endpoint." in o["summary"])
    assert len(noted) == 11
    assert all(re.search(r"country_code|event_plan|outlook_plugin_layout", n) for n in noted)
    for n in ("asset_child_by_entity", "campaign_group_by_id"):
        assert BY[f"halopsa_get_{n}"]["cls"] == "restricted_read"


def test_descriptions():
    for o in READS:
        s = o["summary"]
        assert s and s.endswith(".") or s.endswith("endpoint."), o["name"]
        assert not re.search(r"<|Use this to|Requires authentication", s), o["name"]
    assert BY["halopsa_list_country_code"]["summary"].startswith("List country code")
    d = {p["py"]: p["desc"] for p in BY["halopsa_list_release"]["params"]}
    assert d["search"] == "Text to search for." if "search" in d else True
    assert all(p["desc"] for o in READS for p in o["params"] if p["py"] in ("client_id", "ticket_id", "id", "count"))


DROPPED = [
    "user_email2", "user_email3",
    "password", "api_key", "chargerate", "defaultrate", "hourlyrate", "costprice", "item_cost", "unit_price", "margin",
    "profit", "total_profit", "revenue", "projectmoneybudget", "contract_value", "contractvaluecurrent", "salary",
    "customfields", "ticket_customfields", "gocardless_customfields", "custom_fields",
    "online_url", "button_url", "datto_remote_url", "link", "external_link", "new_external_link", "published_id",
    "report_access_token", "request_body", "automation_params", "uri_params", "command", "script", "connection_string",
    "trace", "log", "email", "emailaddress", "approveremailaddress", "email_list", "attendee_email", "phone", "phonenumber",
    "mobile", "mobilenumber2", "username", "facebook_username", "login", "ticket_count", "open_ticket_count",
    "user_count", "licence_count",
    "phone_mobile", "phone_extn", "telephone", "whatsapp_number", "azure_upn", "email_cc", "email_to", "support_email",
    "main_email_address", "mail", "actionemails", "confforemails", "requestbody", "payload", "custom_payload",
    "rollback_payload", "request_headers", "response_headers", "authentication_header", "sql_string", "sql_server",
    "sql_database", "sql_user", "filter_sql", "rr_log", "audit_log", "ticket_link", "pdfdownloadlink",
    "siteassetenduserlink", "redirecturi", "profilephotouri", "site_links", "href", "uri", "child_count_open",
    "sibling_count_open", "okcount", "failedcount", "logoncount", "unsubcount", "upvotecount", "address", "address1",
    "main_address", "from_address", "ccaddress", "addressfrom", "mailbox_from_address", "amount_added", "amount_used_this_period",
]
KEPT = [
    "exchange_rate", "currency_conversion_rate", "conversion_rate", "taxrate", "tax_rate", "qbotaxrate", "zero_tax_rate",
    "cost_centre", "cost_centre_id", "cost_centres", "cost_centre_name", "record_count", "total_count", "pagination_token",
    "value_is_password_id", "description", "name", "id", "user_name", "client_id", "emailsubject", "email_template_id",
    "send_release1_email", "mobiledevicetype", "permalink_type", "usetechlink", "emailstore_id", "deferred_revenue_code",
    "account", "discount", "country", "ip_address", "sender_email_id", "get_address_from_client_name",
    "show_from_address_by_default", "budgethours", "budgettype_id", "lastlogindate", "count",
]


@pytest.mark.parametrize("k", DROPPED)
def test_pattern_drops(k):
    assert PAT.search(k) and PAT.search(k.upper())


@pytest.mark.parametrize("k", KEPT)
def test_pattern_keeps(k):
    assert not PAT.search(k)


def test_slim_levels():
    row = {"id": 1, "name": "x", "exchange_rate": 1.1, "cost_centre": "A",
           "a": {"b": {"customfields": [{"id": 1}], "ok": 1, "c": {"chargerate": 5, "taxrate": 20}}},
           "ticket_count": 3, "record_count": 7, "items": [{"email": "a@b.c", "emailaddress": "x", "title": "t"}],
           "fields": [{"name": "Hourly Rate", "value": "99"}, {"name": "Region", "value": "EU"}]}
    out = slim(row)
    assert out["exchange_rate"] == 1.1 and out["cost_centre"] == "A" and out["record_count"] == 7
    assert out["a"] == {"b": {"ok": 1, "c": {"taxrate": 20}}}
    assert "ticket_count" not in out
    assert out["items"] == [{"title": "t"}]
    assert out["fields"] == [{"name": "Hourly Rate"}, {"name": "Region", "value": "EU"}]


def test_old_pattern_still_applies():
    for k in ("pass" "word", "client_secret", "access_token", "ssh_private_key", "oauth_state", "iban"):
        assert PAT.search(k)


def test_all_reads_marked_untested():
    assert G.UNTESTED is True


def test_currency_history_rate_kept_other_rates_dropped():
    from halopsa_mcp.tools import generated_rows

    op = {"path": "/Currency/{id}", "params": []}
    data = {"id": 1, "history": [{"id": 1, "cid": 2, "enddate": "2025-01-01", "rate": 1.25}], "charge": {"id": 3, "rate": 50}}
    out = json.loads(generated_rows.shape(op, {}, data))
    assert out["history"] == [{"id": 1, "cid": 2, "enddate": "2025-01-01", "exchange_rate": 1.25}]
    assert out["charge"] == {"id": 3}
    assert "rate" not in slim({"id": 3, "cid": 2, "enddate": "x", "rate": 1})



@pytest.mark.parametrize("n", PAGING_INCOMPLETE)
def test_formerly_incomplete_lists_are_registered_and_page(n):
    op = BY[f"halopsa_list_{n}"]
    assert op["cls"] == "restricted_read" and "paging incomplete" not in op["summary"].lower()


def test_cf_pattern_keeps_other_keys():
    for key in ("cf_defaults", "cf_display_values_only", "CFSerial", "cfcolor", "CF1"):
        assert PAT.search(key), key
    for key in ("description", "confirm", "ccf", "id"):
        assert not PAT.search(key), key
