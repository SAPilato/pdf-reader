"""Focus mode: one sentence at a time, large, on a plain background."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QPainter
from PySide6.QtWidgets import QAbstractScrollArea, QToolTip

from .extraction import DocText
from .settings import Settings

MARGIN = 40
WIDEST = 26  # the longest line, in text sizes. Long lines are hard to follow.
ABOVE, BELOW = 1.0, 0.34  # room for the letters over and under the line, in text sizes


def load_fonts() -> None:
    """Make the fonts that come with the app available."""
    for file in (Path(__file__).parent / "fonts").glob("*.otf"):
        QFontDatabase.addApplicationFont(str(file))


@dataclass(slots=True)
class Piece:
    """A word on the screen. Only a word wider than the window has several."""

    word: int
    text: str
    x: float
    y: float  # top of the line
    width: float
    raised: bool


class FocusView(QAbstractScrollArea):
    word_clicked = Signal(int)

    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self._settings = settings
        self._text: DocText | None = None
        self._word = self._sentence = -1
        self._reasons: dict[int, str] = {}
        self._pieces: list[Piece] = []
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setMouseTracking(True)
        self._slide = QPropertyAnimation(self.verticalScrollBar(), b"value", self)
        self._slide.setDuration(300)
        self._slide.setEasingCurve(QEasingCurve.Type.InOutQuad)

    def set_text(self, text: DocText | None) -> None:
        self._text, self._reasons = text, {}
        self._word = self._sentence = -1
        self._arrange()

    def set_skipped(self, reasons: dict[int, str]) -> None:
        self._reasons = reasons
        self.viewport().update()

    def show_word(self, word: int) -> None:
        if self._text is None or word == self._word:
            return
        self._word = word
        sentence = self._text.sentence_of[word]
        if sentence != self._sentence:
            self._sentence = sentence
            self._arrange()
        self._follow()
        self.viewport().update()

    def refresh(self) -> None:
        """The settings changed."""
        self._arrange()
        self._follow()

    # --- where each word goes ---

    def _font(self, raised: bool = False) -> QFont:
        s = self._settings
        font = QFont(s.font)
        font.setPixelSize(max(round(s.size * (0.6 if raised else 1)), 1))
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, s.letter * s.size)
        return font

    def _arrange(self) -> None:
        self._pieces = []
        self._slide.stop()
        bar = self.verticalScrollBar()
        if self._text is None or self._sentence < 0:
            bar.setRange(0, 0)
            self.viewport().update()
            return
        s = self._settings
        view = self.viewport()
        size, raised_size = QFontMetricsF(self._font()), QFontMetricsF(self._font(True))
        space = max(size.horizontalAdvance(" ") + s.word * s.size, 0.2 * s.size)
        room = max(min(view.width() - 2 * MARGIN, WIDEST * s.size), s.size)
        step = (ABOVE + BELOW) * s.size * s.line
        x = y = 0.0
        sentence = self._text.sentences[self._sentence]
        for i in range(sentence.start, sentence.end):
            word = self._text.words[i]
            metrics = raised_size if word.sup else size
            width = metrics.horizontalAdvance(word.text)
            gap = 0 if not x or word.glued else space
            if x and x + gap + width > room:
                x, y, gap = 0.0, y + step, 0
            x += gap
            rest = word.text
            while width > room and len(rest) > 1:  # a long web address
                n = len(rest) - 1
                while n > 1 and metrics.horizontalAdvance(rest[:n]) > room:
                    n -= 1
                part = metrics.horizontalAdvance(rest[:n])
                self._pieces.append(Piece(i, rest[:n], x, y, part, word.sup))
                rest, x, y = rest[n:], 0.0, y + step
                width = metrics.horizontalAdvance(rest)
            self._pieces.append(Piece(i, rest, x, y, width, word.sup))
            x += width
        widest = max(p.x + p.width for p in self._pieces)
        height = y + step
        left = (view.width() - widest) / 2
        top = max((view.height() - height) / 2, MARGIN)
        for p in self._pieces:
            p.x += left
            p.y += top
        bar.setRange(0, max(0, int(height + 2 * MARGIN - view.height())))
        bar.setPageStep(view.height())
        bar.setSingleStep(round(step))
        bar.setValue(0)
        view.update()

    def _box(self, p: Piece) -> QRectF:
        size = self._settings.size
        y = p.y - self.verticalScrollBar().value()
        return QRectF(p.x, y, p.width, (ABOVE + BELOW) * size)

    def _follow(self) -> None:
        """In a sentence too long for the window, keep the word's line in view."""
        bar = self.verticalScrollBar()
        piece = next((p for p in self._pieces if p.word == self._word), None)
        if not bar.maximum() or piece is None:
            return
        target = min(max(int(piece.y - self.viewport().height() * 0.35), 0), bar.maximum())
        running = self._slide.state() == QPropertyAnimation.State.Running
        if target != (self._slide.endValue() if running else bar.value()):
            self._slide.stop()
            self._slide.setStartValue(bar.value())
            self._slide.setEndValue(target)
            self._slide.start()

    # --- events ---

    def resizeEvent(self, event) -> None:
        self.refresh()

    def paintEvent(self, event) -> None:
        s = self._settings
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.viewport().rect(), QColor(s.color("background")))
        fonts = self._font(), self._font(True)
        normal = QColor(s.color("text"))
        dim = QColor(normal)
        dim.setAlpha(105)
        for p in self._pieces:
            box = self._box(p)
            if p.word == self._word:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(s.color("word")))
                edge = s.size * 0.12
                painter.drawRoundedRect(box.adjusted(-edge, 0, edge, 0), edge, edge)
            painter.setPen(dim if p.word in self._reasons else normal)
            painter.setFont(fonts[p.raised])
            base = box.top() + ABOVE * s.size - (s.size * 0.35 if p.raised else 0)
            painter.drawText(QPointF(box.left(), base), p.text)
        painter.end()

    def word_at(self, point: QPointF) -> int | None:
        near = self._settings.size * 0.3
        best, nearest = None, near
        for p in self._pieces:
            box = self._box(p)
            away = max(box.left() - point.x(), point.x() - box.right(), 0) + max(
                box.top() - point.y(), point.y() - box.bottom(), 0
            )
            if away < nearest:
                best, nearest = p.word, away
        return best

    def mouseMoveEvent(self, event) -> None:
        word = self.word_at(event.position())
        hand = Qt.CursorShape.PointingHandCursor
        self.viewport().setCursor(hand if word is not None else Qt.CursorShape.ArrowCursor)
        if word in self._reasons:
            QToolTip.showText(
                event.globalPosition().toPoint(),
                f"Skipped: {self._reasons[word]}. Click for choices.",
                self.viewport(),
            )
        else:
            QToolTip.hideText()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            word = self.word_at(event.position())
            if word is not None:
                self.word_clicked.emit(word)
