"""Closeness in meaning: how near a text comes to descriptions of the topic.

1. The text is cut into passages of at most ``max_words`` words, on sentence ends.
2. Each passage is embedded and compared (cosine) with the anchor sentences written in
   the text's own language (``settings/<topic>/anchors/<lang>.yaml``).
3. The text's raw score is its best passage against its best anchor.
4. The raw score becomes ``z = (score - mu) / sigma``, where ``mu`` and ``sigma`` come from
   a random sample of the same collection (:func:`calibrate`). A threshold in these units
   carries over between collections and languages where a raw cosine does not.

The embedder is pluggable (:class:`Embedder`). :class:`CohereEmbedder` is the one the
shipped calibration was measured with; any other model needs its own calibration.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol, Sequence

import numpy as np
import yaml

SENTENCE_END = re.compile(r"(?<=[.!?;:])\s+(?=[\"'«(\[]?[A-ZÄÖÜÀÂÉÈÊÎÔÛÇ0-9])")


def sentences(paragraph: str) -> list[str]:
    return [s.strip() for s in SENTENCE_END.split(paragraph) if s.strip()]


def _split_long(sentence: str, max_words: int) -> list[str]:
    words = sentence.split()
    return [" ".join(words[i:i + max_words]) for i in range(0, len(words), max_words)]


def passages(text: str, max_words: int = 200) -> list[str]:
    """``text`` cut into passages of at most ``max_words`` words, keeping sentences whole
    where they fit and starting a new passage at a paragraph once one is half full."""
    out: list[str] = []
    current: list[str] = []
    count = 0
    for para in re.split(r"\n\s*\n", (text or "").replace("\r\n", "\n")):
        if current and count >= max_words / 2:
            out.append(" ".join(current)); current, count = [], 0
        for sent in sentences(" ".join(para.split())):
            n = len(sent.split())
            if n > max_words:
                if current:
                    out.append(" ".join(current)); current, count = [], 0
                out.extend(_split_long(sent, max_words))
            elif count + n <= max_words:
                current.append(sent); count += n
            else:
                out.append(" ".join(current)); current, count = [sent], n
    if current:
        out.append(" ".join(current))
    return out or ([text] if (text or "").strip() else [])


class Embedder(Protocol):
    name: str

    def documents(self, texts: Sequence[str]) -> np.ndarray: ...

    def queries(self, texts: Sequence[str]) -> np.ndarray: ...


class CohereEmbedder:
    """Cohere ``embed-v4.0`` over its REST API. Needs ``COHERE_API_KEY``."""

    name = "cohere/embed-v4.0"
    URL = "https://api.cohere.com/v2/embed"

    def __init__(self, api_key: Optional[str] = None, batch: int = 96):
        import requests

        self._key = api_key or os.environ["COHERE_API_KEY"]
        self._http = requests.Session()
        self._batch = batch
        self.tokens = 0

    def _embed(self, texts: Sequence[str], input_type: str) -> np.ndarray:
        rows = []
        for i in range(0, len(texts), self._batch):
            body = self._post({"model": "embed-v4.0", "texts": list(texts[i:i + self._batch]),
                               "input_type": input_type, "embedding_types": ["float"]})
            rows.extend(body["embeddings"]["float"])
            self.tokens += int((body.get("meta") or {}).get("billed_units", {}).get("input_tokens") or 0)
        return np.asarray(rows, dtype=np.float64)

    def _post(self, payload: dict, attempts: int = 5) -> dict:
        """POST with back-off on rate limits and server errors (Cohere answers 429 and 5xx under load)."""
        import time

        for attempt in range(attempts):
            r = self._http.post(self.URL, timeout=120, json=payload, headers={"Authorization": f"Bearer {self._key}"})
            if r.status_code not in (429, 500, 502, 503, 504) or attempt == attempts - 1:
                r.raise_for_status()
                return r.json()
            time.sleep(2 ** attempt * 3)
        raise RuntimeError("unreachable")

    def documents(self, texts):
        return self._embed(texts, "search_document")

    def queries(self, texts):
        return self._embed(texts, "search_query")


def _unit(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=1, keepdims=True)
    return m / np.where(n == 0, 1.0, n)


@dataclass(frozen=True)
class Calibration:
    mu: float
    sigma: float


class Meaning:
    """Scores texts against a topic's anchors, per language."""

    def __init__(self, anchors: dict[str, list[str]], embedder: Embedder, max_words: int = 200,
                 calibration: Optional[dict[str, dict[str, Calibration]]] = None):
        """``calibration``: ``{collection: {language: Calibration}}``."""
        self.embedder = embedder
        self.max_words = max_words
        self.calibration = calibration or {}
        self._anchor_texts = anchors
        self._anchors: dict[str, np.ndarray] = {}

    @staticmethod
    def read_anchors(folder: str | Path) -> dict[str, list[str]]:
        """``{lang: [descriptor and example sentences]}`` from ``<lang>.yaml`` files."""
        out = {}
        for path in sorted(Path(folder).glob("*.yaml")):
            spec = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            out[path.stem] = [t for facet in spec.values()
                              for t in (*(facet.get("descriptors") or []), *(facet.get("examples") or []))]
        return out

    def languages(self) -> list[str]:
        return sorted(self._anchor_texts)

    def _anchor_vectors(self, lang: str) -> np.ndarray:
        if lang not in self._anchors:
            self._anchors[lang] = _unit(self.embedder.queries(self._anchor_texts[lang]))
        return self._anchors[lang]

    def raw(self, text: str, language: str) -> Optional[float]:
        """Best passage against best anchor; None when the language has no anchors."""
        if language not in self._anchor_texts or not (text or "").strip():
            return None
        vectors = _unit(self.embedder.documents(passages(text, self.max_words)))
        with np.errstate(all="ignore"):  # macOS Accelerate warns falsely on matmul; check the result instead
            sims = vectors @ self._anchor_vectors(language).T
        if not np.isfinite(sims).all():
            raise ValueError("non-finite similarity: an embedding is invalid")
        return float(sims.max())

    def z(self, text: str, language: str, collection: str) -> Optional[float]:
        cal = (self.calibration.get(collection) or {}).get(language)
        score = self.raw(text, language)
        if cal is None or score is None:
            return None
        return (score - cal.mu) / cal.sigma


def calibrate(meaning: Meaning, sample: Sequence[str], language: str) -> Calibration:
    """Mean and spread of raw scores over a random sample of one collection's texts in
    one language. A few hundred texts are enough."""
    scores = [s for t in sample if (s := meaning.raw(t, language)) is not None]
    if len(scores) < 2:
        raise ValueError("a calibration needs at least two scored texts")
    arr = np.asarray(scores)
    return Calibration(float(arr.mean()), float(arr.std()))
