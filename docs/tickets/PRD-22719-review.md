# PRD-22719 · Code review

## Round 1 · 2026-12-09 · reviewed dev/PRD-22719 5f29615 (base 48796e2)

Verdict: approved
Status: frozen @ 5f29615

### Findings
1. [suggestion] src/halopsa_mcp/tools/tickets.py:_check_association — when client_id changes and user_id is not given, the ticket's current end user (belonging to the old client) is left in place. The tool contract only promises that a user from another client is never *supplied*, so this is not a must-fix; consider requiring user_id (or clearing it) when client_id changes.
2. [suggestion] tests/test_paging_offset.py, tests/test_users_search_widening.py — formatter-only changes unrelated to this ticket; harmless.
3. [suggestion] Success criterion 4 (client-notification behaviour) is not verified: TC10/TC11 need a real HaloPSA test tenant. The tool and README carry a neutral "may trigger HaloPSA's own notification rules" warning and nothing is claimed. Verify on a test tenant before customer use.

### Checks
- Credentials only from headers, no new state, no logging of secrets. Structured errors (invalid_argument / not_found / upstream_error) match the technical design.
- Validation happens before any write; post-write re-read verifies client/site/user.
- Tests updated with the tool change (schema snapshot, handlers, not_found path); self-test sha equals branch HEAD 5f29615; no Chinese text in the repo.
