# 2026-12-23 Choose whether a new ticket e-mails the end user

HaloPSA e-mails the end user an acknowledgement when a ticket is created, depending on its own settings.
`halopsa_tickets_create` had no way to turn that off for one ticket.

- New optional parameter `send_acknowledgement` (boolean), sent as HaloPSA's `sendack` in `POST /Tickets`.
  Omitting it sends the same request as before: HaloPSA's settings decide.
- Checked on a HaloPSA test instance: omitted or `true`, the ticket gets an "Emailed Confirmation" action;
  with `false` it does not.
- Only the acknowledgement is covered. Later replies and e-mails from notification rules are separate.
- No new tool, no renamed or removed parameter, no new required parameter.
