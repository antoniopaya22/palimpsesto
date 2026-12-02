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

# Words this short are too easy to find by accident in a page of text.
_MIN_WORD = 4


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

    def close(self) -> None:
        self._document.close()

    def missing(self, page: int, text: str) -> float:
        """Share of the words of `text` that OCR does not find on `page` (1-based)."""
        wanted = [w for w in skeleton(text)[0].split() if len(w) >= _MIN_WORD]
        if not wanted:
            return 0.0
        seen = self._page_words(page)
        return sum(1 for word in wanted if word not in seen) / len(wanted)

    def _page_words(self, page: int) -> set[str]:
        if page not in self._words:
            pdf_page = self._document[page - 1]
            try:
                image = pdf_page.render(scale=self._reader.scale, may_draw_forms=False).to_pil()
            finally:
                pdf_page.close()
            self._words[page] = set(skeleton(self._reader.read(image))[0].split())
        return self._words[page]
