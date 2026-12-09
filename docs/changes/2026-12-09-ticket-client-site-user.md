# 2026-12-09 Set a ticket's client, site and end user on update (PRD-22719)

`halopsa_tickets_update` could not change which client, site or end user a ticket belongs to, so an agent
that had found the right client and contact (`halopsa_clients_search`, `halopsa_users_search`) could not
write them to the ticket.

- New optional parameters `client_id`, `site_id`, `user_id` (integers), sent as HaloPSA's own ticket
  fields in the same `POST /Tickets` as the other fields. Omitting all three sends the same request as
  before and makes no extra calls.
- Before the write (only when one of them is given): the ticket, client, site and contact are read. A
  missing record returns `not_found`; a site of another client, a contact of another client or of another
  site than `site_id`, or a changed `client_id` without `site_id` returns `invalid_argument`. Nothing is
  written in those cases.
- After the write the ticket is re-read; if HaloPSA kept a different client, site or user the tool returns
  `upstream_error` naming the field and the value kept. The re-read ticket is the response.
- Not verified against a live HaloPSA tenant (no test credentials in the dev environment): whether Halo
  applies the three fields on `POST /Tickets`, and whether changing the end user notifies the client. The
  parameter description carries a neutral warning ("may trigger HaloPSA's own notification rules") until the
  check on the test ticket (TC10, TC11) is done at review/INT.
- No new tool, no renamed or removed parameter, no new required parameter.
