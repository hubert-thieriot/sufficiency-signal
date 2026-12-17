"""Measure the filter's calibration on random OpenParlData texts and print it as YAML.

    COHERE_API_KEY=... python scripts/calibrate.py settings/sufficiency

Federal: random items since 2020, each scored in German, French and Italian.
Cantonal and city: random recent items from every parliament but the federal one and
Liechtenstein, in the language they are written in. Paste the output into the topic's
gate.yaml. Costs about 2 million Cohere tokens.
"""
from __future__ import annotations

import argparse
import random
import re

from sufficiency_signal.collect import OpenParlData, item_text
from sufficiency_signal.filter import CohereEmbedder, Meaning, calibrate

FEDERAL_SINCE_2020 = 21000  # items since 2020 sit in the first ~21,500 by -begin_date
CANTONAL_RECENT = 15000


def language(text: str) -> str:
    words = re.findall(r"\w+", text.lower()[:20000])
    count = lambda s: sum(w in s for w in words)
    return max({"de": count({"der", "die", "und", "das", "nicht", "ist", "für"}),
                "fr": count({"le", "les", "des", "et", "est", "pour", "une", "dans"}),
                "it": count({"il", "di", "che", "della", "per", "sono", "una", "nel"})}.items(),
               key=lambda kv: kv[1])[0]


def sample_ids(client: OpenParlData, params: dict, span: int, pages: int, per_page: int, rng: random.Random) -> list[int]:
    seen: list[int] = []
    for offset in rng.sample(range(0, span - per_page), pages):
        payload = client.get("/affairs/", {**params, "offset": offset, "limit": per_page, "fields": "id"})
        seen += [r["id"] for r in payload.get("data") or [] if r["id"] not in seen]
    return seen


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("settings", help="topic folder, e.g. settings/sufficiency")
    ap.add_argument("--seed", type=int, default=20261217)
    ap.add_argument("--federal-pages", type=int, default=100)
    ap.add_argument("--cantonal-pages", type=int, default=200)
    args = ap.parse_args()
    rng = random.Random(args.seed)
    client = OpenParlData()

    federal = sample_ids(client, {"body_key": "CHE", "sort_by": "-begin_date", "exclude_null": "begin_date"},
                         FEDERAL_SINCE_2020, args.federal_pages, 3, rng)
    groups = client.get("/affairs/group_by/body_key", {"limit": 500}).get("data") or []
    bodies = [g["body_key"] for g in groups if g["body_key"] not in ("CHE", "LIE")]
    cantonal = sample_ids(client, {"body_key": ",".join(bodies), "sort_by": "-begin_date", "exclude_null": "begin_date"},
                          CANTONAL_RECENT, args.cantonal_pages, 3, rng)

    texts: dict[tuple[str, str], list[str]] = {}
    for collection, ids in (("federal", federal), ("cantonal", cantonal)):
        for i in range(0, len(ids), 20):
            for affair in client.affairs(ids=ids[i:i + 20], sort_by="id"):
                affair = client.complete(affair) if any(affair.incomplete.values()) else affair
                if collection == "federal":
                    for lang in ("de", "fr", "it"):
                        if (t := item_text(affair, lang)[:60000]).strip():
                            texts.setdefault((collection, lang), []).append(t)
                elif (t := item_text(affair)[:60000]).strip():
                    texts.setdefault((collection, language(t)), []).append(t)

    meaning = Meaning(Meaning.read_anchors(f"{args.settings}/anchors"), CohereEmbedder())
    print("calibration:")
    for collection in ("cantonal", "federal"):
        print(f"  {collection}:")
        for lang in meaning.languages():
            sample = texts.get((collection, lang), [])
            if len(sample) >= 30:
                cal = calibrate(meaning, sample, lang)
                print(f"    {lang}: {{mu: {cal.mu:.6f}, sigma: {cal.sigma:.6f}}}  # n={len(sample)}")


if __name__ == "__main__":
    main()
