from sufficiency_signal.filter.meaning import passages
from sufficiency_signal.people.names import Name, Roster
from sufficiency_signal.people.roster import Member


def test_passages_keep_every_word_under_limit():
    text = "Erster Satz hier. " * 50 + "\n\n" + " ".join(["wort"] * 450)
    out = passages(text, max_words=200)
    assert all(len(p.split()) <= 200 for p in out)
    assert sum(len(p.split()) for p in out) == len(text.split())


def _m(i, first, last):
    return Member(i, f"{first} {last}", first, last, "Grüne", "ZH", True)


def test_roster_full_name_surname_and_ambiguity():
    r = Roster([_m(1, "Irène", "Meier"), _m(2, "Hans", "Meier"), _m(3, "Anna", "Zürcher"), _m(4, "Li", "Wu")])
    assert r.match(Name("Irene Meier", 0, 0)).member.person_id == 1
    assert r.match(Name("Meier Hans", 0, 0)).member.person_id == 2
    assert r.match(Name("Meier", 0, 0)).how == "ambiguous"
    assert r.match(Name("Zürcher", 0, 0)).member.person_id == 3
    assert r.match(Name("Wu", 0, 0)).how == "none"  # too short to match alone
    assert r.match(Name("Peter Muster", 0, 0)).member is None


def test_initials_double_surname_and_repeated_records():
    r = Roster([_m(1, "Thomas", "Fischer"), _m(2, "Anna", "Fischer"), _m(3, "Laurence", "Fehlmann Rielle"),
                Member(4, "Dario Engeler", "Dario", "Engeler", "SP", "ZH", False),
                Member(5, "Dario Engeler", "Dario", "Engeler", "SP", "ZH", True)])
    assert r.match(Name("T. Fischer", 0, 0)).member.person_id == 1
    assert r.match(Name("Fehlmann Rielle", 0, 0)).member.person_id == 3
    m = r.match(Name("Dario Engeler", 0, 0))
    assert (m.member.person_id, m.how) == (5, "full name, several records")
    assert r.match(Name("Ch. Fischer", 0, 0)).member is None


def test_fix_encoding():
    from sufficiency_signal.people.authors import fix_encoding
    assert fix_encoding("Die GrÃ¼ne") == "Die Grüne"
    assert fix_encoding("Die Grünen") == "Die Grünen"
    assert fix_encoding(None) is None
