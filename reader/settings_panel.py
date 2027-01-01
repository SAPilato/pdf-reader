"""The settings panel, and the window for changing shortcuts."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .settings import ACTIONS, COLORS, LIMITS, Settings, default_keys

GOOD_FONTS = ["OpenDyslexic", "Verdana", "Arial", "Calibri", "Comic Sans MS", "Segoe UI", "Tahoma", "Georgia"]

COLOR_NAMES = {"sentence": "Sentence", "word": "Word", "background": "Focus background", "text": "Focus text"}

# Choices that are easy to read on, for light and dark mode
CHOICES = {
    "light": {
        "sentence": {"Yellow": "#fff1a6", "Green": "#d5f2cf", "Blue": "#d3e6fd", "Pink": "#fbdcea", "Gray": "#e3e5e8"},
        "word": {"Orange": "#ffab2e", "Green": "#7fd66f", "Blue": "#7db8ff", "Pink": "#ff9cc8", "Yellow": "#ffe14d"},
        "background": {"Cream": "#faf4e6", "White": "#ffffff", "Light blue": "#e6f0fa", "Light green": "#e8f4e6", "Peach": "#fde9dc"},
        "text": {"Almost black": "#1d2026", "Black": "#000000", "Dark blue": "#12305c", "Dark brown": "#40291a"},
    },
    "dark": {
        "sentence": {"Olive": "#4a4420", "Green": "#24452a", "Blue": "#1f3d63", "Purple": "#44305c", "Gray": "#40444b"},
        "word": {"Orange": "#a35f00", "Green": "#2f7a36", "Blue": "#2563b5", "Purple": "#7a45b0", "Red": "#a83a3a"},
        "background": {"Dark gray": "#1e2024", "Black": "#000000", "Dark blue": "#141f33", "Dark green": "#16251b", "Dark brown": "#2b211a"},
        "text": {"Soft white": "#e8e6e1", "White": "#ffffff", "Cream": "#f3e3bf", "Light blue": "#c9ddf5"},
    },
}


class Slider(QSlider):
    """The mouse wheel scrolls the panel. It must not change a setting by accident."""

    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def wheelEvent(self, event) -> None:
        event.ignore()


class Chooser(QComboBox):
    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def wheelEvent(self, event) -> None:
        event.ignore()


def swatch(color: str) -> QIcon:
    image = QPixmap(22, 22)
    image.fill(QColor(color))
    return QIcon(image)


def side_panel() -> tuple[QScrollArea, QVBoxLayout]:
    """A panel on the right that scrolls when it is too long."""
    inside = QWidget(objectName="bar")
    panel = QScrollArea()
    panel.setFixedWidth(350)
    panel.setWidgetResizable(True)
    panel.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    panel.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    panel.setWidget(inside)
    box = QVBoxLayout(inside)
    box.setContentsMargins(18, 14, 18, 14)
    box.setSpacing(2)
    return panel, box


class SettingsPanel(QWidget):
    changed = Signal(str)  # the name of the setting
    voice_picked = Signal(str)
    shortcuts_wanted = Signal()

    def __init__(self, settings: Settings):
        super().__init__()
        self._settings = settings
        self._shown: list[Callable[[], None]] = []  # each shows one setting again
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        panel, self._box = side_panel()
        outer.addWidget(panel)
        self.setFixedWidth(panel.width())

        self._title("Voice")
        self.voices = Chooser()
        self.voices.addItem("Loading voice…")
        self.voices.setEnabled(False)
        self.voices.textActivated.connect(self.voice_picked)
        self._box.addWidget(self.voices)
        self._slider("pause", "Pause between sentences", 0.05, lambda v: f"{v:.2f} s")
        self.ramp = self._check("ramp", "Slowly get faster")
        self._slider("ramp_minutes", "Add 0.1x every", 1, lambda v: f"{v} min", lambda: settings.ramp)
        self._slider("ramp_limit", "Stop at", 0.1, lambda v: f"{v:.1f}x", lambda: settings.ramp)

        self._title("Colors")
        self.dark = self._check("dark", "Dark mode")
        self.color_buttons: dict[str, QPushButton] = {}
        for name, label in COLOR_NAMES.items():
            self._color(name, label)
        self._button("Back to normal colors", self._reset_colors)

        self._title("Focus mode text")
        note = QLabel("The page shows the real PDF, so these only change focus mode.")
        note.setWordWrap(True)
        self._box.addWidget(note)
        self._box.addSpacing(6)
        self.fonts = Chooser()
        installed = QFontDatabase.families()
        good = [f for f in GOOD_FONTS if f in installed]
        self.fonts.addItems(good)
        self.fonts.insertSeparator(len(good))
        self.fonts.addItems([f for f in installed if f not in good and not f.startswith("@")])
        self.fonts.textActivated.connect(lambda font: self._set("font", font))
        self._shown.append(lambda: self.fonts.setCurrentText(settings.font))
        self._box.addWidget(self.fonts)
        percent = lambda v: f"{v:+.0%}" if v else "Normal"  # noqa: E731
        self._slider("size", "Text size", 2, str)
        self._slider("letter", "Letter spacing", 0.01, percent)
        self._slider("word", "Word spacing", 0.05, percent)
        self._slider("line", "Line spacing", 0.1, lambda v: f"{v:.1f}")

        self._title("Shortcuts")
        self._button("Change shortcuts…", self.shortcuts_wanted.emit)
        self._box.addStretch(1)
        self.refresh()

    def refresh(self) -> None:
        for show in self._shown:
            show()

    def _set(self, name: str, value) -> None:
        if getattr(self._settings, name) == value:
            return
        setattr(self._settings, name, value)
        self.refresh()
        self.changed.emit(name)

    def _title(self, text: str) -> None:
        if self._box.count():
            self._box.addSpacing(18)
        self._box.addWidget(QLabel(text, objectName="title"))
        self._box.addSpacing(4)

    def _button(self, text: str, action) -> QPushButton:
        b = QPushButton(text, clicked=lambda: action())
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._box.addSpacing(6)
        self._box.addWidget(b)
        return b

    def _check(self, name: str, label: str) -> QCheckBox:
        check = QCheckBox(label)
        check.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        check.toggled.connect(lambda on: self._set(name, on))
        self._shown.append(lambda: check.setChecked(getattr(self._settings, name)))
        self._box.addWidget(check)
        return check

    def _slider(self, name: str, label: str, step: float, text, wanted=lambda: True) -> None:
        low, high = LIMITS[name]
        whole = isinstance(step, int)
        whole_row = QWidget()
        rows = QVBoxLayout(whole_row)
        rows.setContentsMargins(0, 8, 0, 0)
        rows.setSpacing(2)
        row = QHBoxLayout()
        title, shown = QLabel(label), QLabel()
        row.addWidget(title, 1)
        row.addWidget(shown)
        slider = Slider()
        slider.setObjectName(name)
        slider.setRange(round(low / step), round(high / step))
        slider.setPageStep(max((slider.maximum() - slider.minimum()) // 10, 1))

        def moved(n: int) -> None:
            self._set(name, n * step if whole else round(n * step, 2))

        def show() -> None:
            value = getattr(self._settings, name)
            slider.blockSignals(True)
            slider.setValue(round(value / step))
            slider.blockSignals(False)
            shown.setText(text(value))
            whole_row.setVisible(wanted())

        slider.valueChanged.connect(moved)
        self._shown.append(show)
        rows.addLayout(row)
        rows.addWidget(slider)
        self._box.addWidget(whole_row)

    # --- colors ---

    def _mode(self) -> str:
        return "dark" if self._settings.dark else "light"

    def _color(self, name: str, label: str) -> None:
        button = QPushButton(label, objectName="color", clicked=lambda: self._color_menu(name))
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._shown.append(lambda: button.setIcon(swatch(self._settings.color(name))))
        self.color_buttons[name] = button
        self._box.addSpacing(4)
        self._box.addWidget(button)

    def _color_menu(self, name: str) -> None:
        menu = QMenu(self)
        for label, color in CHOICES[self._mode()][name].items():
            menu.addAction(swatch(color), label, lambda color=color: self.set_color(name, color))
        menu.addSeparator()
        menu.addAction("Another color…", lambda: self._other_color(name))
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        button = self.color_buttons[name]
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))

    def _other_color(self, name: str) -> None:
        color = QColorDialog.getColor(QColor(self._settings.color(name)), self.window(), COLOR_NAMES[name])
        if color.isValid():
            self.set_color(name, color.name())

    def set_color(self, name: str, color: str) -> None:
        self._settings.colors[self._mode()][name] = color
        self.refresh()
        self.changed.emit("colors")

    def _reset_colors(self) -> None:
        self._settings.colors[self._mode()] = dict(COLORS[self._mode()])
        self.refresh()
        self.changed.emit("colors")


class ShortcutsDialog(QDialog):
    saved = Signal(object)  # id -> keys

    def __init__(self, parent, keys: dict[str, str]):
        super().__init__(parent)
        self.setWindowTitle("Shortcuts")
        column = QVBoxLayout(self)
        column.setContentsMargins(18, 16, 18, 16)
        column.setSpacing(12)
        column.addWidget(QLabel("Click a box, then press the new key."))
        panel, inside = QScrollArea(), QWidget(objectName="bar")
        panel.setWidgetResizable(True)
        panel.setWidget(inside)
        grid = QGridLayout(inside)
        grid.setVerticalSpacing(6)
        grid.setHorizontalSpacing(24)
        self.edits: dict[str, QKeySequenceEdit] = {}
        for row, (id, (label, _)) in enumerate(ACTIONS.items()):
            edit = QKeySequenceEdit(QKeySequence(keys[id]))
            edit.setMaximumSequenceLength(1)
            edit.setClearButtonEnabled(True)
            edit.keySequenceChanged.connect(self._check)
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(edit, row, 1)
            self.edits[id] = edit
        column.addWidget(panel, 1)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setMinimumHeight(44)
        column.addWidget(self.message)

        def button(text, action):
            b = QPushButton(text, clicked=lambda: action())
            b.setAutoDefault(False)
            return b

        row = QHBoxLayout()
        row.addWidget(button("Back to normal", self._reset))
        row.addStretch(1)
        row.addWidget(button("Cancel", self.reject))
        self.save = button("Save", self._save)
        self.save.setObjectName("main")
        row.addWidget(self.save)
        column.addLayout(row)
        self._check()
        # It scrolls on a small screen, so Save can always be reached
        room = self.screen().availableGeometry().height() - 80
        self.resize(480, min(inside.sizeHint().height() + 190, room))

    def keys(self) -> dict[str, str]:
        portable = QKeySequence.SequenceFormat.PortableText
        return {id: edit.keySequence().toString(portable) for id, edit in self.edits.items()}

    def _check(self) -> None:
        used: dict[str, str] = {}
        wrong = ""
        for id, keys in self.keys().items():
            if keys == "Esc":
                wrong = "Esc always leaves focus mode. Pick another key."
            elif keys and keys in used:
                wrong = f"{keys} is used twice: “{ACTIONS[used[keys]][0]}” and “{ACTIONS[id][0]}”."
            used[keys] = id
        self.message.setText(wrong)
        self.save.setEnabled(not wrong)

    def _reset(self) -> None:
        for id, keys in default_keys().items():
            self.edits[id].setKeySequence(QKeySequence(keys))

    def _save(self) -> None:
        self.saved.emit(self.keys())
        self.accept()
