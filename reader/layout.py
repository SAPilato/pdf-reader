"""Work out the reading order of a page, and what each line is.

This only describes the page ("this is a caption"). Whether a caption is read
aloud is decided in skip_rules. Anything unclear stays "body", so it is read.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from statistics import median

Rect = tuple[float, float, float, float]

BODY = "body"
HEADER = "header"  # page numbers, running heads and feet
FOOTNOTE = "footnote"
CAPTION = "caption"
TABLE = "table"
FIGURE = "figure"  # labels inside a drawing
LINE_NUMBER = "line_number"
REFERENCES = "references"

# A line ending in one of these is clearly not finished yet.
UNFINISHED = {
    "a", "an", "the", "of", "by", "and", "or", "in", "on", "to", "with", "for",
    "from", "at", "as", "is", "are", "was", "were", "that", "which", "than",
    "see", "fig.", "figs.", "table",
}


@dataclass(slots=True)
class Raw:
    """A word as found on the page."""

    text: str
    page: int
    block: int
    line: int
    rect: Rect
    size: float = 10.0
    bold: bool = False
    sup: bool = False  # a raised note number, such as the 12 in "pump¹²"
    glued: bool = False  # no space between this and the word before it
    upright: bool = True  # False for text running up the side of the page
    kind: str = BODY


@dataclass(slots=True)
class Page:
    """Everything needed from one page. Holds no PDF objects."""

    number: int
    width: float
    height: float
    words: list[Raw]
    boxes: list[tuple[Rect, str]] = field(default_factory=list)  # from the layout model
    scan: bool = False  # a picture of text, which needs OCR
    turn: tuple[float, ...] | None = None  # from the straightened scan to the page you see


@dataclass(slots=True)
class Line:
    words: list[Raw]
    rect: Rect
    size: float
    hint: str | None = None  # what the layout model thinks this is
    unit: bool = False  # a whole table or drawing, kept together

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def page(self) -> int:
        return self.words[0].page

    @property
    def middle(self) -> float:
        return (self.rect[1] + self.rect[3]) / 2

    @property
    def height(self) -> float:
        return self.rect[3] - self.rect[1]

    @property
    def kind(self) -> str:
        return self.words[0].kind

    @kind.setter
    def kind(self, kind: str) -> None:
        for w in self.words:
            w.kind = kind


def body_text(raw: list[Raw]) -> list[Raw]:
    """Words already in order (used by tests)."""
    return raw


def union(rects: Iterable[Rect]) -> Rect:
    a = list(rects)
    return min(r[0] for r in a), min(r[1] for r in a), max(r[2] for r in a), max(r[3] for r in a)


def make_line(words: list[Raw], hint: str | None = None, unit: bool = False) -> Line:
    sizes = [w.size for w in words if not w.sup] or [w.size for w in words]
    return Line(words, union(w.rect for w in words), median(sizes), hint, unit)


def arrange(pages: list[Page]) -> list[Line]:
    """All lines of the document in reading order, each marked with its kind."""
    body_size = _body_size(pages)
    margins = _find_line_numbers(pages)
    ordered: list[list[Line]] = []
    for page in pages:
        numbers = margins.get(page.number, [])
        taken = {id(w) for w in numbers}
        rest = [w for w in page.words if id(w) not in taken]
        sideways = [w for w in rest if not w.upright]
        lines = order_lines(_make_lines([w for w in rest if w.upright], page))
        if sideways:
            lines.append(make_line(sideways))
            lines[-1].kind = HEADER
        for w in numbers:
            lines.append(make_line([w]))
            lines[-1].kind = LINE_NUMBER
        ordered.append(lines)

    _find_headers(pages, ordered, body_size)
    for page, lines in zip(pages, ordered):
        for line in lines:
            if line.unit and line.kind == BODY:
                line.kind = TABLE if line.hint == "table" else FIGURE
        _find_captions(lines)
        _find_footnotes(page, lines, body_size)
    return [line for lines in ordered for line in lines]


def _body_size(pages: list[Page]) -> float:
    sizes = Counter(round(w.size * 2) / 2 for p in pages for w in p.words if not w.sup)
    return sizes.most_common(1)[0][0] if sizes else 10.0


# --- lines -----------------------------------------------------------------------


def _inside(rect: Rect, box: Rect) -> bool:
    x, y = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    return box[0] - 2 <= x <= box[2] + 2 and box[1] - 2 <= y <= box[3] + 2


def _make_lines(words: list[Raw], page: Page) -> list[Line]:
    lines: list[Line] = []
    left = words
    for box, name in page.boxes:
        if name not in ("table", "picture"):
            continue
        inside = [w for w in left if _inside(w.rect, box)]
        unit = _as_unit(inside, name)
        if unit:
            lines.append(unit)
            taken = {id(w) for w in inside}
            left = [w for w in left if id(w) not in taken]

    groups: dict[tuple[int, int], list[Raw]] = defaultdict(list)
    for w in left:
        groups[w.block, w.line].append(w)
    for group in groups.values():
        part = [group[0]]
        for a, b in zip(group, group[1:]):
            if b.rect[0] - a.rect[2] > max(8.0, 0.9 * max(a.size, b.size)):
                lines.append(make_line(part))
                part = []
            part.append(b)
        lines.append(make_line(part))

    for line in lines:
        if not line.unit:
            line.hint = next((n for box, n in page.boxes if _inside(line.rect, box)), None)
    return lines


def _rows(words: list[Raw]) -> list[list[Raw]]:
    rows: list[list[Raw]] = []
    for w in sorted(words, key=lambda w: (w.rect[1] + w.rect[3]) / 2):
        middle = (w.rect[1] + w.rect[3]) / 2
        if rows and rows[-1][0].rect[1] < middle < rows[-1][0].rect[3]:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w.rect[0]) for r in rows]


def _cells(row: list[Raw]) -> int:
    return 1 + sum(b.rect[0] - a.rect[2] > 0.7 * a.size for a, b in zip(row, row[1:]))


def _as_unit(words: list[Raw], name: str) -> Line | None:
    """A table or drawing, unless it looks like normal text after all."""
    if not words:
        return None
    rows = _rows(words)
    if name == "table":
        if sum(_cells(r) >= 2 for r in rows) < max(2, 0.5 * len(rows)):
            return None
    elif any(len(r) >= 9 and _cells(r) <= 2 for r in rows):
        return None
    return make_line([w for r in rows for w in r], name, unit=True)


# --- reading order ---------------------------------------------------------------


def order_lines(lines: list[Line]) -> list[Line]:
    """Left column, then right column, between each pair of full-width lines."""
    gutter = find_gutter([ln for ln in lines if not ln.unit])
    if gutter is None:
        return _down_the_page(lines)
    wide, left, right = [], [], []
    for ln in lines:
        side = left if ln.rect[2] <= gutter else right if ln.rect[0] >= gutter else wide
        side.append(ln)
    wide.sort(key=lambda ln: ln.middle)
    out: list[Line] = []
    for n in range(len(wide) + 1):
        above = wide[n - 1].middle if n else float("-inf")
        below = wide[n].middle if n < len(wide) else float("inf")
        for side in (left, right):
            zone = [ln for ln in side if above <= ln.middle < below]
            out += order_lines(zone) if len(zone) < len(lines) else _down_the_page(zone)
        if n < len(wide):
            out.append(wide[n])
    return out


def _down_the_page(lines: list[Line]) -> list[Line]:
    """Top to bottom. Pieces side by side on one line go left to right."""
    rows: list[list[Line]] = []
    for ln in sorted(lines, key=lambda ln: ln.middle):
        if rows:
            first = rows[-1][0]
            if abs(ln.middle - first.middle) < 0.45 * min(ln.height, first.height):
                rows[-1].append(ln)
                continue
        rows.append([ln])
    return [ln for row in rows for ln in sorted(row, key=lambda ln: ln.rect[0])]


def find_gutter(lines: list[Line]) -> float | None:
    """The x position of the empty strip between two columns, if there is one."""
    if len(lines) < 8:
        return None
    x0, _, x1, _ = union(ln.rect for ln in lines)
    span = x1 - x0
    strips: list[tuple[float, list[int]]] = []  # what crosses it, and where it is
    for x in range(int(x0 + 0.2 * span), int(x1 - 0.2 * span) + 1):
        left = [ln for ln in lines if ln.rect[2] <= x]
        right = [ln for ln in lines if ln.rect[0] >= x]
        if len(left) < 4 or len(right) < 4:
            continue
        crossing = sum(ln.height for ln in lines if ln.rect[0] < x < ln.rect[2])
        if crossing > 0.7 * min(sum(ln.height for ln in s) for s in (left, right)):
            continue
        if strips and abs(crossing - strips[-1][0]) <= 0.1 and x - strips[-1][1][-1] == 1:
            strips[-1][1].append(x)
        else:
            strips.append((crossing, [x]))
    strips = [s for s in strips if len(s[1]) >= 4]
    if not strips:
        return None
    _, strip = min(strips, key=lambda s: (round(s[0]), -len(s[1])))
    gutter = (strip[0] + strip[-1]) / 2

    left = [ln for ln in lines if ln.rect[2] <= gutter]
    right = [ln for ln in lines if ln.rect[0] >= gutter]
    beside = sum(
        any(a.rect[1] < b.rect[3] and b.rect[1] < a.rect[3] for b in right) for a in left
    )
    if beside < 4:
        return None
    # Real columns are mostly full lines of words. Table cells are not.
    for side, room in ((left, gutter - x0), (right, x1 - gutter)):
        rows = _rows([w for ln in side for w in ln.words])
        if median(len(r) for r in rows) < 4:
            return None
        if median(r[-1].rect[2] - r[0].rect[0] for r in rows) < 0.5 * room:
            return None
    return gutter


# --- patent line numbers ------------------------------------------------------------


def _find_line_numbers(pages: list[Page]) -> dict[int, list[Raw]]:
    """5, 10, 15... evenly spaced down the page, clear of the text."""
    found: dict[int, list[Raw]] = {}
    known: list[tuple[float, int, float]] = []  # x, value, y
    for page in pages:
        numbers = [
            w for w in page.words if re.fullmatch(r"\d{1,2}", w.text) and int(w.text) % 5 == 0 and w.text != "0"
        ]
        for run in _even_runs(numbers):
            if _clear_of_text(run, page):
                found.setdefault(page.number, []).extend(run)
                known += [(_center(w), int(w.text), w.rect[1]) for w in run]
    if known:
        # Short last pages: accept a number in exactly the usual place
        for page in pages:
            have = {id(w) for w in found.get(page.number, [])}
            for w in page.words:
                if id(w) in have or not w.text.isdigit():
                    continue
                if any(
                    abs(_center(w) - x) < 4 and int(w.text) == v and abs(w.rect[1] - y) < 4
                    for x, v, y in known
                ):
                    found.setdefault(page.number, []).append(w)
    return found


def _center(w: Raw) -> float:
    return (w.rect[0] + w.rect[2]) / 2


def _even_runs(numbers: list[Raw]) -> list[list[Raw]]:
    runs: list[list[Raw]] = []
    for w in sorted(numbers, key=lambda w: w.rect[1]):
        for run in runs:
            last = run[-1]
            step = w.rect[1] - last.rect[1]
            if abs(_center(w) - _center(last)) > 6 or int(w.text) != int(last.text) + 5:
                continue
            if step < 3.5 * (w.rect[3] - w.rect[1]) * 0.75:
                continue
            if len(run) > 1 and abs(step - (last.rect[1] - run[-2].rect[1])) > 0.35 * step:
                continue
            run.append(w)
            break
        else:
            runs.append([w])
    return [r for r in runs if len(r) >= 3]


def _clear_of_text(run: list[Raw], page: Page) -> bool:
    x0, _, x1, _ = union(w.rect for w in run)
    mine = {id(w) for w in run}
    others = [w for w in page.words if id(w) not in mine]
    hits = sum(w.rect[0] < x1 and w.rect[2] > x0 for w in others)
    rows = len(_rows(others))
    return hits <= 0.2 * rows and any(w.rect[2] <= x0 or w.rect[0] >= x1 for w in others)


# --- headers, footers, page numbers ----------------------------------------------------

_PAGE_NUMBER = re.compile(r"[-–—\s]*(?:page\s*|p\.\s*)?(\d{1,5})(\s*(?:of|/)\s*\d+)?[-–—\s]*", re.I)


def _find_headers(pages: list[Page], ordered: list[list[Line]], body_size: float) -> None:
    repeated: dict[tuple[str, str], list[Line]] = defaultdict(list)
    numbers: dict[str, list[tuple[int, int, Line]]] = defaultdict(list)
    for page, lines in zip(pages, ordered):
        for line in lines:
            if line.kind != BODY or line.unit:
                continue
            top = line.rect[3] < 0.12 * page.height
            if not (top or line.rect[1] > 0.88 * page.height):
                continue
            zone = "top" if top else "bottom"
            match = _PAGE_NUMBER.fullmatch(line.text)
            if match:
                if match[2]:
                    line.kind = HEADER
                numbers[zone].append((page.number, int(match[1]), line))
            elif not _full_sentence(line.text):
                repeated[zone, re.sub(r"\d+", "#", line.text.lower())].append(line)
            if (
                line.hint in ("page-header", "page-footer")
                and line.size <= 1.2 * body_size
                and len(line.words) <= 15
                and not _full_sentence(line.text)
                and not _part_of_text(line, lines)
            ):
                line.kind = HEADER

    needed = 3 if len(pages) >= 5 else 2
    for lines in repeated.values():
        for line in lines:
            near = {o.page for o in lines if abs(o.middle - line.middle) < 8}
            if len(near) >= needed:
                line.kind = HEADER
    for entries in numbers.values():
        for p, n, line in entries:
            for q, m, other in entries:
                # Patents number columns, so they go up by two per page
                if 0 < abs(q - p) <= 2 and m - n in (q - p, 2 * (q - p)):
                    if abs(other.middle - line.middle) < 8:
                        line.kind = HEADER


def _part_of_text(line: Line, lines: list[Line]) -> bool:
    """Close to another line, or stopping in mid-sentence: not a header."""
    last = line.words[-1].text
    if last.lower() in UNFINISHED or last[-1] in ",-\u2010\u00ad":
        return True
    if last[-1] in ".?!;:" and last.lower() != "al.":
        return True
    return any(
        o is not line
        and 0.45 * line.height < abs(o.middle - line.middle) < 1.6 * max(line.height, o.height)
        and o.rect[0] < line.rect[2]
        and line.rect[0] < o.rect[2]
        for o in lines
    )


def _full_sentence(text: str) -> bool:
    words = text.split()
    return len(words) >= 5 and text[0].isupper() and text[-1] in ".?!"


# --- captions and footnotes --------------------------------------------------------------

_CAPTION = re.compile(
    r"(?:extended data |supplementary |supp\. )?(fig(?:ure|s?\.)?|scheme|plate|table)"
    r"\s*S?(?:\d+|[IVX]+)[a-z]?\b(?P<rest>.*)",
    re.I,
)


def _find_captions(lines: list[Line]) -> None:
    last: Line | None = None  # last body line
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.kind != BODY:
            i += 1
            continue
        new_block = last is None or _block(last) != _block(line)
        kind = _caption_kind(line) if new_block and not _unfinished(last, line) else None
        if kind is None:
            last = line
            i += 1
            continue
        line.kind = kind
        prev = line
        i += 1
        while i < len(lines) and _continues_caption(prev, lines[i], line.hint):
            lines[i].kind = kind
            prev = lines[i]
            i += 1


def _block(line: Line) -> tuple[int, int]:
    return line.page, line.words[0].block


def _unfinished(last: Line | None, line: Line) -> bool:
    """The text before stops in mid-sentence, so "Fig. 3" belongs to it."""
    if last is None or abs(last.size - line.size) > 0.06 * last.size:
        return False
    return last.text.split()[-1].lower() in UNFINISHED or last.text.endswith(",")


def _caption_kind(line: Line) -> str | None:
    match = _CAPTION.match(line.text)
    if not match or not line.text[0].isupper():
        return None
    rest = match["rest"]
    kind = TABLE if match[1].lower() == "table" else CAPTION
    if re.match(r"\s*[.:|—–]\s*($|[A-Z(\[\d])", rest) or not rest.strip():
        return kind
    # "Figure 2 shows that..." is a sentence, whatever the model thinks
    return kind if line.hint == "caption" and re.match(r"\s+[A-Z(]", rest) else None


def _continues_caption(prev: Line, line: Line, hint: str | None) -> bool:
    if line.kind != BODY or line.page != prev.page:
        return False
    if abs(line.size - prev.size) > 0.06 * prev.size:
        return False
    if not 0 <= line.rect[1] - prev.rect[1] < 1.7 * max(prev.height, line.height):
        return False
    if hint == "caption":
        return line.hint == "caption"
    return _block(line) == _block(prev)


def _find_footnotes(page: Page, lines: list[Line], body_size: float) -> None:
    inside = False
    last: Line | None = None
    for line in lines:
        if line.kind != BODY:
            continue
        small = line.size < 0.95 * body_size
        low = line.rect[1] > 0.5 * page.height
        below = last is None or line.rect[1] > last.rect[1]
        first = line.words[0]
        marked = bool(re.match(r"[*†‡§¶]|\d{1,2}$", first.text)) and (
            first.sup or not first.text[0].isdigit() or line.hint == "footnote"
        )
        if inside and not (small and below):
            inside = False
        if small and low and marked:
            inside = True
        if inside:
            line.kind = FOOTNOTE
        last = line


# --- the reference list ------------------------------------------------------------------

_REF_TITLE = re.compile(
    r"(?:\(56\)\s*)?(?:[\dIVX]+\.?\s+)?(references(?: cited| and notes)?|bibliography|literature cited|works cited)[:.]?",
    re.I,
)
_AFTER_REFS = re.compile(
    r"(?:[A-Z\d]+[.)]?\s+)?(appendix|appendices|supplement|acknowledg|abstract|\(57\)|author|funding|data avail|"
    r"conflict|competing|declaration|figure legends|description|claims|what is claimed|background|field of|summary)",
    re.I,
)
_YEAR = re.compile(r"\b(?:19|20)\d{2}[a-z]?\b")


def mark_references(paragraphs: list[list[Line]]) -> None:
    """Mark the reference list, and stop where the next part of the text starts."""
    i = 0
    while i < len(paragraphs):
        title = _text(paragraphs[i])
        if paragraphs[i][0].kind != BODY or not _REF_TITLE.fullmatch(title):
            i += 1
            continue
        after = [p for p in paragraphs[i + 1 :] if p[0].kind == BODY][:6]
        dated = sum(bool(_YEAR.search(_text(p))) for p in after)
        if not after or dated < max(1, 0.4 * len(after)):
            i += 1
            continue
        size = median(ln.size for p in after for ln in p)
        for ln in paragraphs[i]:
            ln.kind = REFERENCES
        i += 1
        while i < len(paragraphs):
            p = paragraphs[i]
            if p[0].kind == BODY:
                if _starts_new_part(p, size):
                    break
                for ln in p:
                    ln.kind = REFERENCES
            i += 1


def _text(paragraph: list[Line]) -> str:
    return " ".join(ln.text for ln in paragraph)


def _starts_new_part(paragraph: list[Line], size: float) -> bool:
    text = _text(paragraph)
    words = text.split()
    if _YEAR.search(text):
        return False
    if len(words) <= 8:
        heading = all(w.bold for ln in paragraph for w in ln.words) or paragraph[0].size > 1.1 * size
        return heading or bool(_AFTER_REFS.match(text))
    return paragraph[0].size > 1.1 * size or len(words) > 80
