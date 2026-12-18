# PRD-22908 · Code review

Status: frozen @ 10f4116

## Round 1 · 2026-12-18 · reviewed dev/PRD-22908 @ 10f4116 (base 5fbfb84)

Verdict: approved

### Findings
1. [suggestion] docs/tickets/PRD-22908.md — The ticket premise (tool not declared read-only) is already false in main: `annotations=READ` at `src/halopsa_mcp/tools/tickets.py:682`, `READ` has `readOnlyHint=True` at `_common.py:24`. The dev leg correctly made no production change and only pinned the declaration by name. The INT publish redeploys main; TC3 (Shadow agent lists the tool after Refresh Tools) must be verified by the INT tester.

### Checks
- Scope: only `tests/test_tools.py` (+7 lines) and ticket docs changed; matches the tech design.
- Test `test_audit_list_is_declared_read_only` asserts readOnlyHint True and destructiveHint False by name; reuses `_tools` helper and `mcp` fixture.
- No guard exception or allow-list added (AC2); no credentials, no Chinese text in the repo changes.
- Self-test: pytest 195 passed, ruff check clean, run on code synced with main @ 5fbfb84.
