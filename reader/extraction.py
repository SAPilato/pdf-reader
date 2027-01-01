"""Get words, their places on the page, and sentences out of a PDF.

The PDF is only ever read, never saved. This module knows nothing about
skip rules, the voice or the window.
"""
from __future__ import annotations

import logging
import multiprocessing
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import BrokenExecutor, ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from . import layout
from .layout import BODY, UNFINISHED, Line, Page, Raw, Rect
from .units import UNITS

log = logging.getLogger(__name__)

# MuPDF must not be used by two threads at once. Hold this for every call.
MUPDF_LOCK = threading.RLock()

HELPERS = 3
HELPER_THREADS = 3

_FLAGS = (
    pymupdf.TEXT_PRESERVE_WHITESPACE
    | pymupdf.TEXT_MEDIABOX_CLIP
    | pymupdf.TEXT_CID_FOR_UNKNOWN_UNICODE
)  # ligatures are left out on purpose, so "ﬁ" comes out as "fi"

_HYPHENS = "-\u2010\u00ad"
_OPENERS = "([{\"'“‘«"
_CLOSERS = ")]}\"'”’»"

# A full stop after these never ends a sentence.
_ABBREVIATIONS = {
    "fig", "figs", "eq", "eqs", "eqn", "al", "vs", "cf", "ref", "refs", "sec",
    "secs", "tab", "approx", "ca", "pat", "pats", "vol", "pp", "ch", "viz",
    "resp", "dr", "mr", "mrs", "ms", "prof", "st", "ser", "appl", "app",
    "dept", "univ", "ed", "eds", "ex", "suppl", "jr", "int", "para", "paras",
    "col", "cols", "pub", "publ",
}
# These end a sentence only when a capital letter follows.
_MAYBE_ABBREVIATIONS = {"etc", "inc", "ltd", "co", "corp", "min", "max"}

# "two-" + "stage" keeps its hyphen; "micro-" + "scope" does not.
_KEEP_HYPHEN_AFTER = {
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "self", "well", "high", "low", "long", "short", "real", "non",
    "state", "large", "small", "cross", "full", "half", "single", "double",
}


@dataclass(slots=True)
class Word:
    index: int
    text: str
    page: int
    rects: tuple[Rect, ...]  # two when the word was split over two lines
    paragraph: int = 0
    pages: tuple[int, ...] = ()  # the page of each rect
    kind: str = BODY  # what part of the page this is, see layout.py
    sup: bool = False  # a raised note number
    glued: bool = False  # no space before it on the page


@dataclass(slots=True)
class Sentence:
    index: int
    start: int  # first word
    end: int  # one past the last word
    paragraph: int


@dataclass(slots=True)
class DocText:
    words: list[Word] = field(default_factory=list)
    sentences: list[Sentence] = field(default_factory=list)
    scans: list[int] = field(default_factory=list)  # pages that need OCR
    sentence_of: list[int] = field(default_factory=list)  # word -> sentence


def extract(
    path: str | Path,
    progress: Callable[[int, int], bool | None] | None = None,
    pool: ProcessPoolExecutor | None = None,
) -> DocText:
    return from_pages(read_pages(path, progress, pool))


def read_pages(
    path: str | Path,
    progress: Callable[[int, int], bool | None] | None = None,
    pool: ProcessPoolExecutor | None = None,
) -> list[Page]:
    """Read the whole PDF. `progress(done, total)` may return False to stop.

    With a pool from `make_pool`, pages are read side by side in helper
    processes, which is faster and keeps the window smooth.
    """
    if pool is not None:
        try:
            return _read_side_by_side(path, progress, pool)
        except (BrokenExecutor, OSError):
            log.exception("the helper processes failed, reading in this one")
    with MUPDF_LOCK:
        pdf = pymupdf.open(path)
    pages: list[Page] = []
    try:
        total = pdf.page_count
        for number in range(total):
            with MUPDF_LOCK:
                pages.append(read_page(pdf[number], total))
            if progress and progress(number + 1, total) is False:
                break
    finally:
        with MUPDF_LOCK:
            pdf.close()
    return pages


def make_pool() -> ProcessPoolExecutor:
    """Helper processes for reading pages. Starts them right away."""
    pool = ProcessPoolExecutor(
        HELPERS, mp_context=multiprocessing.get_context("spawn"), initializer=_start_helper
    )
    for _ in range(HELPERS):
        pool.submit(time.sleep, 0.2)
    return pool


def _start_helper() -> None:
    """Load the layout model, with a few threads so the computer stays usable."""
    try:
        import onnxruntime

        class FewThreads(onnxruntime.SessionOptions):
            def __init__(self):
                super().__init__()
                self.intra_op_num_threads = HELPER_THREADS

        onnxruntime.SessionOptions = FewThreads
        import pymupdf.layout  # noqa: F401

        pymupdf.open().new_page().get_layout()
    except Exception:
        log.exception("the layout model did not load")


def _read_side_by_side(path, progress, pool) -> list[Page]:
    with MUPDF_LOCK, pymupdf.open(path) as pdf:
        total = pdf.page_count
    jobs = [pool.submit(_read_some, str(path), n, min(n + 2, total)) for n in range(0, total, 2)]
    done = 0
    for job in as_completed(jobs):
        done += len(job.result())
        if progress and progress(done, total) is False:
            for j in jobs:
                j.cancel()
            return []
    return [page for job in jobs for page in job.result()]


def _read_some(path: str, start: int, end: int) -> list[Page]:
    with pymupdf.open(path) as pdf:
        return [read_page(pdf[n], pdf.page_count) for n in range(start, end)]


def from_pages(pages: list[Page]) -> DocText:
    paragraphs = _paragraphs(layout.arrange(pages))
    layout.mark_references(paragraphs)
    raw: list[Raw] = []
    breaks: set[int] = set()
    for paragraph in paragraphs:
        if raw:
            breaks.add(len(raw))
        for line in paragraph:
            raw += line.words
    text = build(raw, breaks)
    text.scans = [p.number for p in pages if p.scan]
    _turn_back(text, pages)
    return text


def _turn_back(text: DocText, pages: list[Page]) -> None:
    """A crooked scan was straightened to read it. Put the word boxes where the
    words are on the page you see."""
    turns = {p.number: pymupdf.Matrix(*p.turn) for p in pages if p.turn}
    if not turns:
        return

    def back(page: int, r: Rect) -> Rect:
        if page not in turns:
            return r
        center = pymupdf.Point((r[0] + r[2]) / 2, (r[1] + r[3]) / 2) * turns[page]
        w, h = (r[2] - r[0]) / 2, (r[3] - r[1]) / 2
        return center.x - w, center.y - h, center.x + w, center.y + h

    for word in text.words:
        word.rects = tuple(back(p, r) for p, r in zip(word.pages, word.rects))


def build(raw: list[Raw], breaks: set[int] | None = None) -> DocText:
    """Turn words in reading order into joined words and sentences."""
    words = _join_hyphens(raw, breaks or set())
    sentences = split_sentences(words)
    sentence_of = [0] * len(words)
    for s in sentences:
        for i in range(s.start, s.end):
            sentence_of[i] = s.index
    return DocText(words, sentences, sentence_of=sentence_of)


# --- one page -------------------------------------------------------------

_MARKER = re.compile(r"[\d*†‡§¶‖#]+([,–-][\d*†‡§¶‖#]+)*,?")
_RAISED = str.maketrans("0123456789+-−–", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁻")
_CITATION_END = re.compile(r"(?P<word>.*[\w.,;:)\"'”’%])(?P<cite>\[\d{1,3}(?:[,;–-]\d{1,3})*[\],;][.,;:]?)")
_CAPTION_LINE = re.compile(r"(fig(ure|s?\.)?|scheme|table)\s*S?\d+[a-z]?\s*([.:|—–]|$)", re.I)

Char = tuple[str, Rect]


def read_page(page: pymupdf.Page, total: int) -> Page:
    words = _page_words(page)
    out = Page(page.number, page.rect.width, page.rect.height, words)
    if _is_scan(page, words):
        out.scan, out.words = True, []
        return out
    if words and _needs_model(out, total):
        out.boxes = _model_boxes(page)
    return out


def _is_scan(page: pymupdf.Page, words: list[Raw]) -> bool:
    """Does this page show text that cannot be used without OCR?"""
    if words:
        text = "".join(w.text for w in words)
        odd = sum(c == "\ufffd" or 0xE000 <= ord(c) < 0xF900 for c in text)
        if odd > 0.3 * len(text):
            return True  # the letters have no meaning
        if len(words) > 40:
            return False
        # A scan with only a stamp or a page number as text
        area = page.rect.width * page.rect.height
        pictures = (pymupdf.Rect(i["bbox"]) for i in page.get_image_info())
        return any(abs(r.width * r.height) > 0.8 * area for r in pictures)
    return not page.get_pixmap(dpi=30).is_unicolor  # not simply an empty page


def _needs_model(page: Page, total: int) -> bool:
    """The layout model takes a moment, so only use it where it can help."""
    if total <= 3:
        return True
    lines: dict[tuple[int, int], list[Raw]] = {}
    for w in page.words:
        lines.setdefault((w.block, w.line), []).append(w)
    for words in lines.values():
        if _CAPTION_LINE.match(" ".join(w.text for w in words[:4])):
            return True
        if words[0].sup and words[0].rect[1] > 0.5 * page.height:
            return True
    return False


def _model_boxes(page: pymupdf.Page) -> list[tuple[Rect, str]]:
    """What a small model, running on this computer, thinks is on the page."""
    try:
        import pymupdf.layout  # noqa: F401

        page.get_layout()
        matrix = page.rotation_matrix
        out = []
        for x0, y0, x1, y1, name, *_ in page.layout_information or []:
            r = pymupdf.Rect(x0, y0, x1, y1) * matrix
            out.append(((r.x0, r.y0, r.x1, r.y1), name))
        return out
    except Exception:
        log.exception("the layout model failed on page %d", page.number + 1)
        return []


def _page_words(page: pymupdf.Page) -> list[Raw]:
    matrix = page.rotation_matrix
    out: list[Raw] = []
    for block_no, block in enumerate(page.get_text("rawdict", flags=_FLAGS)["blocks"]):
        for line_no, line in enumerate(block.get("lines", [])):
            dx, dy = line["dir"]
            upright = dx * matrix.a + dy * matrix.c > 0.9
            out += _line_words(line, page.number, block_no, line_no, matrix, upright)
    return out


def _line_words(line, page, block, number, matrix, upright) -> list[Raw]:
    spans = [s for s in line["spans"] if s["chars"]]
    if not spans:
        return []
    main = max(spans, key=lambda s: (sum(not c["c"].isspace() for c in s["chars"]), s["size"]))
    level = lambda s: -s["origin"][0] * line["dir"][1] + s["origin"][1] * line["dir"][0]  # noqa: E731

    out: list[Raw] = []
    parts: list[tuple[bool, list[Char]]] = []  # one word, as raised and normal parts
    look = (main["size"], False)

    def flush():
        if parts:
            _add_word(out, parts, lambda t, r, sup, glued: Raw(
                t, page, block, number, r, look[0], look[1], sup, glued, upright
            ))
            parts.clear()

    for span in spans:
        size = span["size"]
        raised = bool(span["flags"] & 1) or (
            size < 0.85 * main["size"] and level(main) - level(span) > 0.15 * main["size"]
        )
        bold = bool(span["flags"] & 16) or "bold" in span["font"].lower()
        for c in span["chars"]:
            if c["c"].isspace() or not c["c"].isprintable() and c["c"] != "\u00ad":
                flush()
                continue
            r = pymupdf.Rect(c["bbox"]) * matrix
            if not parts:
                look = (size, bold)
            elif not raised:
                look = (max(size, look[0]), bold)
            if not parts or parts[-1][0] != raised:
                parts.append((raised, []))
            parts[-1][1].append((c["c"], (r.x0, r.y0, r.x1, r.y1)))
    flush()
    return out


def _add_word(out: list[Raw], parts: list[tuple[bool, list[Char]]], make) -> None:
    """Keep "mm²" together, but split "pump¹²" into the word and its note."""
    text, chars = "", []
    started = len(out)

    def finish():
        nonlocal text, chars
        if not chars:
            return
        rects = [r for _, r in chars]
        glued = len(out) > started
        match = _CITATION_END.fullmatch(text) if len(text) == len(chars) else None
        if match and not re.fullmatch(r"[A-Za-z]", match["word"]):
            cut = match.start("cite")
            out.append(make(text[:cut], layout.union(rects[:cut]), False, glued))
            out.append(make(text[cut:], layout.union(rects[cut:]), False, True))
        else:
            out.append(make(text, layout.union(rects), False, glued))
        text, chars = "", []

    for raised, part in parts:
        said = "".join(c for c, _ in part)
        if raised and _MARKER.fullmatch(said) and not _is_power(text, said):
            finish()
            out.append(make(said, layout.union(r for _, r in part), True, len(out) > started))
        elif not chars and len(out) > started and out[-1].sup and not any(c.isalnum() for c in said):
            # A comma after the note number belongs to it
            note = out[-1]
            note.text += said
            note.rect = layout.union([note.rect, *(r for _, r in part)])
        else:
            text += said.translate(_RAISED) if raised else said
            chars += part
    finish()


def _is_power(base: str, raised: str) -> bool:
    """10⁶, mm² and x² are part of the sentence. If unsure, say yes."""
    core = base.rstrip(")]}").lstrip("([{")
    if not base:
        return False
    if base[-1].isdigit() or base[-1] in ")]}%°" or len(core) == 1:
        return True
    return raised in ("2", "3") and re.split(r"[/·\d]", core)[-1] in UNITS


# --- paragraphs -----------------------------------------------------------


def _paragraphs(lines: list[Line]) -> list[list[Line]]:
    """Group lines. Things that interrupt a paragraph (a page number, a figure
    caption) go after it, so its sentences stay whole."""
    out: list[list[Line]] = []
    body: list[Line] = []
    asides: list[list[Line]] = []
    last_aside: Line | None = None
    for line in lines:
        if line.kind != BODY:
            if last_aside is not None and _same_aside(last_aside, line):
                asides[-1].append(line)
            else:
                asides.append([line])
            last_aside = line
            continue
        if body and _new_paragraph(body, line):
            out += [body, *asides]
            body, asides = [], []
        elif not body:
            out += asides
            asides = []
        last_aside = None
        body.append(line)
    if body:
        out.append(body)
    return out + asides


def _same_aside(a: Line, b: Line) -> bool:
    if a.unit or b.unit or a.kind != b.kind or a.page != b.page:
        return False
    if a.kind in (layout.HEADER, layout.LINE_NUMBER):
        return False
    return not (a.kind == layout.FOOTNOTE and b.words[0].sup)


def _new_paragraph(body: list[Line], line: Line) -> bool:
    last = body[-1]
    a, b = last.words[-1].text, line.words[0].text
    for w in reversed(last.words):  # look past a note number
        if not w.sup:
            a = w.text
            break
    if re.fullmatch(r"\[\d{4,5}\]", b):
        return True
    if abs(last.size - line.size) > 0.12 * last.size:
        return True
    if all(w.bold for w in last.words) and not any(w.bold for w in line.words):
        return not _starts_lower(b)  # a heading, then its text
    moved = last.page != line.page or line.rect[1] < last.rect[1] - 2
    if moved or last.words[0].block != line.words[0].block:
        return not _runs_on(a, b)
    if line.rect[1] - last.rect[1] > 2.2 * last.height:
        return not _runs_on(a, b)
    if re.fullmatch(r"\d{1,3}\.", b) and a[-1] in ".:;":
        return True  # the next claim
    if not _ends_with_stop(a):
        return False
    if re.match(r"(What (is|I|we) claim|(I|We) claim)", line.text):
        return True
    # An indented first line inside one long block
    near = [
        ln.rect[0]
        for ln in body
        if ln.page == line.page and abs(ln.rect[0] - line.rect[0]) < 60
    ]
    left = min(near, default=line.rect[0])
    return line.rect[0] - left > 0.6 * line.height


def _runs_on(last: str, first: str) -> bool:
    """Does a sentence carry on over a block, column or page break?"""
    if _ends_with_stop(last):
        return False
    if last[-1] in _HYPHENS and len(last) > 1 and _starts_lower(first):
        return True
    if last.endswith(":"):
        return False
    return _starts_lower(first) or last.endswith(",") or last in UNFINISHED


# --- words split by a hyphen ------------------------------------------------


def _join_hyphens(raw: list[Raw], breaks: set[int]) -> list[Word]:
    known = {_bare(w.text) for w in raw}
    words: list[Word] = []
    paragraph = 0
    i = 0
    while i < len(raw):
        if i in breaks:
            paragraph += 1
        parts = [raw[i]]
        text = raw[i].text
        while i + 1 < len(raw) and i + 1 not in breaks:
            joined = _joined(raw[i], raw[i + 1], text, known)
            if joined is None:
                break
            text = joined
            i += 1
            parts.append(raw[i])
        words.append(
            Word(
                len(words),
                text.replace("\u00ad", ""),
                parts[0].page,
                tuple(p.rect for p in parts),
                paragraph,
                tuple(p.page for p in parts),
                parts[0].kind,
                parts[0].sup,
                parts[0].glued,
            )
        )
        i += 1
    return words


def _joined(a: Raw, b: Raw, text: str, known: set[str]) -> str | None:
    """The two halves as one word, or None if they are separate words."""
    same_line = (a.page, a.block, a.line) == (b.page, b.block, b.line)
    if same_line or len(text) < 2 or text[-1] not in _HYPHENS:
        return None
    if not text[-2].isalnum():
        return None
    stem = text[:-1]
    if text[-1] == "\u00ad":
        return stem + b.text
    if not b.text[0].isalnum():
        return None
    if not (b.text[0].islower() and stem[-1].isalpha()):
        # "GPT-" + "4" is still one word, but keeps its hyphen
        return f"{stem}-{b.text}" if (a.page, a.block) == (b.page, b.block) else None

    with_hyphen, without = f"{stem}-{b.text}", stem + b.text
    if _bare(without) in known:
        return without
    first = _bare(stem)
    if _bare(with_hyphen) in known or "-" in stem or first in _KEEP_HYPHEN_AFTER:
        return with_hyphen
    return without


def _bare(text: str) -> str:
    return text.strip(_OPENERS + _CLOSERS + ".,;:?!").lower()


# --- sentences ----------------------------------------------------------------


def split_sentences(words: list[Word]) -> list[Sentence]:
    sentences: list[Sentence] = []
    start = 0
    before = said = ""  # the last two real words, looking past note numbers
    for i, word in enumerate(words):
        following = words[i + 1] if i + 1 < len(words) else None
        if not _is_note(word) or i == start:
            before, said = said, word.text
        if following is None or following.paragraph != word.paragraph:
            end = True
        elif _is_note(following):
            end = False  # the note number belongs to this sentence
        else:
            end = ends_sentence(said, following.text, i == start, before)
        if end:
            sentences.append(Sentence(len(sentences), start, i + 1, word.paragraph))
            start = i + 1
    return sentences


def _is_note(word: Word) -> bool:
    return word.glued and (word.sup or word.text.startswith("["))


def ends_sentence(text: str, following: str, first: bool = False, before: str = "") -> bool:
    core = text.lstrip(_OPENERS).rstrip(_CLOSERS)
    if not core:
        return False
    next_core = following.lstrip(_OPENERS)
    next_upper = next_core[:1].isupper()

    # A citation number stuck to the full stop: "process.12 The"
    if re.search(r"[a-z]{2,}\.\d{1,3}([,\u2013-]\d{1,3})*$", core):
        stem = core[: core.rindex(".")].lower()
        return next_upper and stem not in _ABBREVIATIONS

    if core[-1] in "?!":
        return not next_core[:1].islower()
    if core[-1] != ".":
        return False
    if next_core[:1].islower():
        return False
    if first and re.fullmatch(r"(\d+(\.\d+)*|[IVXivx]+|[A-Za-z])\.", core):
        return False  # "1. A housing ..." is a claim or list number

    stem = core[:-1]
    low = stem.lower()
    if low in _ABBREVIATIONS:
        return False
    if low in ("no", "nos"):
        return not next_core[:1].isdigit()
    if low in _MAYBE_ABBREVIATIONS:
        return next_upper
    if re.fullmatch(r"([A-Za-z]\.)+[A-Za-z]", stem):
        return False  # e.g. / i.e. / U.S.
    if stem in tuple("VAWKCFNJ") and re.fullmatch(r"(?!(19|20)\d\d$)\D?\d[\d.,]*", before):
        return next_upper  # "12 V. The valve", but not "in 1998 J. Smith"
    if len(stem) == 1 and stem.isalpha():
        return stem.islower() and next_upper  # "J. Smith" is a name
    return True


def _ends_with_stop(text: str) -> bool:
    core = text.rstrip(_CLOSERS)
    if core[-1:] not in tuple(".?!"):
        return False
    low = core[:-1].lstrip(_OPENERS).lower()
    return low not in _ABBREVIATIONS and not re.fullmatch(r"([a-z]\.)+[a-z]", low)


def _starts_lower(text: str) -> bool:
    return text.lstrip(_OPENERS)[:1].islower()
