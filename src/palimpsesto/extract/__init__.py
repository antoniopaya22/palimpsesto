"""Format readers.

An extractor takes the bytes of a document and returns its text as segments,
each one labelled with the reasons, if any, why a reader would not see it. That
is the whole contract: extractors know file formats and nothing about prompt
injection.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import PurePath

from palimpsesto.config import Config
from palimpsesto.extract.base import ExtractionError
from palimpsesto.model import Extraction

Extractor = Callable[[bytes, Config], Extraction]

_SUFFIXES = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".docm": "docx",
    ".html": "html",
    ".htm": "html",
    ".xhtml": "html",
    ".tex": "latex",
    ".ltx": "latex",
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "text",
}

FORMATS = tuple(sorted(set(_SUFFIXES.values())))
#: File extensions read as one of FORMATS, lower case with the dot.
SUFFIXES = frozenset(_SUFFIXES)


def detect_format(name: str, data: bytes) -> str:
    """Pick a format from the file's first bytes, falling back to its name."""
    head = data[:1024].lstrip()
    if data[:1024].find(b"%PDF-") != -1:
        return "pdf"
    suffix = PurePath(name).suffix.lower()
    if data[:4] == b"PK\x03\x04":
        if suffix in (".docx", ".docm", ""):
            return "docx"
        raise ExtractionError(f"unsupported zip-based format: {suffix or 'unknown'}")
    if suffix in _SUFFIXES:
        return _SUFFIXES[suffix]
    lowered = head[:256].lower()
    if lowered.startswith((b"<!doctype html", b"<html")):
        return "html"
    if b"\\documentclass" in data[:4096]:
        return "latex"
    if b"\x00" not in data[:4096]:
        return "text"
    raise ExtractionError(f"unsupported file type: {suffix or 'unknown'}")


def get_extractor(fmt: str) -> Extractor:
    # Imported on demand so that reading a text file does not load pdfium.
    if fmt == "pdf":
        from palimpsesto.extract import pdf

        return pdf.extract
    if fmt == "docx":
        from palimpsesto.extract import docx

        return docx.extract
    if fmt == "html":
        from palimpsesto.extract import html

        return html.extract
    if fmt == "latex":
        from palimpsesto.extract import latex

        return latex.extract
    if fmt in ("markdown", "text"):
        from palimpsesto.extract import plain

        return plain.extract_markdown if fmt == "markdown" else plain.extract_text
    raise ExtractionError(f"unsupported format: {fmt}")


__all__ = ["FORMATS", "ExtractionError", "detect_format", "get_extractor"]
