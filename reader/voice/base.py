from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

RATE = 24000


@dataclass(slots=True)
class Clip:
    audio: np.ndarray  # mono float32 at RATE
    starts: list[float]  # when each word starts, in seconds


class Voice(Protocol):
    name: str

    def speak(self, words: list[str]) -> Clip: ...


def fill_gaps(starts: list[float | None], length: float) -> list[float]:
    """Give silent words (a lone dash, say) the time of the word before them."""
    out, last = [], 0.0
    for start in starts:
        last = min(max(last, start if start is not None else last), length)
        out.append(last)
    return out
