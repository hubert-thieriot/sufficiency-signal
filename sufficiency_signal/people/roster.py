"""The members of a parliament, from OpenParlData.

Only what is needed to recognise a member is kept: id, name, party, parliament and
whether they still sit. OpenParlData also holds addresses and birthdays; they are not read.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..collect.openparldata import OpenParlData
from .authors import fix_encoding


@dataclass(frozen=True)
class Member:
    person_id: int
    fullname: str
    firstname: str
    lastname: str
    party: Optional[str]
    body_key: str
    active: bool


def members(client: OpenParlData, body_key: str, page: int = 200) -> list[Member]:
    """Every member, past and present, of one parliament (``body_key``: ``CHE``, ``ZH``...)."""
    out, offset = [], 0
    while True:
        payload = client.get("/persons/", {"body_key": body_key, "offset": offset, "limit": page, "sort_by": "id"})
        rows = payload.get("data") or []
        for r in rows:
            party = r.get("party_harmonized") or r.get("party") or {}
            out.append(Member(
                person_id=int(r["id"]),
                fullname=fix_encoding((r.get("fullname") or "").strip()),
                firstname=fix_encoding((r.get("firstname") or "").strip()),
                lastname=fix_encoding((r.get("lastname") or "").strip()),
                party=fix_encoding(party.get("de") or next(iter(party.values()), None)),
                body_key=body_key,
                active=bool(r.get("active")),
            ))
        if not (payload.get("meta") or {}).get("has_more") or not rows:
            return out
        offset += len(rows)
