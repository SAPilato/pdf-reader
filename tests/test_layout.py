"""Reading order and page parts, on realistic two-column pages."""
import re

import pytest
from papers import CLAIMS, INTRO, METHODS, PATENT, REFERENCES, make_paper, make_patent, put_line, set_lines
from reader.extraction import extract


def clean(text):
    plain = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
    return re.sub(r"[\s^]", "", text).translate(plain)


def kinds(doc, kind):
    return " ".join(w.text for w in doc.words if w.kind == kind)


def paragraphs(doc, kind="body"):
    out = {}
    for w in doc.words:
        if w.kind == kind:
            out.setdefault(w.paragraph, []).append(w.text)
    return [" ".join(p) for p in out.values()]


@pytest.fixture(scope="module")
def paper(tmp_path_factory):
    return extract(make_paper(tmp_path_factory.mktemp("p") / "paper.pdf"))


@pytest.fixture(scope="module")
def patent(tmp_path_factory):
    return extract(make_patent(tmp_path_factory.mktemp("p") / "patent.pdf"))


def test_paper_is_read_in_the_right_order(paper):
    found = [clean(p) for p in paragraphs(paper)]
    wanted = ["1 Introduction", *INTRO, "2 Methods", *METHODS, METHODS[0] + METHODS[2], "3 Results",
              METHODS[1], INTRO[0], METHODS[2], INTRO[1], METHODS[0], "Appendix A"]
    at = -1
    for text in wanted:
        at = found.index(clean(text), at + 1)


def test_title_comes_first(paper):
    assert paragraphs(paper)[0].startswith("A Study of Piezoelectric")
    assert paragraphs(paper)[2].startswith("Abstract.")


def test_sentence_stays_whole_over_columns_and_pages(paper):
    said = [" ".join(w.text for w in paper.words[s.start : s.end]) for s in paper.sentences]
    whole = METHODS[2].split(". ")[1]
    assert said.count(whole) == 3


def test_paper_parts(paper):
    assert kinds(paper, "header").split().count("Journal") == 2
    assert {"101", "102"} <= set(kinds(paper, "header").split())
    assert kinds(paper, "footnote").startswith("1 Present address")
    assert kinds(paper, "footnote").endswith("earlier.")
    assert kinds(paper, "caption") == (
        "Figure 2. Flow rate against drive voltage for four devices. Error bars show one standard deviation."
    )
    assert kinds(paper, "table").startswith("Table 1: Parameters used in every run. Device Voltage")
    assert kinds(paper, "table").endswith("D 20.0 4.10 0.9")
    assert kinds(paper, "references") == "References " + " ".join(REFERENCES)


def test_notes_and_powers_are_told_apart(paper):
    notes = [w.text for w in paper.words if w.sup and w.kind == "body"]
    assert notes == ["1", "2", "12", "3,4", "12", "3,4"]
    texts = [w.text for w in paper.words]
    assert "mm²" in texts and "10⁶" in texts


def test_patent_is_read_in_the_right_order(patent):
    assert [clean(p) for p in paragraphs(patent)] == [
        clean(t) for t in PATENT * 5 + ["What is claimed is:"] + CLAIMS
    ]


def test_patent_line_numbers_are_found(patent):
    numbers = [int(t) for t in kinds(patent, "line_number").split()]
    assert numbers == list(range(5, 59, 5))
    assert kinds(patent, "header").split() == ["US", "11,222,333", "B2", "1", "2"]


def test_measurements_in_the_patent_are_body_text(patent):
    words = [w.text for w in patent.words if w.kind == "body"]
    assert words.count("12") == 5 * 5 + 1 and words.count("mm") >= 11


def test_longer_patent(tmp_path):
    doc = extract(make_patent(tmp_path / "p.pdf", repeat=14))
    pages = doc.words[-1].page + 1
    assert pages == 3
    assert [clean(p) for p in paragraphs(doc)] == [
        clean(t) for t in PATENT * 14 + ["What is claimed is:"] + CLAIMS
    ]
    assert kinds(doc, "line_number").split() == [str(n) for n in range(5, 59, 5)] * pages
    assert [t for t in kinds(doc, "header").split() if len(t) == 1] == list("123456")[: 2 * pages]


def test_table_values_are_not_line_numbers(tmp_path):
    """5, 10, 15... evenly spaced, but inside a page of normal text."""
    import pymupdf

    pdf = pymupdf.open()
    page = pdf.new_page()
    for n in range(12):
        page.insert_text((72, 80 + 14 * n), "This is a full line of ordinary text that runs right across the whole page.")
    for n in range(4):
        page.insert_text((200, 300 + 60 * n), str(5 + 5 * n))
        page.insert_text((320, 300 + 60 * n), "volts")
    pdf.save(tmp_path / "t.pdf")
    doc = extract(tmp_path / "t.pdf")
    assert kinds(doc, "line_number") == ""


def test_one_column_page_stays_in_order(tmp_path):
    import pymupdf

    pdf = pymupdf.open()
    page = pdf.new_page()
    y = 80
    for text in METHODS + INTRO:
        for words in set_lines(text, 11, 450):
            put_line(page, 72, y, words, 11, 450, justify=False)
            y += 14
        y += 8
    pdf.save(tmp_path / "t.pdf")
    doc = extract(tmp_path / "t.pdf")
    assert [clean(p) for p in paragraphs(doc)] == [clean(t) for t in METHODS + INTRO]


def test_nothing_is_lost(tmp_path):
    import pymupdf

    path = make_paper(tmp_path / "p.pdf")
    on_page = "".join(page.get_text() for page in pymupdf.open(path))
    found = "".join(w.text for w in extract(path).words)
    plain = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
    assert sorted(re.sub(r"[\s-]", "", on_page)) == sorted(re.sub("-", "", found.translate(plain)))


def test_helper_processes_give_the_same_result(tmp_path, paper):
    from reader.extraction import make_pool

    path = make_paper(tmp_path / "p.pdf")
    with make_pool() as pool:
        assert extract(path, pool=pool) == paper
