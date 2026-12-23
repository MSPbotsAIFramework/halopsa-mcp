# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""Adapter between the spec-generated tools (tools/generated.py) and HaloClient.

Generated tools call ``client.request(method, path, params=, json_body=, headers=, side_effect=)``.
Paths come straight from the HaloPSA OpenAPI spec ("/Tickets/{id}"). One HaloClient (and one token)
is used per call, exactly like the hand-written tools. Errors are re-raised with ``status_code`` so the
generated registrar can turn them into the shared error envelope.
"""

import json
import re
from typing import Any

from .api import ApiError, HaloClient
from .config import Settings
from .credentials import CredentialError, Credentials, current


_UNCLEAR = "Result unknown: the change may already have been carried out. Check in HaloPSA first; do not run it again before that."
MAX_PAGE_SIZE = 50  # upstream page_size cap; larger values are sent as 50
# endpoints that answer with a file (PDF, attachment): described, not returned
_FILE_PATHS = re.compile(r"^/(Attachment(/.*)?|CustomTableCSV/.*|AgentImage/.*|TeamImage/.*|Report/(print|createpdf)|Invoice/PDF/[^/]+)$")


class GeneratedApiError(Exception):
    def __init__(self, code: str, message: str, status_code: int, retryable: bool, refused: bool = False):
        super().__init__(message)
        self._code = code
        self.status_code = status_code
        self._retryable = retryable
        self.refused = refused  # the vendor said no: nothing was changed

    def to_envelope(self) -> str:
        err = {
            "code": self._code,
            "message": str(self)[:400],
            "retryable": self._retryable,
            "http_status": self.status_code,
        }
        return json.dumps({"error": err}, ensure_ascii=False)


class GeneratedClient:
    def __init__(self, creds: Credentials, settings: Settings, transport: Any = None):
        self._creds, self._settings, self._transport = creds, settings, transport

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
        side_effect: bool = False,
        form_body: Any = None,
        multipart_body: Any = None,
        content: Any = None,
        content_type: str | None = None,
        **_unused: Any,
    ) -> Any:
        is_write = method != "GET" or side_effect
        if params and isinstance(params.get("page_size"), int) and params["page_size"] > MAX_PAGE_SIZE:
            params = {**params, "page_size": MAX_PAGE_SIZE}
        try:
            async with HaloClient(self._creds, self._settings, transport=self._transport) as client:
                hdrs = dict(headers or {})
                if content is not None and content_type:
                    hdrs["Content-Type"] = content_type
                return await client.request(
                    method,
                    path,
                    params=params,
                    body=json_body,
                    idempotent=False if side_effect else None,
                    extra_headers=hdrs or None,
                    form=form_body,
                    multipart=multipart_body,
                    content=content,
                    raw=bool(_FILE_PATHS.match(path)),
                )
        except CredentialError as exc:
            raise GeneratedApiError("invalid_argument", str(exc), 400, False) from exc
        except ApiError as exc:
            status = exc.status if exc.status is not None else 502
            if not is_write:
                raise GeneratedApiError(exc.code, str(exc), status, exc.retryable) from exc
            refused = getattr(exc, "refused", None)
            refused = refused if isinstance(refused, bool) else 400 <= status < 500 and status != 408
            if status == 429:
                message = "Not carried out: HaloPSA is rate limiting. Wait a moment and send it again."
            elif refused:
                message = str(exc)  # the vendor's own reason
            else:
                message = str(exc) if "may already have been carried out" in str(exc) else _UNCLEAR
            raise GeneratedApiError(exc.code, message, status, status == 429, refused) from exc


def make_client_factory(settings: Settings):
    def factory() -> GeneratedClient | None:
        creds = current()
        return GeneratedClient(creds, settings) if creds is not None else None

    return factory
