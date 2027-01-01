import re

import pytest

from reader.extraction import build
from reader.layout import Raw, body_text
from reader.skip_rules import RULES, default_on, find_skips, skipped_words

ALL = {r.id for r in RULES}


def doc_of(*paragraphs, kinds=None):
    """Plain paragraphs as a document. ^12^ marks a superscript."""
    raw, breaks = [], set()
    for p, text in enumerate(paragraphs):
        breaks.add(len(raw))
        for n, word in enumerate(text.split()):
            kind = (kinds or {}).get(p, "body")
            for m, part in enumerate(re.split(r"\^", word)):
                if part:
                    raw.append(Raw(part, 0, p, n // 12, (n, p, n + 1, p + 1), sup=m % 2 == 1,
                                   glued=m > 0, kind=kind))
    return build(body_text(raw), breaks - {0})


def skipped(doc, on=None):
    found = skipped_words(find_skips(doc), default_on() if on is None else on)
    return [doc.words[i].text for i in sorted(found)]


# --- Never skip ----------------------------------------------------------------

NEVER = [
    "The gap is 12 mm wide.",
    "The gap (12 mm) is small.",
    "The gap is 12mm wide and 3.5 cm deep.",
    "The drive voltage is between 5 V and 12 V.",
    "It rose by 3.5% at 250 °C.",
    "The pressure was 15 kPa after 10 seconds.",
    "We used Eq. (4) to find the flow.",
    "So x = 3 + 12 and y = 2x for all n.",
    "Here E = mc² holds and R² = 0.9 was found.",
    "The force is F = k x (3) in every case.",
    "The pump of claim 1, wherein the lid is flat.",
    "The pump of claims 1-3 and claim 12.",
    "1. A pump comprising a housing.",
    "It was built in 2021 by hand.",
    "Smith et al. (2021) showed that it works.",
    "Values lie in the range [0, 1] only.",
    "Values lie in the interval [3, 7] only.",
    "We take x ∈ [3, 7] here.",
    "We take x = [12] here.",
    "The length is [10, 20] mm in total.",
    "As shown in Fig. 3, it bends.",
    "Table 1 lists the values.",
    "Figure 2 shows that the flow rises.",
    "It failed in May (May 2021) twice.",
    "It failed twice (in 2021) there.",
    "We tested many devices (n = 12) there.",
    "The pump (Fig. 2) is small.",
    "The pump (see Section 3) is small.",
    "The pump (version 2.1, 2020) is small.",
    "It failed in 3 of 40 runs.",
    "It contains vitamin B12 and CO2 gas.",
    "See paragraph [0045] of the patent.",
    "The method described in [9] is used.",
    "The work of [12] is used.",
    "The first 48 hours were quiet.",
    "We repeated it 5 times.",
    "The element a[3] is read.",
    "The ratio is 3:1 or 12/5 there.",
    "It costs $12 and weighs 3.",
    "The pump contains 12 valves.",
    "Each tray holds 24 vials at once.",
    "The controller stores 512 values.",
    "The lid uses 40 small bolts.",
    "The wheel turns 120 degrees.",
]


@pytest.mark.parametrize("text", NEVER)
def test_never_skipped_with_every_rule_on(text):
    assert skipped(doc_of(text, text), ALL) == []


def test_numbers_with_units_survive_next_to_part_numbers():
    text = "The housing 12 is 12 mm wide. The housing 12 is open."
    assert skipped(doc_of(text), ALL) == ["12", "12"]
    assert skipped(doc_of(text)) == []


# --- Citations --------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, gone",
    [
        ("Pumps move fluid [12] well.", ["[12]"]),
        ("Pumps move fluid [3-7], which helps.", ["[3-7],"]),
        ("Pumps move fluid [3–7].", ["[3–7]."]),
        ("Pumps move fluid [1, 4, 7–9] well.", ["[1,", "4,", "7–9]"]),
        ("Pumps move fluid (Smith et al., 2021) well.", ["(Smith", "et", "al.,", "2021)"]),
        ("Pumps (Smith and Jones, 2019; Lee, 2020a).", "(Smith and Jones, 2019; Lee, 2020a).".split()),
        ("Pumps (see Smith & Jones 2019) work.", "(see Smith & Jones 2019)".split()),
        ("Pumps (e.g., van der Berg, 2018) work.", "(e.g., van der Berg, 2018)".split()),
        ("Pumps (Smith, 2019, 2021) work.", "(Smith, 2019, 2021)".split()),
        ("Pumps [Smith et al., 2021] work.", "[Smith et al., 2021]".split()),
        ("The actuator^12^ bends.", ["12"]),
        ("The design^3,4^ works.", ["3,4"]),
    ],
)
def test_citations(text, gone):
    assert skipped(doc_of(text)) == gone


def test_place_and_year_is_read_when_it_is_not_in_the_references():
    doc = doc_of(
        "The meeting (Paris, 2015) was short (Smith, 2019).",
        "Smith, A. Small pumps. 2019.",
        kinds={1: "references"},
    )
    assert skipped(doc, {"citations"}) == ["(Smith,", "2019)."]


# --- Other rules ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, gone",
    [
        ("Code is at https://a.com/b-c?d=1 today.", ["https://a.com/b-c?d=1"]),
        ("Code is at www.example.com today.", ["www.example.com"]),
        ("See doi:10.1234/ab.5 today.", ["doi:10.1234/ab.5"]),
        ("See DOI: 10.1234/ab.5 today.", ["DOI:", "10.1234/ab.5"]),
        ("The ratio and/or the input/output is fine.", []),
    ],
)
def test_links(text, gone):
    assert skipped(doc_of(text), {"links"}) == gone


def test_patent_paragraph_number_only_at_the_start():
    doc = doc_of("[0045] The pump of paragraph [0012] is small.")
    assert skipped(doc) == ["[0045]"]


def test_part_numbers_are_off_until_asked_for():
    doc = doc_of("The housing 12 holds the valve 22a. The housing 12 and the valve 22a move.")
    assert skipped(doc) == []
    assert skipped(doc, {"part_numbers"}) == ["12", "22a.", "12", "22a"]


# A patent with enough numbered parts to know how it numbers them
NUMBERED = (
    "The boiler 550 feeds the brew head 540. The boiler 550 and the head 540 are in the frame 510. The frame 510 "
    "has a tank 552. The tank 552 feeds the filter basket 554. The filter basket 554 is open. The valve 22 meets the "
    "seal 24. The valve 22 and the seal 24 are closed."
)


@pytest.mark.parametrize(
    "text, gone",
    [
        ("The boiler 550 heats the brew head 540, which the user opens with a lever 542 beside the frame. "
         "A spring latch 544 locks the lid. A drip tray 546 with two handles catches the coffee. "
         "In one example the tray is about 1.3 m long.",
         ["550", "540,", "542", "544", "546"]),
        ("An adjustable foot 620 is screwed on.", ["620"]),
        ("It has a motor 548.", ["548."]),
        ("The spring 26 is short.", ["26"]),
        ("A pump assembly 530 is shown.", ["530"]),
        ("A bed 532 is shown.", ["532"]),
        ("A controller (560) is shown.", ["(560)"]),
        ("Frame 510 is open.", ["510"]),
        ("An LED 562 is lit.", ["562"]),
        ("A side arm 564A is bent.", ["564A"]),
        ("The valves 22, 24 and 26 are open.", ["22,", "24", "and", "26"]),
        ("The tanks 552 and 556 are open.", ["552", "and", "556"]),
        ("It moves the valve 22 to the open position.", ["22"]),
        ("A front cover 534 is shut.", ["534"]),
        ("A support 536 holds it.", ["536"]),
        ("The supports 536 and 538 hold it.", ["536", "and", "538"]),
        ("A milk pipe 528 runs in a straight line.", ["528"]),
        ("A water inlet channel 532 runs along the back.", ["532"]),
        ("A steam nozzle 516 sits at the front. The two share a round knob 514 there.", ["516", "514"]),
        ("Each side channel 534 is open.", ["534"]),
        ("A drain line 536 and a power bus 538 cross it.", ["536", "538"]),
        ("An optical lens 535, a chassis 537 and a main axis 539 are shown.", ["535,", "537", "539"]),
        ("An apparatus 500 is shown.", ["500"]),
        ("The side walls are flat. The walls 541 extend up.", ["541"]),
        ("It passes through the holes 540, 542, 544.", ["540,", "542,", "544."]),
        ("The springs 528a, 528b bend.", ["528a,", "528b"]),
        ("The valve 22 and 24 screws are here.", ["22"]),
        ("The valves 22 and 24 screws are here.", ["22"]),
    ],
)
def test_part_numbers_named_only_once(text, gone):
    doc = doc_of(NUMBERED, text)
    found = skipped_words(find_skips(doc), {"part_numbers"})
    assert [w.text for w in doc.words if w.paragraph == 1 and w.index in found] == gone


@pytest.mark.parametrize(
    "text",
    NEVER + [
        "The pump made 512 strokes.",
        "The controller can store 512 values.",
        "The test took 520 cycles to end.",
        "A motor may reach 548 turns.",
        "The user must turn 540 degrees.",
        "It sits at a distance 540 away.",
        "A length 540 mm long is cut.",
        "A rod 540 mm long is cut.",
        "A rod 540 centimeters long is cut.",
        "It was sold in the year 2021 there.",
        "It has a resistance 550 times higher.",
        "See US patent 540 for more.",
        "The valve 22 and 24 mm of pipe.",
        "The valve 22 and 12 others are open.",
        "A model 540 was sold.",
        "It follows ISO 9001 and USB 3 rules.",
        "On May 24 it was sold.",
        "Use a dose 520 to start.",
        "The lid supports 540 and 550 vials.",
        "The pump moves 540 and 550 units.",
        "The test took 520 runs in all.",
        "A group did 520 runs there.",
        "We gave the patients 540 doses in all.",
        "The pump moves 540 each time.",
        "A batch 520 runs of the pump were made.",
        "The pump pushes 540 or 550 each time.",
        "The results 540 and 550 mm were close.",
    ],
)
def test_amounts_survive_in_a_numbered_patent(text):
    doc = doc_of(NUMBERED, text)
    found = skipped_words(find_skips(doc), {"part_numbers"})
    got = [w.text for w in doc.words if w.paragraph == 1 and w.index in found]
    assert got == (["22"] if text.startswith("The valve 22") else [])


def test_figure_numbers_in_a_list_of_parts_are_read():
    rows = ["510 frame 2, 3", "540 brew head 2", "550 boiler 2, 4", "552 tank 2", "554 filter basket 2, 3"]
    doc = doc_of(NUMBERED, *rows, *rows, " ".join(rows))
    found = skipped_words(find_skips(doc), {"part_numbers"})
    assert [w.text for w in doc.words if w.paragraph > 0 and w.index in found] == []


def test_a_paragraph_may_go_on_with_a_number_after_a_page_break():
    doc = doc_of(NUMBERED, "550 is joined to the brew head 540 while the tank 552 is open.")
    found = skipped_words(find_skips(doc), {"part_numbers"})
    assert [w.text for w in doc.words if w.paragraph == 1 and w.index in found] == ["540", "552"]


@pytest.mark.parametrize("name", ["cover", "support", "upper cover", "hold", "tool set", "turn", "supports", "bed"])
def test_part_names_that_are_also_verbs(name):
    doc = doc_of(f"The {name} 14 is here. The {name} 14 is there.")
    assert skipped(doc, {"part_numbers"}) == ["14", "14"]


@pytest.mark.parametrize("text", ["The lid supports 16 bolts.", "The lid covers 16 holes.", "The lids cover 16 holes.",
                                  "It can store 16 values.", "They hold 16 vials."])
def test_verbs_before_an_amount_are_not_part_names(text):
    assert skipped(doc_of(text, text, text), ALL) == []


def test_a_number_named_once_is_read_when_nothing_else_is_numbered():
    assert skipped(doc_of("It has a lever 542 on the side."), ALL) == []


@pytest.mark.parametrize(
    "kind, rule",
    [
        ("header", "headers"),
        ("footnote", "footnotes"),
        ("references", "references"),
        ("table", "tables"),
        ("caption", "captions"),
        ("line_number", "line_numbers"),
    ],
)
def test_each_page_part_has_its_own_switch(kind, rule):
    doc = doc_of("Body text here.", "Other words there.", kinds={1: kind})
    assert skipped(doc, {rule}) == ["Other", "words", "there."]
    assert skipped(doc, ALL - {rule}) == []


def test_rules_only_mark_and_never_delete():
    text = "Pumps [12] move (Smith et al., 2021) at www.a.com fast."
    doc = doc_of(text)
    before = [(w.index, w.text, w.rects) for w in doc.words]
    find_skips(doc)
    assert [(w.index, w.text, w.rects) for w in doc.words] == before


def test_only_part_numbers_are_off_at_first():
    assert ALL - default_on() == {"part_numbers"}
