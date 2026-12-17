"""A stand-alone client for OpenParlData.ch (https://api.openparldata.ch/v1).

OpenParlData harmonises the open data of the Swiss cantonal and city
parliaments (and the federal one) behind one REST API: *affairs* (Geschäfte:
motions, interpellations, questions, bills, ...) with their *docs* (the
documents, text already extracted), *texts* (descriptive text blocks) and
*contributors* (authors, responsible department).

Standard library plus ``requests``. It returns plain records (``Affair``,
``Doc``, ``TextBlock``, ``Contributor``); what to store is the caller's choice.

Licence of the data: CC BY 4.0. Credit: "Source: OpenParlData.ch" (:data:`CREDIT`).
The API is in beta.

What the API does (measured 2026-12-11):

* ``/affairs/`` lists with ``body_key=<csv>``, ``sort_by=-begin_date,-id``,
  ``exclude_null=begin_date``, ``expand=docs,texts,contributors`` and
  ``offset``/``limit``. **There is no date filter**: an unknown query key is
  silently ignored and returns the whole table (``begin_date_from=...`` gave
  ``total_records`` 8,505 for a canton that has 8,505), so a window is a SORT
  plus a stop, never a filter. ``offset`` is capped at 100,000.
* ``updated_at`` moves when a document is added (167 of 167 late documents
  sit under an affair whose ``updated_at`` is on or after the document's
  date), so ``sort_by=-updated_at`` finds late documents.
* A descending sort on ``begin_date`` lists affairs WITHOUT a date first.
* An expanded relation holds up to 100 rows with a ``meta.has_more``;
  :meth:`OpenParlData.complete` reads the rest from the relation endpoint.
* It answers 500/502/503/504 and times out under load: every read retries with
  back-off, and a page that still fails is split down to single affairs. An
  affair that cannot be read is recorded in :attr:`OpenParlData.failures`
  (never skipped silently); the caller decides what an incomplete walk means.
"""
from __future__ import annotations

import html
import json
import logging
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Any, Optional

import requests

logger = logging.getLogger(__name__)

API = "https://api.openparldata.ch/v1"
CREDIT = "Source: OpenParlData.ch"
LICENCE = "CC BY 4.0"
LICENCE_URL = "https://creativecommons.org/licenses/by/4.0/"
MIN_INTERVAL = 1.0
TIMEOUT = 120
MAX_BYTES = 60_000_000
PAGE_SIZE = 50
OFFSET_CAP = 100_000
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
EXPAND = "docs,texts,contributors"
#: The languages the API writes titles and texts in (``rm`` and ``en`` exist as labels only).
LANGUAGES = ("de", "fr", "it", "rm", "en")

#: ``get(path, params) -> parsed JSON`` (injected in tests).
Get = Callable[[str, dict], Any]


class OpenParlDataError(RuntimeError):
    """A read that did not succeed after its retries."""


@dataclass(frozen=True)
class Body:
    """A parliament the API indexes: a canton, a city, or the Confederation."""
    key: str
    type: str  # "canton" | "city" | "country" | ...
    canton: Optional[str]
    names: dict[str, str]
    language: Optional[str]  # the body's own working language, lower case
    affairs: int

    def name(self, lang: Optional[str] = None) -> str:
        for code in (lang, self.language, "de", "fr", "it", "en"):
            if code and self.names.get(code):
                return self.names[code]
        return self.key


@dataclass(frozen=True)
class Doc:
    id: int
    name: str
    category: dict[str, str]
    category_harmonized: Optional[str]
    date: Optional[date]
    language: Optional[str]  # as labelled by the API ("de", "fr;de", None): NOT reliable
    format: Optional[str]
    size: Optional[int]
    url: Optional[str]  # the publisher's file
    file_hash: Optional[str]  # sha256 of the file, from files.openparldata.ch/doc/<BODY>/<sha256>
    text: str  # extracted, cleaned; "" when the API holds none


@dataclass(frozen=True)
class TextBlock:
    id: int
    type: dict[str, str]
    date: Optional[date]
    text: dict[str, str]  # language -> plain text


@dataclass(frozen=True)
class Contributor:
    kind: str  # "person" | "group"
    role: dict[str, str]  # role_harmonized, per language
    fullname: Optional[str]
    firstname: Optional[str]
    lastname: Optional[str]
    party: dict[str, str]
    person_id: Optional[int]
    group_id: Optional[int]
    position: Optional[int]

    @property
    def role_de(self) -> str:
        return (self.role.get("de") or "").strip()


@dataclass
class Affair:
    id: int
    body_key: str
    number: Optional[str]
    external_id: Optional[str]
    titles: dict[str, str]
    title_long: dict[str, str]
    type_name: dict[str, str]
    type_harmonized: dict[str, str]
    state_name: dict[str, str]
    begin_date: Optional[date]
    created_at: Optional[datetime]
    updated_at: Optional[datetime]
    urls: dict[str, str]  # language -> the public permalink on the parliament's own site
    docs: list[Doc] = field(default_factory=list)
    texts: list[TextBlock] = field(default_factory=list)
    contributors: list[Contributor] = field(default_factory=list)
    #: relation -> True when the expanded page held fewer rows than the API has.
    incomplete: dict[str, bool] = field(default_factory=dict)

    @property
    def api_url(self) -> str:
        return f"{API}/affairs/{self.id}"


@dataclass(frozen=True)
class Failure:
    """A read that did not succeed: never a silently smaller census."""
    what: str
    offset: Optional[int]
    error: str


# -- plain-text helpers --------------------------------------------------------------

class _Strip(HTMLParser):
    BLOCKS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []

    def handle_starttag(self, tag, attrs):  # noqa: ARG002
        if tag in self.BLOCKS:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.BLOCKS:
            self.out.append("\n")

    def handle_data(self, data):
        self.out.append(data)


_SPACES = re.compile(r"[ \t   ]+")
_BLANKS = re.compile(r"\n{3,}")


def clean_text(text: Optional[str]) -> str:
    """A document text without PDF-extraction padding: no-break spaces become
    spaces, runs of spaces one, every line stripped, three or more blank lines
    two."""
    if not text:
        return ""
    lines = [_SPACES.sub(" ", line).strip() for line in str(text).replace("\r", "\n").split("\n")]
    return _BLANKS.sub("\n\n", "\n".join(lines)).strip()


def html_to_plain(value: str) -> str:
    parser = _Strip()
    parser.feed(value)
    return clean_text(html.unescape("".join(parser.out)))


# -- normalisation: the API's rows to plain records ------------------------------------

def _lang_map(value: Any) -> dict[str, str]:
    """A nested ``{lang: text}`` field without empty values (a flat string is
    kept under ``""``)."""
    if isinstance(value, dict):
        return {str(k): str(v).strip() for k, v in value.items() if isinstance(v, str) and v.strip()}
    if isinstance(value, str) and value.strip():
        return {"": value.strip()}
    return {}


def _day(value: Any) -> Optional[date]:
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _instant(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _rows(value: Any) -> list[dict]:
    rows = value.get("data") if isinstance(value, dict) else value
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _more(value: Any) -> bool:
    meta = value.get("meta") if isinstance(value, dict) else None
    return bool(isinstance(meta, dict) and meta.get("has_more"))


_FILE_HASH = re.compile(r"/doc/[^/]+/([0-9a-f]{64})/?$")


def normalise_doc(row: dict) -> Doc:
    match = _FILE_HASH.search(str(row.get("url_oparl") or ""))
    size = row.get("size")
    return Doc(
        id=int(row["id"]), name=clean_text(row.get("name")),
        category=_lang_map(row.get("category")),
        category_harmonized=row.get("category_harmonized") or None,
        date=_day(row.get("date")), language=(str(row["language"]).strip().lower() or None) if row.get("language") else None,
        format=row.get("format") or None, size=int(size) if isinstance(size, (int, float)) else None,
        url=row.get("url") or None, file_hash=match.group(1) if match else None,
        text=clean_text(row.get("text")))


def normalise_text(row: dict) -> TextBlock:
    raw = row.get("text")
    fmt = str(row.get("text_format") or "").lower()
    langs = {k: (html_to_plain(v) if fmt == "html" else clean_text(v))
             for k, v in raw.items() if isinstance(v, str)} if isinstance(raw, dict) else {}
    return TextBlock(id=int(row["id"]), type=_lang_map(row.get("type")), date=_day(row.get("text_date")),
                     text={k: v for k, v in langs.items() if v})


def normalise_contributor(row: dict) -> Contributor:
    pos = row.get("position")
    return Contributor(
        kind=str(row.get("type") or ""), role=_lang_map(row.get("role_harmonized")) or _lang_map(row.get("role")),
        fullname=(row.get("fullname") or "").strip() or None, firstname=(row.get("firstname") or "").strip() or None,
        lastname=(row.get("lastname") or "").strip() or None, party=_lang_map(row.get("party_harmonized")) or _lang_map(row.get("party")),
        person_id=row.get("person_id"), group_id=row.get("group_id"), position=int(pos) if isinstance(pos, (int, float)) else None)


def normalise_affair(row: dict) -> Affair:
    """One affair row (with its expanded ``docs``/``texts``/``contributors``, when
    asked for) as a plain :class:`Affair`."""
    affair = Affair(
        id=int(row["id"]), body_key=str(row.get("body_key") or ""), number=row.get("number") or None,
        external_id=row.get("external_id") or None, titles=_lang_map(row.get("title")),
        title_long=_lang_map(row.get("title_long")), type_name=_lang_map(row.get("type_name")),
        type_harmonized=_lang_map(row.get("type_harmonized")), state_name=_lang_map(row.get("state_name")),
        begin_date=_day(row.get("begin_date")), created_at=_instant(row.get("created_at")),
        updated_at=_instant(row.get("updated_at")), urls=_lang_map(row.get("url_external")))
    for name, build, store in (("docs", normalise_doc, "docs"), ("texts", normalise_text, "texts"),
                               ("contributors", normalise_contributor, "contributors")):
        value = row.get(name)
        setattr(affair, store, [build(r) for r in _rows(value)])
        affair.incomplete[name] = _more(value)
    return affair


# -- the client -------------------------------------------------------------------------

class OpenParlData:
    """Serial, paced, retried reads. ``get`` replaces the HTTP transport (tests,
    or a caller's own session); ``on_request`` is called after every HTTP read
    (the adapter counts calls there)."""

    def __init__(self, *, user_agent: str = "openparldata-client/0.1", min_interval: float = MIN_INTERVAL,
                 timeout: float = TIMEOUT, max_bytes: int = MAX_BYTES, retries: int = 4,
                 get: Optional[Get] = None, on_request: Optional[Callable[[], None]] = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> None:
        self.min_interval, self.timeout, self.max_bytes, self.retries = min_interval, timeout, max_bytes, retries
        self.requests = 0
        self.failures: list[Failure] = []
        self._get = get or self._http_get
        self._on_request, self._sleep, self._clock = on_request, sleep, clock
        self._last = float("-inf")
        self._session = requests.Session() if get is None else None
        if self._session is not None:
            self._session.headers.update({"User-Agent": user_agent, "Accept": "application/json"})

    def close(self) -> None:
        if self._session is not None:
            self._session.close()

    # transport ----------------------------------------------------------------------
    def _pace(self) -> None:
        wait = self._last + self.min_interval - self._clock()
        if wait > 0:
            self._sleep(wait)
        self._last = self._clock()

    def _http_get(self, path: str, params: dict) -> Any:
        assert self._session is not None
        last = "no attempt"
        for attempt in range(self.retries + 1):
            self._pace()
            delay = 0.0
            try:
                with self._session.get(API + path, params=params, timeout=self.timeout, stream=True) as r:
                    self.requests += 1
                    if self._on_request:
                        self._on_request()
                    if r.status_code in RETRY_STATUS:
                        last = f"HTTP {r.status_code}"
                        retry_after = r.headers.get("Retry-After", "")
                        delay = float(retry_after) if retry_after.isdigit() else 0.0
                    elif r.status_code != 200:
                        raise OpenParlDataError(f"HTTP {r.status_code} for {path}: {r.text[:200]}")
                    else:
                        body = bytearray()
                        for block in r.iter_content(65536):
                            body.extend(block)
                            if len(body) > self.max_bytes:
                                raise OpenParlDataError(f"response for {path} exceeds {self.max_bytes} bytes")
                        return json.loads(bytes(body))
            except (requests.ConnectionError, requests.Timeout, ValueError) as exc:
                last = f"{type(exc).__name__}: {exc}"[:200]
            if attempt < self.retries:
                self._sleep(max(delay, min(60.0, 5.0 * 2 ** attempt)))
        raise OpenParlDataError(f"{path} {params.get('offset', '')} failed after {self.retries + 1} attempts ({last})")

    def get(self, path: str, params: Optional[dict] = None) -> Any:
        return self._get(path, dict(params or {}))

    # bodies ---------------------------------------------------------------------------
    def bodies(self) -> list[Body]:
        """Every parliament that holds affairs, with its names and working
        language (two reads)."""
        counted = _rows(self.get("/affairs/group_by/body_key", {"limit": 500}))
        keys = [str(r["body_key"]) for r in counted if r.get("body_key")]
        info = {str(r["body_key"]): r for r in _rows(self.get("/bodies/", {"body_key": ",".join(keys), "limit": 500}))}
        out = []
        for r in counted:
            key = str(r.get("body_key") or "")
            if not key:
                continue
            extra = info.get(key, {})
            lang = str(extra.get("lang") or extra.get("languages") or "").strip().lower()
            out.append(Body(key=key, type=str(r.get("body_type") or extra.get("type") or ""),
                            canton=r.get("canton_key") or extra.get("canton_key"),
                            names=_lang_map(r.get("body_name")) or _lang_map(extra.get("name")),
                            language=lang if lang in ("de", "fr", "it", "rm") else None,
                            affairs=int(r.get("count") or 0)))
        return out

    # affairs --------------------------------------------------------------------------
    def affairs(self, *, body_keys: Optional[list[str]] = None, ids: Optional[list[int]] = None,
                sort_by: str = "-updated_at,-id", dated_only: bool = False, expand: Optional[str] = EXPAND,
                fields: Optional[str] = None, page_size: int = PAGE_SIZE, offset: int = 0) -> Iterator[Affair]:
        """Affairs in the order of ``sort_by``, page by page (lazy: a caller that
        stops reading stops paying). ``fields`` with ``expand=None`` is the LIGHT
        listing (a page of 500 is ~50 kB, a heavy page of 50 with documents
        ~170-700 kB). A page that fails after its retries is read again in
        smaller pages, down to one affair; an affair that still fails goes to
        :attr:`failures` and the walk moves one place on. Each affair is yielded
        once."""
        params: dict[str, Any] = {"sort_by": sort_by}
        if expand:
            params["expand"] = expand
        if fields:
            params["fields"] = fields
        if body_keys:
            params["body_key"] = ",".join(body_keys)
        if ids is not None:
            params["id"] = ",".join(str(i) for i in ids)
        if dated_only:
            params["exclude_null"] = "begin_date"
        seen: set[int] = set()
        while offset < OFFSET_CAP:
            rows, step, has_more = self._page(params, offset, page_size)
            for row in rows:
                affair = normalise_affair(row)
                if affair.id not in seen:
                    seen.add(affair.id)
                    yield affair
            offset += step
            if not has_more or not step:
                return
        self.failures.append(Failure("affairs", offset, f"offset cap {OFFSET_CAP} reached; walk is incomplete"))

    def _page(self, params: dict, offset: int, size: int) -> tuple[list[dict], int, bool]:
        try:
            payload = self.get("/affairs/", {**params, "offset": offset, "limit": size})
        except OpenParlDataError as exc:
            if size <= 1:
                self.failures.append(Failure("affair", offset, str(exc)))
                return [], 1, True
            logger.warning("openparldata: page offset=%s limit=%s failed (%s); splitting", offset, size, exc)
            rows: list[dict] = []
            read = 0
            small = max(1, size // 5)
            while read < size:
                part, step, more = self._page(params, offset + read, min(small, size - read))
                rows.extend(part)
                read += step
                if not more:
                    return rows, read, False
            return rows, read, True
        data = _rows(payload)
        return data, len(data), _more(payload) and bool(data)

    def complete(self, affair: Affair) -> Affair:
        """Read the rest of an expanded relation that held more rows than one
        page (a consultation with 150 documents). A relation that cannot be
        read in full is recorded in :attr:`failures` and stays flagged
        ``incomplete``."""
        for name, build in (("docs", normalise_doc), ("texts", normalise_text), ("contributors", normalise_contributor)):
            if not affair.incomplete.get(name):
                continue
            rows: list[dict] = []
            offset = 0
            try:
                while True:
                    payload = self.get(f"/affairs/{affair.id}/{name}", {"offset": offset, "limit": 100, "sort_by": "id"})
                    page = _rows(payload)
                    rows.extend(page)
                    offset += len(page)
                    if not page or not _more(payload):
                        break
            except OpenParlDataError as exc:
                self.failures.append(Failure(f"affair {affair.id} {name}", offset, str(exc)))
                continue
            setattr(affair, name, [build(r) for r in rows])
            affair.incomplete[name] = False
        return affair
