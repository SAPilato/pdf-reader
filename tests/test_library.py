from test_extraction import make_pdf

from reader.extraction import extract
from reader.library import KEPT, SHOWN, Library, find_spot, spot_of


def library(tmp_path):
    return Library(tmp_path / "library.json")


def test_recent_files_newest_first_and_no_doubles(tmp_path):
    lib = library(tmp_path)
    for key in "abca":
        lib.opened(key, tmp_path / f"{key}.pdf", 3)
    lib.save()
    assert [e.name for e in library(tmp_path).recent()] == ["a.pdf", "c.pdf", "b.pdf"]


def test_place_is_kept_when_the_file_is_moved(tmp_path):
    lib = library(tmp_path)
    lib.opened("a", tmp_path / "old.pdf", 3).place = [1, 50.0, 60.0, "pump"]
    lib.save()
    again = library(tmp_path)
    entry = again.opened("a", tmp_path / "new.pdf", 3)
    assert entry.place == [1, 50.0, 60.0, "pump"]
    assert [e.name for e in again.recent()] == ["new.pdf"]


def test_changed_file_replaces_the_old_one_in_the_list(tmp_path):
    lib = library(tmp_path)
    lib.opened("a", tmp_path / "x.pdf", 3)
    lib.opened("b", tmp_path / "x.pdf", 4)
    assert [e.key for e in lib.recent()] == ["b"]


def test_clearing_the_list_keeps_your_places(tmp_path):
    lib = library(tmp_path)
    lib.opened("a", tmp_path / "x.pdf", 3).place = [0, 1.0, 2.0, "x"]
    lib.clear()
    assert lib.recent() == []
    assert lib.opened("a", tmp_path / "x.pdf", 3).place


def test_list_stays_short(tmp_path):
    lib = library(tmp_path)
    for n in range(KEPT + 5):
        lib.opened(str(n), tmp_path / f"{n}.pdf", 1)
    assert len(lib.recent()) == SHOWN
    assert len(lib.entries) == KEPT


def test_broken_file_is_kept_aside(tmp_path):
    (tmp_path / "library.json").write_text("{oops", encoding="utf-8")
    lib = library(tmp_path)
    assert lib.entries == [] and "could not be read" in lib.message
    assert list(tmp_path.glob("library.broken-*.json"))


def test_every_word_finds_its_own_spot(tmp_path):
    lines = ["the pump and the valve and the pump", "the pump and the valve and the pump"]
    text = extract(make_pdf(tmp_path / "t.pdf", [[lines], [lines]]))
    for w in text.words:
        assert find_spot(text, spot_of(text, w.index)) == w.index
        assert find_spot(text, spot_of(text, w.index), exact=True) == w.index


def test_spot_survives_a_new_page_before_it(tmp_path):
    one = extract(make_pdf(tmp_path / "a.pdf", [[], [["Hello there my friend."]]]))
    two = extract(make_pdf(tmp_path / "b.pdf", [[["Now this has words."]], [["Hello there my friend."]]]))
    word = find_spot(two, spot_of(one, 2))
    assert two.words[word].text == "my"


def test_spot_on_a_page_without_words(tmp_path):
    text = extract(make_pdf(tmp_path / "a.pdf", [[["One."]], [], [["Three."]]]))
    assert text.words[find_spot(text, [1, 50, 50, "gone"])].text == "Three."
    assert find_spot(text, [9, 50, 50, "gone"]) is None
    assert find_spot(text, [0, 50, 50, "gone"], exact=True) is None
