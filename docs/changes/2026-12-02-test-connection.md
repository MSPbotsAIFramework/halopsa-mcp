# 2026-12-02 `halopsa_test_connection` for the connection health probe (PRD-22582)

The platform's connection health probe called `halopsa_status`, which reports a failed connection as
`connected: false` inside a normal result. The probe only treats an error envelope (or `isError`) as a
failure, so a connection whose HaloPSA application was disabled or deleted still showed as healthy.

- New tool `halopsa_test_connection` (read only, no parameters): gets a fresh token and calls
  `GET /TicketType?count=1`. Success returns `{"connected": true, "instance_url": ...}`; every failure
  returns the standard error envelope: `unauthorized` when HaloPSA rejects the client ID / secret
  (400/401/403 from the token endpoint, as for a disabled or deleted application) or the token,
  `not_configured` when credentials are missing or incomplete, `upstream_error` otherwise.
- The token is never reused across calls, so a disabled application fails on the next probe.
- `halopsa_status` is unchanged (diagnostics for people; it keeps its normal-result shape).
- Registry: set `health_tool` to `halopsa_test_connection` on INT and PRD after the container update.
