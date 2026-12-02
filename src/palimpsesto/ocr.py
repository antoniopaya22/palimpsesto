"""Optional second opinion on visibility: read the page the way an eye would.

The pixel test in `extract/pdf.py` knows whether text leaves ink. It does not
know whether the ink spells the same words: a font can map the codes of one
sentence to the glyphs of another, and /ActualText can replace what a run of
glyphs says. OCR closes that gap, at a price: it is slow, it needs language
packs, and it makes mistakes of its own, so by default it is only pointed at
text that already looks like an instruction.
"""

from __future__ import annotations

import shutil
import unicodedata
from typing import Any

from palimpsesto.config import OcrConfig
from palimpsesto.intent.base import DetectorUnavailable
from palimpsesto.textnorm import skeleton

# Language code of a lexicon -> Tesseract traineddata name.
_TESSERACT = {
    "en": "eng",
    "es": "spa",
    "pt": "por",
    "fr": "fra",
    "de": "deu",
    "it": "ita",
    "zh": "chi_sim",
    "ja": "jpn",
    "ca": "cat",
    "nl": "nld",
    "ko": "kor",
    "ru": "rus",
}

# Scripts other than Latin that a Tesseract language pack reads. A pack of
# this kind is only brought in for a page whose text has letters of its
# script, and it reads the page on its own, in a pass of its own: given
# Chinese together with half a dozen European languages, Tesseract reads
# small Chinese print as nothing at all.
_SCRIPTS: dict[str, frozenset[str]] = {
    "rus": frozenset({"CYRILLIC"}),
    "ukr": frozenset({"CYRILLIC"}),
    "bul": frozenset({"CYRILLIC"}),
    "srp": frozenset({"CYRILLIC"}),
    "ell": frozenset({"GREEK"}),
    "kor": frozenset({"HANGUL"}),
    "ara": frozenset({"ARABIC"}),
    "heb": frozenset({"HEBREW"}),
    "chi_sim": frozenset({"CJK"}),
    "chi_tra": frozenset({"CJK"}),
    "jpn": frozenset({"CJK", "HIRAGANA", "KATAKANA"}),
}
_KANA = frozenset({"HIRAGANA", "KATAKANA"})

# Scripts written without spaces. OCR breaks their lines into pieces of its
# own, so there are no words to look for: pairs of neighbouring characters
# are compared instead.
_UNSPACED = frozenset({"CJK", "HIRAGANA", "KATAKANA"})

# A page has a script when its text has at least this many letters of it.
_SCRIPT_LETTERS = 8

# Words this short are too easy to find by accident in a page of text.
_MIN_WORD = 4

# A piece of text in an unspaced script is only judged when it has this many
# pairs of characters: a pair is far weaker evidence than a word.
_MIN_PAIRS = 4

# A line is taken as not readable when it has at least this many words, or
# this many pairs, to go by and this share of them is nowhere on the page.
# All three are set high: OCR drops a word here and there, never most of a
# line of prose.
_LINE_WORDS = 4
_LINE_PAIRS = 8
_LINE_MISSING = 0.75


class PageReader:
    """OCR for the pages of one PDF, cached per page."""

    def __init__(self, config: OcrConfig, languages: list[str]) -> None:
        try:
            import pytesseract
        except ImportError as exc:
            raise DetectorUnavailable(
                "OCR needs the 'ocr' extra: pip install 'palimpsesto[ocr]'"
            ) from exc
        if shutil.which("tesseract") is None:
            raise DetectorUnavailable("OCR is enabled but the tesseract binary is not installed")
        self._tesseract: Any = pytesseract
        self._config = config
        self._languages = self._pick_languages(languages)

    def _pick_languages(self, languages: list[str]) -> list[str]:
        installed = set(self._tesseract.get_languages(config=""))
        if self._config.languages:
            wanted = list(self._config.languages)
        elif "all" in languages:
            wanted = [code for code in _TESSERACT.values() if code in installed]
        else:
            wanted = [_TESSERACT[code] for code in languages if code in _TESSERACT]
        usable = [code for code in wanted if code in installed]
        if not usable:
            raise DetectorUnavailable(
                "no Tesseract language pack available for "
                f"{', '.join(wanted) or 'the configured languages'} "
                f"(installed: {', '.join(sorted(installed - {'osd'}))})"
            )
        return usable

    def open(self, data: bytes) -> DocumentReader:
        return DocumentReader(self, data)

    def packs(self, scripts: set[str]) -> tuple[list[str], frozenset[str]]:
        """How to read a page: the packs for each pass, and the scripts they cover.

        `scripts` are the scripts the text of the page is written in.
        """
        return _packs_for(self._languages, scripts)

    def read(self, image: Any, languages: str) -> str:
        return str(self._tesseract.image_to_string(image, lang=languages))

    @property
    def scale(self) -> float:
        return self._config.dpi / 72.0


class DocumentReader:
    def __init__(self, reader: PageReader, data: bytes) -> None:
        import pypdfium2 as pdfium

        self._reader = reader
        self._document = pdfium.PdfDocument(data)
        self._words: dict[int, set[str]] = {}
        self._sideways: dict[int, set[str]] = {}
        self._packs: dict[int, tuple[list[str], frozenset[str]]] = {}

    def close(self) -> None:
        self._document.close()

    def missing(self, page: int, text: str) -> float | None:
        """Share of the words of `text` that OCR does not find on `page` (1-based).

        None when there is nothing to go by: no word long enough, or none in
        a script the installed language packs can read.
        """
        words, pairs = self._wanted(page, text)
        if not words and len(pairs) < _MIN_PAIRS:
            return None
        return _share_missing(words + pairs, self._page_words(page))

    def unreadable(self, page: int, line: str) -> bool:
        """Whether a line of text is absent from what OCR reads on `page` (1-based).

        Of the words, only those in unaccented Latin letters are compared, so
        that a line is never called unreadable for being in a language
        Tesseract has no data for, and only lines with several such words, or
        with a good run of Chinese or Japanese, are judged at all.
        """
        words, pairs = self._wanted(page, line)
        words = [w for w in words if w.isascii()]
        if len(words) < _LINE_WORDS and len(pairs) < _LINE_PAIRS:
            return False
        wanted = words + pairs
        seen = self._page_words(page)
        if _share_missing(wanted, seen) < _LINE_MISSING:
            return False
        # Tesseract reads one direction at a time. Before calling the line
        # unreadable, turn the page: axis labels and margin stamps run sideways.
        return _share_missing(wanted, seen | self._sideways_words(page)) >= _LINE_MISSING

    def _wanted(self, page: int, text: str) -> tuple[list[str], list[str]]:
        """The words and the character pairs of `text` that OCR could find on `page`."""
        readable = self._page_packs(page)[1]
        words: list[str] = []
        pairs: list[str] = []
        for token in skeleton(text)[0].split():
            scripts = {_script(c) for c in token if c.isalpha()}
            if not scripts or not scripts <= readable:
                continue
            if scripts & _UNSPACED:
                pairs += _pairs(token)
            elif len(token) >= _MIN_WORD:
                words.append(token)
        return words, pairs

    def _page_packs(self, page: int) -> tuple[list[str], frozenset[str]]:
        if page not in self._packs:
            pdf_page = self._document[page - 1]
            try:
                textpage = pdf_page.get_textpage()
                try:
                    text = textpage.get_text_range()
                finally:
                    textpage.close()
            finally:
                pdf_page.close()
            letters: dict[str, int] = {}
            for ch in text:
                if ch.isalpha():
                    script = _script(ch)
                    letters[script] = letters.get(script, 0) + 1
            scripts = {script for script, count in letters.items() if count >= _SCRIPT_LETTERS}
            self._packs[page] = self._reader.packs(scripts)
        return self._packs[page]

    def _page_words(self, page: int) -> set[str]:
        if page not in self._words:
            self._words[page] = self._read(page, 0)
        return self._words[page]

    def _sideways_words(self, page: int) -> set[str]:
        if page not in self._sideways:
            self._sideways[page] = self._read(page, 90) | self._read(page, 270)
        return self._sideways[page]

    def _read(self, page: int, turned: int) -> set[str]:
        passes, scripts = self._page_packs(page)
        pdf_page = self._document[page - 1]
        try:
            image = pdf_page.render(
                scale=self._reader.scale, rotation=turned, may_draw_forms=False
            ).to_pil()
        finally:
            pdf_page.close()
        seen: set[str] = set()
        for packs in passes:
            read = self._reader.read(image, packs)
            seen.update(skeleton(read)[0].split())
            if scripts & _UNSPACED:
                # Tesseract puts spaces between ideographs as it pleases.
                for line in read.splitlines():
                    for token in skeleton("".join(line.split()))[0].split():
                        seen.update(_pairs(token))
        return seen


def _packs_for(languages: list[str], scripts: set[str]) -> tuple[list[str], frozenset[str]]:
    passes: list[str] = []
    covered = {"LATIN"}
    # Kana settle whether ideographs are to be read as Japanese or as Chinese.
    japanese = bool(_KANA & scripts) and "jpn" in languages
    for code in languages:
        reads = _SCRIPTS.get(code)
        if reads is None or not reads & scripts:
            continue
        if "CJK" in reads and (code == "jpn") != japanese:
            continue
        passes.append(code)
        covered |= reads
    latin = "+".join(code for code in languages if code not in _SCRIPTS)
    if latin and ("LATIN" in scripts or not passes):
        passes.insert(0, latin)
    return passes, frozenset(covered)


def _script(ch: str) -> str:
    """Rough name of the script of a letter, from its Unicode name."""
    return unicodedata.name(ch, "").split(" ")[0].split("-")[0]


def _pairs(token: str) -> list[str]:
    """Neighbouring pairs within each run of an unspaced script."""
    pairs: list[str] = []
    previous = ""
    for ch in token:
        current = ch if _script(ch) in _UNSPACED else ""
        if previous and current:
            pairs.append(previous + current)
        previous = current
    return pairs


def _share_missing(wanted: list[str], seen: set[str]) -> float:
    return sum(1 for unit in wanted if unit not in seen) / len(wanted)
