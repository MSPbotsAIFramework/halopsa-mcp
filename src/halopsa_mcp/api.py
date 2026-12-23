# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""Thin async client for the HaloPSA REST API.

Reference: HaloPSA API documentation (https://halo.halopsa.com/apidoc/ and each instance's /apidoc/).
- OAuth2 client credentials: ``POST <root>/auth/token`` with ``grant_type=client_credentials``,
  ``client_id``, ``client_secret`` and ``scope=all``; hosted instances may also need ``?tenant=``.
- Resource server ``<root>/api``; ``Authorization: Bearer <token>``.
- Creates and updates are ``POST /<Resource>`` with a JSON array; an object with ``id`` is an update.
- Lists accept ``pageinate``/``page_size``/``page_no`` or ``count``; many wrap rows as
  ``{"record_count": n, "<resource>": [...]}`` while some return a bare array.

A token is fetched once per tool call and never kept beyond it.
"""

import asyncio
import email.utils
import json
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .config import Settings
from .credentials import Credentials, Endpoints, resolve_endpoints

RETRY_STATUSES = {429, 500, 502, 503, 504}
NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
MAX_BACKOFF = 20.0
USER_AGENT = "mspbots-halopsa-mcp/1.0"


_FILE_TYPES = ("application/pdf", "image/", "application/zip", "application/vnd.", "text/csv")


@dataclass
class ApiError(Exception):
    code: str
    message: str
    retryable: bool = False
    status: int | None = None
    # True when the vendor definitely did not carry the change out (4xx, 429 included, 408 excluded).
    refused: bool = False
    # True when a change was sent and its outcome is unknown.
    unknown: bool = False

    def __str__(self) -> str:
        return self.message


def _status_to_error(status: int, detail: str) -> ApiError:
    error = _map_status(status, detail)
    error.refused = 400 <= status < 500 and status != 408
    return error


def _map_status(status: int, detail: str) -> ApiError:
    if status in (401, 403):
        return ApiError(
            "unauthorized",
            f"HaloPSA refused the request ({status}). Check the API application's permissions. {detail}".strip(),
            False,
            status,
        )
    if status == 404:
        return ApiError("not_found", f"Not found in HaloPSA. {detail}".strip(), False, status)
    if status == 400 and "not found" in detail.lower():
        # Halo answers a write to a missing record with 400 "Record not found" / "Ticket not found."
        return ApiError("not_found", f"Not found in HaloPSA. {detail}".strip(), False, status)
    if status in (400, 405, 409, 415, 422):
        return ApiError("invalid_argument", f"HaloPSA refused the request ({status}). {detail}".strip(), False, status)
    if status == 429:
        return ApiError("rate_limited", "HaloPSA rate limit reached. Try again shortly.", True, status)
    return ApiError("upstream_error", f"HaloPSA returned {status}. {detail}".strip(), status >= 500, status)


def _blank(value: Any) -> bool:
    """[], {} or a list of only empty objects."""
    if isinstance(value, list):
        return all(isinstance(v, dict) and not v for v in value)
    return value is None or (isinstance(value, dict) and not value)


def unclear(why: str, status: int | None = None) -> ApiError:
    """A change was sent and its outcome is unknown: say so, and never invite a blind repeat."""
    return ApiError(
        "upstream_error",
        f"Result unknown: {why}. The change may already have been carried out. "
        "Check in HaloPSA first; do not run it again before that.",
        False,
        status,
        unknown=True,
    )


def sentence(text: str) -> str:
    """``text`` ending in sentence punctuation, so another sentence can follow."""
    text = text.strip()
    return text if not text or text[-1] in ".!?" else text + "."


def partial_failure(exc: ApiError, done: str, step: str, todo: str) -> ApiError:
    """An error for a multi-step write whose first step(s) already succeeded.

    ``done`` says what was saved, ``step`` names the failed step, ``todo`` says what is left to do.
    """
    reason = sentence(exc.message)
    if exc.unknown:
        tail = (
            f"The result of {step} is unknown: it may already have been carried out. "
            f"Check in HaloPSA first, and only then {todo}"
        )
    elif exc.status == 429:
        tail = f"{step[:1].upper()}{step[1:]} was NOT carried out (rate limit). Wait a moment, then {todo}"
    else:
        tail = f"{step[:1].upper()}{step[1:]} was not carried out: {reason} Then {todo}"
    # The next call must differ from this one (a blind repeat could duplicate the first step).
    return ApiError(exc.code, f"{done} {tail}", False, exc.status, exc.refused, exc.unknown)


def error_detail(response: httpx.Response) -> str:
    """HaloPSA's own explanation, from a JSON or plain-text error body."""
    try:
        body = response.json()
    except ValueError:
        return response.text.strip()[:500]
    if isinstance(body, dict):
        for key in ("error_description", "message", "Message", "detail", "title", "error", "ClassName"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:500]
    if isinstance(body, str):
        return body.strip()[:500]
    return str(body)[:500]


def _retry_after(response: httpx.Response, attempt: int) -> float:
    value = response.headers.get("retry-after")
    if value:
        try:
            return min(float(value), MAX_BACKOFF)
        except ValueError:
            try:
                parsed = email.utils.parsedate_to_datetime(value)
            except (TypeError, ValueError):
                parsed = None
            if parsed is not None:
                return max(0.0, min(parsed.timestamp() - time.time(), MAX_BACKOFF))
    return min(2.0**attempt, MAX_BACKOFF)


class HaloClient:
    """One instance per tool call; wraps a single httpx client and one access token for that call."""

    def __init__(self, creds: Credentials, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self._settings = settings
        self._creds = creds
        self.endpoints: Endpoints = resolve_endpoints(creds)
        self._token: str | None = None
        self._deadline = time.monotonic() + settings.call_budget_seconds
        self._http = httpx.AsyncClient(
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
            timeout=httpx.Timeout(settings.read_timeout, connect=settings.connect_timeout),
            transport=transport,
        )

    async def __aenter__(self) -> "HaloClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._http.aclose()

    async def _send(self, method: str, url: str, *, idempotent: bool = True, **kwargs: Any) -> httpx.Response:
        """Send with retries on 429/5xx/timeouts, honouring Retry-After and the per-call budget.

        A write (``idempotent=False``) is sent once, whatever the answer: after a 5xx or a timeout HaloPSA may
        already have saved it, and sending it again would create a duplicate.
        """
        attempt = 0
        while True:
            try:
                response = await self._http.request(method, url, **kwargs)
            except httpx.TimeoutException as exc:
                if idempotent and attempt < self._settings.max_retries and time.monotonic() + 1 < self._deadline:
                    attempt += 1
                    await asyncio.sleep(min(2.0**attempt, MAX_BACKOFF))
                    continue
                if not idempotent and not isinstance(exc, NOT_SENT):
                    raise unclear("HaloPSA did not respond in time") from exc
                raise ApiError("upstream_error", "HaloPSA did not respond in time.", idempotent) from exc
            except httpx.HTTPError as exc:
                if not idempotent and not isinstance(exc, NOT_SENT):
                    raise unclear(f"the connection to HaloPSA broke ({type(exc).__name__})") from exc
                raise ApiError("upstream_error", f"Could not reach HaloPSA: {type(exc).__name__}.", idempotent) from exc

            if idempotent and response.status_code in RETRY_STATUSES and attempt < self._settings.max_retries:
                wait = _retry_after(response, attempt + 1)
                if time.monotonic() + wait < self._deadline:
                    attempt += 1
                    await asyncio.sleep(wait)
                    continue
            return response

    async def token(self) -> str:
        if self._token:
            return self._token
        params = {"tenant": self.endpoints.tenant} if self.endpoints.tenant else None
        response = await self._send(
            "POST",
            self.endpoints.token_url,
            params=params,
            data={
                "grant_type": "client_credentials",
                "client_id": self._creds.client_id,
                "client_secret": self._creds.client_secret,
                "scope": "all",
            },
        )
        if response.status_code in (400, 401, 403):
            raise ApiError(
                "unauthorized",
                "HaloPSA did not accept the client ID / secret "
                f"({response.status_code}). {error_detail(response)}".strip(),
                False,
                response.status_code,
                refused=True,
            )
        if response.status_code == 404:
            raise ApiError(
                "not_configured",
                f"No HaloPSA authorisation server at {self.endpoints.token_url}. Check the tenant or base URL.",
                False,
                404,
            )
        if response.status_code >= 400:
            raise _status_to_error(response.status_code, error_detail(response))
        try:
            token = response.json().get("access_token")
        except (ValueError, AttributeError):
            token = None
        if not token:
            raise ApiError("upstream_error", "HaloPSA token response had no access_token.", True)
        self._token = token
        return token

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: Any = None,
        idempotent: bool | None = None,
        extra_headers: dict[str, str] | None = None,
        form: dict[str, Any] | None = None,
        multipart: dict[str, Any] | None = None,
        content: str | None = None,
        allow_empty: bool = False,
        raw: bool = False,
    ) -> Any:
        """``raw``: a file answer is described (type, size), never returned.
        ``allow_empty``: a 200 with no content is a success (an update Halo may not echo); the caller re-reads."""
        token = await self.token()
        clean = {k: _param(v) for k, v in (params or {}).items() if v is not None and v != ""}
        read = (method in ("GET", "HEAD")) if idempotent is None else idempotent
        response = await self._send(
            method,
            f"{self.endpoints.api_url}{path}",
            params=clean,
            **self._payload(body, form, multipart, content),
            headers={**({"Accept": "*/*"} if raw else {}), **(extra_headers or {}), "Authorization": f"Bearer {token}"},
            idempotent=read,
        )
        status = response.status_code
        if not read and (300 <= status < 400 or status == 408 or status >= 500):
            detail = error_detail(response) if status >= 400 else ""
            raise unclear(f"HaloPSA returned {status}" + (f" ({detail[:300]})" if detail else ""), status)
        if 300 <= status < 400:
            message = f"HaloPSA answered with a redirect ({status}). Check the URL."
            raise ApiError("upstream_error", message, False, status)
        if status == 429 and not read:
            raise ApiError(
                "rate_limited",
                "HaloPSA rate limit reached. The change was NOT carried out. Wait a moment, then it can be sent again.",
                True,
                status,
                refused=True,
            )
        if status >= 400:
            error = _status_to_error(status, error_detail(response))
            error.retryable = error.retryable and read
            raise error
        if status == 204:
            return None
        if not response.content.strip():
            if not read and not allow_empty:  # a saved change is echoed back
                raise unclear("HaloPSA returned an empty response", status)
            return None
        try:
            parsed = response.json()
        except ValueError as exc:
            ctype = (response.headers.get("content-type") or "").lower()
            # a change counts as answered with a file only when the type clearly says so
            if raw and (read or ctype.startswith(_FILE_TYPES)):
                return {"content_type": response.headers.get("content-type"), "size_bytes": len(response.content),
                        "note": "HaloPSA returned a file; this tool does not return file content."}
            if not read:
                raise unclear("HaloPSA returned a response that is not JSON", status) from exc
            raise ApiError("upstream_error", "HaloPSA returned a response that is not JSON.", True) from exc
        if not read and not allow_empty and _blank(parsed):  # same as an empty body: nothing says it was saved
            raise unclear("HaloPSA returned an empty result", status)
        return parsed

    @staticmethod
    def _payload(body: Any, form: Any, multipart: Any, content: Any) -> dict[str, Any]:
        if form is not None:
            return {"data": {k: _param(v) for k, v in form.items()}}
        if multipart is not None:  # text-only multipart/form-data fields
            return {"files": {k: (None, v if isinstance(v, str) else json.dumps(v)) for k, v in multipart.items()}}
        if content is not None:
            return {"content": content}
        return {"json": body}

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self.request("GET", path, params=params)

    async def post(
        self, path: str, body: Any, params: dict[str, Any] | None = None, *, allow_empty: bool = False
    ) -> Any:
        return await self.request("POST", path, body=body, params=params, allow_empty=allow_empty)


def _param(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


# ---- response helpers -------------------------------------------------------


def rows(payload: Any, key: str) -> list[dict[str, Any]]:
    """Rows of a list response, whether Halo wraps them (``{"<key>": [...]}``) or not (``[...]``)."""
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        value = payload.get(key)
        if not isinstance(value, list):
            # Some endpoints use a different wrapper key; take the first list of objects.
            value = next((v for v in payload.values() if isinstance(v, list)), [])
        return [r for r in value if isinstance(r, dict)]
    return []


def record_count(payload: Any) -> int | None:
    if isinstance(payload, dict) and isinstance(payload.get("record_count"), int):
        return payload["record_count"]
    return None


def first(payload: Any) -> dict[str, Any]:
    """The object returned by a POST (Halo returns the first saved object, sometimes in a list)."""
    if isinstance(payload, list):
        payload = payload[0] if payload else None
    return payload if isinstance(payload, dict) else {}
