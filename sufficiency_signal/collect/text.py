"""One item's text, in one language."""
from __future__ import annotations

from typing import Optional

from .openparldata import Affair


def item_text(affair: Affair, language: Optional[str] = None) -> str:
    """Title and body of an item.

    Cantonal and city items carry documents (``docs``) with extracted text, usually in
    one language. Federal items carry text blocks (submitted text, reasons, the
    government's answer) in German, French and Italian: ``language`` picks one
    (default German, the language every federal item is translated into).
    """
    language = language or "de"
    title = affair.titles.get(language) or next(iter(affair.titles.values()), "")
    body = [d.text for d in affair.docs if d.text]
    if not body:
        body = [b for tb in affair.texts if (b := tb.text.get(language)) and b.strip() != title.strip()]
    return "\n\n".join(x for x in [title, *body] if x)
