"""Recent files, and your place in each one. Saved on this computer.

A file is known by what is in it, so your place is kept when you move or
rename the PDF. A place is a spot on a page, not a word number: word numbers
change when a page is read with OCR or the app gets better at reading.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import storage
from .extraction import DocText

PATH = storage.FOLDER / "library.json"
SHOWN = 8  # files in the recent list
KEPT = 500  # files whose place is remembered

Spot = list  # [page, x, y, the word]


@dataclass(slots=True)
class Entry:
    key: str  # a fingerprint of what is in the file
    path: str
    place: Spot | None = None  # None means the start
    page: int = 0
    pages: int = 0
    finished: bool = False
    listed: bool = True  # in the recent list
    heard: list[Spot] = field(default_factory=list)  # words you stopped skipping

    @property
    def name(self) -> str:
        return Path(self.path).name

    @property
    def progress(self) -> str:
        if self.finished:
            return "Finished"
        return f"Page {self.page + 1} of {self.pages}" if self.place else "Not started"


class Library:
    def __init__(self, path: Path = PATH):
        self._path = path
        self.entries: list[Entry] = []  # newest first
        broken = storage.read(path, self._load)
        self.message = (
            f"Your recent files could not be read. The old file is kept as {broken}." if broken else None
        )

    def _load(self, data: dict) -> None:
        self.entries = [Entry(**e) for e in data["files"]]

    def save(self) -> None:
        storage.write(self._path, {"files": [asdict(e) for e in self.entries]})

    def opened(self, key: str, path: str, pages: int) -> Entry:
        """Put this file on top of the list, and get what was saved about it."""
        path = str(Path(path).absolute())
        entry = next((e for e in self.entries if e.key == key), None) or Entry(key, path)
        for other in self.entries:
            if other is not entry and other.path == path:
                other.listed = False  # the file at this place has changed
        entry.path, entry.pages, entry.listed = path, pages, True
        self.entries = [entry, *(e for e in self.entries if e is not entry)][:KEPT]
        return entry

    def recent(self) -> list[Entry]:
        return [e for e in self.entries if e.listed][:SHOWN]

    def clear(self) -> None:
        """Empty the list. Your places are kept."""
        for e in self.entries:
            e.listed = False


def spot_of(text: DocText, word: int) -> Spot:
    w = text.words[word]
    x0, y0, x1, y1 = w.rects[0]
    return [w.pages[0], round((x0 + x1) / 2, 1), round((y0 + y1) / 2, 1), w.text]


def find_spot(text: DocText, spot: Spot, exact: bool = False) -> int | None:
    """The word at this spot. With `exact` it must be the same word."""
    page, x, y, said = spot
    best, nearest = None, 0.0
    for w in text.words:
        if page not in w.pages:
            continue
        x0, y0, x1, y1 = w.rects[w.pages.index(page)]
        # Being on the same line matters most
        away = abs((x0 + x1) / 2 - x) + 4 * abs((y0 + y1) / 2 - y)
        if exact and (w.text != said or away > 12):
            continue
        if w.text != said:
            away += 20
        if best is None or away < nearest:
            best, nearest = w.index, away
    if best is None and not exact:
        best = next((w.index for w in text.words if w.page >= page), None)
    return best
