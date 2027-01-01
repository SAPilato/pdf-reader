import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from papers import make_paper, make_patent, make_scan
from test_extraction import make_pdf
from test_playback import FakeStream, FakeVoice, hear

from reader import ocr
from reader.library import Library
from reader.my_rules import MyRule
from reader.profiles import Store
from reader.settings import SettingsFile
from reader.window import Window


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    lines = [f"Sentence number {n} is here to read." for n in range(30)]
    path = make_pdf(tmp_path / "t.pdf", [[[line] for line in lines[i : i + 10]] for i in (0, 10, 20)])
    w = Window(lambda: ({"Fake": FakeVoice}, None), lambda fill: FakeStream(), lambda: None, Store(tmp_path / "rules.json"), SettingsFile(tmp_path / "settings.json"),
               Library(tmp_path / "library.json"), tmp_path / "ocr")
    w.resize(900, 600)
    w.show()
    w.open_file(str(path))
    wait(lambda: w._player)
    yield w
    w.close()


def pause(ms):
    """Like QTest.qWait, which would hold up Python's background threads."""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait(test, seconds=10):
    end = time.time() + seconds
    while not test():
        assert time.time() < end, "timed out"
        pause(10)


def point_of(w, index):
    word = w._text.words[index]
    return w.view._to_view(word.pages[0], word.rects[0]).center().toPoint()


def color_at(w, index):
    word = w._text.words[index]
    box = w.view._to_view(word.pages[0], word.rects[0]).toRect()
    return w.view.viewport().grab().toImage().pixelColor(box.topLeft() + QPoint(3, round(box.height() * 0.2))).getRgb()[:3]


def test_word_and_sentence_are_colored(window):
    pause(60)
    word, same_sentence, other = color_at(window, 0), color_at(window, 2), color_at(window, 9)
    assert word == (255, 162, 30)  # orange over the yellow
    assert same_sentence == (255, 241, 166)
    assert other == (255, 255, 255)


def test_space_plays_and_pauses(window):
    QTest.keyClick(window.view, Qt.Key.Key_Space)
    assert window._player.status().playing
    QTest.keyClick(window.view, Qt.Key.Key_Space)
    assert not window._player.status().playing


def test_arrow_keys(window):
    QTest.keyClick(window.view, Qt.Key.Key_Right)
    assert window._player.status().word == 7
    QTest.keyClick(window.view, Qt.Key.Key_Left)
    assert window._player.status().word == 0
    QTest.keyClick(window.view, Qt.Key.Key_Up)
    assert window._player.speed == 1.1
    QTest.keyClick(window.view, Qt.Key.Key_Down)
    assert window._player.speed == 1.0


def test_click_a_word_reads_from_there(window):
    QTest.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=point_of(window, 10))
    status = window._player.status()
    assert status.word == 10 and status.playing


@pytest.mark.parametrize("zooms", [0, 3, -3])
def test_clicks_hit_the_right_word_at_any_zoom(window, zooms):
    for _ in range(abs(zooms)):
        window.view.zoom_by(1.15 if zooms > 0 else 1 / 1.15)
    view = window.view.viewport().rect()
    seen = [i for i in range(len(window._text.words)) if view.contains(point_of(window, i))]
    assert len(seen) > 20
    assert all(window.view.word_at(point_of(window, i).toPointF()) == i for i in seen)


@pytest.fixture
def paper(window, tmp_path):
    window.open_file(str(make_paper(tmp_path / "paper.pdf")))
    wait(lambda: window._player, 20)
    return window


def find(w, text):
    return next(i for i, word in enumerate(w._text.words) if word.text == text)


def ink_at(w, index):
    """The darkest color inside a word."""
    word = w._text.words[index]
    box = w.view._to_view(word.pages[0], word.rects[0]).toRect()
    image = w.view.viewport().grab(box).toImage()
    return min(
        image.pixelColor(x, y).lightness() for x in range(image.width()) for y in range(image.height())
    )


def test_skipped_text_is_dimmed_but_still_visible(paper):
    cite, normal = find(paper, "[12]."), find(paper, "Microfluidic")
    paper.view.verticalScrollBar().setValue(200)
    pause(60)
    assert cite in paper._dimmed()
    assert ink_at(paper, normal) < 60
    assert 110 < ink_at(paper, cite) < 200


def test_switching_a_rule_off_reads_the_text_again(paper):
    cite = find(paper, "[12].")
    spoken = lambda: {i for c in paper._player._chunks for i in c.words}  # noqa: E731
    assert cite not in spoken()
    paper._checks["citations"].setChecked(False)
    assert cite in spoken() and cite not in paper._dimmed()
    paper._checks["citations"].setChecked(True)
    assert cite not in spoken()


def test_click_dimmed_text_to_hear_it_or_stop_skipping_it(paper):
    cite = find(paper, "(Smith")
    paper.view.verticalScrollBar().setValue(200)
    QTest.mouseClick(paper.view.viewport(), Qt.MouseButton.LeftButton, pos=point_of(paper, cite))
    menu = QApplication.activePopupWidget()
    assert [a.text() for a in menu.actions()][1:] == [
        "Read this now", "Stop skipping this", "Turn this rule off",
    ]
    menu.actions()[1].trigger()
    menu.close()
    status = paper._player.status()
    assert status.playing and status.word == cite
    assert cite in paper._dimmed()  # heard once, still a skipped word

    paper._stop_skipping(paper._skip_at(cite))
    assert cite not in paper._dimmed()
    paper._forget_kept()
    assert cite in paper._dimmed()


# --- your own rules ---


def drag(w, first, last):
    """Select words with the mouse. Returns the menu that opens."""
    view, left = w.view.viewport(), Qt.MouseButton.LeftButton
    QTest.mousePress(view, left, pos=point_of(w, first))
    for word in (first + 1, last):
        send_move(view, point_of(w, word))
    QTest.mouseRelease(view, left, pos=point_of(w, last))
    return QApplication.activePopupWidget()


def send_move(widget, point):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent

    left = Qt.MouseButton.LeftButton
    where = point.toPointF()
    QApplication.sendEvent(widget, QMouseEvent(
        QEvent.Type.MouseMove, where, widget.mapToGlobal(where), Qt.MouseButton.NoButton, left,
        Qt.KeyboardModifier.NoModifier,
    ))


def choose(menu, text):
    next(a for a in menu.actions() if a.text().startswith(text)).trigger()
    menu.close()


def texts(w, indexes):
    return [w._text.words[i].text for i in sorted(indexes)]


def test_select_text_then_always_skip_this(window):
    menu = drag(window, 1, 3)  # "number 0 is" of "Sentence number 0 is here to read."
    assert not window._player.status().playing  # selecting is not clicking
    choose(menu, "Always skip this")
    dialog = window._dialog
    assert dialog.rule().text == "number 0 is"
    assert not dialog._save.isEnabled()  # not before the matches are shown
    wait(dialog._save.isEnabled)
    assert dialog._count.text() == "1 will be skipped"
    assert window.view._marks and not window._dimmed()  # a preview only
    dialog._save.click()
    assert texts(window, window._dimmed()) == ["number", "0", "is"]
    assert window._dialog is None and not window.view._marks
    spoken = {i for c in window._player._chunks for i in c.words}
    assert not spoken & {1, 2, 3} and 4 in spoken


def test_skip_text_like_this_finds_the_others(window):
    choose(drag(window, 0, 2), "Skip text like this")
    wait(window._dialog._save.isEnabled)
    assert window._dialog._count.text() == "30 will be skipped"
    assert window._dialog._list.toPlainText().count("Page 3") == 10


def test_cancel_saves_nothing(window):
    choose(drag(window, 1, 3), "Always skip this")
    wait(window._dialog._save.isEnabled)
    window._dialog.reject()
    assert not window._dimmed() and not window._store.current.rules and not window.view._marks


def test_typing_in_the_builder_does_not_play(window):
    window._build_rule()
    dialog = window._dialog
    dialog._text.setFocus()
    QTest.keyClicks(dialog._text, "Sentence number 2")
    wait(dialog._save.isEnabled)
    assert dialog._text.text() == "Sentence number 2"
    assert not window._player.status().playing
    assert dialog._count.text() == "1 will be skipped"
    QTest.keyClick(dialog._text, Qt.Key.Key_Return)
    assert window._dialog is dialog and not window._store.current.rules  # Enter does not save


def test_edit_switch_off_and_delete(window):
    window._save_rule(MyRule("exact", "here"))
    rule = window._store.current.rules[0]
    assert len(window._dimmed()) == 30
    window._my_checks[rule.id].setChecked(False)
    assert not window._dimmed()
    window._my_checks[rule.id].setChecked(True)

    window._build_rule(rule)
    window._dialog._text.setText("read")
    wait(window._dialog._save.isEnabled)
    window._dialog._save.click()
    assert [r.text for r in window._store.current.rules] == ["read"]

    window._build_rule(window._store.current.rules[0])
    window._dialog._delete.click()
    assert window._store.current.rules  # asks first
    window._dialog._delete.click()
    assert not window._store.current.rules and not window._dimmed()


def test_protected_numbers_are_shown_as_still_read(paper):
    paper._build_rule(MyRule("exact", "12 mm"), True)
    wait(paper._dialog._save.isEnabled)
    assert paper._dialog._count.text().startswith("0 will be skipped, ")
    assert "(measurement)" in paper._dialog._list.toPlainText()


def test_click_a_match_shows_it_on_the_page(window):
    window._build_rule(MyRule("exact", "29"), True)
    window._dialog.go_to.emit(len(window._text.words) - 1)
    pause(50)
    assert window.view.viewport().rect().contains(point_of(window, len(window._text.words) - 1))
    assert window._player.status().word == 0


def test_click_text_skipped_by_my_rule(window):
    window._save_rule(MyRule("exact", "here to read"))
    QTest.mouseClick(window.view.viewport(), Qt.MouseButton.LeftButton, pos=point_of(window, 4))
    menu = QApplication.activePopupWidget()
    assert "here to read" in menu.actions()[0].text()
    choose(menu, "Turn this rule off")
    assert not window._dimmed() and not window._store.current.rules[0].on


def test_each_profile_has_its_own_rules(window):
    window._use_profile("Paper")
    window._save_rule(MyRule("exact", "here"))
    window._checks["tables"].setChecked(False)
    window._use_profile("Patent")
    assert not window._dimmed() and window._checks["tables"].isChecked()
    window._use_profile("Paper")
    assert window._dimmed() and not window._checks["tables"].isChecked()
    saved = Store(window._store._path)
    assert saved.active == "Paper" and [r.text for r in saved.current.rules] == ["here"]


def test_suggests_a_profile_but_does_not_switch_by_itself(window, tmp_path):
    assert window._suggestion.isHidden()
    window.open_file(str(make_patent(tmp_path / "patent.pdf", repeat=2)))
    wait(lambda: window._player, 20)
    assert not window._suggestion.isHidden() and "patent" in window._suggest_label.text()
    assert window._store.active == "Custom"
    window._suggest_yes.click()
    assert window._store.active == "Patent" == window._profile_box.currentText()
    assert window._suggestion.isHidden()


def test_builder_stays_open_when_you_open_another_file(window, tmp_path):
    window._build_rule(MyRule("exact", "pump"), True)
    window.open_file(str(make_patent(tmp_path / "patent.pdf", repeat=2)))
    assert not window._dialog._save.isEnabled()
    wait(window._dialog._save.isEnabled, 20)
    assert "will be skipped" in window._dialog._count.text()


def test_page_scrolls_to_keep_the_word_in_view(window):
    last = window._text.sentences[-1].start
    window._player.go_to_word(last)
    pause(600)
    assert window.view.viewport().rect().contains(point_of(window, last))


def test_scrolling_by_hand_is_left_alone(window):
    window.view._user_scrolled = time.monotonic()
    window.view.verticalScrollBar().setValue(900)
    window._player.play()
    hear(window._player, 1.0)
    pause(500)
    assert window.view.verticalScrollBar().value() == 900


def test_finishing_stops_cleanly(window):
    window._player.go_to_word(len(window._text.words) - 1)
    window.toggle()
    hear(window._player, 1.0)
    pause(80)
    assert not window._player.status().playing
    assert window._status.text() == "Finished."


def test_page_without_text_says_so(window, tmp_path):
    window.open_file(str(make_pdf(tmp_path / "blank.pdf", [[]])))
    wait(lambda: "No text" in window._status.text())
    assert window._player is None
    assert window._ocr_bar.isHidden(), "an empty page is not a scan"


def test_broken_file_says_so(window, tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_text("not a pdf")
    window.open_file(str(bad))
    assert "Could not open" in window._status.text()


# --- focus mode, looks, settings and shortcuts ---


def press(w, key, modifier=Qt.KeyboardModifier.NoModifier):
    QTest.keyClick(w, key, modifier)


def test_window_fits_half_a_screen(window):
    # The test screen has a wide font. This is about 660 pixels on real Windows.
    assert window.minimumSizeHint().width() <= 950


def test_focus_mode_shows_one_sentence_and_follows(window):
    press(window.view, Qt.Key.Key_F)
    focus = window.focus
    assert focus.isVisible() and not window.view.isVisible()
    pause(50)
    shown = lambda: " ".join(p.text for p in focus._pieces)  # noqa: E731
    assert shown() == "Sentence number 0 is here to read."
    press(focus, Qt.Key.Key_Right)
    pause(50)
    assert shown() == "Sentence number 1 is here to read."
    press(focus, Qt.Key.Key_Space)
    assert window._player.status().playing
    press(focus, Qt.Key.Key_Escape)
    assert window.view.isVisible() and not focus.isVisible()


def piece_point(w, index):
    w.focus._slide.stop()
    return w.focus._box(next(p for p in w.focus._pieces if p.word == index)).center().toPoint()


def test_focus_mode_click_reads_from_there(window):
    window._toggle_focus()
    pause(50)
    QTest.mouseClick(window.focus.viewport(), Qt.MouseButton.LeftButton, pos=piece_point(window, 4))
    assert window._player.status().word == 4 and window._player.status().playing


def test_focus_mode_dims_skipped_words_and_lets_you_hear_them(window):
    window._save_rule(MyRule("exact", "here to read"))
    window._toggle_focus()
    pause(50)
    focus = window.focus
    image = focus.viewport().grab().toImage()

    def darkest(index):
        box = focus._box(next(p for p in focus._pieces if p.word == index)).toRect()
        return min(image.pixelColor(x, y).lightness() for x in range(box.left(), box.right())
                   for y in range(box.top(), box.bottom()))

    assert darkest(2) < 60 and 100 < darkest(4) < 200
    QTest.mouseClick(focus.viewport(), Qt.MouseButton.LeftButton, pos=piece_point(window, 4))
    choose(QApplication.activePopupWidget(), "Read this now")
    assert window._player.status().word == 4


@pytest.mark.parametrize("font", ["OpenDyslexic", "Arial"])
@pytest.mark.parametrize("size, letter, word, line", [(16, 0, 0, 1.0), (40, -0.1, -0.5, 1.0), (40, 0.1, 0.5, 1.4), (96, 0.3, 1.5, 3.0)])
def test_focus_words_never_overlap_and_stay_inside(window, font, size, letter, word, line):
    s = window.settings
    s.font, s.size, s.letter, s.word, s.line = font, size, letter, word, line
    window._toggle_focus()
    pause(30)
    window.focus.refresh()
    window.focus._slide.stop()
    boxes = [window.focus._box(p) for p in window.focus._pieces]
    assert all(a.right() <= b.left() or a.bottom() <= b.top() for a, b in zip(boxes, boxes[1:]))
    width = window.focus.viewport().width()
    assert all(b.left() >= 0 and b.right() <= width for b in boxes)


def test_long_sentence_in_big_text_follows_the_word(window):
    window.settings.size = 96
    window._toggle_focus()
    window._player.go_to_word(6)
    pause(500)
    box = window.focus._box(window.focus._pieces[-1])
    assert 0 <= box.top() and box.bottom() <= window.focus.viewport().height()


def test_plus_and_minus_change_the_text_in_focus_mode(window):
    zoom, size = window.view.zoom, window.settings.size
    window._toggle_focus()
    press(window.focus, Qt.Key.Key_Equal, Qt.KeyboardModifier.ControlModifier)
    assert window.settings.size == size + 4 and window.view.zoom == zoom
    window._toggle_focus()
    press(window.view, Qt.Key.Key_Equal, Qt.KeyboardModifier.ControlModifier)
    assert window.settings.size == size + 4 and window.view.zoom > zoom


def test_dark_mode_keeps_text_readable(window):
    press(window.view, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    pause(60)
    assert window.settings.dark and window._panel.dark.isChecked()
    word, other = color_at(window, 0), color_at(window, 9)
    assert max(other) < 60  # dark paper
    assert word[0] > 140 and word[2] < 60  # still orange

    def brightest(index):
        w = window._text.words[index]
        box = window.view._to_view(w.pages[0], w.rects[0]).toRect()
        image = window.view.viewport().grab(box).toImage()
        return max(image.pixelColor(x, y).lightness() for x in range(image.width()) for y in range(image.height()))

    assert brightest(0) > 180 and brightest(9) > 180  # light text, also on the highlight
    window._toggle_dark()
    pause(30)
    assert color_at(window, 9) == (255, 255, 255)


def test_dark_page_keeps_red_red():
    import numpy as np

    from reader.page_view import darken

    white, black, red = darken(np.array([[[255, 255, 255], [0, 0, 0], [220, 20, 20]]], np.uint8))[0].tolist()
    assert max(white) < 40 and min(black) > 200
    assert red[0] > red[1] + 80


def test_change_a_color(window):
    window._panel.set_color("word", "#7db8ff")
    pause(50)
    assert color_at(window, 0)[2] > 150  # blue now
    assert window.settings.colors["dark"]["word"] == "#a35f00"  # dark mode has its own
    window._panel._reset_colors()
    pause(50)
    assert color_at(window, 0) == (255, 162, 30)


def slide(w, name, value):
    from PySide6.QtWidgets import QSlider

    w._panel.findChild(QSlider, name).setValue(value)


def test_settings_are_remembered(window):
    slide(window, "size", 30)
    slide(window, "pause", 20)
    window.change_speed(5)
    window._toggle_dark()
    assert window._player._sentence_pause == 1.0
    pause(800)
    s = SettingsFile(window._settings_file._path).values
    assert (s.size, s.pause, s.speed, s.dark) == (60, 1.0, 1.5, True)


def test_mouse_wheel_does_not_change_a_setting(window):
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QSlider

    window._toggle_settings()
    size = window.settings.size
    slider = window._panel.findChild(QSlider, "size")
    QApplication.sendEvent(slider, QWheelEvent(
        QPointF(5, 5), slider.mapToGlobal(QPointF(5, 5)), QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
    ))
    assert window.settings.size == size


def test_one_panel_at_a_time(window):
    window._rules_button.click()
    window._settings_button.click()
    assert window._panel.isVisible() and not window._rules_panel.isVisible()
    assert window._settings_button.isChecked() and not window._rules_button.isChecked()
    window._settings_button.click()
    assert not window._panel.isVisible() and not window._settings_button.isChecked()


def test_slow_ramp_raises_speed_but_not_your_starting_speed(window):
    window.settings.ramp = True
    window._ramp._heard = 5 * 60
    window._tick()
    assert window._speed == 1.0  # not while paused
    window.toggle()
    wait(lambda: not window._player.status().waiting or window._player.fill(__import__("numpy").zeros(10)))
    window._tick()
    assert window._speed == window._player.speed == 1.1 and window._slider.value() == 11
    assert window.settings.speed == 1.0


def test_paragraph_keys_and_repeat(paper):
    start = find(paper, "Microfluidic")
    paper._player.go_to_word(start)
    press(paper.view, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
    after = paper._player.status().word
    words = paper._text.words
    assert after > start and words[after].paragraph != words[start].paragraph
    press(paper.view, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
    assert paper._player.status().word == start
    paper._player.go_to_word(start + 4)
    press(paper.view, Qt.Key.Key_R)
    assert paper._player.status().word == start and paper._player.status().playing


def test_shortcuts_window_fits_a_small_screen(window):
    from reader.settings_panel import ShortcutsDialog

    dialog = ShortcutsDialog(window, window.settings.keys)
    assert dialog.minimumSizeHint().height() < 400
    assert dialog.height() <= window.screen().availableGeometry().height()


def test_speed_up_choices_show_only_when_it_is_on(window):
    from PySide6.QtWidgets import QSlider

    window._toggle_settings()
    limit = window._panel.findChild(QSlider, "ramp_limit")
    assert not limit.isVisible()
    window._panel.ramp.setChecked(True)
    assert limit.isVisible() and window.settings.ramp


def test_change_a_shortcut(window):
    window._change_shortcuts()
    from reader.settings_panel import ShortcutsDialog

    dialog = window.findChild(ShortcutsDialog)
    QTest.keyClick(dialog.edits["play"], Qt.Key.Key_F)
    assert "used twice" in dialog.message.text() and not dialog.save.isEnabled()
    QTest.keyClick(dialog.edits["play"], Qt.Key.Key_P)
    assert dialog.save.isEnabled()
    dialog.save.click()
    window.activateWindow()  # Windows does this by itself, the test screen does not
    pause(30)
    press(window.view, Qt.Key.Key_Space)
    assert not window._player.status().playing
    press(window.view, Qt.Key.Key_P)
    assert window._player.status().playing
    assert "(P)" in window._play.toolTip()


# --- scans, your place, and recent files ---


def reopen(w, path, tmp_path):
    """Close the app and start it again with the same saved files."""
    w.close()
    again = Window(lambda: ({"Fake": FakeVoice}, None), lambda fill: FakeStream(), lambda: None,
                   Store(tmp_path / "rules.json"), SettingsFile(tmp_path / "settings.json"),
                   Library(tmp_path / "library.json"), tmp_path / "ocr")
    again.resize(900, 600)
    again.show()
    if path:
        again.open_file(str(path))
        wait(lambda: again._player)
    return again


@pytest.fixture
def scan(tmp_path):
    source = make_pdf(tmp_path / "source.pdf", [[["The gap was 12 mm wide."]], [["Second page of the scan."]]])
    return make_scan(source, tmp_path / "scan.pdf", 0.5, 3)


def test_scan_is_offered_ocr_and_only_runs_if_you_say_yes(window, scan, tmp_path):
    window.open_file(str(scan))
    wait(lambda: not window._ocr_bar.isHidden())
    assert window._player is None and not (tmp_path / "ocr").exists()
    window._ocr_yes.click()
    wait(lambda: window._player, 30)
    wait(lambda: window._ocr_bar.isHidden())
    said = " ".join(w.text for w in window._text.words)
    assert "12 mm wide." in said and "Second page" in said

    # The next time it is ready at once, without asking
    window.open_file(str(scan))
    wait(lambda: window._player)
    assert window._ocr_bar.isHidden()


def test_saying_not_now_leaves_the_file_open(window, scan):
    window.toggle()
    pause(60)
    window.open_file(str(scan))
    wait(lambda: not window._ocr_bar.isHidden())
    window._ocr_no.click()
    assert window._ocr_bar.isHidden() and window.view._pdf is not None
    assert "Play" in window._play.text(), "nothing is playing any more"


def test_stopping_ocr_keeps_what_is_done_and_offers_the_rest(window, scan, monkeypatch):
    window.open_file(str(scan))
    wait(lambda: not window._ocr_bar.isHidden())
    real = ocr.read_scan

    def read(page):
        window._ocr_stop = True  # you press Stop during the first page
        return real(page)

    monkeypatch.setattr(ocr, "read_scan", read)
    window._ocr_yes.click()
    wait(lambda: window._player, 30)
    wait(lambda: window._ocr_job == 0)
    assert window._text.scans == [1]
    assert not window._ocr_bar.isHidden() and not window._ocr_yes.isHidden()


def test_ocr_that_fails_says_so(window, scan, monkeypatch):
    window.open_file(str(scan))
    wait(lambda: not window._ocr_bar.isHidden())
    monkeypatch.setattr(ocr, "read_scan", lambda page: 1 / 0)
    window._ocr_yes.click()
    wait(lambda: "Could not read the scan" in window._status.text())
    assert not window._ocr_yes.isHidden()


def test_ocr_of_some_pages_keeps_your_place_and_keeps_playing(window, scan, tmp_path):
    import pymupdf

    with pymupdf.open(scan) as pdf, pymupdf.open(make_pdf(tmp_path / "m.pdf", [[["These are real words. And some more words here."]]])) as text:
        pdf.insert_pdf(text)
        pdf.save(tmp_path / "mixed.pdf")
    window.open_file(str(tmp_path / "mixed.pdf"))
    wait(lambda: window._player)
    assert "2 pages are scans" in window._ocr_label.text()
    window._read_from(5)
    word = window._text.words[window._player.status().word].text
    window._ocr_yes.click()
    wait(lambda: not window._text.scans, 30)
    now = window._text.words[window._player.status().word]
    assert (now.page, now.text) == (2, word)
    assert window._player.status().playing


def test_opening_another_file_during_ocr(window, scan, tmp_path):
    window.open_file(str(scan))
    wait(lambda: not window._ocr_bar.isHidden())
    window._ocr_yes.click()
    window.open_file(str(tmp_path / "t.pdf"))
    wait(lambda: window._player)
    pause(300)
    assert window._ocr_bar.isHidden() and len(window._text.words) == 30 * 7


def test_comes_back_to_your_place(window, tmp_path):
    window._read_from(100)
    window.toggle()
    word = window._player.status().word
    page = window._text.words[word].page + 1
    again = reopen(window, tmp_path / "t.pdf", tmp_path)
    assert again._player.status().word == word
    assert not again._player.status().playing, "it must not start talking by itself"
    assert f"back on page {page}" in again._status.text()
    wait(lambda: again.view._word == word)
    again.close()


def test_each_file_has_its_own_place(window, tmp_path):
    other = make_pdf(tmp_path / "o.pdf", [[["Another file with a few words in it."]]])
    window._read_from(50)
    window.toggle()
    word = window._player.status().word
    window.open_file(str(other))
    wait(lambda: window._player)
    assert window._player.status().word == 0
    window.open_file(str(tmp_path / "t.pdf"))
    wait(lambda: window._player)
    assert window._player.status().word == word


def test_finished_file_starts_from_the_top(window, tmp_path):
    window._read_from(len(window._text.words) - 1)
    hear(window._player, 1.0)
    wait(lambda: window._entry.finished)
    again = reopen(window, tmp_path / "t.pdf", tmp_path)
    assert again._player.status().word == 0
    again.close()


def test_stop_skipping_this_is_remembered(paper, tmp_path):
    skip = next(s for s in paper._active_skips() if s.rule == "citations")
    paper._stop_skipping(skip)
    kept = set(paper._keep)
    path = paper._path
    again = reopen(paper, path, tmp_path)
    assert again._keep == kept and not kept & again._dimmed().keys()
    again.close()


def test_start_screen_lists_recent_files(window, tmp_path):
    again = reopen(window, None, tmp_path)
    assert again._pages.currentWidget() is again.start
    QTest.keyClick(again, Qt.Key.Key_F)  # there is nothing to focus on yet
    QTest.keyClick(again, Qt.Key.Key_Escape)
    assert again._pages.currentWidget() is again.start
    [row] = again.start.rows
    QTest.mouseClick(row, Qt.MouseButton.LeftButton)
    wait(lambda: again._player)
    assert again._pages.currentWidget() is again.view
    again.close()


def test_recent_file_that_is_gone(window, tmp_path):
    (gone := make_pdf(tmp_path / "gone.pdf", [[["Some words."]]])).rename(tmp_path / "elsewhere.pdf")
    window._open_recent(str(gone))
    assert "moved or deleted" in window._status.text()
    assert window._player, "the open file stays open"


def test_recent_menu_and_clear(window, tmp_path):
    window.open_file(str(make_pdf(tmp_path / "o.pdf", [[["Another file."]]])))
    wait(lambda: window._player)
    window._show_recent()
    menu = QApplication.activePopupWidget()
    names = [a.text() for a in menu.actions()]
    assert names[0].startswith("t.pdf") and "Clear this list" in names
    menu.close()
    window._clear_recent()
    assert Library(tmp_path / "library.json").recent() == []
