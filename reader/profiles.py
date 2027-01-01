"""Sets of skip rules: Paper, Patent and Custom. Saved on this computer."""
from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import layout, storage
from .extraction import DocText
from .my_rules import MyRule
from .skip_rules import RULES, default_on

log = logging.getLogger(__name__)

PATH = storage.FOLDER / "profiles.json"


@dataclass(slots=True)
class Profile:
    on: set[str]  # built-in rules that are switched on
    rules: list[MyRule] = field(default_factory=list)


def _fresh() -> dict[str, Profile]:
    everything = default_on()
    return {
        "Paper": Profile(everything - {"para_numbers", "line_numbers"}),
        "Patent": Profile(set(everything)),
        "Custom": Profile(set(everything)),
    }


class Store:
    def __init__(self, path: Path = PATH):
        self._path = path
        self.profiles = _fresh()
        self.active = "Custom"
        self.message: str | None = None  # something you should know
        aside = storage.read(path, self._load)
        if aside:
            self.profiles, self.active = _fresh(), "Custom"
            self.message = f"Your saved rules could not be read. They were kept in {aside}."

    @property
    def current(self) -> Profile:
        return self.profiles[self.active]

    def _load(self, data: dict) -> None:
        known = {r.id for r in RULES}
        for name, saved in data["profiles"].items():
            rules = []
            for item in saved["rules"]:
                try:
                    rules.append(MyRule(**item))
                except (TypeError, ValueError):
                    log.warning("left out a rule I do not know: %r", item)
            # A built-in rule added in a newer version starts at its default
            new = known - set(saved["known"])
            base = self.profiles[name].on if name in self.profiles else default_on()
            self.profiles[name] = Profile((set(saved["on"]) & known) | (new & base), rules)
        if data["active"] in self.profiles:
            self.active = data["active"]

    def save(self) -> None:
        data = {
            "active": self.active,
            "profiles": {
                name: {
                    "on": sorted(p.on),
                    "known": sorted(r.id for r in RULES),
                    "rules": [asdict(r) for r in p.rules],
                }
                for name, p in self.profiles.items()
            },
        }
        storage.write(self._path, data)


def suggest(doc: DocText) -> str | None:
    """Paper, Patent, or None when it is not clear."""
    kinds = {w.kind for w in doc.words}
    text = " ".join(w.text for w in doc.words)
    count = lambda pattern: len(re.findall(pattern, text))  # noqa: E731
    patent = [
        layout.LINE_NUMBER in kinds,
        count(r"(?:^| )\[0\d{3}\] [A-Z]") >= 3,
        count(r"(?i)\b(?:what is claimed|(?:i|we) claim|the \w+(?: \w+)? of claim \d)") >= 1,
        count(r"\bFIGS?\. ?\d") >= 3,
        count(r"(?i)\bembodiments?\b") >= 3,
        count(r"(?i)\b(?:united states patent|patent application publication|U\.?S\.? Patent|US \d[\d,]+ [AB]\d)") >= 1,
    ]
    paper = [
        layout.REFERENCES in kinds,
        count(r"(?i)\babstract\b") >= 1,
        count(r"\[\d{1,3}(?:[,–-] ?\d{1,3})*\]") + count(r"et al\.,? \(?(?:19|20)\d\d") >= 3,
        count(r"(?i)\bdoi\b|arxiv") >= 1,
        count(r"(?i)\b(?:introduction|methods|results|discussion|conclusions?)\b") >= 3,
    ]
    a, b = sum(patent), sum(paper)
    if max(a, b) < 2 or a == b:
        return None
    return "Patent" if a > b else "Paper"
