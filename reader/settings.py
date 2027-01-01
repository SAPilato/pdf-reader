"""Your settings: looks, reading and shortcuts. Saved on this computer."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import storage

PATH = storage.FOLDER / "settings.json"

# The lowest and highest value of every number
LIMITS = {
    "speed": (0.5, 3.0),
    "size": (16, 96),
    "letter": (-0.1, 0.3),
    "word": (-0.5, 1.5),
    "line": (1.0, 3.0),
    "pause": (0.0, 3.0),
    "ramp_minutes": (1, 30),
    "ramp_limit": (0.6, 3.0),
}

COLORS = {
    "light": {"sentence": "#fff1a6", "word": "#ffab2e", "background": "#faf4e6", "text": "#1d2026"},
    "dark": {"sentence": "#4a4420", "word": "#a35f00", "background": "#1e2024", "text": "#e8e6e1"},
}

# id -> (name, default keys)
ACTIONS = {
    "play": ("Play or pause", "Space"),
    "back": ("Back one sentence", "Left"),
    "next": ("Forward one sentence", "Right"),
    "para_back": ("Back one paragraph", "Ctrl+Left"),
    "para_next": ("Forward one paragraph", "Ctrl+Right"),
    "repeat": ("Repeat this sentence", "R"),
    "faster": ("Faster", "Up"),
    "slower": ("Slower", "Down"),
    "focus": ("Focus mode", "F"),
    "dark": ("Dark mode", "Ctrl+D"),
    "open": ("Open a PDF", "Ctrl+O"),
    "recent": ("Recent files", "Ctrl+H"),
    "rules": ("Skip rules", "Ctrl+R"),
    "settings": ("Settings", "Ctrl+,"),
    "bigger": ("Bigger page or text", "Ctrl+="),
    "smaller": ("Smaller page or text", "Ctrl+-"),
    "fit": ("Fit the page to the window", "Ctrl+0"),
}


def default_keys() -> dict[str, str]:
    return {id: keys for id, (_, keys) in ACTIONS.items()}


@dataclass(slots=True)
class Settings:
    dark: bool = False
    speed: float = 1.0
    voice: str = ""  # empty means the best one
    pause: float = 0.25  # seconds between sentences
    ramp: bool = False  # get faster bit by bit
    ramp_minutes: int = 5
    ramp_limit: float = 2.0
    # Focus mode
    font: str = "OpenDyslexic"
    size: int = 40
    letter: float = 0.0  # more or less space, as a part of the text size
    word: float = 0.0
    line: float = 1.4
    colors: dict[str, dict[str, str]] = field(
        default_factory=lambda: {mode: dict(c) for mode, c in COLORS.items()}
    )
    keys: dict[str, str] = field(default_factory=default_keys)

    def color(self, name: str) -> str:
        return self.colors["dark" if self.dark else "light"][name]


class SettingsFile:
    def __init__(self, path: Path = PATH):
        self._path = path
        self.values = Settings()
        aside = storage.read(path, self._load)
        self.message = aside and f"Your settings could not be read. They were kept in {aside}."

    def _load(self, data: dict) -> None:
        """Take every value that makes sense. Anything else keeps its default."""
        loaded = Settings()
        for f in fields(Settings):
            value, default = data.get(f.name), getattr(loaded, f.name)
            if isinstance(default, bool):
                if isinstance(value, bool):
                    setattr(loaded, f.name, value)
            elif f.name in LIMITS:
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    low, high = LIMITS[f.name]
                    setattr(loaded, f.name, type(default)(min(max(value, low), high)))
            elif isinstance(default, str) and isinstance(value, str):
                setattr(loaded, f.name, value)
        for mode, colors in loaded.colors.items():
            for name in colors:
                value = data.get("colors", {}).get(mode, {}).get(name)
                if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
                    colors[name] = value
        saved = data.get("keys", {})
        loaded.keys |= {k: v for k, v in saved.items() if k in ACTIONS and isinstance(v, str)}
        # A shortcut that is new in this version must not take over one you chose
        chosen = {v for k, v in saved.items() if v}
        for id in ACTIONS:
            if id not in saved and loaded.keys[id] in chosen:
                loaded.keys[id] = ""
        self.values = loaded

    def save(self) -> None:
        storage.write(self._path, asdict(self.values))
