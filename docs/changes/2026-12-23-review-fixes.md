# Review fixes for the generated reads (T-725)

Generated reads: 157 -> 137 served (still only with `x-mspbots-explicit-tools: 1`; `halopsa_list_online_status` is now a
write and 15 reads whose return is not documented are restricted reads, none registered). `halopsa_list_dashboard_links_repository`, `halopsa_list_meter_reading`,
`halopsa_list_release` and `halopsa_list_service_status` are restricted reads too (paging incomplete, to be fixed; the
records stay in the operations table).

- Withheld at every level: costs, rates, prices, margins, revenue, budgets, custom fields (also top-level `CF*` keys and `{name, value}` pairs named `CF*`), links and URLs, free-form request
  bodies / scripts / commands / traces / logs, personal e-mail, phone and user names, and ticket/user/licence counts.
  Currency exchange rates, tax rates, `cost_centre*` and `record_count` are kept.
- Removed parameters that could probe withheld values: `third_party_*`, `order*`, `orderdesc*`, `includecriteriainfo`,
  `include_devops_project`, `includeqbotaxrates`, `showcounts`, `getreporttoken`.
- List tools without upstream paging take `limit` / `offset` (local slice, max 50); the four `page_size` tools cap it at 50
  and say how to fetch the next page.
- Descriptions cleaned up (no HTML, no filler, every tool and most parameters described); tools whose endpoint may be
  missing in some HaloPSA versions say so.
- `tools/generated.py` is the shared version; writes that get 429 are "not carried out, can be sent again" (retryable), other
  4xx keep HaloPSA's reason, unknown outcomes say to check first.

Existing tools:
- `halopsa_clients_create`, `halopsa_tickets_update`, `halopsa_tickets_add_attachment`: when the first step succeeded and a later
  one fails, the result names what was done (ids) and what is left; no second client / duplicate note on retry.
- `halopsa_tickets_update`, `halopsa_users_update`: an empty 200 to the write is answered by re-reading the record, as before
  the write-once change.
- Any write that gets 429 returns `retryable: true` with "not carried out" (the flag used to contradict the text).
- A write that gets 200 with `[]`, `{}` or only empty objects is "result unknown, may have been carried out, check first"
  (`retryable: false`), like an empty body. `halopsa_tickets_update` and `halopsa_users_update` still re-read the record.
