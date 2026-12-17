"""Phrase matching: does a text use one of the word list's phrases?

A word list is a YAML file (see ``settings/sufficiency/phrases/``)::

    facets:
      energy:
        terms_by_language:
          de: [Stromspar*, Strassenbeleuchtung*]
          fr: [réduire la consommation]
    language_scope:
      single_word_terms: document_language   # or all_languages
      multi_word_terms: all_languages

Matching rules:

* lowercase, on word boundaries: ``Abbruch`` does not match inside ``Abbrucharbeiten``;
* a trailing ``*`` on a word lets it inflect: ``Stromspar*`` matches ``Stromsparkampagne``.
  The star is per word, so ``zu grosse Wohnung*`` needs both words in that order;
* a word without a star may still take ``s``, ``es``, ``ed`` or ``ing``;
* a space in a phrase matches any run of whitespace (PDF text is often justified);
* with ``single_word_terms: document_language``, a one-word phrase only counts in a text
  of its own language (``Moratorium`` means one thing in German and another in Italian);
  phrases of several words count in every language. A text of unknown language is
  checked against every phrase.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

import yaml

STEM = "*"


def _word_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def word_pattern(word: str) -> str:
    """Regex for one word of a phrase."""
    if word.endswith(STEM):
        core = word[:-1]
        lead = r"\b" if core and _word_char(core[0]) else ""
        return lead + re.escape(core) + r"\w*"
    lead = r"\b" if word and _word_char(word[0]) else ""
    trail = r"\b" if word and _word_char(word[-1]) else ""
    return lead + re.escape(word) + r"(?:s|es|ed|ing)?" + trail


def phrase_pattern(phrase: str) -> str:
    return r"\s+".join(word_pattern(w) for w in phrase.lower().split())


@dataclass(frozen=True)
class Hit:
    facet: str
    phrase: str
    language: str
    start: int
    end: int


@dataclass
class _Term:
    facet: str
    phrase: str
    language: str
    single_word: bool
    regex: re.Pattern


class Phrases:
    """One or more word lists, compiled once."""

    def __init__(self, terms: list[_Term], single_word_in_own_language: bool, multi_word_in_own_language: bool):
        self._terms = terms
        self._single_own = single_word_in_own_language
        self._multi_own = multi_word_in_own_language

    @classmethod
    def load(cls, paths: Iterable[str | Path]) -> "Phrases":
        terms: list[_Term] = []
        single_own = multi_own = False
        for path in paths:
            spec = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
            scope = spec.get("language_scope") or {}
            single_own |= scope.get("single_word_terms") == "document_language"
            multi_own |= scope.get("multi_word_terms") == "document_language"
            for facet, body in (spec.get("facets") or {}).items():
                for lang, phrases in (body.get("terms_by_language") or {}).items():
                    for phrase in phrases or []:
                        phrase = str(phrase).strip()
                        if phrase:
                            terms.append(_Term(facet, phrase, lang, len(phrase.split()) == 1,
                                               re.compile(phrase_pattern(phrase))))
        return cls(terms, single_own, multi_own)

    def __len__(self) -> int:
        return len(self._terms)

    def _applies(self, term: _Term, language: Optional[str]) -> bool:
        if not language:
            return True
        own = self._single_own if term.single_word else self._multi_own
        return not own or term.language == language

    def hits(self, text: str, language: Optional[str] = None) -> list[Hit]:
        """Every phrase found in ``text`` (first occurrence of each)."""
        low = (text or "").lower()
        language = (language or "").lower()[:2] or None
        found = []
        for term in self._terms:
            if self._applies(term, language) and (m := term.regex.search(low)):
                found.append(Hit(term.facet, term.phrase, term.language, m.start(), m.end()))
        return found
