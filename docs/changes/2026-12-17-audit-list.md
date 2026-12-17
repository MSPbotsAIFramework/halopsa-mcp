# 2026-12-17 Add halopsa_audit_list (PRD-22890)

- New read-only tool `halopsa_audit_list(ticket_id, limit, offset, full_response)`: one `GET /Audit?ticket_id=<id>`,
  returns `date`, `value` (field key), `from`, `to`, `agent_id` (and `id` when sent) in the standard list envelope.
- Why: ticket type and category changes have no action row, so the FRE triage analysis could not learn them from
  `halopsa_tickets_list_actions`.
- Compatibility: purely additive (one baseline entry, `DOMAINS["tickets"]`); no existing tool changed.
- Caveat: raw `/Audit` key names and the API application's read permission are not verified against a live tenant.
