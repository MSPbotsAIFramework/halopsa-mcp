"""Smaller tools/list entries for the generated tools: no schema titles, no null unions, no output schema, short _meta.

The validation model of each tool is untouched; only the schema shown to clients is trimmed.
"""

from typing import Any

_NULL = {"type": "null"}


def _strip(s: Any) -> Any:
    if isinstance(s, dict):
        s = {k: _strip(v) for k, v in s.items() if not (k == "title" and isinstance(v, str))}
        any_of = s.get("anyOf")
        if isinstance(any_of, list) and len(any_of) == 2 and _NULL in any_of:
            s.pop("anyOf")
            s = {**[x for x in any_of if x != _NULL][0], **s}
            if s.get("default", 0) is None:
                s.pop("default")
        return s
    if isinstance(s, list):
        return [_strip(x) for x in s]
    return s


def _compact(schema: dict) -> dict:
    """Drop descriptions that only repeat the parameter name; show a body as a plain array / object."""
    props = schema.get("properties") or {}
    for name, v in list(props.items()):
        if v.get("description") == name:
            v.pop("description")
        if name == "body" and "anyOf" in v:
            d = v.get("description", "")
            props[name] = (
                {"type": "array", "items": {"type": "object"}, "description": d}
                if d.startswith("JSON array")
                else ({"type": "object", "description": d} if d.startswith("JSON object") else v)
            )
    return schema


def shrink(mcp) -> None:
    for tool in mcp._tool_manager.list_tools():
        meta = tool.meta or {}
        if meta.get("category") != "generated":
            continue
        tool.parameters = _compact(_strip(tool.parameters))
        tool.fn_metadata = tool.fn_metadata.model_copy(update={"output_schema": None})  # the answer is a JSON string
        a = tool.annotations  # openWorldHint=true and idempotentHint=false are the protocol defaults
        if a is not None:
            tool.annotations = a.model_copy(
                update={
                    "openWorldHint": None,
                    "idempotentHint": a.idempotentHint if not a.readOnlyHint and a.idempotentHint else None,
                }
            )
        tool.meta = {k: v for k, v in meta.items() if k not in ("category", "tags")}
