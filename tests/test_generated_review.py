"""What the review of the generated reads decided: how many are served, which response values never leave, what is marked untested."""
import json

from halopsa_mcp.tools import explicit, generated
from halopsa_mcp.tools.generated_ops import OPS

READS = [op for op in OPS if op["cls"] == "read"]


def test_number_of_served_reads():
    assert len(READS) == 159


def test_secret_keys_never_leave_at_any_depth():
    for key in ("password", "new_client_secret", "api_key", "apiKey", "Refresh_Token", "clientSecret", "agent_integration_credentials"):
        out = generated.render({"rows": [{"id": 1, key: "SECRET", "in": {key: {"x": "SECRET"}}}], key: "SECRET"})
        assert json.loads(out) == {"rows": [{"id": 1}]}, key


def test_custom_field_named_like_a_secret_loses_its_value():
    fields = [{"name": "Admin Password", "value": "SECRET"}, {"label": "API key", "display": "SECRET"}, {"name": "Location", "value": "HQ"}]
    assert json.loads(generated.render({"customfields": fields})) == {
        "customfields": [{"name": "Admin Password"}, {"label": "API key"}, {"name": "Location", "value": "HQ"}]
    }


def test_untested_tools_say_so(monkeypatch):
    from mcp.server.fastmcp import FastMCP

    def marked(value):
        monkeypatch.setattr(generated, "UNTESTED", value)
        mcp = FastMCP("t")
        generated.register(mcp, lambda: None, check_grant=explicit.opened)
        tools = mcp._tool_manager.list_tools()
        assert len(tools) == len(READS)
        return {t.name for t in tools if "not yet tested with a live account" in t.description}

    names = {op["name"] for op in READS}
    one = READS[0]["name"]
    assert marked(True) == names
    assert marked({one}) == {one}
    assert marked(False) == set()


def test_gets_that_change_something_are_not_reads():
    cls = {(op["method"], op["path"]): op["cls"] for op in OPS}
    assert cls[("GET", "/MO/b")] == cls[("GET", "/MO/r")] == cls[("GET", "/ServiceStatus/Subscribe/{id}")] == "write"


def test_paging_token_is_kept():
    assert json.loads(generated.render({"pagination_token": "abc"})) == {"pagination_token": "abc"}
