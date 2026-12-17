from pathlib import Path

import yaml

from sufficiency_signal.filter.phrases import Phrases


def _lists(tmp_path, facets, scope=None):
    p = tmp_path / "w.yaml"
    p.write_text(yaml.safe_dump({"facets": facets, "language_scope": scope or {}}), encoding="utf-8")
    return Phrases.load([p])


def test_stem_and_boundary(tmp_path):
    ph = _lists(tmp_path, {"energy": {"terms_by_language": {"de": ["Stromspar*", "Abbruch"]}}})
    assert [h.phrase for h in ph.hits("Eine Stromsparkampagne", "de")] == ["Stromspar*"]
    assert ph.hits("Die Abbrucharbeiten", "de") == []
    assert ph.hits("kein Abbruch", "de")


def test_whitespace_run_and_star_per_word(tmp_path):
    ph = _lists(tmp_path, {"housing": {"terms_by_language": {"de": ["zu grosse Wohnung*"]}}})
    assert ph.hits("in  zu\ngrosse   Wohnungen", "de")
    assert not ph.hits("zu grossen Wohnungen", "de")


def test_single_word_only_in_own_language(tmp_path):
    ph = _lists(tmp_path, {"x": {"terms_by_language": {"de": ["Moratorium", "kein Ausbau"]}}},
                {"single_word_terms": "document_language", "multi_word_terms": "all_languages"})
    assert ph.hits("un moratorium", "it") == []
    assert ph.hits("kein Ausbau", "fr")
    assert ph.hits("un moratorium", None)


def test_shipped_lists_load():
    root = Path(__file__).parents[1] / "settings" / "sufficiency" / "phrases"
    assert len(Phrases.load(sorted(root.glob("*.yaml")))) > 100
