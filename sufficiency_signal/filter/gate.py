"""The filter's verdict: phrases and meaning together.

A text passes if

* it uses a phrase and its meaning score is at least ``confirm_z``, or
* its meaning score is at least ``alone_z``, with no phrase needed.

A text whose language has no anchors, or whose collection and language have no
calibration, keeps its phrase verdict.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

from .meaning import Calibration, Embedder, Meaning
from .phrases import Hit, Phrases


@dataclass
class Verdict:
    keep: bool
    why: str  # "phrase+meaning" | "meaning alone" | "phrase, unscored" | "no"
    z: Optional[float]
    hits: list[Hit] = field(default_factory=list)


class Gate:
    def __init__(self, phrases: Phrases, meaning: Meaning, confirm_z: float, alone_z: float):
        if not alone_z > confirm_z:
            raise ValueError("alone_z must be above confirm_z")
        self.phrases, self.meaning = phrases, meaning
        self.confirm_z, self.alone_z = confirm_z, alone_z

    @classmethod
    def from_settings(cls, folder: str | Path, embedder: Embedder) -> "Gate":
        """Load a topic folder: ``gate.yaml``, ``phrases/*.yaml``, ``anchors/<lang>.yaml``."""
        folder = Path(folder)
        spec = yaml.safe_load((folder / "gate.yaml").read_text(encoding="utf-8"))
        cal = {coll: {lang: Calibration(**row) for lang, row in langs.items()}
               for coll, langs in (spec.get("calibration") or {}).items()}
        meaning = Meaning(Meaning.read_anchors(folder / "anchors"), embedder,
                          max_words=spec.get("max_words", 200), calibration=cal)
        phrases = Phrases.load(sorted((folder / "phrases").glob("*.yaml")))
        return cls(phrases, meaning, spec["confirm_z"], spec["alone_z"])

    def judge(self, text: str, language: Optional[str], collection: str) -> Verdict:
        """``collection`` names the calibration to read (``federal``, ``cantonal``...)."""
        language = (language or "").lower()[:2] or None
        hits = self.phrases.hits(text, language)
        z = self.meaning.z(text, language, collection) if language else None
        if z is None:
            return Verdict(bool(hits), "phrase, unscored" if hits else "no", None, hits)
        if hits and z >= self.confirm_z:
            return Verdict(True, "phrase+meaning", z, hits)
        if z >= self.alone_z:
            return Verdict(True, "meaning alone", z, hits)
        return Verdict(False, "no", z, hits)
