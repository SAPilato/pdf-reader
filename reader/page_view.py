"""Shows the real PDF pages, with the sentence and word highlighted."""
from __future__ import annotations

import time
from collections import OrderedDict
from collections.abc import Iterable

import numpy as np
import pymupdf
from PySide6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QToolTip

from .extraction import MUPDF_LOCK, DocText
from .layout import Rect

GAP = 16
BACKGROUND = {False: QColor("#5b6068"), True: QColor("#121315")}  # dark mode or not
SELECTED = {False: QColor("#b9d4ff"), True: QColor("#2b4a78")}  # dark mode or not
# Fades skipped text, but you can still read it
DIM = {False: QColor(255, 255, 255, 160), True: QColor(30, 30, 30, 150)}
MIN_ZOOM, MAX_ZOOM = 0.4, 5.0
MAX_FIT_ZOOM = 2.0
HOLD_AFTER_SCROLL = 5.0  # seconds to leave the page alone after you scroll


_SOFTER = np.array([30 + n * 205 // 255 for n in range(256)], np.uint8)  # not pure black and white


def darken(pixels: np.ndarray) -> np.ndarray:
    """White paper becomes dark gray and black text light. Colors stay the
    same color: red stays red."""
    r, g, b = pixels[..., 0], pixels[..., 1], pixels[..., 2]
    light = np.maximum(np.maximum(r, g), b) + np.minimum(np.minimum(r, g), b)
    # The result is always 0 to 255, so bytes that wrap around are still right
    return _SOFTER[pixels + (255 - light)[..., None]]


class PageView(QAbstractScrollArea):
    word_clicked = Signal(int)
    text_selected = Signal(int, int)  # first word, and one past the last
    zoom_changed = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setMouseTracking(True)
        self._pdf: pymupdf.Document | None = None
        self._sizes: list[tuple[float, float]] = []
        self._tops: list[float] = []  # in page units, without gaps
        self._text: DocText | None = None
        self._on_page: dict[int, list[tuple[Rect, int]]] = {}
        self._images: OrderedDict[int, QImage] = OrderedDict()
        self._zoom = 1.0
        self._fit = True
        self._word = -1
        self._sentence = -1
        self._bands: list[tuple[int, Rect]] = []
        self._dim: dict[int, list[Rect]] = {}
        self._reasons: dict[int, str] = {}  # skipped word -> why
        self._marks: list[tuple[int, Rect]] = []  # selected text, or a rule's matches
        self._pressed: QPointF | None = None
        self._anchor: int | None = None  # the word where a selection starts
        self._selection: tuple[int, int] | None = None
        self._dark = False
        self._sentence_color, self._word_color = QColor("#fff1a6"), QColor("#ffab2e")
        self._user_scrolled = 0.0
        self._slide = QPropertyAnimation(self.verticalScrollBar(), b"value", self)
        self._slide.setDuration(350)
        self._slide.setEasingCurve(QEasingCurve.Type.InOutQuad)

    # --- document ---

    def open(self, path: str) -> None:
        with MUPDF_LOCK:
            pdf = pymupdf.open(path)
            if pdf.needs_pass:
                pdf.close()
                raise ValueError("This PDF is locked with a password.")
            sizes = [(p.rect.width, p.rect.height) for p in pdf]
        self.close_document()
        self._pdf, self._sizes = pdf, sizes
        self._layout()
        self.verticalScrollBar().setValue(0)

    def close_document(self) -> None:
        if self._pdf is not None:
            with MUPDF_LOCK:
                self._pdf.close()
        self._pdf, self._text = None, None
        self._sizes, self._bands, self._marks = [], [], []
        self._pressed = self._anchor = self._selection = None
        self._on_page.clear()
        self._dim, self._reasons = {}, {}
        self._images.clear()
        self._word = self._sentence = -1
        self._user_scrolled = 0.0
        self._layout()

    def set_colors(self, dark: bool, sentence: str, word: str) -> None:
        self._sentence_color, self._word_color = QColor(sentence), QColor(word)
        if dark != self._dark:
            self._dark = dark
            self._images.clear()
        self.viewport().update()

    def set_text(self, text: DocText) -> None:
        self._text = text
        self._on_page.clear()
        for word in text.words:
            for page, rect in zip(word.pages, word.rects):
                self._on_page.setdefault(page, []).append((rect, word.index))

    def set_skipped(self, reasons: dict[int, str]) -> None:
        """Dim these words. They stay on the page and can be clicked."""
        self._reasons = reasons
        self._dim = {}
        for page, band in self._join_words(sorted(reasons)):
            self._dim.setdefault(page, []).append(band)
        self.viewport().update()

    def mark(self, words: Iterable[int]) -> None:
        """Color these words, to show a selection or what a rule would skip."""
        self._marks = self._join_words(sorted(words))
        self.viewport().update()

    def show_place(self, word: int) -> None:
        """Scroll to a word without changing where the reading is."""
        w = self._text.words[word]
        self._slide.stop()
        self._user_scrolled = time.monotonic()
        bar = self.verticalScrollBar()
        center = self._to_view(w.pages[0], w.rects[0]).center().y()
        bar.setValue(int(bar.value() + center - self.viewport().height() * 0.35))

    # --- layout ---

    def _layout(self) -> None:
        if self._fit and self._sizes:
            widest = max(w for w, _ in self._sizes)
            room = self.viewport().width() - 2 * GAP
            self._zoom = min(max(room / widest, MIN_ZOOM), MAX_FIT_ZOOM)
        self._tops, top = [], float(GAP)
        for _, height in self._sizes:
            self._tops.append(top)
            top += height * self._zoom + GAP
        width = max((w for w, _ in self._sizes), default=0) * self._zoom + 2 * GAP
        bar, side = self.verticalScrollBar(), self.horizontalScrollBar()
        view = self.viewport().size()
        bar.setRange(0, max(0, int(top - view.height())))
        bar.setPageStep(view.height())
        bar.setSingleStep(40)
        side.setRange(0, max(0, int(width - view.width())))
        side.setPageStep(view.width())
        self.viewport().update()

    def _left(self, page: int) -> float:
        width = self._sizes[page][0] * self._zoom
        widest = max(w for w, _ in self._sizes) * self._zoom + 2 * GAP
        return max(self.viewport().width(), widest) / 2 - width / 2

    def _to_view(self, page: int, rect: Rect) -> QRectF:
        x = self._left(page) - self.horizontalScrollBar().value()
        y = self._tops[page] - self.verticalScrollBar().value()
        z = self._zoom
        return QRectF(
            x + rect[0] * z, y + rect[1] * z, (rect[2] - rect[0]) * z, (rect[3] - rect[1]) * z
        )

    def _ink_area(self, page: int, rect: Rect) -> QRectF:
        """Around the letters only. Word boxes reach into the line above."""
        area = self._to_view(page, rect)
        return area.adjusted(-2, area.height() * 0.16, 2, -area.height() * 0.02)

    def resizeEvent(self, event) -> None:
        self._keep_place(self._layout)

    def _keep_place(self, change) -> None:
        """Run `change`, then show the same part of the page as before."""
        bar = self.verticalScrollBar()
        page = self._page_at(bar.value())
        if page is None:
            change()
            return
        part = (bar.value() - self._tops[page]) / self._zoom
        old = self._zoom
        change()
        if self._zoom != old:
            self._images.clear()
        bar.setValue(int(self._tops[page] + part * self._zoom))

    def _page_at(self, y: float) -> int | None:
        found = None
        for i, top in enumerate(self._tops):
            if i and top > y:
                break
            found = i
        return found

    @property
    def zoom(self) -> float:
        return self._zoom

    def zoom_by(self, factor: float) -> None:
        def change():
            self._fit = False
            self._zoom = min(max(self._zoom * factor, MIN_ZOOM), MAX_ZOOM)
            self._layout()

        self._keep_place(change)
        self.zoom_changed.emit(self._zoom)

    def fit_width(self) -> None:
        self._fit = True
        self._keep_place(self._layout)
        self.zoom_changed.emit(self._zoom)

    # --- highlight ---

    def show_word(self, word: int, follow: bool) -> None:
        if self._text is None or word == self._word:
            return
        self._word = word
        sentence = self._text.sentence_of[word]
        if sentence != self._sentence:
            self._sentence = sentence
            self._bands = self._sentence_bands(sentence)
        self.viewport().update()
        if follow:
            self._follow()

    def _sentence_bands(self, sentence: int) -> list[tuple[int, Rect]]:
        """Join the words on each line, so the color has no holes."""
        s = self._text.sentences[sentence]
        return self._join_words(i for i in range(s.start, s.end) if i not in self._reasons)

    def _join_words(self, indexes: Iterable[int]) -> list[tuple[int, Rect]]:
        bands: list[tuple[int, Rect]] = []
        before = None
        for index in indexes:
            word = self._text.words[index]
            follows, before = before == index - 1, index
            for page, r in zip(word.pages, word.rects):
                if bands and follows:
                    last_page, b = bands[-1]
                    middle = (r[1] + r[3]) / 2
                    height = r[3] - r[1]
                    if (
                        page == last_page
                        and b[1] < middle < b[3]
                        and -height < r[0] - b[2] < 3 * height
                    ):
                        bands[-1] = (page, (b[0], min(b[1], r[1]), r[2], max(b[3], r[3])))
                        continue
                bands.append((page, r))
        return bands

    def _follow(self) -> None:
        """Scroll when the word gets near the edge, unless you just scrolled."""
        if time.monotonic() - self._user_scrolled < HOLD_AFTER_SCROLL:
            return
        word = self._text.words[self._word]
        view = self._to_view(word.pages[-1], word.rects[-1])
        height, width = self.viewport().height(), self.viewport().width()
        bar, side = self.verticalScrollBar(), self.horizontalScrollBar()
        if not height * 0.12 < view.center().y() < height * 0.68:
            target = int(bar.value() + view.center().y() - height * 0.3)
            target = min(max(target, 0), bar.maximum())
            sliding = self._slide.state() == QPropertyAnimation.State.Running
            if not (sliding and abs(self._slide.endValue() - target) < 5):
                self._slide.stop()
                self._slide.setStartValue(bar.value())
                self._slide.setEndValue(target)
                self._slide.start()
        if view.left() < 0 or view.right() > width:
            side.setValue(int(side.value() + view.center().x() - width / 2))

    def follow_now(self) -> None:
        self._user_scrolled = 0.0
        if self._text is not None and self._word >= 0:
            self._follow()

    # --- painting ---

    def _image(self, page: int) -> QImage:
        image = self._images.get(page)
        if image is None:
            ratio = self.devicePixelRatioF()
            scale = self._zoom * ratio
            with MUPDF_LOCK:
                pix = self._pdf[page].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            data, stride = pix.samples, pix.stride
            if self._dark:
                pixels = np.frombuffer(data, np.uint8).reshape(pix.height, stride)
                pixels = pixels[:, : pix.width * 3].reshape(pix.height, pix.width, 3)
                data, stride = darken(pixels).tobytes(), pix.width * 3
            image = QImage(
                data, pix.width, pix.height, stride, QImage.Format.Format_RGB888
            ).copy()
            image.setDevicePixelRatio(ratio)
            self._images[page] = image
            while len(self._images) > 8:
                self._images.popitem(last=False)
        self._images.move_to_end(page)
        return image

    def paintEvent(self, event) -> None:
        painter = QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), BACKGROUND[self._dark])
        height = self.viewport().height()
        shown = []
        for page, (w, h) in enumerate(self._sizes):
            area = self._to_view(page, (0, 0, w, h))
            if area.bottom() < 0 or area.top() > height:
                continue
            painter.drawImage(area.topLeft(), self._image(page))
            shown.append(page)
            for rect in self._dim.get(page, []):
                painter.fillRect(self._ink_area(page, rect), DIM[self._dark])
        # The text keeps its own color: black on light, or light on dark
        mode = QPainter.CompositionMode
        painter.setCompositionMode(
            mode.CompositionMode_Lighten if self._dark else mode.CompositionMode_Multiply
        )
        painter.setPen(Qt.PenStyle.NoPen)
        for page, rect in self._bands:
            if page in shown:
                painter.fillRect(self._ink_area(page, rect), self._sentence_color)
        for page, rect in self._marks:
            if page in shown:
                painter.fillRect(self._ink_area(page, rect), SELECTED[self._dark])
        if self._text is not None and self._word >= 0:
            word = self._text.words[self._word]
            painter.setBrush(self._word_color)
            for page, rect in zip(word.pages, word.rects):
                if page in shown:
                    painter.drawRoundedRect(self._ink_area(page, rect), 3, 3)
        painter.end()

    # --- mouse ---

    def word_at(self, point: QPointF) -> int | None:
        for page, (w, h) in enumerate(self._sizes):
            if not self._to_view(page, (0, 0, w, h)).contains(point):
                continue
            z = self._zoom
            x = (point.x() + self.horizontalScrollBar().value() - self._left(page)) / z
            y = (point.y() + self.verticalScrollBar().value() - self._tops[page]) / z
            best, nearest = None, 6.0  # a near miss still counts
            for (x0, y0, x1, y1), index in self._on_page.get(page, []):
                away = max(x0 - x, x - x1, 0) + max(y0 - y, y - y1, 0)
                if away < nearest:
                    best, nearest = index, away
            return best
        return None

    def mouseMoveEvent(self, event) -> None:
        word = self.word_at(event.position())
        if self._pressed is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._select_to(event.position(), word)
            return
        over = word is not None
        if word in self._reasons:
            QToolTip.showText(
                event.globalPosition().toPoint(),
                f"Skipped: {self._reasons[word]}. Click for choices.",
                self.viewport(),
            )
        else:
            QToolTip.hideText()
        shape = Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor
        self.viewport().setCursor(shape)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = event.position()
            self._anchor = self.word_at(event.position())
            self._selection = None

    def _select_to(self, point: QPointF, word: int | None) -> None:
        moved = (point - self._pressed).manhattanLength()
        if self._selection is None and moved < QApplication.startDragDistance():
            return
        QToolTip.hideText()
        self._slide.stop()
        self._user_scrolled = time.monotonic()  # do not scroll away while you select
        if point.y() < 0 or point.y() > self.viewport().height():
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() + (-30 if point.y() < 0 else 30))
        if word is None:
            return
        if self._anchor is None:
            self._anchor = word
        self._selection = min(self._anchor, word), max(self._anchor, word) + 1
        self.mark(range(*self._selection))

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._pressed is None:
            return
        word, selection = self._anchor, self._selection
        moved = (event.position() - self._pressed).manhattanLength()
        self._pressed = self._anchor = self._selection = None
        if selection:
            self.text_selected.emit(*selection)
        elif word is not None and moved < QApplication.startDragDistance():
            self._user_scrolled = 0.0
            self.word_clicked.emit(word)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_by(1.1 if event.angleDelta().y() > 0 else 1 / 1.1)
            return
        self._slide.stop()
        self._user_scrolled = time.monotonic()
        super().wheelEvent(event)
