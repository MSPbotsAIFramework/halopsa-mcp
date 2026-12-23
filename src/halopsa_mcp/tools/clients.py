# Copyright 2026 MSPbots.ai
# SPDX-License-Identifier: Apache-2.0
"""Clients (the MSP's customer companies)."""

from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from .. import api
from ..config import Settings
from ._common import (
    CREATE,
    INCLUDE_INACTIVE_DESC,
    READ,
    Limit25,
    Limit50,
    Offset,
    ToolInputError,
    cap,
    fetch_page,
    run,
    seg,
    slim,
    with_phones,
)

CREATED_FIELDS = (
    "id",
    "name",
    "website",
    "notes",
    "main_site_id",
    "main_phonenumber",
    "main_contact_id",
    "main_contact_name",
    "main_contact_email",
)
DEFAULT_CONTACT_NAME = "Main Contact"


def register(mcp: FastMCP, settings: Settings) -> None:
    async def _list(
        client: api.HaloClient,
        size: int,
        offset: int | None,
        search: str | None,
        inactive: bool | None,
    ) -> dict:
        params = {"search": search, "includeinactive": True if inactive else None}
        page = await fetch_page(client, "/Client", "clients", params, size, offset)
        # PRD-22078: phone_fields (every number on the record) and the country, for contact sync.
        page["items"] = [with_phones(row, row) for row in page["items"]]
        return page

    @mcp.tool(name="halopsa_clients_list", description="List companies", annotations=READ, structured_output=False)
    async def halopsa_clients_list(
        search: Annotated[str | None, Field(description="Text to match in the company name.")] = None,
        inactive: Annotated[bool | None, Field(description=INCLUDE_INACTIVE_DESC)] = None,
        limit: Limit50 = None,
        offset: Offset = None,
    ) -> str:
        size = cap(limit, 50)
        return await run(settings, lambda client: _list(client, size, offset, search, inactive))

    @mcp.tool(
        name="halopsa_clients_get", description="Get company details by ID", annotations=READ, structured_output=False
    )
    async def halopsa_clients_get(client_id: int) -> str:
        async def handler(client: api.HaloClient):
            record = api.first(await client.get(f"/Client/{seg(client_id)}", {"includedetails": True}))
            return with_phones(record, slim(record))

        return await run(settings, handler)

    @mcp.tool(name="halopsa_clients_create", description="Create company", annotations=CREATE, structured_output=False)
    async def halopsa_clients_create(
        name: str,
        website: str | None = None,
        phonenumber: Annotated[
            str | None, Field(description="Main phone number; HaloPSA keeps it on the client's main site.")
        ] = None,
        email: Annotated[
            str | None,
            Field(description="Email of the client's main contact; HaloPSA has no company-level email."),
        ] = None,
        notes: str | None = None,
        contact_name: Annotated[
            str | None,
            Field(description=f'Name of the main contact that holds email (default "{DEFAULT_CONTACT_NAME}").'),
        ] = None,
    ) -> str:
        async def handler(client: api.HaloClient):
            if not name.strip():
                raise ToolInputError("name must not be empty.")
            contact = (contact_name or "").strip() or DEFAULT_CONTACT_NAME
            # Halo has no phonenumber / email on a client: on create they go to the main site and the
            # main contact Halo creates with it. Unknown fields are ignored without an error, and Halo
            # creates no main contact from an email without a contact name.
            body: dict[str, Any] = {
                "name": name.strip(),
                "website": website,
                "notes": notes,
                "newclient_phonenumber": phonenumber,
                "newclient_contactemail": email,
            }
            if email is not None:
                body["newclient_contactname"] = contact
                body["newclient_sendwelcomeemail"] = False
            saved = api.first(await client.post("/Client", [{k: v for k, v in body.items() if v is not None}]))
            client_id = saved.get("id")
            if client_id is None:
                raise api.unclear("HaloPSA did not return the new client's id")

            def created(current: dict[str, Any], warning: str) -> dict[str, Any]:
                out = {k: current[k] for k in CREATED_FIELDS if current.get(k) not in (None, "")}
                out.setdefault("id", client_id)
                out["warning"] = warning
                return out

            async def reread(current: dict[str, Any]) -> dict[str, Any]:
                return api.first(await client.get(f"/Client/{seg(client_id)}", {"includedetails": True})) or current

            made = f"The client was created (id {client_id}); do not create it again."
            if (phonenumber or email) and client_id is not None:
                try:
                    saved = await reread(saved)
                except api.ApiError as exc:
                    return created(
                        saved,
                        f"{made} Reading it back failed: {api.sentence(exc.message)} It is not known whether the "
                        "main contact exists. Check with halopsa_users_search first, then add it with "
                        "halopsa_users_create if missing.",
                    )
            if email and client_id is not None and not saved.get("main_contact_email") and saved.get("main_site_id"):
                # Halo did not create the main contact: add it as a contact of the main site.
                try:
                    posted = api.first(
                        await client.post(
                            "/Users",
                            [
                                {
                                    "name": contact,
                                    "emailaddress": email,
                                    "client_id": int(client_id),
                                    "site_id": int(seg(saved["main_site_id"])),
                                    "ismaincontact": True,
                                }
                            ],
                        )
                    )
                    if posted.get("id") is None:
                        raise api.unclear("HaloPSA did not return the new contact's id")  # noqa: TRY301
                except api.ApiError as exc:
                    if exc.unknown:
                        why = (
                            "the result of creating the contact is unknown (it may already exist): check with "
                            "halopsa_users_search first, then add it with halopsa_users_create if missing."
                        )
                    elif exc.status == 429:
                        why = (
                            "the contact was NOT created (rate limit). Wait a moment, then add it with "
                            "halopsa_users_create."
                        )
                    else:
                        reason = api.sentence(exc.message)
                        why = f"the contact was not created: {reason} Add it with halopsa_users_create."
                    return created(saved, f"{made} But {why}")
                try:
                    saved = await reread(saved)
                except api.ApiError as exc:
                    reason = api.sentence(exc.message)
                    return created(
                        saved,
                        f"{made} The contact was created, but reading the client back failed: {reason} "
                        "The details shown may be incomplete.",
                    )
            result: dict[str, Any] = {k: saved[k] for k in CREATED_FIELDS if saved.get(k) not in (None, "")}
            stored = (
                ("phonenumber", phonenumber, "main_phonenumber", "the client's main site"),
                ("email", email, "main_contact_email", "the client's main contact"),
            )
            missing = [(label, where) for label, value, key, where in stored if value and not saved.get(key)]
            if missing:
                labels = " and ".join(label for label, _ in missing)
                places = " and ".join(f"{label} on {where}" for label, where in missing)
                result["warning"] = f"The client was created, but HaloPSA did not save {labels}. Set {places}."
            return result

        return await run(settings, handler)

    @mcp.tool(
        name="halopsa_clients_search", description="Search companies by name", annotations=READ, structured_output=False
    )
    async def halopsa_clients_search(query: str, limit: Limit25 = None, offset: Offset = None) -> str:
        size = cap(limit, 25)

        async def handler(client: api.HaloClient):
            if not query.strip():
                raise ToolInputError("query must not be empty.")
            return await _list(client, size, offset, query.strip(), None)

        return await run(settings, handler)
