"""How each word should be said. Only the voice uses this: the words shown on
the page never change. One string comes back per word, so timings line up.
"""
from __future__ import annotations

import re

from ..units import POWERS, UNITS

_SYMBOLS = {
    "±": "plus or minus", "≤": "less than or equal to",
    "≥": "greater than or equal to", "<": "less than", ">": "greater than",
    "=": "equals", "≈": "approximately", "~": "about", "×": "times",
    "÷": "divided by", "−": "minus", "→": "to", "∞": "infinity", "+": "plus",
    "∑": "sum", "∫": "integral", "√": "square root of", "∂": "partial",
    "∈": "in", "≠": "not equal to", "∝": "proportional to", "°": "degrees",
    "²": "squared", "³": "cubed", "·": "times", "∙": "times",
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon",
    "ϵ": "epsilon", "ζ": "zeta", "η": "eta", "θ": "theta", "κ": "kappa",
    "λ": "lambda", "μ": "mu", "µ": "mu", "ν": "nu", "ξ": "xi", "π": "pi",
    "ρ": "rho", "σ": "sigma", "τ": "tau", "φ": "phi", "ϕ": "phi", "χ": "chi",
    "ψ": "psi", "ω": "omega", "Γ": "gamma", "Δ": "delta", "Θ": "theta",
    "Λ": "lambda", "Π": "pi", "Σ": "sigma", "Φ": "phi", "Ψ": "psi",
    "Ω": "omega",
}

_NUMBER = r"[±~≈<>≤≥−+-]?\d[\d.,]*(?:[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)?"
_LEAD = r"(?P<lead>[(\[\"'“‘]*)"
_TAIL = r"(?P<tail>[)\].,;:?!\"'”’]*)"
_ATTACHED = re.compile(rf"{_LEAD}(?P<num>{_NUMBER}(?:[–-]\d[\d.,]*)?)(?P<dash>-?)(?P<unit>[^\d\s.,)][^\s,)]*?){_TAIL}")
_ALONE = re.compile(rf"{_LEAD}(?P<unit>[^\s]+?){_TAIL}")
_ENDS_IN_NUMBER = re.compile(rf"[(\[\"'“‘]*(?:.*[=<>≤≥≈~–-])?{_NUMBER}")


def spoken_words(words: list[str]) -> list[str]:
    return [
        _spoken(word, words[i - 1] if i else "") for i, word in enumerate(words)
    ]


def _spoken(word: str, before: str) -> str:
    if _ENDS_IN_NUMBER.fullmatch(before) and not before.endswith((".", ",")):
        match = _ALONE.fullmatch(word)
        if match and (unit := _unit(match["unit"], _is_one(before))):
            return match["lead"] + unit + match["tail"]
    match = _ATTACHED.fullmatch(word)
    if match:
        single = bool(match["dash"]) or _is_one(match["num"])
        if unit := _unit(match["unit"], single):
            return f"{match['lead']}{_symbols(match['num'])} {unit}{match['tail']}"
    return _symbols(word)


def _unit(text: str, one: bool) -> str | None:
    """"mm2" -> "square millimeters", "m/s" -> "meters per second"."""
    text = text.replace("μ", "µ")  # two different characters that look alike
    top, *bottom = text.split("/")
    parts = [_simple_unit(top, one)] + [_simple_unit(b, True) for b in bottom]
    return " per ".join(parts) if all(parts) else None


def _simple_unit(text: str, one: bool) -> str | None:
    if text in UNITS:
        return UNITS[text][0 if one else 1]
    if text.endswith("⁻¹") and text[:-2] in UNITS:
        return f"per {UNITS[text[:-2]][0]}"
    if text[:-1] in UNITS and text[-1:] in POWERS and text[:-1].endswith("m"):
        return f"{POWERS[text[-1]]} {UNITS[text[:-1]][0 if one else 1]}"
    return None


def _is_one(number: str) -> bool:
    return number.strip("([\"'“‘+") == "1"


_UP = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")
_POWER = re.compile(r"(?<=[\w)])([⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)(?![⁺⁻])")


def _power(match: re.Match) -> str:
    value = match[1].translate(_UP)
    if value in ("2", "3"):
        return {"2": " squared", "3": " cubed"}[value]
    return f" to the power of {value.replace('-', 'minus ').replace('+', '')} "


def _symbols(word: str) -> str:
    word = _POWER.sub(_power, word)
    word = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+", lambda m: f" {m[0].translate(_UP)} ", word)
    word = re.sub(r"(?<=\d)[–—](?=\d)", " to ", word)
    if not any(c in _SYMBOLS for c in word):
        return " ".join(word.split())
    word = " ".join(word.split())
    return " ".join("".join(f" {_SYMBOLS[c]} " if c in _SYMBOLS else c for c in word).split())
