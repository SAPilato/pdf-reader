"""The app window: buttons, shortcuts, and keeping everything in step."""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import ocr
from .extraction import DocText, from_pages, make_pool, read_pages
from .focus_view import FocusView, load_fonts
from .layout import Page
from .library import Entry, Library, find_spot, spot_of
from .my_rules import Finder, Match, MyRule, describe, rule_like
from .page_view import PageView
from .playback import MAX_SPEED, MIN_SPEED, Player, Ramp, open_speakers
from .profiles import Store, suggest
from .rule_dialog import RuleDialog
from .settings import ACTIONS, LIMITS, SettingsFile
from .settings_panel import SettingsPanel, ShortcutsDialog, side_panel
from .skip_rules import LABELS, RULES, Skip, find_skips
from .start_view import StartView, shorten
from .theme import stylesheet
from .voice.base import Voice

log = logging.getLogger(__name__)

SAVE_PLACE_EVERY = 10.0  # seconds, while reading


def load_voices() -> tuple[dict[str, Callable[[], Voice]], str | None]:
    """All voices by name, best first, and a message if Kokoro is missing."""
    voices: dict[str, Callable[[], Voice]] = {}
    problem = None
    try:
        from .voice.kokoro import VOICES, KokoroEngine, KokoroVoice

        engine = KokoroEngine()
        engine.speak(["Ready."], "af_heart")  # the first time is slow
        for label in VOICES:
            voices[label] = lambda label=label: KokoroVoice(engine, label)
    except Exception:
        log.exception("Kokoro did not load")
        problem = "The main voice did not load. Using a Windows voice."
    try:
        from .voice.windows import WindowsVoice, installed

        for name in installed():
            voices[f"{name} (Windows)"] = lambda name=name: WindowsVoice(name)
    except Exception:
        log.exception("Windows voices did not load")
    if not voices:
        problem = "No voice could be loaded."
    return voices, problem


class _Signals(QObject):
    voices = Signal(object, object)
    progress = Signal(int, int, int)
    text = Signal(int, object)
    ocr_progress = Signal(int, int, int)
    ocr_failed = Signal(int, str)
    failed = Signal(int, str)


def _understand(pages: list[Page], scans: dict[int, Page]) -> tuple:
    """Everything the window needs to know about the text. Runs in the background."""
    text = from_pages(ocr.use_scans(pages, scans))
    return text, find_skips(text), Finder(text), suggest(text)


class Window(QMainWindow):
    def __init__(self, get_voices=load_voices, open_stream=open_speakers, get_pool=make_pool, store=None, settings=None,
                 library=None, ocr_folder=ocr.FOLDER):
        super().__init__()
        load_fonts()
        self._settings_file = settings or SettingsFile()
        self.settings = self._settings_file.values
        self.setWindowTitle("PDF Reader")
        screen = self.screen().availableGeometry()
        self.resize(min(1100, screen.width() - 40), min(950, screen.height() - 60))
        self.setAcceptDrops(True)
        self._open_stream = open_stream
        self._get_pool = get_pool
        self._pool = get_pool()  # ready before you pick a file
        self._voices: dict[str, Callable[[], Voice]] = {}
        self._voice: Voice | None = None
        self._text: DocText | None = None
        self._path = ""
        self._raw_pages: list[Page] = []  # as read from the PDF, before OCR
        self._library = library or Library()
        self._entry: Entry | None = None  # the open file, in the library
        self._last_saved = time.monotonic()
        self._ocr_folder = ocr_folder
        self._ocr_job = 0  # the file OCR is running for, or 0
        self._ocr_stop = False
        self._player: Player | None = None
        self._job = 0  # goes up with each file, so old results are ignored
        self._speed = self.settings.speed
        self._ramp = Ramp()
        self._last_tick = time.monotonic()
        self._shortcuts: list[QShortcut] = []
        self._actions = {
            "play": self.toggle,
            "back": lambda: self._move(-1),
            "next": lambda: self._move(1),
            "para_back": lambda: self._move_paragraph(-1),
            "para_next": lambda: self._move_paragraph(1),
            "repeat": self._repeat,
            "faster": lambda: self.change_speed(1),
            "slower": lambda: self.change_speed(-1),
            "focus": self._toggle_focus,
            "dark": self._toggle_dark,
            "open": self.choose_file,
            "recent": self._show_recent,
            "rules": self._toggle_rules,
            "settings": self._toggle_settings,
            "bigger": lambda: self._resize(1),
            "smaller": lambda: self._resize(-1),
            "fit": lambda: self.view.fit_width(),
        }
        self._store = store or Store()
        self._skips: list[Skip] = []  # from the built-in rules
        self._finder: Finder | None = None
        self._mine: dict[str, list[Match]] = {}  # your rule's id -> what it matches
        self._dialog: RuleDialog | None = None
        self._keep: set[int] = set()  # words you chose to stop skipping
        self._once: set[int] = set()  # dimmed words you asked to hear now

        self._signals = _Signals()
        self._signals.voices.connect(self._voices_ready)
        self._signals.progress.connect(self._show_progress)
        self._signals.text.connect(self._text_ready)
        self._signals.failed.connect(self._open_failed)
        self._signals.ocr_progress.connect(self._ocr_moved)
        self._signals.ocr_failed.connect(self._ocr_ended)

        self._save_soon = QTimer(self, singleShot=True, interval=600)
        self._save_soon.timeout.connect(self._save_settings)
        self._build()
        self._apply_theme()
        self._make_shortcuts()
        self._timer = QTimer(self, interval=30)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        self._say(self._store.message or self._settings_file.message or self._library.message or "Open a PDF to start.")
        threading.Thread(
            target=lambda: self._signals.voices.emit(*get_voices()), daemon=True
        ).start()

    # --- look ---

    def _build(self) -> None:
        self._tips: dict[str, list[QPushButton]] = {}

        def button(text, action, name="", checkable=False):
            b = QPushButton(text, clicked=lambda: self._actions[action]())
            b.setObjectName(name)
            b.setCheckable(checkable)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # Space must always play/pause
            self._tips.setdefault(action, []).append(b)
            return b

        self.view = PageView()
        self.view.word_clicked.connect(self._word_clicked)
        self.view.text_selected.connect(self._ask_about_selection)
        self._status = QLabel()
        self._status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.focus = FocusView(self.settings)
        self.focus.word_clicked.connect(self._word_clicked)
        top = QHBoxLayout()
        top.addWidget(button("Open PDF", "open"))
        self._recent_button = button("Recent", "recent")
        top.addWidget(self._recent_button)
        top.addWidget(self._status, 1)
        self._size_label = QLabel("Page")
        top.addWidget(self._size_label)
        top.addWidget(button("−", "smaller"))
        top.addWidget(button("+", "bigger"))
        self._fit_button = button("Fit", "fit")
        top.addWidget(self._fit_button)
        top.addSpacing(12)
        self._focus_button = button("Focus", "focus", checkable=True)
        self._rules_button = button("Skip rules", "rules", checkable=True)
        self._settings_button = button("Settings", "settings", checkable=True)
        for b in (self._focus_button, self._rules_button, self._settings_button):
            top.addWidget(b)

        self._play = button("▶  Play", "play", name="play")
        self._moves = [
            button("◀◀  Paragraph", "para_back"),
            button("◀  Sentence", "back"),
            self._play,
            button("Sentence  ▶", "next"),
            button("Paragraph  ▶▶", "para_next"),
            button("Repeat", "repeat"),
        ]
        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(round(MIN_SPEED * 10), round(MAX_SPEED * 10))
        self._slider.setValue(round(self._speed * 10))
        self._slider.setFixedWidth(220)
        self._slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._slider.valueChanged.connect(lambda v: self._set_speed(v / 10))
        self._speed_label = QLabel(f"{self._speed:.1f}x")
        self._speed_label.setMinimumWidth(48)

        # Two rows, so the window still fits on half a screen
        moves, speed, bottom = QHBoxLayout(), QHBoxLayout(), QVBoxLayout()
        for row, widgets in (
            (moves, self._moves[:-1]),
            (speed, [
                self._moves[-1], QLabel("Speed"), button("−", "slower"), self._slider,
                button("+", "faster"), self._speed_label,
            ]),
        ):
            row.addStretch(1)
            for w in widgets:
                row.addWidget(w)
            row.addStretch(1)
            bottom.addLayout(row)
        speed.insertSpacing(2, 24)

        self._pages = QStackedWidget()
        self._pages.addWidget(self.view)
        self._pages.addWidget(self.focus)
        self.start = StartView()
        self.start.show_files(self._library.recent())
        self.start.picked.connect(self._open_recent)
        self.start.open_wanted.connect(self.choose_file)
        self.start.clear_wanted.connect(self._clear_recent)
        self._pages.addWidget(self.start)
        self._pages.setCurrentWidget(self.start)
        self._panel = SettingsPanel(self.settings)
        self._panel.changed.connect(self._setting_changed)
        self._panel.voice_picked.connect(self._pick_voice)
        self._panel.shortcuts_wanted.connect(self._change_shortcuts)
        self._panel.hide()

        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        for i, row in enumerate((top, self._pages, bottom)):
            if i == 1:
                column.addWidget(self._build_ocr_bar())
                column.addWidget(self._build_suggestion())
                middle = QHBoxLayout()
                middle.setSpacing(0)
                middle.addWidget(row, 1)
                middle.addWidget(self._build_rules())
                middle.addWidget(self._panel)
                column.addLayout(middle, 1)
                continue
            bar = QWidget(objectName="bar")
            bar.setLayout(row)
            row.setContentsMargins(12, 8, 12, 8)
            column.addWidget(bar)
        self.setCentralWidget(page)
        self._refresh_buttons()

    def _build_suggestion(self) -> QWidget:
        self._suggestion = QWidget(objectName="suggest")
        row = QHBoxLayout(self._suggestion)
        row.setContentsMargins(18, 8, 12, 8)
        self._suggest_label = QLabel()
        self._suggest_yes = QPushButton(clicked=lambda: self._use_profile(self._suggested))
        self._suggest_yes.setObjectName("main")
        no = QPushButton("No thanks", clicked=self._suggestion.hide)
        row.addWidget(self._suggest_label, 1)
        for b in (self._suggest_yes, no):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(b)
        self._suggested = ""
        self._suggestion.hide()
        return self._suggestion

    def _build_ocr_bar(self) -> QWidget:
        self._ocr_bar = QWidget(objectName="suggest")
        row = QHBoxLayout(self._ocr_bar)
        row.setContentsMargins(18, 8, 12, 8)
        self._ocr_label = QLabel()
        self._ocr_label.setWordWrap(True)
        self._ocr_yes = QPushButton("Read the scan", clicked=self._start_ocr)
        self._ocr_yes.setObjectName("main")
        self._ocr_no = QPushButton("Not now", clicked=self._ocr_bar.hide)
        self._ocr_end = QPushButton("Stop", clicked=self._stop_ocr)
        row.addWidget(self._ocr_label, 1)
        for b in (self._ocr_yes, self._ocr_no, self._ocr_end):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(b)
        self._ocr_bar.hide()
        return self._ocr_bar

    def _build_rules(self) -> QWidget:
        self._rules_panel, box = side_panel()
        self._profile_box = QComboBox()
        self._profile_box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._profile_box.addItems(list(self._store.profiles))
        self._profile_box.setCurrentText(self._store.active)
        self._profile_box.setToolTip("Each profile has its own switches and rules")
        self._profile_box.textActivated.connect(self._use_profile)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(QLabel("Profile"))
        row.addWidget(self._profile_box, 1)
        box.addLayout(row)
        box.addSpacing(12)
        box.addWidget(QLabel("Skip these when reading", objectName="title"))
        note = QLabel("Skipped text is dimmed. Click it to hear it.")
        note.setWordWrap(True)
        box.addWidget(note)
        box.addSpacing(8)
        self._checks: dict[str, QCheckBox] = {}
        for rule in RULES:
            check = QCheckBox(rule.label)
            check.setChecked(rule.id in self._store.current.on)
            check.setToolTip(rule.example)
            check.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            check.toggled.connect(lambda on, id=rule.id: self._switch_rule(id, on))
            box.addWidget(check)
            self._checks[rule.id] = check
        box.addSpacing(12)
        box.addWidget(QLabel("My rules", objectName="title"))
        note = QLabel("Select text on the page, or make one here.")
        note.setWordWrap(True)
        box.addWidget(note)
        self._my_box = QVBoxLayout()
        self._my_box.setSpacing(2)
        box.addLayout(self._my_box)
        self._my_checks: dict[str, QCheckBox] = {}
        box.addSpacing(6)
        self._new_rule = QPushButton("New rule", clicked=lambda: self._build_rule())
        self._new_rule.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        box.addWidget(self._new_rule)
        box.addSpacing(8)
        self._undo_keep = QPushButton("Skip all my exceptions again", clicked=self._forget_kept)
        self._undo_keep.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._undo_keep.hide()
        box.addWidget(self._undo_keep)
        box.addStretch(1)
        self._rules_panel.hide()
        self._find_mine()
        return self._rules_panel

    def _make_shortcuts(self) -> None:
        for shortcut in self._shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        keys = self.settings.keys
        wanted = [(keys[id], action, id) for id, action in self._actions.items() if keys[id]]
        # Ctrl and + is "Ctrl+Shift+=" on many keyboards, so take both
        if keys["bigger"] == "Ctrl+=" and "Ctrl++" not in keys.values():
            wanted.append(("Ctrl++", self._actions["bigger"], "bigger"))
        self._shortcuts = []
        for text, action, id in wanted:
            shortcut = QShortcut(QKeySequence(text), self, activated=action)
            # Holding a key down may move or change speed, but not switch on and off
            shortcut.setAutoRepeat(id in ("back", "next", "faster", "slower", "bigger", "smaller"))
            self._shortcuts.append(shortcut)
        leave = QShortcut(QKeySequence("Esc"), self, activated=lambda: self._show_focus(False))
        self._shortcuts.append(leave)
        for id, buttons in self._tips.items():
            shown = QKeySequence(keys[id]).toString(QKeySequence.SequenceFormat.NativeText)
            for b in buttons:
                b.setToolTip(ACTIONS[id][0] + (f" ({shown})" if shown else ""))

    def _change_shortcuts(self) -> None:
        dialog = ShortcutsDialog(self, self.settings.keys)
        dialog.saved.connect(self._use_shortcuts)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    def _use_shortcuts(self, keys: dict[str, str]) -> None:
        self.settings.keys = keys
        self._make_shortcuts()
        self._save_soon.start()

    def _say(self, message: str) -> None:
        self._status.setText(message)

    def _refresh_buttons(self) -> None:
        ready = self._player is not None
        for b in self._moves:
            b.setEnabled(ready)
        if not ready:
            self._play.setText("▶  Play")

    # --- opening a file ---

    def choose_file(self) -> None:
        if self._player:
            self._player.pause()
        path, _ = QFileDialog.getOpenFileName(self, "Open a PDF", "", "PDF files (*.pdf)")
        if path:
            self.open_file(path)

    def open_file(self, path: str) -> None:
        try:
            self.view.open(path)
        except Exception as e:
            log.exception("could not open %s", path)
            self._say(f"Could not open this file. {e}")
            return
        self._save_place()
        self._close_player()
        self._text, self._entry, self._raw_pages, self._path = None, None, [], path
        self._ocr_job = 0
        self._ocr_bar.hide()
        if self._pages.currentWidget() is self.start:
            self._pages.setCurrentWidget(self.view)
        self.focus.set_text(None)
        self._skips, self._keep, self._once = [], set(), set()
        self._finder = None
        self._suggestion.hide()
        self._show_counts()
        self._find_mine()
        if self._dialog:
            self._dialog.set_document(None)
        self._job += 1
        self.setWindowTitle(f"{Path(path).name} - PDF Reader")
        self._say("Reading the pages…")
        threading.Thread(target=self._extract, args=(path, self._job), daemon=True).start()

    def _extract(self, path: str, job: int) -> None:
        def progress(done: int, total: int) -> bool:
            if done % 10 == 0:
                self._signals.progress.emit(job, done, total)
            return job == self._job

        try:
            pool, self._pool = self._pool or self._get_pool(), None
            try:
                pages = read_pages(path, progress, pool)
            finally:
                if pool:
                    pool.shutdown(wait=False, cancel_futures=True)
            key = ocr.fingerprint(path)
            scans = ocr.load(key, self._ocr_folder) if any(p.scan for p in pages) else {}
            self._signals.text.emit(job, (pages, key, *_understand(pages, scans)))
        except Exception as e:
            log.exception("could not read %s", path)
            self._signals.failed.emit(job, str(e))

    def _show_progress(self, job: int, done: int, total: int) -> None:
        if job == self._job and self._text is None:
            self._say(f"Reading the pages… {done} of {total}")

    def _open_failed(self, job: int, message: str) -> None:
        if job == self._job:
            self._say(f"Could not read the text. {message}")

    def _text_ready(self, job: int, result: tuple) -> None:
        if job != self._job:
            return
        pages, key, text, self._skips, self._finder, profile = result
        first = self._entry is None
        was_playing = bool(self._player) and self._player.status().playing
        if first:
            self._entry = self._library.opened(key, self._path, len(pages))
            self._raw_pages = pages
        else:  # OCR has added pages
            self._save_place()
            if self._text.words:
                profile = None  # already asked
        self._text = text
        self._keep = {w for s in self._entry.heard if (w := find_spot(text, s, exact=True)) is not None}
        self.view.set_text(text)
        self.focus.set_text(text)
        self._show_counts()
        self._find_mine()
        if self._dialog:
            self._dialog.set_document(text, self._finder.matches)
        if profile and profile != self._store.active:
            self._suggested = profile
            self._suggest_label.setText(f"This looks like a {profile.lower()}.")
            self._suggest_yes.setText(f"Use the {profile} profile")
            self._suggestion.show()
        self._offer_ocr(after=not first)
        self._save_library()
        if not text.words:
            self._close_player()
            self._say("This page is a scan." if len(pages) == 1 and text.scans else
                      "These pages are scans." if text.scans else "No text found in this file.")
            return
        self._make_player()
        if was_playing and self._player:
            self.toggle()

    def _voices_ready(self, voices, problem) -> None:
        self._voices = voices
        box = self._panel.voices
        box.clear()
        box.addItems(list(voices))
        box.setEnabled(bool(voices))
        if voices:
            name = self.settings.voice if self.settings.voice in voices else next(iter(voices))
            box.setCurrentText(name)
            self._voice = voices[name]()
        if problem:
            self._say(problem)
        self._make_player()

    def _make_player(self) -> None:
        if self._text is None or not self._text.words:
            return
        if self._voice is None:
            self._say("Loading the voice…")
            return
        self._close_player()
        self._player = Player(
            self._text, self._voice, self._speed, self.settings.pause, self._open_stream
        )
        self._apply_rules()
        self._refresh_buttons()
        entry = self._entry
        place = find_spot(self._text, entry.place) if entry.place and not entry.finished else None
        if place:
            self._player.go_to_word(place)
            self.view.follow_now()
            self._say(f"Ready. You are back on page {self._text.words[place].page + 1}.")
        else:
            self._say("Ready. Press Space, or click a word.")

    # --- your place, and recent files ---

    def _save_place(self) -> None:
        """Remember where you are in this file, and what you stopped skipping."""
        self._last_saved = time.monotonic()
        if not (self._entry and self._text and self._player):
            return
        status, entry = self._player.status(), self._entry
        new = (
            spot_of(self._text, status.word) if status.word > 0 else None,
            self._text.words[status.word].page,
            status.finished,
            [spot_of(self._text, w) for w in sorted(self._keep)],
        )
        if new != (entry.place, entry.page, entry.finished, entry.heard):
            entry.place, entry.page, entry.finished, entry.heard = new
            self._save_library()

    def _save_library(self) -> None:
        try:
            self._library.save()
        except OSError as e:
            log.exception("could not save the recent files")
            self._say(f"Could not save your place. {e}")

    def _show_recent(self) -> None:
        self._save_place()
        menu = QMenu(self)
        others = [e for e in self._library.recent() if e is not self._entry]
        for e in others:
            name = shorten(e.name, 52).replace("&", "&&")
            menu.addAction(f"{name}   ({e.progress})", lambda path=e.path: self._open_recent(path))
        if others:
            menu.addSeparator()
            menu.addAction("Clear this list", self._clear_recent)
        else:
            menu.addAction("No other files yet").setEnabled(False)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(self._recent_button.mapToGlobal(self._recent_button.rect().bottomLeft()))

    def _open_recent(self, path: str) -> None:
        if Path(path).exists():
            self.open_file(path)
        else:
            self._say("This file was moved or deleted. Use Open PDF to find it.")

    def _clear_recent(self) -> None:
        self._library.clear()
        self._save_library()
        self.start.show_files([])
        self._say("The list is empty. Your place in each file is kept.")

    # --- scans ---

    def _offer_ocr(self, after: bool = False) -> None:
        scans = self._text.scans
        self._ocr_bar.setVisible(bool(scans) and not after)
        if not scans:
            return
        if not ocr.available():
            self._ocr_label.setText("This file has scanned pages, but the OCR file is missing from the models folder.")
        elif len(scans) == len(self._raw_pages):
            self._ocr_label.setText("This PDF is a scan: pictures of text. Turn it into words? This runs on your computer.")
        else:
            some = f"Page {scans[0] + 1} is a scan" if len(scans) == 1 else f"{len(scans)} pages are scans"
            self._ocr_label.setText(f"{some}, so there are no words to read yet. Turn it into words?"
                                    if len(scans) == 1 else
                                    f"{some}, so there are no words to read yet. Turn them into words?")
        self._ocr_yes.setVisible(ocr.available())
        self._ocr_no.show()
        self._ocr_end.hide()

    def _start_ocr(self) -> None:
        if self._ocr_job or not self._text or not self._text.scans:
            return
        self._ocr_job, self._ocr_stop = self._job, False
        self._ocr_yes.hide()
        self._ocr_no.hide()
        self._ocr_end.setEnabled(True)
        self._ocr_end.show()
        self._ocr_moved(self._job, 0, len(self._text.scans))
        threading.Thread(
            target=self._read_scans, args=(self._path, self._job, self._raw_pages, self._text.scans), daemon=True
        ).start()

    def _read_scans(self, path: str, job: int, pages: list[Page], numbers: list[int]) -> None:
        def progress(done: int, total: int) -> bool:
            self._signals.ocr_progress.emit(job, done, total)
            return job == self._job and not self._ocr_stop

        try:
            pool = self._get_pool()
            try:
                scans = ocr.read_file(path, numbers, pool, progress, self._ocr_folder)
            finally:
                if pool:
                    pool.shutdown(wait=False, cancel_futures=True)
            self._signals.text.emit(job, (pages, "", *_understand(pages, scans)))
            self._signals.ocr_failed.emit(job, "")
        except Exception as e:
            log.exception("could not read the scan %s", path)
            self._signals.ocr_failed.emit(job, str(e) or type(e).__name__)

    def _ocr_moved(self, job: int, done: int, total: int) -> None:
        if job == self._ocr_job and not self._ocr_stop:
            self._ocr_label.setText(f"Turning pictures into words… {done} of {total} done. You only need to do this once.")

    def _stop_ocr(self) -> None:
        self._ocr_stop = True
        self._ocr_end.setEnabled(False)
        self._ocr_label.setText("Stopping after this page… What is done is saved.")

    def _ocr_ended(self, job: int, problem: str) -> None:
        if job != self._ocr_job:
            return
        self._ocr_job = 0
        self._ocr_bar.hide()
        if problem:
            self._offer_ocr()
            self._say(f"Could not read the scan. {problem}")
        elif self._text.scans:
            self._offer_ocr()

    def _close_player(self) -> None:
        if self._player:
            self._player.close()
        self._player = None
        self._refresh_buttons()

    # --- controls ---

    def toggle(self) -> None:
        if not self._player:
            return
        try:
            self._player.toggle()
        except Exception as e:
            log.exception("no sound")
            self._say(f"Could not play sound. {e}")
            return
        self.view.follow_now()

    def _move(self, step: int) -> None:
        if self._player:
            self._player.move_sentence(step)
            self.view.follow_now()

    def _move_paragraph(self, step: int) -> None:
        if self._player:
            self._player.move_paragraph(step)
            self.view.follow_now()

    def _repeat(self) -> None:
        if self._player:
            self._player.repeat_sentence()
            if not self._player.status().playing:
                self.toggle()

    def _word_clicked(self, word: int) -> None:
        if not self._player:
            return
        if word in self._dimmed():
            self._ask_about(word)
            return
        self._read_from(word)

    def _read_from(self, word: int) -> None:
        self._player.go_to_word(word)
        if not self._player.status().playing:
            self.toggle()

    # --- skip rules ---

    def _toggle_rules(self) -> None:
        self._show_panel(self._rules_panel if self._rules_panel.isHidden() else None)

    def _label(self, rule: str) -> str:
        if rule in LABELS:
            return LABELS[rule]
        return "My rule, " + next(describe(r) for r in self._store.current.rules if r.id == rule)

    def _active_skips(self) -> list[Skip]:
        """Matches of every rule that is switched on, built-in rules first."""
        profile = self._store.current
        return [s for s in self._skips if s.rule in profile.on] + [
            Skip(r.id, m.start, m.end)
            for r in profile.rules
            if r.on
            for m in self._mine.get(r.id, [])
            if not m.kept
        ]

    def _dimmed(self) -> dict[int, str]:
        """Every skipped word, and the rule that skips it."""
        return {
            i: self._label(s.rule)
            for s in self._active_skips()
            for i in range(s.start, s.end)
            if i not in self._keep
        }

    def _apply_rules(self) -> None:
        dimmed = self._dimmed()
        self.view.set_skipped(dimmed)
        self.focus.set_skipped(dimmed)
        self._undo_keep.setVisible(bool(self._keep))
        if self._player:
            self._player.set_skipped(dimmed.keys() - self._once)

    def _switch_rule(self, rule: str, on: bool) -> None:
        chosen = self._store.current.on
        (chosen.add if on else chosen.discard)(rule)
        self._rules_changed()

    def _rules_changed(self) -> None:
        self._once.clear()
        self._apply_rules()
        try:
            self._store.save()
        except OSError as e:
            log.exception("could not save the rules")
            self._say(f"Could not save your rules. {e}")

    def _use_profile(self, name: str) -> None:
        if self._dialog:
            self._dialog.reject()  # it was for the other profile
        self._store.active = name
        self._suggestion.hide()
        self._profile_box.setCurrentText(name)
        for id, check in self._checks.items():
            check.blockSignals(True)
            check.setChecked(id in self._store.current.on)
            check.blockSignals(False)
        self._find_mine()
        self._rules_changed()
        self._say(f"Using the {name} profile.")

    def _show_counts(self) -> None:
        for rule in RULES:
            count = sum(s.rule == rule.id for s in self._skips)
            self._checks[rule.id].setText(f"{rule.label}  ({count})" if count else rule.label)

    def _skip_at(self, word: int) -> Skip:
        return next(s for s in self._active_skips() if s.start <= word < s.end)

    def _ask_about(self, word: int) -> None:
        """You clicked dimmed text: hear it, or stop skipping it?"""
        skip = self._skip_at(word)
        menu = QMenu(self)
        menu.addAction(f"Skipped: {self._label(skip.rule)}").setEnabled(False)
        menu.addAction("Read this now", lambda: self._hear(skip))
        menu.addAction("Stop skipping this", lambda: self._stop_skipping(skip))
        menu.addAction(
            "Turn this rule off",
            lambda: (self._checks | self._my_checks)[skip.rule].setChecked(False),
        )
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(QCursor.pos())

    def _hear(self, skip: Skip) -> None:
        self._once = set(range(skip.start, skip.end))
        self._apply_rules()
        self._read_from(skip.start)

    def _stop_skipping(self, skip: Skip) -> None:
        self._keep |= set(range(skip.start, skip.end))
        self._apply_rules()
        self._save_place()

    def _forget_kept(self) -> None:
        self._keep.clear()
        self._apply_rules()
        self._save_place()

    # --- your own rules ---

    def _find_mine(self) -> None:
        """Match your rules against this file, and list them in the panel."""
        self._mine, self._my_checks = {}, {}
        while self._my_box.count():
            row = self._my_box.takeAt(0).widget()
            row.hide()
            row.deleteLater()
        self._new_rule.setEnabled(self._finder is not None)
        for rule in self._store.current.rules:
            slow = False
            if self._finder:
                try:
                    self._mine[rule.id] = self._finder.matches(rule)
                except TimeoutError:
                    slow = True
            self._my_box.addWidget(self._rule_row(rule, slow))

    def _rule_row(self, rule: MyRule, slow: bool) -> QWidget:
        matches = self._mine.get(rule.id, [])
        skipped = sum(not m.kept for m in matches)
        name = describe(rule)
        check = QCheckBox()
        count = f"  ({skipped})" if skipped else ""
        metrics = check.fontMetrics()
        room = 175 - metrics.horizontalAdvance(count)
        name_shown = metrics.elidedText(name, Qt.TextElideMode.ElideRight, room)
        check.setText((name_shown + count).replace("&", "&&"))
        kept = len(matches) - skipped
        tip = name + (f"\n{kept} more are still read, to be safe" if kept else "")
        check.setToolTip("Too slow for this file, so it is not used" if slow else tip)
        check.setChecked(rule.on)
        check.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        def switch(on: bool) -> None:
            rule.on = on
            self._rules_changed()

        check.toggled.connect(switch)
        self._my_checks[rule.id] = check
        edit = QPushButton("Edit", clicked=lambda: self._build_rule(rule))
        edit.setObjectName("small")
        edit.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        edit.setEnabled(self._finder is not None)
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(check, 1)
        line.addWidget(edit)
        return row

    def _ask_about_selection(self, start: int, end: int) -> None:
        text = " ".join(w.text for w in self._text.words[start:end])
        menu = QMenu(self)
        shown = text if len(text) <= 50 else f"{text[:34]} … {text[-12:]}"
        menu.addAction(f"“{shown}”".replace("&", "&&")).setEnabled(False)
        menu.addAction("Always skip this…", lambda: self._build_rule(MyRule("exact", text), True))
        menu.addAction(
            "Skip text like this…",
            lambda: self._build_rule(rule_like(self._text, start, end), True),
        )
        menu.aboutToHide.connect(lambda: self.view.mark([]))
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(QCursor.pos())

    def _build_rule(self, rule: MyRule | None = None, new: bool = False) -> None:
        """Open the rule builder. Nothing is saved until you press Save."""
        if self._dialog:
            self._dialog.reject()
        if rule is None:
            rule, new = MyRule("starts", ""), True
        dialog = self._dialog = RuleDialog(self, rule, self._store.active, new, self.settings.dark)
        dialog.saved.connect(self._save_rule)
        dialog.deleted.connect(self._delete_rule)
        dialog.preview.connect(self.view.mark)
        dialog.go_to.connect(self.view.show_place)
        dialog.finished.connect(lambda: self._dialog_closed(dialog))
        dialog.set_document(self._text, self._finder.matches)
        dialog.show()
        corner = self.mapToGlobal(self.rect().topRight())
        dialog.move(corner.x() - dialog.width() - 24, corner.y() + 70)

    def _dialog_closed(self, dialog: RuleDialog) -> None:
        if self._dialog is dialog:
            self._dialog = None
            self.view.mark([])
        dialog.deleteLater()

    def _save_rule(self, rule: MyRule) -> None:
        rules = self._store.current.rules
        place = next((i for i, r in enumerate(rules) if r.id == rule.id), None)
        if place is None:
            rules.append(rule)
        else:
            rules[place] = rule
        self._say(f"Rule saved in {self._store.active}.")
        self._find_mine()
        self._rules_changed()

    def _delete_rule(self, rule: MyRule) -> None:
        rules = self._store.current.rules
        rules[:] = [r for r in rules if r.id != rule.id]
        self._say("Rule deleted.")
        self._find_mine()
        self._rules_changed()

    # --- speed and voice ---

    def change_speed(self, steps: int) -> None:
        self._slider.setValue(self._slider.value() + steps)

    def _set_speed(self, speed: float, by_hand: bool = True) -> None:
        self._speed_label.setText(f"{speed:.1f}x")
        self._slider.blockSignals(True)
        self._slider.setValue(round(speed * 10))
        self._slider.blockSignals(False)
        self._speed = speed
        if self._player:
            self._player.set_speed(speed)
        if by_hand:  # the slow ramp must not change where you start next time
            self._ramp.restart()
            self.settings.speed = speed
            self._save_soon.start()

    def _pick_voice(self, name: str) -> None:
        self._voice = self._voices[name]()
        self.settings.voice = name
        self._save_soon.start()
        if self._player:
            self._player.set_voice(self._voice)

    # --- settings and focus mode ---

    def _show_panel(self, panel: QWidget | None) -> None:
        """One panel at a time, so the page keeps its room."""
        for p, b in (
            (self._rules_panel, self._rules_button),
            (self._panel, self._settings_button),
        ):
            p.setVisible(p is panel)
            b.setChecked(p is panel)

    def _toggle_settings(self) -> None:
        self._show_panel(self._panel if self._panel.isHidden() else None)

    def _show_focus(self, on: bool) -> None:
        if self._pages.currentWidget() is self.start:
            self._focus_button.setChecked(False)
            return
        self._pages.setCurrentWidget(self.focus if on else self.view)
        self._focus_button.setChecked(on)
        self._fit_button.setEnabled(not on)
        self._size_label.setText("Text" if on else "Page")
        if not on:
            self.view.follow_now()

    def _toggle_focus(self) -> None:
        self._show_focus(self._pages.currentWidget() is self.view)

    def _resize(self, step: int) -> None:
        """Bigger or smaller: the page, or the text in focus mode."""
        if self._pages.currentWidget() is self.view:
            self.view.zoom_by(1.15**step)
            return
        low, high = LIMITS["size"]
        self.settings.size = min(max(self.settings.size + 4 * step, low), high)
        self._panel.refresh()
        self._setting_changed("size")

    def _toggle_dark(self) -> None:
        self.settings.dark = not self.settings.dark
        self._panel.refresh()
        self._setting_changed("dark")

    def _setting_changed(self, name: str) -> None:
        if name == "dark":
            self._apply_theme()
        elif name == "colors":
            self._apply_colors()
        elif name == "pause":
            if self._player:
                self._player.set_pause(self.settings.pause)
        elif name.startswith("ramp"):
            self._ramp.restart()
        else:
            self.focus.refresh()
        self._save_soon.start()

    def _apply_theme(self) -> None:
        dark = self.settings.dark
        scheme = Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light
        QApplication.styleHints().setColorScheme(scheme)
        self.setStyleSheet(stylesheet(dark))
        if self._dialog:
            self._dialog.set_dark(dark)
        self._apply_colors()

    def _apply_colors(self) -> None:
        s = self.settings
        self.view.set_colors(s.dark, s.color("sentence"), s.color("word"))
        self.focus.viewport().update()

    def _save_settings(self) -> None:
        self._save_soon.stop()
        try:
            self._settings_file.save()
        except OSError as e:
            log.exception("could not save the settings")
            self._say(f"Could not save your settings. {e}")

    def _tick(self) -> None:
        now = time.monotonic()
        passed, self._last_tick = now - self._last_tick, now
        if not self._player:
            return
        status = self._player.status()
        if now - self._last_saved > SAVE_PLACE_EVERY:
            self._save_place()
        if status.finished and self._player._stream is not None:
            self._player.pause()
            self._save_place()
            self._say("Finished.")
        self._play.setText("Pause" if status.playing else "▶  Play")
        self.view.show_word(status.word, follow=True)
        self.focus.show_word(status.word)
        if self.settings.ramp and status.playing and not status.waiting:
            s = self.settings
            faster = self._ramp.listen(passed, self._speed, s.ramp_minutes, s.ramp_limit)
            if faster:
                self._set_speed(faster, by_hand=False)
        if status.error:
            self._say(status.error)
        elif status.waiting:
            self._say("Preparing the voice…")
        elif status.playing:
            page = self._text.words[status.word].page + 1
            self._say(f"Page {page}")

    # --- window events ---

    def come_forward(self, path: str = "") -> None:
        """The app was started again while it is already open."""
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()
        if path:
            self.open_file(path)

    def dragEnterEvent(self, event) -> None:
        if self._dropped(event):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if path := self._dropped(event):
            self.open_file(path)

    @staticmethod
    def _dropped(event) -> str | None:
        for url in event.mimeData().urls():
            if url.isLocalFile() and url.toLocalFile().lower().endswith(".pdf"):
                return url.toLocalFile()
        return None

    def closeEvent(self, event) -> None:
        self._timer.stop()
        if self._save_soon.isActive():
            self._save_settings()
        self._save_place()
        self._job += 1
        if self._dialog:
            self._dialog.reject()
        self._close_player()
        self.view.close_document()
        if self._pool:
            self._pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)
