# Restricted reads, writes, deletes and secret-returning tools (T-725)

All 1674 generated HaloPSA tools are now registered (before: 137 reads). They are listed and callable only with
`x-mspbots-explicit-tools: 1`; without it they do not exist. There is no other switch: no `confirm` parameter, no
environment flag. HaloPSA's own permissions are the only other limit.

Counts: read 140, restricted_read 752, write 200 (create/update/actions), high_risk 582 (deletes and actions), of which 25 return a
password / secret in plain text (first sentence of the description says so; only those tools show password / secret / token /
API key values, every other tool still withholds them).

- Added the 22 spec operations the generator had missed: attachment image/document download and delete, device flow,
  health, report print / PDF, invoice PDF, login token, mail integrators and mail processing. Not added: the multipart
  `POST /Attachment/image` (stream-bound model; use `halopsa_save_attachment`), `/mcp` and the host's test endpoints.
- File answers (attachments, PDFs) are described (type, size), never returned.
- Changes are sent once, redirects are not followed; 429 = not carried out and retryable; other 4xx = HaloPSA's reason;
  5xx, timeout, disconnect, 3xx, empty or `[]` / `{}` answer = "may already have been carried out, check first", not retryable.
  A 204 to a delete is a success. Descriptions say what a change overwrites and that a delete cannot be undone.
- Restricted reads without upstream paging take `limit` / `offset`; the four lists that were held back
  (`dashboard_links_repository`, `meter_reading`, `release`, `service_status`) are registered again: when HaloPSA
  ignores `page_size` the page is cut locally, so every page can be read.
- Parameters that filter by or reveal withheld values (custom fields, e-mail, user name, phone, tokens) are not offered on
  reads and restricted reads.
- The list shown with the header is under 1 MB: schema titles, null unions, output schemas and category tags are left out
  of the generated tools' entries (validation is unchanged); their descriptions no longer repeat the method and path;
  body descriptions list at most six fields.
- `tools/generated.py` is the shared template plus `SECRET_TOOLS` / `SECRET_KEYS` (secret tools), a shorter note text and
  no `[loc]` prefix on query parameters.

Existing tools: unchanged (names, parameters, descriptions).
- A `null` 200 to a change, or a text/HTML 200 to an attachment or report change, now counts as result unknown. `tickets_update` / `users_update` still re-read after an empty 200 (kept on purpose).
