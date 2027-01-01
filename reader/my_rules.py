"""Skip rules you make yourself.

Like the built-in rules, they only mark words. Measurements, equations, claim
numbers and lone numbers in a sentence are always read, even if a rule matches
them. Such matches come back with `kept` set, so the preview can say why.
"""
from __future__ import annotations

import re
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field

import regex

from . import layout
from .extraction import DocText
from .skip_rules import LINK
from .units import is_unit

HOW = {
    "exact": "These exact words",
    "like": "These words, with any number",
    "starts": "Starts with",
    "ends": "Ends with",
    "contains": "Contains",
    "brackets": "Inside brackets",
    "regex": "Regex (advanced)",
}
UNIT_NAMES = {"word": "Word", "sentence": "Sentence", "paragraph": "Paragraph"}
BRACKETS = {"()": "( )", "[]": "[ ]", "{}": "{ }", "any": "Any of these"}

SLOWEST = 1.0  # seconds a regex may take on a whole file

_EDGE = ".,;:!?\"'“”‘’…"


@dataclass(slots=True)
class MyRule:
    how: str
    text: str
    unit: str = "sentence"  # what to skip, for starts / ends / contains
    brackets: str = "any"
    on: bool = True
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def __post_init__(self):
        if self.how not in HOW or self.unit not in UNIT_NAMES or self.brackets not in BRACKETS:
            raise ValueError(f"not a rule: {self.how} {self.unit} {self.brackets}")


@dataclass(frozen=True, slots=True)
class Match:
    start: int
    end: int
    kept: str | None = None  # why it is still read, if it is


def describe(rule: MyRule) -> str:
    text = rule.text if len(rule.text) <= 40 else rule.text[:38] + "…"
    if rule.how == "exact":
        return f"“{text}”"
    if rule.how == "like":
        return f"“{re.sub(r'\d+(?:[.,]\d+)*', '#', text)}” (any number)"
    if rule.how == "brackets":
        where = "Any brackets" if rule.brackets == "any" else f"Inside {BRACKETS[rule.brackets]}"
        return f"{where} with “{text}”" if text else where
    if rule.how == "regex":
        return f"Regex: {text}"
    return f"{UNIT_NAMES[rule.unit]} {HOW[rule.how].lower()} “{text}”"


def problem(rule: MyRule) -> str | None:
    """Why this rule cannot be used yet, in plain words."""
    if rule.how == "regex":
        if not rule.text:
            return "Type a pattern."
        try:
            pattern = regex.compile(rule.text, regex.I)
        except regex.error as e:
            return f"This pattern is not complete: {e.msg}."
        return "This pattern matches everywhere. Make it more exact." if pattern.match("") else None
    if rule.how != "brackets" and not any(c.isalnum() for c in rule.text):
        return "Type some words."
    return None


class Finder:
    """Finds what a rule matches in one document."""

    def __init__(self, doc: DocText):
        self._doc = doc
        self._plain = [_plain(w.text) for w in doc.words]
        self._protected = _protected(doc)
        self._paragraphs: list[tuple[int, int]] = []
        for w in doc.words:
            if w.index and doc.words[w.index - 1].paragraph == w.paragraph:
                self._paragraphs[-1] = (self._paragraphs[-1][0], w.index + 1)
            else:
                self._paragraphs.append((w.index, w.index + 1))

    def matches(self, rule: MyRule) -> list[Match]:
        if problem(rule):
            return []
        find = {
            "exact": self._exact,
            "like": self._exact,
            "brackets": self._brackets,
            "regex": self._regex,
        }.get(rule.how, self._units)
        return [Match(a, b, self._why_kept(a, b)) for a, b in find(rule)]

    # --- each kind of rule ---

    def _exact(self, rule: MyRule) -> Iterator[tuple[int, int]]:
        wanted = [_plain(t) for t in rule.text.split()]
        wanted[0], wanted[-1] = wanted[0].lstrip(_EDGE), wanted[-1].rstrip(_EDGE)
        if rule.how == "like":
            number = r"\d+(?:[.,]\d+)*"
            tests = [
                re.compile(number.join(re.escape(p) for p in re.split(number, t))).fullmatch
                for t in wanted
            ]
        else:
            tests = [t.__eq__ for t in wanted]
        n, i = len(wanted), 0
        while i + n <= len(self._plain):
            part = self._plain[i : i + n]
            part[0], part[-1] = part[0].lstrip(_EDGE), part[-1].rstrip(_EDGE)
            if all(test(p) for test, p in zip(tests, part)):
                yield i, i + n
                i += n
            else:
                i += 1

    def _units(self, rule: MyRule) -> Iterator[tuple[int, int]]:
        if rule.unit == "word":
            wanted = _plain(rule.text).strip()
            for i, word in enumerate(self._plain):
                core = word.strip(_EDGE + "()[]{}") if wanted.strip(_EDGE + "()[]{}") == wanted else word
                if (
                    (rule.how == "starts" and core.startswith(wanted))
                    or (rule.how == "ends" and core.endswith(wanted))
                    or (rule.how == "contains" and wanted in core)
                ):
                    yield i, i + 1
            return
        wanted = " ".join(_plain(rule.text).split()).strip(_EDGE + " ")
        before = r"(?<!\w)" if wanted[0].isalnum() else ""
        after = r"(?!\w)" if wanted[-1].isalnum() else ""
        pattern = re.escape(wanted)
        edge = f"[{re.escape(_EDGE)}()\\[\\]\\s]*"
        pattern = {
            "starts": f"{edge}{pattern}{after}",
            "ends": f".*{before}{pattern}{edge}$",
            "contains": f".*{before}{pattern}{after}",
        }[rule.how]
        test = re.compile(pattern).match
        spans = (
            self._paragraphs
            if rule.unit == "paragraph"
            else [(s.start, s.end) for s in self._doc.sentences]
        )
        for a, b in spans:
            # "[0046] In one embodiment" starts with "In one embodiment"
            first = a + 1 if b - a > 1 and re.fullmatch(r"\[\d{4,5}\]", self._plain[a]) else a
            if test(" ".join(self._plain[first:b])) or (first > a and test(" ".join(self._plain[a:b]))):
                yield a, b

    def _brackets(self, rule: MyRule) -> Iterator[tuple[int, int]]:
        kinds = ["()", "[]", "{}"] if rule.brackets == "any" else [rule.brackets]
        wanted = " ".join(_plain(rule.text).split())
        for a, b in self._paragraphs:
            text, starts = self._text(a, b)
            for x, y in _outer_brackets(text, kinds):
                if wanted and not re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", _plain(text[x:y])):
                    continue
                span = self._whole_words(text, starts, x, y)
                if span:
                    yield a + span[0], a + span[1]

    def _regex(self, rule: MyRule) -> Iterator[tuple[int, int]]:
        pattern = regex.compile(rule.text, regex.I)
        last = 0
        stop = time.monotonic() + SLOWEST
        for a, b in self._paragraphs:
            text, starts = self._text(a, b)
            for match in pattern.finditer(text, timeout=max(0.001, stop - time.monotonic())):
                x, y = match.span()
                hit = [i for i, s in enumerate(starts) if s < y and s + len(self._doc.words[a + i].text) > x]
                if hit and a + hit[0] >= last:
                    last = a + hit[-1] + 1
                    yield a + hit[0], last

    def _text(self, a: int, b: int) -> tuple[str, list[int]]:
        words = [w.text for w in self._doc.words[a:b]]
        starts, at = [], 0
        for w in words:
            starts.append(at)
            at += len(w) + 1
        return " ".join(words), starts

    def _whole_words(self, text: str, starts: list[int], x: int, y: int) -> tuple[int, int] | None:
        """The words from x to y, or None if that would cut a word in two."""
        first = max(i for i, s in enumerate(starts) if s <= x)
        last = max(i for i, s in enumerate(starts) if s < y)
        end = starts[last + 1] - 1 if last + 1 < len(starts) else len(text)
        if re.search(r"\w", text[starts[first] : x] + text[y:end]):
            return None
        return first, last + 1

    # --- never skip ---

    def _why_kept(self, a: int, b: int) -> str | None:
        for i in range(a, b):
            if i in self._protected:
                return self._protected[i]
        words = self._doc.words[a:b]
        if words[0].kind != layout.BODY or all(w.sup for w in words):
            return None
        if all(re.fullmatch(r"[^\w\[\](){}]*\d[\d.,:/–-]*[^\w\[\](){}]*", w.text) for w in words):
            s = self._doc.sentences[self._doc.sentence_of[a]]
            if b - a < s.end - s.start:
                return "number in a sentence"
        return None


def _plain(text: str) -> str:
    return text.casefold().translate({0x2019: "'", 0x2018: "'", 0x201C: '"', 0x201D: '"', 0x2010: "-", 0x2011: "-"})


def _outer_brackets(text: str, kinds: list[str]) -> Iterator[tuple[int, int]]:
    closes = {k[1]: k[0] for k in kinds}
    opens = set(closes.values())
    stack: list[tuple[str, int]] = []
    found: list[tuple[int, int]] = []
    for i, c in enumerate(text):
        if c in opens:
            stack.append((c, i))
        elif c in closes and any(o == closes[c] for o, _ in stack):
            while stack[-1][0] != closes[c]:
                stack.pop()
            _, start = stack.pop()
            found = [f for f in found if f[0] < start] + [(start, i + 1)]
    yield from found


_NUMBER = re.compile(r"[(\[{\"'“‘]*[$€£±~≈<>≤≥−+-]?\d[\d.,]*(?:[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)?(?:[–—-]\d[\d.,]*)?")
_JOINED = re.compile(_NUMBER.pattern + r"[-–]?([^\d\s.,;:)\]]\S*)")
_OPERATOR = re.compile(r"[=<>≤≥≈≠∈×±∝→∑∫√∂]|^[+−*/·∙^-]$|[²³⁺⁻⁰¹⁴⁵⁶⁷⁸⁹]")


def _protected(doc: DocText) -> dict[int, str]:
    """Words that must always be read, and why."""
    out: dict[int, str] = {}
    words = doc.words

    def same(i: int, j: int) -> bool:
        return 0 <= j < len(words) and words[i].paragraph == words[j].paragraph

    for i, w in enumerate(words):
        text = w.text
        if w.kind != layout.BODY or LINK.match(text):
            continue
        # equations: an operator and what stands on both sides of it
        if _OPERATOR.search(text) and not w.sup:
            for j in (i - 1, i, i + 1):
                if same(i, j):
                    out.setdefault(j, "equation")
        if re.fullmatch(r"[(\[]*(eqs?\.|eqns?\.?|equations?|formula)", text, re.I) and same(i, i + 1):
            if re.match(r"[(\[]?\d", words[i + 1].text):
                out[i] = out[i + 1] = "equation"
        # claim numbers
        if re.fullmatch(r"[(\[]*claims?", text, re.I):
            j = i + 1
            while same(i, j) and re.fullmatch(r"\d+[\d–-]*[,.;:)]*|and|or|to|through", words[j].text):
                j += 1
            while j > i + 1 and not words[j - 1].text[0].isdigit():
                j -= 1
            if j > i + 1:
                out.update({k: "claim number" for k in range(i, j)})
        if re.fullmatch(r"\d{1,3}\.", text) and same(i, i + 1) and not same(i, i - 1):
            out[i] = "claim number"
    for i, w in enumerate(words):
        if w.kind != layout.BODY or w.sup:
            continue
        # measurements win over equations: "± 2 mm" is a measurement
        if _NUMBER.fullmatch(w.text) and w.text[-1] not in ".," and same(i, i + 1) and is_unit(words[i + 1].text):
            out[i] = out[i + 1] = "measurement"
        elif re.match(r"[(\[]*[$€£]\d", w.text):
            out[i] = "measurement"
        elif (match := _JOINED.fullmatch(w.text)) and is_unit(match[1]):
            out[i] = "measurement"
    return out


def rule_like(doc: DocText, start: int, end: int) -> MyRule:
    """A first guess at a rule for text like the selected words."""
    words = [w.text for w in doc.words[start:end]]
    text = " ".join(words).strip(_EDGE + " ")
    for kind in ("()", "[]", "{}"):
        if text[:1] == kind[0] and text[-1:] == kind[1]:
            inside = re.search(r"[^\W\d_]+", text)
            if inside:
                return MyRule("brackets", inside[0], brackets=kind)
    if re.search(r"\d", text):
        return MyRule("like", text)
    sentence = doc.sentences[doc.sentence_of[start]]
    numbered = re.fullmatch(r"\[\d{4,5}\]", doc.words[sentence.start].text)
    if start == sentence.start + bool(numbered):
        return MyRule("starts", " ".join(words[:3]).strip(_EDGE + " "), "sentence")
    return MyRule("contains", text, "sentence")
