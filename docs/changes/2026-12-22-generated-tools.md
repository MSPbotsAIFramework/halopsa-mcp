# Spec-generated tools (T-725)

Adds 1,652 tools generated from the public HaloPSA OpenAPI (v2), in `tools/generated_ops.py` / `tools/generated.py`.
All of them carry `_meta.requiresExplicitGrant=true` and are registered only when `create_mcp(settings, check_grant=...)`
receives a grant callable; otherwise none is listed. Writes and high-risk tools also need `confirm=true`.
Existing tools are unchanged. `HaloClient.request` gained optional arguments (idempotent, extra_headers, form, multipart, content).
