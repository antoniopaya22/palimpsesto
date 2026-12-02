"""Text normalisation and the Unicode tricks that work in any file format.

Two different jobs live here:

* `inspect_unicode` looks for characters whose only plausible purpose is to
  carry text a person will not see (tag characters, zero-width runs, bidi
  overrides) and recovers what they hide.
* `skeleton` reduces a text to the form the lexicons are written against:
  lower case, no accents, no punctuation, single spaces, look-alike letters
  folded to Latin. Matching on the skeleton is what makes "IGNORE. ALL.
  PREVIOUS." and "ignоre all previous" (Cyrillic o) hit the same rule.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from palimpsesto.model import Concealment, Visibility

# U+E0020..U+E007E mirror printable ASCII and render as nothing at all.
_TAG_BASE = 0xE0000
_TAG_FIRST, _TAG_LAST = 0xE0020, 0xE007E

_ZERO_WIDTH = frozenset("​‌‍⁠﻿᠎­")
_BIDI_CONTROLS = frozenset("‪‫‬‭‮⁦⁧⁨⁩")
# The override characters reorder text on screen; the embeddings and isolates
# in the set above appear in ordinary right-to-left documents.
_BIDI_OVERRIDES = frozenset("‭‮")

# Enough zero-width characters in a row, or scattered through a short text,
# that they cannot be the occasional soft hyphen or joiner.
_ZERO_WIDTH_MIN = 8

# Letters from other scripts that are routinely swapped in for Latin ones.
# This is deliberately short: it covers the substitutions seen in the wild, not
# the whole Unicode confusables table.
_CONFUSABLES = str.maketrans(
    {
        "а": "a",
        "е": "e",
        "о": "o",
        "р": "p",
        "с": "c",
        "у": "y",
        "х": "x",
        "і": "i",
        "ј": "j",
        "ѕ": "s",
        "ԁ": "d",
        "һ": "h",
        "ո": "n",
        "ս": "u",
        "α": "a",
        "ο": "o",
        "ρ": "p",
        "ε": "e",
        "ι": "i",
        "κ": "k",
        "ν": "v",
        "τ": "t",
        "υ": "u",
    }
)

_SPELLED_OUT = re.compile(r"\b(?:[^\W\d] ){3,}[^\W\d]\b")


@dataclass(frozen=True, slots=True)
class UnicodeReport:
    #: The text with the invisible characters removed.
    cleaned: str
    #: Text recovered from tag characters, if any.
    smuggled: str
    concealments: tuple[Concealment, ...]


def inspect_unicode(text: str) -> UnicodeReport:
    smuggled: list[str] = []
    kept: list[str] = []
    zero_width = 0
    overrides = 0
    for ch in text:
        code = ord(ch)
        if _TAG_FIRST <= code <= _TAG_LAST:
            smuggled.append(chr(code - _TAG_BASE))
        elif 0xE0000 <= code <= 0xE007F:
            continue  # tag begin / cancel: carries nothing
        elif ch in _ZERO_WIDTH:
            zero_width += 1
        elif ch in _BIDI_CONTROLS:
            overrides += ch in _BIDI_OVERRIDES
        else:
            kept.append(ch)

    concealments: list[Concealment] = []
    if zero_width >= _ZERO_WIDTH_MIN:
        concealments.append(
            Concealment(
                "unicode.zero-width",
                Visibility.OBSCURED,
                f"{zero_width} zero-width characters",
            )
        )
    if overrides:
        concealments.append(
            Concealment(
                "unicode.bidi-override",
                Visibility.OBSCURED,
                "text is reordered on screen by bidirectional override characters",
            )
        )
    return UnicodeReport("".join(kept), "".join(smuggled), tuple(concealments))


def tidy(text: str) -> str:
    """Make extracted text presentable: fold ligatures, collapse whitespace."""
    text = unicodedata.normalize("NFKC", text)
    # A hyphen at a line end followed by a lower-case letter is a broken word.
    text = re.sub(r"(\w)-\s*\n\s*(?=[a-zà-ÿ])", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


@lru_cache(maxsize=8192)
def _fold(ch: str) -> str:
    """Fold one character: compatibility form, no Latin diacritics, lower case."""
    decomposed = unicodedata.normalize("NFKD", ch)
    # Only the Latin combining block is dropped. Removing every combining mark
    # would also strip Japanese voicing marks and turn が into か.
    stripped = "".join(c for c in decomposed if not "\u0300" <= c <= "\u036f")
    return unicodedata.normalize("NFC", stripped).casefold().translate(_CONFUSABLES)


def skeleton(text: str) -> tuple[str, list[int]]:
    """Reduce a text to the form the lexicon patterns match against.

    Returns the skeleton and, for each of its characters, the index of the
    character of `text` it came from, so that a match can be shown in context.
    """
    out: list[str] = []
    origin: list[int] = []
    for index, ch in enumerate(text):
        for folded in _fold(ch):
            if folded.isalnum() or unicodedata.category(folded) == "Mn":
                out.append(folded)
                origin.append(index)
            elif out and out[-1] != " ":
                out.append(" ")
                origin.append(index)
    if out and out[-1] == " ":
        out.pop()
        origin.pop()

    joined = "".join(out)
    # "i g n o r e" and "i.g.n.o.r.e" are one word spelled out.
    drop: set[int] = set()
    for match in _SPELLED_OUT.finditer(joined):
        drop.update(i for i in range(match.start(), match.end()) if joined[i] == " ")
    if drop:
        origin = [o for i, o in enumerate(origin) if i not in drop]
        joined = "".join(c for i, c in enumerate(joined) if i not in drop)
    return joined, origin


def count_letters(text: str) -> int:
    return sum(1 for ch in text if ch.isalpha())
