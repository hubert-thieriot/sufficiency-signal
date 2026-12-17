"""Who wrote a parliamentary item, as the parliament itself records it.

OpenParlData lists each item's contributors with a harmonised role. Authors carry the
role ``Urheber/in`` (first signatory, ``Auteur``, ``Presentata``... in the source).
About 69% of a sample of 1,335 recent items named one (17 December 2026); items such
as government bills often have none.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..collect.openparldata import Affair

AUTHOR_ROLE = "Urheber/in"


@dataclass(frozen=True)
class Author:
    name: str
    kind: str  # "person" | "group" (a party group, a committee, the government)
    party: Optional[str]
    person_id: Optional[int]  # OpenParlData's id, when the author is a member
    body_key: str


def authors(affair: Affair) -> list[Author]:
    """The item's authors, first signatory first."""
    found = sorted((c for c in affair.contributors if c.role_de == AUTHOR_ROLE),
                   key=lambda c: (c.position is None, c.position or 0))
    out, seen = [], set()
    for c in found:
        name = c.fullname or " ".join(x for x in (c.firstname, c.lastname) if x)
        if not name or name in seen:
            continue
        seen.add(name)
        party = c.party.get("de") or next(iter(c.party.values()), None)
        out.append(Author(name, c.kind, party, c.person_id, affair.body_key))
    return out
