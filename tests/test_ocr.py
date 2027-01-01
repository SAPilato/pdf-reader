import difflib
import hashlib

import pymupdf
import pytest
from papers import make_paper, make_patent, make_scan
from test_extraction import make_pdf

from reader import ocr
from reader.extraction import extract, from_pages, read_pages
from reader.skip_rules import default_on, find_skips

pytestmark = pytest.mark.skipif(not ocr.available(), reason="the OCR language file is missing")


def digest(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


@pytest.fixture(scope="module")
def paper(tmp_path_factory):
    folder = tmp_path_factory.mktemp("paper")
    return scanned(folder, make_paper, 1.2)


@pytest.fixture(scope="module")
def patent(tmp_path_factory):
    folder = tmp_path_factory.mktemp("patent")
    return scanned(folder, lambda p: make_patent(p, 2), -0.7)


def scanned(folder, make, angle):
    """(the real text, the text from OCR), for the first page"""
    source = make(folder / "a.pdf")
    path = make_scan(source, folder / "s.pdf", angle, pages=1)
    before = digest(path)
    pages = read_pages(path)
    assert [p.scan for p in pages] == [True]
    found = ocr.read_file(path, [0], folder=folder / "ocr")
    assert digest(path) == before, "the original PDF must not change"
    return extract(source), from_pages(ocr.use_scans(pages, found))


def words(text, page=0):
    return [w.text for w in text.words if w.page == page]


def read_aloud(text):
    off = {i for s in find_skips(text) if s.rule in default_on() for i in range(s.start, s.end)}
    return " ".join(w.text for w in text.words if w.index not in off)


@pytest.mark.parametrize("which", ["paper", "patent"])
def test_words_come_out_right_and_in_order(which, request):
    real, found = request.getfixturevalue(which)
    a, b = words(real), words(found)
    same = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    assert same / len(a) > 0.95


def test_never_skip_on_a_scan(paper, patent):
    said = read_aloud(paper[1])
    for text in ("was 12 mm and", "3.5 percent", "250 °C", "described in [9]", "range [0, 1]", "0.5 mm deep",
                 "Eq. (4)", "3 of 40 runs", "first 48 hours"):
        assert text in said, text
    said = read_aloud(patent[1])
    for text in ("is 12 mm wide and 30 mm long", "5 V and 12 V", "15 kPa", "after 10 seconds", "0.5 mm", "claim 1,"):
        assert text in said, text


def test_skip_rules_work_on_a_scan(paper, patent):
    said = read_aloud(paper[1])
    for text in ("[12]", "[3-7]", "(Smith et al., 2021)", "https:", "Error bars", "Present address", "Journal of Small"):
        assert text not in said, text
    said = read_aloud(patent[1])
    assert "[0045]" not in said and "US 11" not in said
    numbers = [s for s in find_skips(patent[1]) if s.rule == "line_numbers"]
    assert len(numbers) >= 9


def test_sentences_stay_whole_on_a_scan(patent):
    real, found = patent
    sentences = lambda t: {" ".join(w.text for w in t.words[s.start : s.end]) for s in t.sentences}  # noqa: E731
    wanted = {s for s in sentences(real) if "FIG." in s or "embodiment" in s}
    assert wanted and len(wanted & sentences(found)) >= 0.8 * len(wanted)


@pytest.mark.parametrize("angle", [-3, 0, 2])
def test_highlight_lands_on_the_word_of_a_crooked_page(tmp_path, angle):
    source = make_pdf(tmp_path / "a.pdf", [[
        ["Alpha beta gamma delta epsilon zeta eta theta.", "Nothing else is written on this line here."] * 6,
        ["Wonderful gypsy"],
    ]])
    path = make_scan(source, tmp_path / "s.pdf", angle, noise=3)
    found = ocr.read_file(path, [0], folder=tmp_path / "ocr")
    text = from_pages(ocr.use_scans(read_pages(path), found))
    last = next(w for w in text.words if w.text == "Wonderful")
    x0, y0, x1, y1 = last.rects[0]
    with pymupdf.open(path) as pdf:
        pix = pdf[0].get_pixmap(clip=(0, y0 - 6, x1 + 2, y1 + 6), colorspace=pymupdf.csGRAY)
    dark = [(x + pix.x, y + pix.y) for y in range(pix.height) for x in range(pix.width) if pix.pixel(x, y)[0] < 110]
    assert dark
    near = [(x, y) for x, y in dark if x0 - 3 <= x <= x1 + 3 and y0 - 3 <= y <= y1 + 3]
    assert len(near) > 0.9 * len(dark)
    if angle == 0:  # the "gypsy" beside it must not pull the box down
        assert 1.5 < y1 - max(y for _, y in near) < 4.5


def test_runs_only_once_per_file(tmp_path, monkeypatch):
    path = make_scan(make_pdf(tmp_path / "a.pdf", [[["Hello there, my good friend."]]]), tmp_path / "s.pdf", 0, 3)
    ocr.read_file(path, [0], folder=tmp_path / "ocr")
    monkeypatch.setattr(ocr, "read_scan", lambda page: pytest.fail("read again"))
    moved = tmp_path / "other name.pdf"
    path.rename(moved)
    found = ocr.read_file(moved, [0], folder=tmp_path / "ocr")
    assert "friend." in [w.text for w in found[0].words]


def test_stopping_keeps_the_pages_that_are_done(tmp_path):
    path = make_scan(make_pdf(tmp_path / "a.pdf", [[["Page one."]], [["Page two."]]]), tmp_path / "s.pdf", 0, 3)
    ocr.read_file(path, [0, 1], None, lambda done, total: False, tmp_path / "ocr")
    assert list(ocr.load(ocr.fingerprint(path), tmp_path / "ocr")) == [0]


def test_one_bad_page_does_not_stop_the_rest(tmp_path, monkeypatch):
    path = make_scan(make_pdf(tmp_path / "a.pdf", [[["Page one."]], [["Page two."]]]), tmp_path / "s.pdf", 0, 3)
    real = ocr.read_scan
    monkeypatch.setattr(ocr, "read_scan", lambda p: real(p) if p.number else 1 / 0)
    assert list(ocr.read_file(path, [0, 1], folder=tmp_path / "ocr")) == [1]
    with pytest.raises(ZeroDivisionError):
        ocr.read_file(path, [0], folder=tmp_path / "ocr2")


def test_which_pages_need_ocr(tmp_path):
    normal = make_pdf(tmp_path / "n.pdf", [[["Some normal text."]], []])
    assert extract(normal).scans == [], "an empty page is not a scan"

    scan = make_scan(normal, tmp_path / "s.pdf", 0, 3, pages=1)
    with pymupdf.open(scan) as pdf:
        pdf[0].insert_text((500, 30), "Downloaded 2026")  # a stamp on a scan
        pdf.save(tmp_path / "stamp.pdf")
    assert extract(tmp_path / "stamp.pdf").scans == [0]


def test_scan_that_already_has_text_is_left_alone(tmp_path):
    scan = make_scan(make_pdf(tmp_path / "n.pdf", [[["Some text."]]]), tmp_path / "s.pdf", 0, 3)
    with pymupdf.open(scan) as pdf:
        for n in range(12):
            pdf[0].insert_text((50, 60 + 14 * n), "these words were already here", render_mode=3)
        pdf.save(tmp_path / "ready.pdf")
    assert extract(tmp_path / "ready.pdf").scans == []


def test_picture_without_text(tmp_path):
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.draw_circle((300, 400), 150, fill=(0.4, 0.5, 0.7))
    pdf.save(tmp_path / "p.pdf")
    found = ocr.read_file(tmp_path / "p.pdf", [0], folder=tmp_path / "ocr")
    text = from_pages(ocr.use_scans(read_pages(tmp_path / "p.pdf"), found))
    assert text.scans == [] and len(text.words) <= 2
