"""What you see before a PDF is open: your recent files."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .library import Entry


class StartView(QScrollArea):
    picked = Signal(str)  # the file to open
    open_wanted = Signal()
    clear_wanted = Signal()

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.rows: list[QPushButton] = []
        self.show_files([])

    def show_files(self, entries: list[Entry]) -> None:
        inside = QWidget(objectName="start")
        sides = QHBoxLayout(inside)
        column = QVBoxLayout()
        sides.addStretch(1)
        sides.addLayout(column, 8)
        sides.addStretch(1)
        column.setContentsMargins(12, 32, 12, 24)
        column.setSpacing(10)
        column.addWidget(QLabel("Recent files" if entries else "No files yet", objectName="title"))
        self.rows = []
        for e in entries:
            row = QPushButton(objectName="file")
            row.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.setToolTip(e.path)
            row.setAccessibleName(f"{e.name}, {e.progress}")
            row.clicked.connect(lambda _=False, path=e.path: self.picked.emit(path))
            line = QHBoxLayout(row)
            line.setContentsMargins(16, 12, 16, 12)
            name = QLabel(shorten(e.name, 52))
            name.setTextFormat(Qt.TextFormat.PlainText)
            for label in (name, QLabel(e.progress, objectName="soft")):
                label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                line.addWidget(label, 1 if label is name else 0)
            row.setMinimumHeight(52)
            column.addWidget(row)
            self.rows.append(row)
        if not entries:
            column.addWidget(QLabel("Open a PDF, or drop one on this window."))
        buttons = QHBoxLayout()
        open_one = QPushButton("Open a PDF", clicked=lambda: self.open_wanted.emit())
        open_one.setObjectName("main")
        buttons.addWidget(open_one)
        if entries:
            buttons.addWidget(QPushButton("Clear this list", clicked=lambda: self.clear_wanted.emit()))
        for i in range(buttons.count()):
            buttons.itemAt(i).widget().setFocusPolicy(Qt.FocusPolicy.NoFocus)
        buttons.addStretch(1)
        column.addSpacing(10)
        column.addLayout(buttons)
        column.addStretch(1)
        self.setWidget(inside)


def shorten(name: str, most: int) -> str:
    """Keep both ends, since file names often differ only at the end."""
    return name if len(name) <= most else f"{name[: most - 15]}…{name[-14:]}"
