"""Names of people in a text (Stanza), and which parliament members they are.

Stanza's named-entity models for German, French and Italian find the names. A name is
matched to a member only when it can be told apart:

* the full name ("Irène Meier", "Meier Irène") matches a member of that name. Where
  several records share it (the same person in two terms, usually), the sitting member's
  record is taken and the match says so;
* initials and a surname ("I. Meier", "Ch. Hartmann") match when exactly one member has
  that surname and a first name starting with those letters;
* a surname alone ("Meier", "Fehlmann Rielle") matches when exactly one member of the
  parliament carries it. Surnames shorter than 4 letters never match alone.

A name that matches nobody, or several people, stays unmatched. Unmatched names may be
private people: keep them out of anything published.
"""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable, Optional

from .roster import Member

MIN_SURNAME = 4
INITIAL = re.compile(r"[a-z]{1,2}\.")
_PIPELINES: dict[str, object] = {}


@dataclass(frozen=True)
class Name:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class Match:
    name: Name
    member: Optional[Member]
    how: str  # "full name" | "full name, several records" | "initials" | "surname" | "ambiguous" | "none"


def find_names(text: str, language: str) -> list[Name]:
    """People named in ``text`` (``language``: de, fr or it). Downloads the Stanza model
    on first use (about 200-400 MB per language)."""
    import stanza

    if language not in _PIPELINES:
        stanza.download(language, processors="tokenize,ner", verbose=False)
        _PIPELINES[language] = stanza.Pipeline(language, processors="tokenize,ner", verbose=False)
    doc = _PIPELINES[language](text)
    return [Name(e.text, e.start_char, e.end_char) for e in doc.ents if e.type == "PER"]


def key(name: str) -> str:
    """Lowercase, no accents, single spaces: "Irène  Meier-Huber" -> "irene meier-huber"."""
    flat = unicodedata.normalize("NFKD", name)
    flat = "".join(c for c in flat if not unicodedata.combining(c))
    return " ".join(flat.lower().replace("’", "'").split())


class Roster:
    """Members indexed for matching."""

    def __init__(self, members: Iterable[Member]):
        self._full: dict[str, set[int]] = defaultdict(set)
        self._surname: dict[str, set[int]] = defaultdict(set)
        self._by_id: dict[int, Member] = {}
        for m in members:
            self._by_id[m.person_id] = m
            for form in (m.fullname, f"{m.firstname} {m.lastname}", f"{m.lastname} {m.firstname}"):
                if form.strip():
                    self._full[key(form)].add(m.person_id)
            if m.lastname:
                self._surname[key(m.lastname)].add(m.person_id)

    def match(self, name: Name) -> Match:
        k = key(name.text)
        ids = self._full.get(k)
        if ids:
            if len(ids) == 1:
                return Match(name, self._by_id[next(iter(ids))], "full name")
            best = sorted((self._by_id[i] for i in ids), key=lambda m: (not m.active, -m.person_id))[0]
            return Match(name, best, "full name, several records")
        parts = k.split(" ")
        initials = []
        while len(parts) > 1 and INITIAL.fullmatch(parts[0]):
            initials.append(parts.pop(0).rstrip("."))
        surname = " ".join(parts)
        ids = self._surname.get(surname)
        if initials and ids:
            first = "".join(initials)
            hit = [i for i in ids if key(self._by_id[i].firstname).replace("-", "").replace(" ", "").startswith(first)]
            if len(hit) == 1:
                return Match(name, self._by_id[hit[0]], "initials")
            return Match(name, None, "ambiguous" if hit or len(ids) > 1 else "none")
        if ids and len(surname) >= MIN_SURNAME:
            if len(ids) == 1:
                return Match(name, self._by_id[next(iter(ids))], "surname")
            return Match(name, None, "ambiguous")
        return Match(name, None, "none")

    def match_all(self, names: Iterable[Name]) -> list[Match]:
        return [self.match(n) for n in names]
