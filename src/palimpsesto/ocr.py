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

# Scripts other than Latin that a Tesseract language pack reads. Chinese and
# Japanese are left out on purpose: they are written without spaces, OCR
# breaks them into pieces of its own, and no word of ours would ever be found.
_SCRIPTS = {
    "rus": "CYRILLIC",
    "ukr": "CYRILLIC",
    "bul": "CYRILLIC",
    "srp": "CYRILLIC",
    "ell": "GREEK",
    "kor": "HANGUL",
    "ara": "ARABIC",
    "heb": "HEBREW",
}

# Words this short are too easy to find by accident in a page of text.
_MIN_WORD = 4

# A line is taken as not readable when it has at least this many words to go
# by and this share of them is nowhere on the page. Both are set high: OCR
# drops a word here and there, never most of a line of prose.
_LINE_WORDS = 4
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
        self.scripts = {"LATIN"} | {
            _SCRIPTS[code] for code in self._languages.split("+") if code in _SCRIPTS
        }

    def _pick_languages(self, languages: list[str]) -> str:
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
        return "+".join(usable)

    def open(self, data: bytes) -> DocumentReader:
        return DocumentReader(self, data)

    def read(self, image: Any) -> str:
        return str(self._tesseract.image_to_string(image, lang=self._languages))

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

    def close(self) -> None:
        self._document.close()

    def missing(self, page: int, text: str) -> float | None:
        """Share of the words of `text` that OCR does not find on `page` (1-based).

        None when there is nothing to go by: no word long enough, or none in
        a script the installed language packs can read.
        """
        wanted = [w for w in skeleton(text)[0].split() if len(w) >= _MIN_WORD and self._reads(w)]
        if not wanted:
            return None
        return _share_missing(wanted, self._page_words(page))

    def _reads(self, word: str) -> bool:
        letters = [c for c in word if c.isalpha()]
        return bool(letters) and all(
            unicodedata.name(c, "").split(" ")[0] in self._reader.scripts for c in letters
        )

    def unreadable(self, page: int, line: str) -> bool:
        """Whether a line of text is absent from what OCR reads on `page` (1-based).

        Only words in Latin letters are compared, so that a line is never
        called unreadable for being in a script Tesseract has no data for,
        and only lines with several such words are judged at all.
        """
        wanted = [
            w
            for w in skeleton(line)[0].split()
            if len(w) >= _MIN_WORD and w.isascii() and w.isalpha()
        ]
        if len(wanted) < _LINE_WORDS:
            return False
        seen = self._page_words(page)
        if _share_missing(wanted, seen) < _LINE_MISSING:
            return False
        # Tesseract reads one direction at a time. Before calling the line
        # unreadable, turn the page: axis labels and margin stamps run sideways.
        return _share_missing(wanted, seen | self._sideways_words(page)) >= _LINE_MISSING

    def _page_words(self, page: int) -> set[str]:
        if page not in self._words:
            self._words[page] = self._read(page, 0)
        return self._words[page]

    def _sideways_words(self, page: int) -> set[str]:
        if page not in self._sideways:
            self._sideways[page] = self._read(page, 90) | self._read(page, 270)
        return self._sideways[page]

    def _read(self, page: int, turned: int) -> set[str]:
        pdf_page = self._document[page - 1]
        try:
            image = pdf_page.render(
                scale=self._reader.scale, rotation=turned, may_draw_forms=False
            ).to_pil()
        finally:
            pdf_page.close()
        return set(skeleton(self._reader.read(image))[0].split())


def _share_missing(wanted: list[str], seen: set[str]) -> float:
    return sum(1 for word in wanted if word not in seen) / len(wanted)
