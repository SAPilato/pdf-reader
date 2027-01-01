"""The rule builder. It shows every match before you can save."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from html import escape

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

from . import theme
from .extraction import DocText
from .my_rules import BRACKETS, HOW, UNIT_NAMES, Match, MyRule, problem

HINTS = {
    "exact": "Skips these words wherever they appear.",
    "like": "Skips the same words with other numbers too. “Sheet 3 of 8” also finds “Sheet 4 of 8”.",
    "starts": "Skips every word, sentence or paragraph that starts this way.",
    "ends": "Skips every word, sentence or paragraph that ends this way.",
    "contains": "Skips every word, sentence or paragraph with this in it.",
    "brackets": "Skips brackets and what is in them. Add a word to only skip brackets with that word.",
    "regex": "For experts. A pattern such as Ref-\\d+",
}
AROUND = 5  # words shown before and after a match


class RuleDialog(QDialog):
    saved = Signal(object)  # the rule
    deleted = Signal(object)
    preview = Signal(object)  # the words that would be skipped
    go_to = Signal(int)  # you clicked a match

    def __init__(self, parent, rule: MyRule, profile: str, new: bool, dark: bool = False):
        super().__init__(parent)
        self._colors = theme.colors(dark)
        self.setWindowTitle("New skip rule" if new else "Edit skip rule")
        self.resize(560, 700)
        self._rule = rule
        self._doc: DocText | None = None
        self._find: Callable[[MyRule], list[Match]] | None = None

        self._how = QComboBox()
        for key, label in HOW.items():
            self._how.addItem(label, key)
        self._text = QLineEdit(rule.text)
        self._unit = QComboBox()
        for key, label in UNIT_NAMES.items():
            self._unit.addItem(label, key)
        self._brackets = QComboBox()
        for key, label in BRACKETS.items():
            self._brackets.addItem(label, key)
        for box, value in (
            (self._how, rule.how), (self._unit, rule.unit), (self._brackets, rule.brackets)
        ):
            box.setCurrentIndex(box.findData(value))

        self._form = QFormLayout()
        self._form.setVerticalSpacing(10)
        self._form.addRow("Find", self._how)
        self._form.addRow("Text", self._text)
        self._form.addRow("Skip the whole", self._unit)
        self._form.addRow("Brackets", self._brackets)
        self._hint = QLabel()
        self._hint.setWordWrap(True)
        self._count = QLabel(objectName="title")
        self._count.setWordWrap(True)
        self._list = QTextBrowser()
        self._list.setOpenLinks(False)
        self._list.anchorClicked.connect(lambda url: self.go_to.emit(int(url.fragment())))

        # Enter must not save by accident, before you have seen the matches
        def button(text, action):
            b = QPushButton(text, clicked=lambda: action())
            b.setAutoDefault(False)
            return b

        self._delete = button("Delete rule", self._ask_delete)
        self._delete.setVisible(not new)
        self._save = button(f"Save to {profile}", self._save_rule)
        self._save.setObjectName("main")
        buttons = QHBoxLayout()
        buttons.addWidget(self._delete)
        buttons.addStretch(1)
        buttons.addWidget(button("Cancel", self.reject))
        buttons.addWidget(self._save)

        column = QVBoxLayout(self)
        column.setContentsMargins(18, 16, 18, 16)
        column.setSpacing(12)
        column.addLayout(self._form)
        column.addWidget(self._hint)
        column.addWidget(self._count)
        column.addWidget(self._list, 1)
        column.addLayout(buttons)

        self._wait = QTimer(self, singleShot=True, interval=250)
        self._wait.timeout.connect(self._show_matches)
        for box in (self._how, self._unit, self._brackets):
            box.currentIndexChanged.connect(self._changed)
        self._text.textChanged.connect(self._changed)
        self._changed()

    def rule(self) -> MyRule:
        return replace(
            self._rule,
            how=self._how.currentData(),
            text=self._text.text().strip(),
            unit=self._unit.currentData(),
            brackets=self._brackets.currentData(),
        )

    def set_document(self, doc: DocText | None, find=None) -> None:
        self._doc, self._find = doc, find
        self._changed()

    def set_dark(self, dark: bool) -> None:
        self._colors = theme.colors(dark)
        self._changed()

    def _changed(self) -> None:
        how = self._how.currentData()
        self._hint.setText(HINTS[how])
        self._form.setRowVisible(self._unit, how in ("starts", "ends", "contains"))
        self._form.setRowVisible(self._brackets, how == "brackets")
        self._form.labelForField(self._text).setText(
            {"brackets": "With the word", "regex": "Pattern"}.get(how, "Text")
        )
        self._text.setPlaceholderText("Any" if how == "brackets" else "")
        self._save.setEnabled(False)  # until the new matches are on screen
        self._wait.start()

    def _show_matches(self) -> None:
        rule = self.rule()
        wrong = problem(rule)
        matches: list[Match] = []
        if self._doc is None:
            wrong = "Open a PDF to see what this rule matches."
        elif not wrong:
            try:
                matches = self._find(rule)
            except TimeoutError:
                wrong = "This pattern is too slow. Make it simpler."
        skip = [m for m in matches if not m.kept]
        kept = [m for m in matches if m.kept]
        self._save.setEnabled(not wrong)
        self.preview.emit({i for m in skip for i in range(m.start, m.end)})
        if wrong:
            self._count.setText(wrong)
            self._list.clear()
            return
        text = f"{len(skip)} will be skipped" if matches else "No matches in this file"
        if kept:
            text += f", {len(kept)} will still be read"
        self._count.setText(text)
        rows = [self._row(m) for m in skip]
        if kept:
            rows.append("<p><b>Still read aloud, to be safe</b></p>")
            rows += [self._row(m) for m in kept]
        self._list.setHtml("".join(rows))

    def _row(self, m: Match) -> str:
        words = self._doc.words
        paragraph = words[m.start].paragraph
        before, after = m.start, m.end
        while before > max(0, m.start - AROUND) and words[before - 1].paragraph == paragraph:
            before -= 1
        while after < min(len(words), m.end + AROUND) and words[after].paragraph == paragraph:
            after += 1

        def text(a: int, b: int) -> str:
            return escape(" ".join(w.text for w in words[a:b]))

        found = text(m.start, m.end)
        if m.end - m.start > 24:
            found = f"{text(m.start, m.start + 16)} … {text(m.end - 6, m.end)}"
        c = self._colors
        why = f" <span style='color:{c['soft']}'>({m.kept})</span>" if m.kept else ""
        color = c["kept"] if m.kept else c["match"]
        return (
            f"<p style='margin:0 0 10px 0'>"
            f"<a href='#{m.start}' style='color:{c['link']}'>Page {words[m.start].page + 1}</a>{why}<br>"
            f"{text(before, m.start)} <span style='background:{color}'>{found}</span> "
            f"{text(m.end, after)}</p>"
        )

    def _save_rule(self) -> None:
        self.saved.emit(self.rule())
        self.accept()

    def _ask_delete(self) -> None:
        if self._delete.text() == "Delete rule":
            self._delete.setText("Yes, delete it")
            return
        self.deleted.emit(self._rule)
        self.accept()
