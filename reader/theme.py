"""The look of the app itself, light and dark."""
from __future__ import annotations

from pathlib import Path

ICONS = (Path(__file__).parent / "icons").as_posix()

LIGHT = {
    "panel": "#ffffff", "text": "#1d2026", "soft": "#5b6068", "off": "#9aa0a8", "border": "#b9bec6",
    "button": "#f4f5f7", "hover": "#e6e9ee", "chosen": "#dbe7fa", "accent": "#1f5fbf",
    "accent_hover": "#194f9f", "accent_off": "#a9b9d1", "on_accent": "#ffffff", "notice": "#e8f0fd",
    "link": "#1f5fbf", "match": "#cfe0fb", "kept": "#eef0f3",
}
DARK = {
    "panel": "#25282d", "text": "#e8e6e1", "soft": "#a9aeb6", "off": "#767c85", "border": "#4b5058",
    "button": "#32363d", "hover": "#3d424a", "chosen": "#2b4a78", "accent": "#3b78d8",
    "accent_hover": "#4f88e2", "accent_off": "#34445c", "on_accent": "#ffffff", "notice": "#2a3546",
    "link": "#8ab4f8", "match": "#2b4a78", "kept": "#3a3e45",
}

_STYLE = """
QWidget { font-family: "Segoe UI"; font-size: 16px; }
QPushButton { padding: 8px 14px; border-radius: 6px; border: 1px solid @border;
              background: @button; color: @text; }
QPushButton:hover { background: @hover; }
QPushButton:disabled { color: @off; }
QPushButton:checked { background: @chosen; border-color: @accent; }
QPushButton#play, QPushButton#main { background: @accent; color: @on_accent; border: none;
                                     font-weight: 600; }
QPushButton#play { font-size: 18px; min-width: 110px; }
QPushButton#play:hover, QPushButton#main:hover { background: @accent_hover; }
QPushButton#play:disabled, QPushButton#main:disabled { background: @accent_off; }
QPushButton#file { text-align: left; background: @panel; }
QPushButton#file:hover { background: @hover; }
QWidget#start { background: @panel; }
QLabel#soft { color: @soft; }
QPushButton#small { padding: 3px 10px; }
QPushButton#color { text-align: left; padding: 6px 10px; }
QLineEdit, QComboBox { padding: 6px 8px; }
QTextBrowser { background: @panel; color: @text; border: 1px solid @border; padding: 8px; }
QWidget#suggest { background: @notice; }
QScrollArea { border: none; background: @panel; }
QCheckBox { color: @text; spacing: 10px; padding: 7px 0; }
QCheckBox::indicator { width: 20px; height: 20px; border: 2px solid @soft; border-radius: 4px;
                       background: @panel; }
QCheckBox::indicator:checked { background: @accent; border-color: @accent; image: url("@icons/check.svg"); }
QSlider::groove:horizontal { height: 6px; border-radius: 3px; background: @border; }
QSlider::sub-page:horizontal { border-radius: 3px; background: @accent; }
QSlider::handle:horizontal { width: 18px; margin: -7px 0; border-radius: 9px; background: @panel;
                             border: 2px solid @accent; }
QSlider { min-height: 24px; }
QLabel { color: @text; }
QLabel#title { font-size: 18px; font-weight: 600; }
QMenu { background: @panel; color: @text; border: 1px solid @border; }
QMenu::item { padding: 10px 24px; }
QMenu::item:selected { background: @chosen; color: @text; }
QMenu::item:disabled { color: @soft; }
QToolTip { background: @panel; color: @text; border: 1px solid @border; padding: 4px; }
QMainWindow, QDialog, QWidget#bar { background: @panel; color: @text; }
"""


def colors(dark: bool) -> dict[str, str]:
    return DARK if dark else LIGHT


def stylesheet(dark: bool) -> str:
    style = _STYLE.replace("@icons", ICONS)
    # Longest names first, so "@accent" does not eat "@accent_hover"
    for name, value in sorted(colors(dark).items(), key=lambda c: -len(c[0])):
        style = style.replace(f"@{name}", value)
    return style
