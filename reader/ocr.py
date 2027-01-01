"""Read scanned pages (pictures of text) with Tesseract, on this computer.

Each page is straightened first, and each column is read by itself: Tesseract
mixes up columns that are close together. The result is saved, so every file
only needs this once. The PDF itself is never changed.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from statistics import median

import numpy as np
import pymupdf

from . import storage
from .extraction import MUPDF_LOCK, _model_boxes
from .layout import Page, Raw, Rect
from .units import is_unit

log = logging.getLogger(__name__)

LANGUAGE = Path(__file__).parent.parent / "models" / "tessdata" / "eng.traineddata"
FOLDER = storage.FOLDER / "ocr"
VERSION = 1  # raise this when the saved pages would come out better
DPI = 300
MAX_PIXELS = 5000  # the longest side, for posters
LOOK = 100  # dots per inch for finding the tilt and the columns
MIN_GAP = 6.0  # points between two columns
MIN_COLUMN = 100.0  # points, so table columns are not taken for text columns
MIN_HEIGHT = 90.0
_WIDTHS = pymupdf.Font("tiro")


def available() -> bool:
    return LANGUAGE.exists()


# --- one page -----------------------------------------------------------------------


def read_scan(page: pymupdf.Page) -> Page:
    """The words on a picture of a page. Their places are on the straightened
    page; `turn` brings them back to the page you see."""
    dpi = min(DPI, MAX_PIXELS * 72 / max(page.rect.width, page.rect.height))
    zoom = dpi / 72
    matrix = pymupdf.Matrix(zoom, zoom).prerotate(-find_tilt(page))
    pix = page.get_pixmap(matrix=matrix, colorspace=pymupdf.csGRAY)
    gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, : pix.width]

    step = max(round(dpi / LOOK), 1)
    zones = find_zones(_ink(_shrink(gray, step)), 72 * step / dpi)
    words: list[Raw] = []
    for n, (x0, y0, x1, y1) in enumerate(zones):
        left, top = int(x0 * zoom), int(y0 * zoom)
        part = gray[top : int(y1 * zoom) + 1, left : int(x1 * zoom) + 1]
        words += _read_zone(part, dpi, x0, y0, page.number, n)

    width, height = pix.width / zoom, pix.height / zoom
    out = Page(page.number, width, height, _tidy(words))
    back = ~matrix
    out.turn = tuple(pymupdf.Matrix(zoom, 0, 0, zoom, pix.x, pix.y) * back)
    out.boxes = _blots(out.words) + _find_parts(out, gray)
    return out


def _shrink(gray: np.ndarray, step: int) -> np.ndarray:
    h, w = (n // step * step for n in gray.shape)
    return gray[:h, :w].reshape(h // step, step, w // step, step).mean(axis=(1, 3))


def _ink(gray: np.ndarray) -> np.ndarray:
    paper = float(np.median(gray))
    return gray < paper - max(0.35 * (paper - float(gray.min())), 20)


def find_tilt(page: pymupdf.Page) -> float:
    """How many degrees the page is crooked. Straight lines of text make a
    sharp pattern of dark and empty rows."""
    pix = page.get_pixmap(dpi=LOOK, colorspace=pymupdf.csGRAY)
    gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, : pix.width]
    y, x = np.nonzero(_ink(gray))
    if len(y) < 200:
        return 0.0

    def sharpness(degrees: float) -> float:
        rows = y - x * np.tan(np.radians(degrees))
        counts = np.bincount((rows - rows.min()).astype(int)).astype(float)
        return float((np.diff(counts) ** 2).sum())

    rough = max(np.arange(-5, 5.01, 0.25), key=sharpness)
    return round(float(max(np.arange(rough - 0.25, rough + 0.26, 0.05), key=sharpness)), 2)


def find_zones(ink: np.ndarray, scale: float) -> list[Rect]:
    """Cut the page into blocks that Tesseract can read one at a time.
    `scale` is points per dot. Zones come in points."""
    found: list[tuple[int, int, int, int]] = []

    def cut(x0: int, y0: int, x1: int, y1: int) -> None:
        part = ink[y0:y1, x0:x1]
        rows, columns = np.flatnonzero(part.any(axis=1)), np.flatnonzero(part.any(axis=0))
        if not len(rows):
            return
        x0, x1 = x0 + int(columns[0]), x0 + int(columns[-1]) + 1
        y0, y1 = y0 + int(rows[0]), y0 + int(rows[-1]) + 1
        strip = _empty_strip(ink[y0:y1, x0:x1], scale)
        if strip is None:
            found.append((x0, y0, x1, y1))
            return
        x, top, bottom = strip
        cut(x0, y0, x1, y0 + top)
        cut(x0, y0 + top, x0 + x, y0 + bottom)
        cut(x0 + x, y0 + top, x1, y0 + bottom)
        cut(x0, y0 + bottom, x1, y1)

    cut(0, 0, ink.shape[1], ink.shape[0])
    return [tuple(v * scale for v in z) for z in found]


def _empty_strip(part: np.ndarray, scale: float) -> tuple[int, int, int] | None:
    """The tallest empty strip with a column of text on both sides."""
    height, width = part.shape
    gap, side = max(round(MIN_GAP / scale), 2), round(MIN_COLUMN / scale)
    if width < 2 * side + gap or height * scale < MIN_HEIGHT:
        return None
    total = np.cumsum(np.pad(part, ((0, 0), (1, 0))), axis=1, dtype=np.int32)
    best, tallest = None, MIN_HEIGHT / scale
    for x in range(side, width - side - gap + 1):
        filled = np.flatnonzero(total[:, x + gap] - total[:, x])
        edges = np.concatenate([[-1], filled, [height]])
        n = int(np.argmax(np.diff(edges)))
        top, bottom = int(edges[n]) + 1, int(edges[n + 1])
        if bottom - top <= tallest:
            continue
        # Real columns have text beside the strip most of the way down
        beside = [part[top:bottom, :x].any(axis=1), part[top:bottom, x + gap :].any(axis=1)]
        if min(b.mean() for b in beside) < 0.35:
            continue
        best, tallest = (x + gap // 2, top, bottom), bottom - top
    if best is None:
        return None
    # Cut between two lines of text, not through the tails of a "y" or a comma
    x, top, bottom = best
    full = part.sum(axis=1)
    near = round(7 / scale)

    def between(row: int) -> int:
        if row in (0, height):
            return row
        rows = range(max(row - near, 0), min(row + near + 1, height))
        return min(rows, key=lambda n: (int(full[n]), abs(n - row)))

    return x, between(top), between(bottom)


# Every word in Tesseract's result is written like this, one by one
_PIECES = re.compile(
    rb"/F0 (?P<size>[\d.]+) Tf|(?P<wide>[-\d.]+) Tz|(?P<dx>[-\d.]+) (?P<dy>[-\d.]+) Td"
    rb"|<(?P<text>[0-9a-fA-F]+)>Tj|(?P<start>\bBT\b)"
)


def _read_zone(gray: np.ndarray, dpi: float, left: float, top: float, page: int, zone: int) -> list[Raw]:
    edge = round(dpi / 8)  # Tesseract needs some empty space around the text
    paper = int(np.median(gray))
    image = np.repeat(np.pad(gray, edge, constant_values=paper)[..., None], 3, axis=2)
    pix = pymupdf.Pixmap(pymupdf.csRGB, image.shape[1], image.shape[0], image.tobytes(), False)
    pix.set_dpi(round(dpi), round(dpi))
    data = pix.pdfocr_tobytes(compress=False, language="eng", tessdata=str(LANGUAGE.parent))
    with pymupdf.open("pdf", data) as pdf:
        height = pdf[0].rect.height
        stream = b"\n".join(pdf.xref_stream(x) or b"" for x in pdf[0].get_contents())

    left, top = left - edge * 72 / dpi, top - edge * 72 / dpi
    x = y = 0.0
    size, wide, line = 10.0, 1.0, -1
    out = []
    for m in _PIECES.finditer(stream):
        if m["size"]:
            size = float(m["size"])
        elif m["wide"]:
            wide = float(m["wide"]) / 100
        elif m["start"]:
            x = y = 0.0
            line += 1
        elif m["dx"]:
            x, y = x + float(m["dx"]), y + float(m["dy"])
            line += float(m["dy"]) != 0
        else:
            text = bytes.fromhex(m["text"].decode()).decode("utf-16-be", "ignore").strip()
            base = top + height - y
            box = (left + x, base - size, left + x + len(text) * 0.5 * size * wide, base + 0.28 * size)
            if text:
                out.append(Raw(text, page, zone, line, box, size))
    _find_baselines(out, _ink(image[..., 0]), dpi / 72, left, top)
    return out


def _find_baselines(words: list[Raw], ink: np.ndarray, zoom: float, left: float, top: float) -> None:
    """Tesseract gives the bottom of a line, which is too low when a letter has
    a tail. The baseline is where most of the ink stops."""
    lines: dict[int, list[Raw]] = {}
    for w in words:
        lines.setdefault(w.line, []).append(w)
    for ws in lines.values():
        size, base = ws[0].size, ws[0].rect[3] - 0.28 * ws[0].size
        first = max(int((base - 0.55 * size - top) * zoom), 0)
        last = int((base + 0.15 * size - top) * zoom) + 1
        rows = sum(
            ink[first:last, int((w.rect[0] - left) * zoom) : int((w.rect[2] - left) * zoom)].sum(axis=1).astype(int)
            for w in ws
        )
        if len(rows) < 3 or not rows.any():
            continue
        shift = top + (first + int(np.argmax(rows[:-1] - rows[1:])) + 1) / zoom - base
        for w in ws:
            x0, y0, x1, y1 = w.rect
            w.rect = (x0, y0 + shift, x1, y1 + shift)


# --- making it tidy -----------------------------------------------------------------


def _tidy(words: list[Raw]) -> list[Raw]:
    """Even out the sizes, mark the paragraphs, and drop specks and lines that
    were taken for letters."""
    lines: dict[tuple[int, int], list[Raw]] = {}
    for w in words:
        lines.setdefault((w.block, w.line), []).append(w)
    kept = [ws for ws in lines.values() if any(c.isalnum() for w in ws for c in w.text)]
    if not kept:
        return []
    sizes = [_size(ws) for ws in kept]
    body = median(s for s, ws in zip(sizes, kept) for _ in ws)
    out: list[Raw] = []
    block, before = 0, None
    pitch = _line_pitch(kept)
    for number, ws in enumerate(kept):
        size = sizes[number]
        if 0.89 * body < size < 1.14 * body:
            size = body
        base = ws[0].rect[3] - 0.28 * ws[0].size
        down = base - before[1] if before and before[0] == ws[0].block else None
        if down is None or not 0 < down < 1.28 * pitch:
            block += 1
        before = ws[0].block, base
        for n, w in enumerate(ws):
            after = ws[n + 1].text if n + 1 < len(ws) else ""
            w.text = _mend(w.text, ws[n - 1].text if n else "", after)
            w.rect = (w.rect[0], base - 0.95 * size, w.rect[2], base + 0.28 * size)
            w.size, w.block, w.line = size, block, number
            out.append(w)
        first = ws[0]
        if size < body and len(ws) > 3 and re.fullmatch(r"['’‘!\"”?°*]{1,2}", first.text):
            first.text, first.sup = "*", True  # a note mark too small to read
    return out


def _size(words: list[Raw]) -> float:
    """The text size, from how wide the words are. Tesseract's own guess uses
    the height of the letters, which is wrong for a short line without tails."""
    wide = sum(_WIDTHS.text_length(w.text, 1) for w in words)
    return max(sum(w.rect[2] - w.rect[0] for w in words) / max(wide, 0.1), 1.0)


def _line_pitch(lines: list[list[Raw]]) -> float:
    steps = [
        b[0].rect[3] - a[0].rect[3]
        for a, b in zip(lines, lines[1:])
        if a[0].block == b[0].block and 0 < b[0].rect[3] - a[0].rect[3] < 3 * a[0].size
    ]
    return median(steps) if steps else 12.0


def _mend(text: str, before: str, after: str) -> str:
    """A small raised 2 is often read as "?": "25 mm? in" is "25 mm² in"."""
    if text.endswith("?") and after[:1].islower() and re.fullmatch(r"\d[\d.,]*", before):
        if is_unit(text[:-1]):
            return text[:-1] + "²"
    return text


def _blots(words: list[Raw]) -> list[tuple[Rect, str]]:
    """Parts of a drawing can come out as a few huge letters. Call them a
    picture. A big first letter of a chapter stays."""
    body = median(w.size for w in words) if words else 0
    return [
        (w.rect, "picture") for w in words
        if w.size > 2.6 * body and len(w.text) <= 4 and not re.fullmatch("[A-Z]", w.text)
    ]


def _find_parts(page: Page, gray: np.ndarray) -> list[tuple[Rect, str]]:
    """Ask the layout model about tables and captions. It needs a PDF page, so
    make one in memory with the picture and the words."""
    if not page.words:
        return []
    with pymupdf.open() as pdf:
        new = pdf.new_page(width=page.width, height=page.height)
        pix = pymupdf.Pixmap(pymupdf.csGRAY, gray.shape[1], gray.shape[0], gray.tobytes(), False)
        new.insert_image(new.rect, pixmap=pix, keep_proportion=False)
        writer = pymupdf.TextWriter(new.rect)
        font = pymupdf.Font("helv")
        for w in page.words:
            size = w.size * min((w.rect[2] - w.rect[0]) / max(font.text_length(w.text, w.size), 1), 1.2)
            writer.append((w.rect[0], w.rect[3] - 0.28 * w.size), w.text, font, max(size, 3))
        writer.write_text(new, render_mode=3)
        return _model_boxes(pdf.reload_page(new))


# --- a whole file, once ---------------------------------------------------------------


def fingerprint(path: str | Path) -> str:
    """The same file gets the same name, even after you move or rename it."""
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def load(key: str, folder: Path = FOLDER) -> dict[int, Page]:
    """Pages that were read before."""
    pages: dict[int, Page] = {}

    def use(data: dict) -> None:
        if data["version"] != VERSION:
            return
        for number, p in data["pages"].items():
            n = int(number)
            words = [Raw(t, n, b, ln, tuple(r), s, sup=sup) for t, b, ln, r, s, sup in p["words"]]
            page = Page(n, p["width"], p["height"], words, [(tuple(r), k) for r, k in p["boxes"]])
            page.turn = tuple(p["turn"])
            pages[n] = page

    if storage.read(folder / f"{key}.json", use):
        pages.clear()
    return pages


def save(key: str, pages: dict[int, Page], folder: Path = FOLDER) -> None:
    tidy = lambda r: [round(v, 1) for v in r]  # noqa: E731
    storage.write(folder / f"{key}.json", {
        "version": VERSION,
        "pages": {
            n: {
                "width": p.width, "height": p.height, "turn": p.turn,
                "words": [[w.text, w.block, w.line, tidy(w.rect), round(w.size, 1), w.sup] for w in p.words],
                "boxes": [[tidy(r), k] for r, k in p.boxes],
            }
            for n, p in sorted(pages.items())
        },
    }, compact=True)


def read_file(
    path: str | Path,
    numbers: Iterable[int],
    pool: ProcessPoolExecutor | None = None,
    progress: Callable[[int, int], bool | None] | None = None,
    folder: Path = FOLDER,
) -> dict[int, Page]:
    """Read these pages, save each one, and return all the pages known so far.
    `progress(done, total)` may return False to stop. What is done stays saved."""
    key = fingerprint(path)
    pages = load(key, folder)
    wanted = [n for n in numbers if n not in pages]
    if pool is None:
        results = ((n, lambda n=n: _read_here(str(path), n)) for n in wanted)
        jobs = {}
    else:
        jobs = {pool.submit(_read_one, str(path), n): n for n in wanted}
        results = ((jobs[job], job.result) for job in as_completed(jobs))
    failed: Exception | None = None
    try:
        for done, (number, result) in enumerate(results, 1):
            try:
                pages[number] = result()
                save(key, pages, folder)
            except Exception as e:
                log.exception("could not read the scan on page %d", number + 1)
                failed = e
            if progress and progress(done, len(wanted)) is False:
                break
    finally:
        for job in jobs:
            job.cancel()
    if failed and not any(n in pages for n in wanted):
        raise failed
    return pages


def _read_one(path: str, number: int) -> Page:
    """Runs in a helper process."""
    _be_polite()
    with pymupdf.open(path) as pdf:
        return read_scan(pdf[number])


def _read_here(path: str, number: int) -> Page:
    with MUPDF_LOCK, pymupdf.open(path) as pdf:
        return read_scan(pdf[number])


def use_scans(pages: list[Page], scans: dict[int, Page]) -> list[Page]:
    """Put what OCR found in place of the pages that were only pictures."""
    return [scans[p.number] if p.scan and p.number in scans else p for p in pages]


def _be_polite() -> None:
    """Let the voice and the window go first."""
    if sys.platform == "win32":
        import ctypes

        below_normal = 0x4000
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), below_normal)
    else:
        os.nice(5)
