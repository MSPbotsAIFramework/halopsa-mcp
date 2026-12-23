"""HaloPSA wording and flags for the generated tools (hooks read by generated.py)."""

import re

from .generated_ops import OPS

# Tools whose job is to return a password / secret in plain text; they are not withheld or cut.
SECRET_BASES = (
    "/licenseinfo/password",
    "/assetdiscoverycredential",
    "/mailboxcredential",
    "/keyvault",
    "/passwordfield",
    "/securesecretlink",
    "/scimconnection",
    "/application",
    "/webhook",
    "/mailbox",
    "/certificate",
    "/deviceflow",
)
SECRET_PATHS = frozenset(SECRET_BASES) | frozenset(b + "/{id}" for b in SECRET_BASES) | {"/securesecretlink/validate"}
SECRET_TOOLS = frozenset(
    op["name"]
    for op in OPS
    if (op["cls"] == "restricted_read" and op["path"].lower() in SECRET_PATHS) or op["path"] == "/LoginToken"
)
PAGING_PARAMS = (("page_size", "page_no"), ("limit", "offset"))

_SEG = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _phrase(path: str) -> str:
    words = []
    for seg in (s for s in path.strip("/").split("/") if not s.startswith("{")):
        words += [w if w.isupper() and len(w) > 1 else w.lower() for w in _SEG.sub(" ", seg).split()]
    return " ".join(words)


def _one_segment(op) -> bool:
    return len([s for s in op["path"].strip("/").split("/") if not s.startswith("{")]) == 1 and "{" not in op["path"]


def _effect(op) -> str:
    m = op["method"]
    if m == "DELETE":
        return "Permanent: cannot be undone."
    if m == "POST" and op["name"].startswith("halopsa_save_") and _one_segment(op):
        return "No id: creates; with id: overwrites (old values lost). Resending duplicates."
    if op["path"] == "/LoginToken":
        return "Creates a login token that gives that user's access until it expires."
    if m in ("PUT", "PATCH"):
        return "Overwrites the fields sent; old values are lost."
    return "Runs an action; may not be reversible; do not repeat."


EFFECTS = {op["name"]: _effect(op) for op in OPS if op["cls"] in ("write", "high_risk")}
# a save is also an update of the record it names, so it counts as an overwrite
OVERWRITES = frozenset(
    op["name"]
    for op in OPS
    if op["cls"] == "write" and op["method"] == "POST" and op["name"].startswith("halopsa_save_") and _one_segment(op)
)
NOT_IDEMPOTENT = frozenset(op["name"] for op in OPS if op["cls"] in ("write", "high_risk") and op["method"] != "DELETE")

FILE_BODY_KEYS = ("data_base64",)
