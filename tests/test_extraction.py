import hashlib

import pymupdf
import pytest

from reader.extraction import extract


def make_pdf(path, pages, rotate=0):
    """Each page is a list of paragraphs; each paragraph is a list of lines."""
    pdf = pymupdf.open()
    for paragraphs in pages:
        page = pdf.new_page()
        y = 80
        for lines in paragraphs:
            for line in lines:
                page.insert_text((72, y), line, fontsize=11)
                y += 14
            y += 24
        page.set_rotation(rotate)
    pdf.save(path)
    pdf.close()
    return path


def sentences(path):
    doc = extract(path)
    return [" ".join(w.text for w in doc.words[s.start : s.end]) for s in doc.sentences]


@pytest.fixture
def read(tmp_path):
    return lambda *lines: sentences(make_pdf(tmp_path / "t.pdf", [[list(lines)]]))


def test_splits_plain_sentences(read):
    assert read("The pump starts. The valve opens.") == [
        "The pump starts.",
        "The valve opens.",
    ]


@pytest.mark.parametrize(
    "line",
    [
        "The result is shown in Fig. 3 and in Figs. 4 and 5.",
        "As shown in Fig. A the part moves.",
        "Smith et al. Reported a gain.",
        "Smith et al. reported a gain.",
        "Use a metal, e.g. Steel or copper.",
        "Use one metal, i.e. Steel.",
        "The yield rose by 3.5 percent to 12.25 mm.",
        "See Eq. 4 and No. 7 for details.",
        "The work of J. R. Smith is known.",
        "See U.S. Patent 5,123,456 for details.",
        "1. A housing comprising a lid.",
        "2.1. Methods used here",
    ],
)
def test_does_not_split_here(read, line):
    assert read(line) == [line]


def test_splits_after_a_one_letter_unit(read):
    assert read("It needs 5 V to 12 V. The valve opens.") == ["It needs 5 V to 12 V.", "The valve opens."]
    assert read("It was built in 1998 by J. Smith.") == ["It was built in 1998 by J. Smith."]
    assert read("Made in 1998 J. Smith was first.") == ["Made in 1998 J. Smith was first."]


def test_splits_after_citation_number_stuck_to_full_stop(read):
    assert read("It was fast.12 The pump failed.") == ["It was fast.12", "The pump failed."]


def test_splits_after_measurement(read):
    assert read("The gap is 12 mm. The lid is 3.5 mm.") == [
        "The gap is 12 mm.",
        "The lid is 3.5 mm.",
    ]


def test_rejoins_hyphenated_word_and_keeps_both_places(tmp_path):
    path = make_pdf(tmp_path / "t.pdf", [[["We used a micro-", "controller here."]]])
    doc = extract(path)
    word = next(w for w in doc.words if w.text == "microcontroller")
    assert len(word.rects) == 2
    assert word.rects[1][1] > word.rects[0][1]


@pytest.mark.parametrize(
    "lines, expected",
    [
        (["It is a two-", "stage process."], "two-stage"),
        (["A state-of-the-", "art device."], "state-of-the-art"),
        (["The gas-", "filled and gas-filled tube."], "gas-filled"),
        (["We ran GPT-", "4 today."], "GPT-4"),
    ],
)
def test_keeps_real_hyphens(read, lines, expected):
    assert expected in read(*lines)[0].split()


def test_sentence_runs_over_a_page_break(tmp_path):
    path = make_pdf(tmp_path / "t.pdf", [[["The pump moves the"]], [["fluid up. It stops."]]])
    assert sentences(path) == ["The pump moves the fluid up.", "It stops."]


def test_heading_is_its_own_sentence(tmp_path):
    path = make_pdf(tmp_path / "t.pdf", [[["Background"], ["The pump is old."]]])
    assert sentences(path) == ["Background", "The pump is old."]


def test_every_word_on_the_page_is_kept(tmp_path):
    line = "The housing 12 [0045] is 12 mm wide [3-7] (Smith et al., 2021) at http://a.b/c ."
    path = make_pdf(tmp_path / "t.pdf", [[[line]]])
    doc = extract(path)
    assert " ".join(w.text for w in doc.words) == line
    assert [i for s in doc.sentences for i in range(s.start, s.end)] == list(
        range(len(doc.words))
    )


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_word_places_match_the_drawn_page(tmp_path, rotate):
    path = make_pdf(tmp_path / "t.pdf", [[["Hello"]]], rotate)
    (x0, y0, x1, y1) = extract(path).words[0].rects[0]
    pdf = pymupdf.open(path)
    pix = pdf[0].get_pixmap(colorspace=pymupdf.csGRAY)
    dark = [
        (x, y) for y in range(pix.height) for x in range(pix.width) if pix.pixel(x, y)[0] < 128
    ]
    assert dark
    assert all(x0 - 2 <= x <= x1 + 2 and y0 - 2 <= y <= y1 + 2 for x, y in dark)


def test_empty_page_is_not_a_scan(tmp_path):
    path = make_pdf(tmp_path / "t.pdf", [[["Some text."]], []])
    assert extract(path).scans == []


def test_original_file_is_not_changed(tmp_path):
    path = make_pdf(tmp_path / "t.pdf", [[["Some text."]]])
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    extract(path)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
