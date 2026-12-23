# Spec-generated tools (T-725)

Adds 1,652 tools generated from the public HaloPSA OpenAPI (v2), in `tools/generated_ops.py` / `tools/generated.py`.
All of them carry `_meta.requiresExplicitGrant=true` and are registered only when `create_mcp(settings, check_grant=...)`
receives a grant callable; otherwise none is listed. Writes and high-risk tools also need `confirm=true`.
Existing tools are unchanged. `HaloClient.request` gained optional arguments (idempotent, extra_headers, form, multipart, content).

2026-12-23: only the 157 plain reads are served, and only to requests that carry `x-mspbots-explicit-tools: 1`; restricted reads,
writes and high-risk tools are not registered. Response keys and custom fields named like a secret are never returned. Writes are
sent once: a timeout, a 5xx, a redirect or an unreadable answer is reported as an unknown result instead of being repeated.
