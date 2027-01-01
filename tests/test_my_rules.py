import json

import pytest
from test_skip_rules import doc_of

from reader.my_rules import Finder, MyRule, describe, problem, rule_like
from reader.profiles import Store, suggest


def found(doc, rule):
    """(skipped, still read) as text."""
    words = lambda m: " ".join(w.text for w in doc.words[m.start : m.end])  # noqa: E731
    matches = Finder(doc).matches(rule)
    return [words(m) for m in matches if not m.kept], [words(m) for m in matches if m.kept]


TEXT = doc_of(
    "In some embodiments, the pump is red. The pump (see FIG. 2) is small. Sheet 3 of 8 shows it.",
    "Copyright Example Press. All rights reserved by them. Sheet 12 of 8 is here [note 4] too.",
    "The pump is red. In some embodiments, the lid is flat! Ref-22 and Ref-9 differ.",
)


@pytest.mark.parametrize(
    "rule, skipped",
    [
        (MyRule("exact", "sheet 3 of 8"), ["Sheet 3 of 8"]),
        (MyRule("exact", "the pump is red"), ["the pump is red.", "The pump is red."]),
        (MyRule("like", "Sheet 3 of 8"), ["Sheet 3 of 8", "Sheet 12 of 8"]),
        (MyRule("starts", "In some embodiments", "sentence"),
         ["In some embodiments, the pump is red.", "In some embodiments, the lid is flat!"]),
        (MyRule("ends", "by them", "sentence"), ["All rights reserved by them."]),
        (MyRule("contains", "rights", "sentence"), ["All rights reserved by them."]),
        (MyRule("contains", "right", "sentence"), []),  # whole words only
        (MyRule("starts", "Copyright", "paragraph"),
         ["Copyright Example Press. All rights reserved by them. Sheet 12 of 8 is here [note 4] too."]),
        (MyRule("starts", "Ref-", "word"), ["Ref-22", "Ref-9"]),
        (MyRule("brackets", "", brackets="()"), ["(see FIG. 2)"]),
        (MyRule("brackets", "", brackets="[]"), ["[note 4]"]),
        (MyRule("brackets", "", brackets="any"), ["(see FIG. 2)", "[note 4]"]),
        (MyRule("brackets", "see", brackets="()"), ["(see FIG. 2)"]),
        (MyRule("brackets", "other", brackets="()"), []),
        (MyRule("regex", r"Ref-\d+"), ["Ref-22", "Ref-9"]),
        (MyRule("regex", r"all rights \w+"), ["All rights reserved"]),
    ],
)
def test_matches(rule, skipped):
    assert found(TEXT, rule) == (skipped, [])


@pytest.mark.parametrize("unit", ["sentence", "paragraph"])
def test_patent_paragraph_number_does_not_hide_the_start(unit):
    doc = doc_of("[0046] In one embodiment, the lid is flat.", "[0047] The lid is open.")
    rule = MyRule("starts", "In one embodiment", unit)
    assert found(doc, rule)[0] == ["[0046] In one embodiment, the lid is flat."]
    made = rule_like(doc, 1, 5)
    assert (made.how, made.text) == ("starts", "In one embodiment")


def test_nested_brackets_are_one_match():
    doc = doc_of("The pump (see FIG. 2 (left side) for more) is small.")
    assert found(doc, MyRule("brackets", "", brackets="()"))[0] == ["(see FIG. 2 (left side) for more)"]


def test_brackets_inside_a_word_are_left_alone():
    assert found(doc_of("The pump(s) and f(x) work."), MyRule("brackets", "", brackets="()")) == ([], [])


# --- Never skip, even when you ask for it ------------------------------------------


@pytest.mark.parametrize(
    "text, rule, why",
    [
        ("The gap is 12 mm wide.", MyRule("exact", "12 mm"), "measurement"),
        ("The gap is 12 mm wide.", MyRule("exact", "12"), "measurement"),
        ("The gap is 12mm wide.", MyRule("starts", "12", "word"), "measurement"),
        ("The gap (12 mm) is small.", MyRule("brackets", "", brackets="()"), "measurement"),
        ("In some cases, the gap is 12 mm.", MyRule("starts", "In some", "sentence"), "measurement"),
        ("It rose by 3.5% here.", MyRule("regex", r"[\d.]+%"), "measurement"),
        ("It ran for 48 hours there.", MyRule("like", "48 hours"), "measurement"),
        ("We use x = 3 + 12 here.", MyRule("exact", "x = 3"), "equation"),
        ("We use E = mc² here.", MyRule("contains", "mc", "word"), "equation"),
        ("We use Eq. (4) here.", MyRule("brackets", "", brackets="()"), "equation"),
        ("The lid of claim 12 is flat.", MyRule("like", "claim 1"), "claim number"),
        ("The lid of claims 1, 2 and 3 is flat.", MyRule("exact", "2 and 3"), "claim number"),
        ("1. A pump with a lid.", MyRule("regex", r"^\d+\."), "claim number"),
        ("The housing 12 is open.", MyRule("exact", "12"), "number in a sentence"),
        ("It was built in 2021 by hand.", MyRule("regex", r"\d{4}"), "number in a sentence"),
    ],
)
def test_never_skipped(text, rule, why):
    doc = doc_of(text)
    skipped, kept = found(doc, rule)
    assert skipped == [] and kept
    assert {m.kept for m in Finder(doc).matches(rule)} == {why}


def test_a_part_with_its_name_can_be_skipped():
    assert found(doc_of("The housing 12 is open."), MyRule("exact", "housing 12"))[0] == ["housing 12"]


# --- Making a rule from selected text -------------------------------------------------


@pytest.mark.parametrize(
    "select, rule",
    [
        ("Sheet 3 of 8", MyRule("like", "Sheet 3 of 8")),
        ("(see FIG. 2)", MyRule("brackets", "see", brackets="()")),
        ("In some embodiments, the pump is red.", MyRule("starts", "In some embodiments", "sentence")),
        ("In some embodiments,", MyRule("starts", "In some embodiments", "sentence")),
        ("rights reserved", MyRule("contains", "rights reserved", "sentence")),
    ],
)
def test_rule_like_the_selection(select, rule):
    texts = [w.text for w in TEXT.words]
    wanted = select.split()
    start = next(i for i in range(len(texts)) if texts[i : i + len(wanted)] == wanted)
    made = rule_like(TEXT, start, start + len(wanted))
    assert (made.how, made.text, made.unit, made.brackets) == (rule.how, rule.text, rule.unit, rule.brackets)
    assert select in " ".join(found(TEXT, made)[0])


@pytest.mark.parametrize(
    "rule, ok",
    [
        (MyRule("exact", "  "), False),
        (MyRule("exact", "..."), False),
        (MyRule("starts", "a", "sentence"), True),
        (MyRule("brackets", "", brackets="()"), True),
        (MyRule("regex", "(unclosed"), False),
        (MyRule("regex", "x*"), False),  # matches nothing at all, everywhere
        (MyRule("regex", r"\d+"), True),
    ],
)
def test_bad_rules_are_explained(rule, ok):
    assert (problem(rule) is None) == ok


def test_slow_regex_is_stopped():
    doc = doc_of("a" * 60 + "!")
    with pytest.raises(TimeoutError):
        Finder(doc).matches(MyRule("regex", r"(a|aa)+$(?<!!)"))


def test_every_rule_has_a_plain_name():
    for rule in (MyRule("exact", "a"), MyRule("like", "Sheet 3"), MyRule("starts", "a", "word"),
                 MyRule("ends", "a"), MyRule("contains", "a"), MyRule("brackets", "see", brackets="[]"),
                 MyRule("brackets", ""), MyRule("regex", "a")):
        assert describe(rule)


# --- Profiles ------------------------------------------------------------------------


def test_profiles_are_saved_and_loaded(tmp_path):
    store = Store(tmp_path / "p.json")
    assert list(store.profiles) == ["Paper", "Patent", "Custom"]
    assert "part_numbers" not in store.profiles["Patent"].on
    store.active = "Patent"
    rule = MyRule("starts", "In some", "sentence")
    store.profiles["Patent"].rules.append(rule)
    store.profiles["Patent"].on.discard("tables")
    store.save()

    again = Store(tmp_path / "p.json")
    assert again.active == "Patent"
    assert again.profiles["Patent"].rules == [rule]
    assert "tables" not in again.profiles["Patent"].on
    assert again.profiles["Paper"].rules == []


def test_broken_file_is_kept_aside_not_lost(tmp_path):
    path = tmp_path / "p.json"
    path.write_text("{broken", encoding="utf-8")
    store = Store(path)
    assert list(store.profiles) == ["Paper", "Patent", "Custom"]
    assert store.message
    assert [p.read_text(encoding="utf-8") for p in tmp_path.glob("p.broken*.json")] == ["{broken"]


def test_one_bad_rule_does_not_lose_the_others(tmp_path):
    path = tmp_path / "p.json"
    store = Store(path)
    store.profiles["Paper"].rules.append(MyRule("exact", "hello"))
    store.save()
    data = json.loads(path.read_text(encoding="utf-8"))
    data["profiles"]["Paper"]["rules"].insert(0, {"how": "magic"})
    path.write_text(json.dumps(data), encoding="utf-8")
    assert [r.text for r in Store(path).profiles["Paper"].rules] == ["hello"]


def test_suggests_a_profile(tmp_path):
    from papers import make_paper, make_patent

    from reader.extraction import extract

    assert suggest(extract(make_paper(tmp_path / "a.pdf"))) == "Paper"
    assert suggest(extract(make_patent(tmp_path / "b.pdf"))) == "Patent"
    assert suggest(doc_of("A letter to my friend about a walk in the park.")) is None
