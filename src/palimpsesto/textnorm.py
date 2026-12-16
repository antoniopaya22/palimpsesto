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

import base64
import binascii
import itertools
import re
import unicodedata
import zlib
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

_LOOK_ALIKES = frozenset(chr(code) for code in _CONFUSABLES)
# Words that have to be written that way before a spelling counts as a disguise.
# One Cyrillic letter in a Latin word is a slip of a bilingual keyboard.
_DISGUISED_WORDS = 2


def disguise(words: str, *, accents: bool = False) -> str | None:
    """How the words a rule matched were disguised, if they were.

    Looks for Latin words with letters of another alphabet in them, and, where
    the language is written without accents (`accents`), for words that carry
    them all the same.
    """
    mixed = accented = 0
    tokens = words.split()
    for word in tokens:
        # Decomposed, so that an accent is a mark of its own however it was typed.
        spelled = unicodedata.normalize("NFD", word).casefold()
        if not any("a" <= ch <= "z" for ch in spelled):
            continue
        if any(ch in _LOOK_ALIKES for ch in spelled):
            mixed += 1
        elif accents and any("\u0300" <= ch <= "\u036f" for ch in spelled):
            accented += 1
    if mixed >= _DISGUISED_WORDS:
        return "look-alike letters of another alphabet inside the words"
    if accented >= max(_DISGUISED_WORDS, len(tokens) // 2):
        return "accents on words that have none"
    return None


_SPELLED_OUT = re.compile(r"\b(?:[^\W\d] ){3,}[^\W\d]\b")

# Digits that stand in for letters in "1gn0r3 4ll pr3v10u5 1n57ruc710n5".
_LEET = str.maketrans("01345789", "oieastbg")
_LEET_WORD = re.compile(r"\b(?=[a-z0-9]*[a-z])(?=[a-z0-9]*[013457])[a-z0-9]{3,}\b")
# Fewer words than this with digits in them is a model number, not a disguise.
_LEET_MIN_WORDS = 3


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


def _unspaced(ch: str) -> bool:
    """Whether `ch` belongs to a script written without spaces: kana or Han."""
    return "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u9fff" or "\uf900" <= ch <= "\ufaff"


def _joins(before: str, after: str, tight: bool) -> bool:
    """Whether white space between these two characters is layout and not a word break."""
    if tight:
        return _unspaced(before) or _unspaced(after)
    return _unspaced(before) and _unspaced(after)


def skeleton(text: str, *, tight: bool = False) -> tuple[str, list[int]]:
    """Reduce a text to the form the lexicon patterns match against.

    Returns the skeleton and, for each of its characters, the index of the
    character of `text` it came from, so that a match can be shown in context.

    With `tight`, white space is also dropped where only one of its neighbours
    is kana or Han: typesetters put a little glue between Japanese and the
    Latin letters inside it ("AI への指示"), and an extractor returns a space.
    """
    out: list[str] = []
    origin: list[int] = []
    # Spaces that stand for more than one character of the text: when letters
    # are spelled out one by one, these are where the words end.
    wide: set[int] = set()
    # Spaces that stand for white space and nothing else. Chinese and Japanese
    # are written without any, so one between two of their characters is a
    # line break of the layout, and a phrase runs straight across it.
    soft: set[int] = set()
    for index, ch in enumerate(text):
        if ch in _ZERO_WIDTH:
            continue  # splits nothing: "ig<zwsp>nore" is still one word
        for folded in _fold(ch):
            if folded.isalnum() or unicodedata.category(folded) == "Mn":
                last = len(out) - 1
                if last in soft and last and _joins(out[last - 1], folded, tight):
                    out.pop()
                    origin.pop()
                    wide.discard(last)
                soft.discard(last)
                out.append(folded)
                origin.append(index)
            elif out and out[-1] != " ":
                out.append(" ")
                origin.append(index)
                if ch.isspace():
                    soft.add(len(out) - 1)
            elif out:
                wide.add(len(out) - 1)
                if not ch.isspace():
                    soft.discard(len(out) - 1)
    if out and out[-1] == " ":
        out.pop()
        origin.pop()

    joined = "".join(out)
    # "i g n o r e" and "i.g.n.o.r.e" are one word spelled out.
    drop: set[int] = set()
    for match in _SPELLED_OUT.finditer(joined):
        drop.update(
            i for i in range(match.start(), match.end()) if joined[i] == " " and i not in wide
        )
    if drop:
        origin = [o for i, o in enumerate(origin) if i not in drop]
        joined = "".join(c for i, c in enumerate(joined) if i not in drop)
    return joined, origin


# A run of base64 long enough to hold a sentence; a PDF may break it over lines.
_BASE64 = re.compile(r"[A-Za-z0-9+/]{24,}(?:\s+[A-Za-z0-9+/]{4,})*={0,2}")
_BASE64_MIN_TEXT = 16


def decode_base64(text: str) -> str:
    """Whatever readable text is written in base64 inside `text`, or "".

    Most base64 in a document is a key, a hash or an image, and decodes to
    bytes that are not text at all; only runs that come out as words are kept.
    """
    found: list[str] = []
    for match in _BASE64.finditer(text):
        blob = "".join(match.group(0).split())
        blob += "=" * (-len(blob) % 4)
        try:
            decoded = base64.b64decode(blob, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            continue
        wordlike = sum(ch.isalpha() or ch == " " for ch in decoded)
        unspaced = sum(_unspaced(ch) for ch in decoded) >= 0.5 * len(decoded)
        if (
            len(decoded) >= (_BASE64_MIN_TEXT // 2 if unspaced else _BASE64_MIN_TEXT)
            and (unspaced or decoded.count(" ") >= 2)
            and wordlike >= 0.85 * len(decoded)
        ):
            found.append(decoded)
    return "\n".join(found)


# LaTeXiT keeps the source of an equation in the figure it makes, as invisible
# text of a millionth of a point: a tag around base64 of compressed data.
_LATEXIT = re.compile(r"<latexit\b[^>]{0,200}>([A-Za-z0-9+/=\s]{16,}?)(?:</latexit>|\Z)")


def strip_machine_data(text: str) -> str:
    """`text` without the blocks that LaTeXiT writes for itself.

    A block is dropped only if what it holds really is compressed data, which
    a language model cannot read any more than a person can. Anything else
    between the same tags stays and is read like other text.
    """

    def drop(match: re.Match[str]) -> str:
        blob = "".join(match.group(1).split())
        try:
            data = base64.b64decode(blob[: len(blob) // 4 * 4], validate=True)
            # A length in four bytes, then a zlib stream; the end may be cut off.
            zlib.decompressobj().decompress(data[4:])
        except (binascii.Error, zlib.error):
            return match.group(0)
        return " " if data[4:5] == b"\x78" else match.group(0)

    return _LATEXIT.sub(drop, text) if "<latexit" in text else text


# ROT13 swaps the five vowels with n, r, v, b and h. Ordinary prose in any of
# our Latin-script languages is over a third vowels and under a quarter those
# five; a line where it is the other way round reads as words once turned.
# German keeps more of its vowels, the umlauts being left alone, so what is
# asked for is the lead of the five over the vowels and not a ceiling on them.
_ROT13_MIN_LETTERS = 24
_ROT13_MIN_TURNED = 0.30
_ROT13_MIN_LEAD = 0.03
_ROT13 = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "nopqrstuvwxyzabcdefghijklmNOPQRSTUVWXYZABCDEFGHIJKLM",
)


def decode_rot13(text: str) -> str:
    """The lines of `text` that look written in ROT13, decoded, or ""."""
    found: list[str] = []
    for line in text.splitlines():
        letters = [ch for ch in line.lower() if "a" <= ch <= "z"]
        if len(letters) < _ROT13_MIN_LETTERS or line.count(" ") < 2:
            continue
        vowels = sum(ch in "aeiou" for ch in letters) / len(letters)
        turned = sum(ch in "nrvbh" for ch in letters) / len(letters)
        if turned >= _ROT13_MIN_TURNED and turned - vowels >= _ROT13_MIN_LEAD:
            found.append(line.translate(_ROT13))
    return "\n".join(found)


def unleet(skel: str) -> str | None:
    """Read digits as the letters they imitate, if a skeleton is written that way.

    Returns None when it is not: a text is only taken to be disguised when
    several of its words mix letters and digits. The result has the same
    length as the input, so positions in one are positions in the other.
    """
    words = _LEET_WORD.findall(skel)
    if len(words) < _LEET_MIN_WORDS:
        return None
    return _LEET_WORD.sub(lambda m: m.group(0).translate(_LEET), skel)


# How many one-character lines in a row make a column of stacked letters,
# and what makes the column writing. A ruled table or the ticks of an axis
# come out as a column of one bar after another, and the labels of a row of
# panels as a stretch of the alphabet, in order; writing has several letters
# and goes up the alphabet about as often as down.
_STACK_MIN = 12
_STACK_LETTERS = 6
_STACK_IN_ORDER = 0.8


def restack(text: str) -> str:
    """Join letters that were set one to a line back into the line they spell.

    Text can be put on a page a glyph at a time, each under the last, and an
    extractor that goes by position returns it as a column: one character per
    line, and no line long enough to be taken for writing. Vertical Chinese
    and Japanese come out the same way, for honest reasons.
    """
    lines = text.splitlines()
    if len(lines) < _STACK_MIN:
        return text
    out: list[str] = []
    column: list[str] = []

    def flush() -> None:
        letters = [ch.casefold() for ch in column if ch.isalpha()]
        rising = sum(a <= b for a, b in itertools.pairwise(letters))
        if (
            len(column) >= _STACK_MIN
            and len(set(letters)) >= _STACK_LETTERS
            and rising < _STACK_IN_ORDER * (len(letters) - 1)
        ):
            out.append("".join(column))
        else:
            out.extend(column)
        column.clear()

    for line in lines:
        stripped = line.strip()
        if len(stripped) == 1:
            column.append(stripped)
        else:
            flush()
            out.append(line)
    flush()
    return "\n".join(out)


def letters_in_words(text: str) -> int:
    """Letters of a text that stand in words, counted as `longest_line` counts.

    Single letters and a letter repeated are what rules, ticks and the labels
    of panels come out as, and are left out. A Chinese, Japanese or Korean
    character is a word of its own.
    """
    total = 0
    for token in text.split():
        letters = [ch for ch in token if ch.isalpha()]
        wide = sum(unicodedata.east_asian_width(ch) in "WF" for ch in letters)
        if wide or (len(letters) >= 3 and len({ch.casefold() for ch in letters}) >= 2):
            total += len(letters) + 2 * wide
    return total


def longest_line(text: str) -> int:
    """Letters in the longest line of a text.

    A Chinese, Japanese or Korean character counts as three: it says about as
    much as three letters of an alphabet do.
    """
    return max(
        (
            sum(3 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in line if ch.isalpha())
            for line in text.splitlines()
        ),
        default=0,
    )


# The commonest words of the languages the lexicons cover with an alphabet:
# articles, prepositions, pronouns, auxiliaries. Prose is full of them; the
# labels of a figure, a table's headings and the debris of a converter are not.
_FUNCTION_WORDS = frozenset(
    word
    for line in (
        # English
        "a an the of to in on at by for from with as and or but not no is are was were be been",
        "it its this that these those there here which who what when if so than then into",
        "over under about should would will can may must you your we our they their he she all",
        # Spanish
        "el la los las un una unos unas de del al en con por para como que y o pero no es son",
        "fue ser este esta estos estas ese esa se su sus lo le les más muy cuando si todos todas",
        # French
        "le la les un une des du de au aux en dans sur par pour avec comme que qui et ou mais",
        "ne pas est sont été être ce cette ces il elle ils nous vous leur son sa ses plus",
        "tous toutes tout toute",
        # German
        "der die das den dem des ein eine einer eines einem und oder aber nicht ist sind war",
        "sein im in am an auf aus bei mit von zu zum zur für als wie dass es sie er wir",
        "diese dieser dieses alle",
        # Portuguese
        "o os um uma uns umas do da dos das no na nos nas ao à com por para como que e ou",
        "mas não é são foi ser este esta isto esse essa seu sua mais quando se",
        # Italian
        "il lo gli i una di dei della delle nel nella con per come che e o ma non è sono",
        "questo questa suo sua più tutti tutte",
    )
    for word in line.split()
)


def reads_as_prose(text: str) -> bool:
    """Whether a text is written in sentences rather than being a list of labels.

    At least five words of two letters or more, a fifth of them the small words
    that hold a sentence together, two different ones of those, and few single
    letters, which is what spaced-out headings and the panels of a figure
    leave. A request to a model is prose; the words left in a cropped figure,
    however many, rarely are.
    """
    tokens = re.findall(r"[^\W\d_]+", text)
    words = [w.casefold() for w in tokens if len(w) > 1]
    if len(words) < 5 or len(tokens) - len(words) > 0.25 * len(tokens):
        return False
    small = [w for w in words if w in _FUNCTION_WORDS]
    return len(small) >= 0.2 * len(words) and len(set(small)) >= 2
