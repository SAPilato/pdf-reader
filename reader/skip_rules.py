"""Decide which words are not read aloud.

Rules only mark words. Nothing is deleted or changed, so the page and the
highlights stay lined up. A rule that is not sure must leave the text alone.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from . import layout
from .extraction import DocText
from .units import is_unit


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    label: str
    example: str
    on: bool = True


RULES = [
    Rule("headers", "Page numbers, headers, footers", "Page 3, or the journal name on every page"),
    Rule("citations", "Citations", "[12], [3-7], (Smith et al., 2021), raised numbers"),
    Rule("footnotes", "Footnotes", "Small notes at the bottom of a page"),
    Rule("references", "Reference list", "The list of sources at the end"),
    Rule("tables", "Tables", "Tables and their titles"),
    Rule("captions", "Figure captions", "Captions, and labels inside drawings"),
    Rule("links", "Web links and DOIs", "https://..., doi:10.1234/..."),
    Rule("para_numbers", "Patent paragraph numbers", "[0045]"),
    Rule("line_numbers", "Patent line numbers", "5, 10, 15... between the columns"),
    Rule("part_numbers", "Patent part numbers", 'The 12 in "housing 12". These can carry meaning.', on=False),
]
LABELS = {r.id: r.label for r in RULES}

_KINDS = {
    layout.HEADER: "headers",
    layout.FOOTNOTE: "footnotes",
    layout.REFERENCES: "references",
    layout.TABLE: "tables",
    layout.CAPTION: "captions",
    layout.FIGURE: "captions",
    layout.LINE_NUMBER: "line_numbers",
}


@dataclass(frozen=True, slots=True)
class Skip:
    """Words start..end-1 match a rule."""

    rule: str
    start: int
    end: int


def default_on() -> set[str]:
    return {r.id for r in RULES if r.on}


def find_skips(doc: DocText) -> list[Skip]:
    """Every match of every rule, whether the rule is switched on or not."""
    skips = _page_parts(doc)
    names = _names_in_references(doc)
    parts = _known_part_numbers(doc)
    for s in doc.sentences:
        if doc.words[s.start].kind != layout.BODY:
            continue
        skips += _raised_notes(doc, s.start, s.end)
        skips += _in_sentence(doc, s.start, s.end, names)
        skips += _part_numbers(doc, s.start, s.end, parts)
        first = doc.words[s.start]
        if re.fullmatch(r"\[\d{4,5}\]", first.text) and _starts_paragraph(doc, s.start):
            skips.append(Skip("para_numbers", s.start, s.start + 1))
    return skips


def skipped_words(skips: Iterable[Skip], on: set[str]) -> set[int]:
    return {i for s in skips if s.rule in on for i in range(s.start, s.end)}


def _starts_paragraph(doc: DocText, i: int) -> bool:
    return i == 0 or doc.words[i - 1].paragraph != doc.words[i].paragraph


def _page_parts(doc: DocText) -> list[Skip]:
    out: list[Skip] = []
    for w in doc.words:
        rule = _KINDS.get(w.kind)
        if rule is None:
            continue
        last = out[-1] if out else None
        if (
            last
            and last.rule == rule
            and last.end == w.index
            and doc.words[w.index - 1].paragraph == w.paragraph
        ):
            out[-1] = Skip(rule, last.start, w.index + 1)
        else:
            out.append(Skip(rule, w.index, w.index + 1))
    return out


# --- citations and links -----------------------------------------------------------

_NUMBERED = re.compile(r"\[\d{1,3}(?:\s*[,;–—-]\s*\d{1,3})*\]")
# "in [12]" and "x = [12]" need the number to make sense, so it is read
_NEEDS_NUMBER = {
    "in", "of", "by", "from", "to", "with", "than", "on", "at", "per", "via", "under", "following",
    "range", "interval", "domain", "between", "over", "within", "set", "equation", "eq.",
    "section", "chapter", "claim", "claims", "step", "ref.", "refs.", "ref", "reference", "references",
}
_MATH_BEFORE = re.compile(r"[=<>≤≥≈∈×+*/−~^]$")

_AUTHOR = r"(?:(?:van|von|de|der|den|di|da|la|le|el|al|bin|ter)\s+)*(?:[A-Z]\.\s*)*[A-Z][\w'’\-]+(?:\s+(?:[A-Z]\.\s*)+)?"
_YEARS = r"(?:19|20)\d{2}[a-z]?(?:\s*,\s*(?:(?:19|20)\d{2}[a-z]?|[a-z]\b))*"
_ONE_SOURCE = re.compile(
    rf"(?:(?:see(?:\s+also)?|e\.g\.|i\.e\.|cf\.|but\s+see|reviewed\s+in|as\s+in),?\s+)*"
    rf"(?P<name>{_AUTHOR})(?:\s*,\s*{_AUTHOR})*"
    rf"(?P<more>,?\s+et\s+al\.?|,?\s*(?:and|&)\s+{_AUTHOR})?"
    rf"(?P<comma>\s*,)?\s+(?:in\s+press|{_YEARS})(?:,?\s*pp?\.\s*\d+(?:[–-]\d+)?)?"
)
_NOT_AUTHORS = {
    "january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
    "november", "december", "spring", "summer", "autumn", "fall", "winter", "fig", "figure", "table",
    "section", "version", "windows", "model", "since", "until", "in", "the", "equation", "eq",
}

LINK = re.compile(
    r"(?:https?://|www\.)\S+"
    r"|\bdoi:?\s*(?:https?://\S+|10\.\d{4,9}/\S+)"
    r"|\b10\.\d{4,9}/\S+",
    re.I,
)


def _in_sentence(doc: DocText, start: int, end: int, names: set[str] | None) -> list[Skip]:
    words = doc.words[start:end]
    text = " ".join(w.text for w in words)
    out = []
    for match in _NUMBERED.finditer(text):
        if _number_citation(text, match):
            out.append(("citations", match.span()))
    for match in re.finditer(r"[(\[]([^()\[\]]*\d{4}[a-z]?[^()\[\]]*)[)\]]", text):
        if _author_citation(match[1], names):
            out.append(("citations", match.span()))
    for match in LINK.finditer(text):
        out.append(("links", match.span()))

    at, spans = 0, []
    for w in words:
        spans.append((at, at + len(w.text)))
        at += len(w.text) + 1
    skips = []
    for rule, (a, b) in out:
        hit = [i for i, (x, y) in enumerate(spans) if x < b and a < y]
        # The match must fill whole words, apart from punctuation around it
        before = text[spans[hit[0]][0] : a]
        after = text[b : spans[hit[-1]][1]]
        if re.search(r"\w", before + after):
            continue
        skips.append(Skip(rule, start + hit[0], start + hit[-1] + 1))
    return skips


def _number_citation(text: str, match: re.Match) -> bool:
    before = text[: match.start()].rstrip()
    after = text[match.end() :].lstrip()
    last = before.split()[-1].lower() if before else ""
    if not before or last.lstrip("(") in _NEEDS_NUMBER or _MATH_BEFORE.search(before):
        return False
    numbers = [int(n) for n in re.findall(r"\d+", match[0])]
    if 0 in numbers:
        return False  # [0, 1] is a range of values
    following = after.split()[0] if after else ""
    if is_unit(following) or re.match(r"[=<>≤≥×+*/−^]", following):
        return False
    # "a[3]" is an item in a list
    return not (match.start() == len(before) and re.search(r"(?:^|\W)[A-Za-z]$", before))


def _author_citation(inside: str, names: set[str] | None) -> bool:
    for source in inside.split(";"):
        match = _ONE_SOURCE.fullmatch(source.strip())
        if not match:
            return False
        name = re.sub(r"[^\w'’\-]", " ", match["name"]).split()[-1].lower()
        if name in _NOT_AUTHORS:
            return False
        if not (match["more"] or match["comma"]):
            return False  # "(Paris 2015)" could be anything
        if names is not None and not match["more"] and name not in names:
            return False  # not in this paper's own reference list
    return True


def _names_in_references(doc: DocText) -> set[str] | None:
    words = [w.text for w in doc.words if w.kind == layout.REFERENCES]
    if not words:
        return None
    return {re.sub(r"[^\w'’\-]", "", w).lower() for w in words}


def _raised_notes(doc: DocText, start: int, end: int) -> list[Skip]:
    return [Skip("citations", i, i + 1) for i in range(start, end) if doc.words[i].sup]


# --- patent part numbers ----------------------------------------------------------------

_PART = re.compile(r"\(?(\d{1,4}[a-zA-Z]?)['’]?[,.;:)]*")
_NOT_PARTS = {
    "claim", "claims", "fig", "figs", "figure", "figures", "table", "tables", "equation", "equations",
    "example", "examples", "step", "steps", "section", "page", "pages", "chapter", "paragraph", "formula",
    "about", "approximately", "between", "and", "or", "than", "over", "under", "least", "most", "only",
    "exceeds", "every", "within", "until", "after", "before", "for", "from", "with", "was", "were", "are",
    "has", "have", "had", "the", "first", "last", "next", "type", "version", "number", "level", "phase",
    "class", "grade", "day", "days", "week", "year", "years", "age", "aged", "times", "ratio", "into",
    "equals", "equal", "value", "temperature", "pressure", "per", "around", "nearly", "almost", "below",
    "above", "costs", "weighs", "failed", "vitamin", "group", "groups", "stage", "version", "sample",
    "patent", "patents", "model", "series", "serial", "standard", "another", "other", "all", "some", "any",
    "each", "these", "those", "that", "which", "but", "not", "then", "when", "while", "where", "just", "even",
    # an amount comes after these: "contains 12 valves"
    "contain", "contains", "include", "includes", "use", "uses", "need", "needs", "take", "takes", "took",
    "require", "requires", "comprise", "comprises", "give", "gives", "gave", "make", "makes", "made", "show",
    "shows", "provide", "provides", "receive", "receives", "reach", "reaches", "ran", "lasts", "send", "sends",
    "sent", "keep", "keeps", "kept", "held", "put", "puts", "sell", "sells", "sold", "built", "lost", "found",
    "got", "get", "gets", "saw", "add", "adds", "deliver", "delivers", "carry", "carries", "produce", "produces",
    "perform", "performs", "being", "having", "using", "containing", "including", "holding",
}
# Parts or verbs: "the cover 14", but "the lids cover 14 holes"
_MAYBE_VERBS = {
    "cover", "support", "hold", "store", "run", "turn", "measure", "move", "set", "cut", "read", "total", "average",
}
# These only look like "slowly" and "moved"
_NOUNS = {"assembly", "subassembly", "sub-assembly", "supply", "ply", "family", "belly", "bed", "feed", "seed", "reed", "sled",
          "shed", "thread", "led", "embed", "weed", "trolley", "anomaly", "fly"}
# "a distance 540" may be a real amount
_MEASURED = {
    "distance", "length", "width", "height", "depth", "thickness", "diameter", "radius", "angle", "speed", "rate",
    "voltage", "current", "frequency", "power", "force", "weight", "mass", "volume", "dose", "concentration",
    "minimum", "maximum", "mean", "median", "score", "resistance", "capacity", "duration", "time", "count", "energy",
    "amount", "size", "area", "density",
}
_ONE = {"a", "an", "the", "said", "this", "each", "another", "one"}
# A word of this kind between "the" and the number means it is not one name
_BREAKS = _NOT_PARTS | {
    "to", "can", "may", "must", "will", "shall", "should", "could", "would", "might", "of", "in", "on", "at", "by",
    "as", "is", "be", "been", "it", "its", "they", "if", "so", "up", "down", "out", "off", "via", "no", "do", "does",
} - {"first", "last", "next", "other"}
_JOINED = {"and", "or", "through", "and/or"}


def _plural(word: str) -> bool:
    """True for "walls", but not for "glass", "bus", "axis" or "lens"."""
    return word.endswith("s") and not word.endswith(("ss", "us", "is", "lens", "gas", "bias", "canvas", "atlas"))


def _number(doc: DocText, i: int) -> tuple[str, int] | None:
    """("12a", 12) when word i is a plain number that is not an amount."""
    word = doc.words[i]
    match = _PART.fullmatch(word.text)
    if not match or word.sup or word.kind != layout.BODY or i == 0 or doc.words[i - 1].paragraph != word.paragraph:
        return None
    if word.text[0] == "(" and not word.text.rstrip(",.;:").endswith(")"):
        return None  # the start of a longer remark
    if word.text.endswith(match[1]) and i + 1 < len(doc.words):
        following = doc.words[i + 1].text
        if is_unit(following) or following in ("others", "more"):
            return None
        if following == "runs":  # "a pipe 528 runs along", but not "we did 528 runs"
            after = doc.words[i + 2].text if i + 2 < len(doc.words) else ""
            if _article(doc, i - 1) is None or after in ("of", "were", "are", "had", "have"):
                return None
    return match[1], int(re.match(r"\d+", match[1])[0])


def _pair(doc: DocText, i: int) -> tuple[str, str] | None:
    """("housing", "12") when word i looks like a part number."""
    number = _number(doc, i)
    if number is None:
        return None
    noun = doc.words[i - 1].text
    if re.fullmatch(r"[A-Z]{2,5}", noun):  # "LED 14"
        return noun, number[0]
    if re.fullmatch(r"[A-Z][a-z\-]{2,}", noun) and _starts_sentence(doc, i - 1):
        noun = noun.lower()  # "Housing 12 is open."
    if not re.fullmatch(r"[a-z][a-z\-]{2,}", noun) or noun in _NOT_PARTS:
        return None
    if noun.endswith(("ly", "ed")) and noun not in _NOUNS:
        return None
    if noun.removesuffix("s") in _MAYBE_VERBS and not _is_named(doc, i - 1):
        return None
    return noun, number[0]


def _is_named(doc: DocText, i: int) -> bool:
    """True when word i is a thing: "the cover", "a front cover"."""
    if _starts_sentence(doc, i):
        return True
    if doc.words[i].text.endswith("s"):
        return doc.words[i - 1].text.lower() in _ONE | {"these", "those"}
    return _article(doc, i) is not None


def _article(doc: DocText, i: int) -> str | None:
    """The "a" or "the" that the name ending in word i starts with."""
    for n in range(i - 1, max(i - 6, -1), -1):
        word = doc.words[n].text
        if doc.sentence_of[n] != doc.sentence_of[i]:
            return None
        if word.lower() in _ONE:
            return word.lower()
        if word in _BREAKS or not re.fullmatch(r"[A-Za-z][A-Za-z\-]*", word) or _plural(word):
            return None
    return None


def _starts_sentence(doc: DocText, i: int) -> bool:
    return doc.sentences[doc.sentence_of[i]].start == i


@dataclass(slots=True)
class _Parts:
    """How this patent numbers its parts."""

    pairs: set[tuple[str, str]]
    nouns: set[str]
    numbers: set[int]
    lists: set[int]

    def fits(self, number: int) -> bool:
        """542 fits in a patent with a 540. 26 fits next to a 24."""
        if number < 10:
            return False
        if number < 100:
            return any(abs(n - number) <= 6 for n in self.numbers if n < 100)
        return any(n // 100 == number // 100 for n in self.numbers)


def _parts_lists(doc: DocText) -> set[int]:
    """Paragraphs like "510 housing 2, 3". The last numbers there are figures."""
    words: dict[int, list[str]] = {}
    for w in doc.words:
        words.setdefault(w.paragraph, []).append(w.text)
    return {
        p for p, texts in words.items()
        if re.fullmatch(r"\d{1,4}[a-zA-Z]?", texts[0])
        and 4 * sum(bool(_PART.fullmatch(t)) for t in texts) >= len(texts)
    }


def _known_part_numbers(doc: DocText) -> _Parts:
    """Most parts are named again and again, always with the same number."""
    lists = _parts_lists(doc)
    found = Counter(
        p for i in range(1, len(doc.words)) if doc.words[i].paragraph not in lists and (p := _pair(doc, i))
    )
    pairs = {p for p, count in found.items() if count >= 2}
    numbers = {int(re.match(r"\d+", n)[0]) for noun, n in pairs if not noun.isupper()}
    return _Parts({p for p in pairs if not p[0].isupper()}, {p[0] for p in pairs}, numbers, lists)


def _named_once(doc: DocText, i: int, pair: tuple[str, str], known: _Parts) -> bool:
    """"a lever 542" is a part, if this patent has enough other numbered parts."""
    noun, number = pair[0], _number(doc, i)[1]
    if len(known.numbers) < 4 or number < 10:
        return False
    if noun.isupper():
        return known.fits(number)
    if noun in _MEASURED:
        return False
    fits = known.fits(number)
    if fits and (noun in known.nouns or noun.removesuffix("s") in known.nouns):
        return True
    if _plural(noun):
        # "the walls 540 extend", but not "the pump moves 540 ..." or "the results 540 and 550 mm"
        named = doc.words[i - 2].text.lower() in ("the", "said", "these")
        joined = i + 2 < len(doc.words) and doc.words[i + 1].text in _JOINED and _PART.fullmatch(doc.words[i + 2].text)
        if not fits or not named or _is_amount(doc, i):
            return False
        return not joined or _next_in_list(doc, i, known) is not None
    article = _article(doc, i - 1)
    return article is not None and (fits or number >= 100 and article in ("a", "an"))


def _is_amount(doc: DocText, i: int) -> bool:
    """The 24 in "the valves 22 and 24 screws"."""
    if not doc.words[i].text[-1].isalnum() or i + 1 >= len(doc.words):
        return False
    following = doc.words[i + 1].text.strip(",.;:)")
    return _plural(following) and following not in ("was", "has", "as", "its")


def _next_in_list(doc: DocText, i: int, known: _Parts) -> int | None:
    """In "the valves 22, 24 and 26": from the 22 to the 24, and from the 24 to the 26."""
    at = i + 1
    joined = at < len(doc.words) and doc.words[at].text in _JOINED
    at += joined
    if at >= len(doc.words) or doc.sentence_of[at] != doc.sentence_of[i]:
        return None
    if not joined and not doc.words[i].text.endswith(","):
        return None
    number = _number(doc, at)
    return at if number and known.fits(number[1]) and not _is_amount(doc, at) else None


def _part_numbers(doc: DocText, start: int, end: int, known: _Parts) -> list[Skip]:
    out = []
    if doc.words[start].paragraph in known.lists:
        return out
    i = start
    while (i := i + 1) < end:
        pair = _pair(doc, i)
        if pair is None or not (pair in known.pairs or _named_once(doc, i, pair, known)):
            continue
        out.append(Skip("part_numbers", i, i + 1))
        while _plural(pair[0]) and (following := _next_in_list(doc, i, known)):
            out.append(Skip("part_numbers", i + 1, following + 1))
            i = following
    return out
