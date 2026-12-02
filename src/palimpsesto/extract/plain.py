"""Plain text and Markdown.

There is no formatting to hide behind in a text file, so everything is visible
except what sits in a comment. The Unicode checks that matter most for these
formats (tag characters, zero-width runs) are applied to every format further
down the pipeline, not here.
"""

from __future__ import annotations

import codecs
import re

from palimpsesto.config import Config
from palimpsesto.model import Concealment, Extraction, Location, Segment, Visibility

_HTML_COMMENT = re.compile(r"<!--(.*?)-->", re.DOTALL)
_BOMS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


def decode(data: bytes) -> str:
    for bom, encoding in _BOMS:
        if data.startswith(bom):
            return data.decode(encoding, "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        # Every byte is valid Latin-1, so this cannot fail; accents may come
        # out wrong, which the lexicons do not care about.
        return data.decode("latin-1")


def extract_text(data: bytes, config: Config) -> Extraction:
    text = decode(data)
    segments = [Segment(text)] if text.strip() else []
    return Extraction(format="text", segments=segments)


def extract_markdown(data: bytes, config: Config) -> Extraction:
    text = decode(data)
    comment = Concealment("markdown.comment", Visibility.OUT_OF_BAND, "HTML comment")
    segments = [
        Segment(
            found.group(1),
            Location("comment", ref=f"line {_line(text, found.start())}"),
            (comment,),
        )
        for found in _HTML_COMMENT.finditer(text)
        if found.group(1).strip()
    ]
    body = _HTML_COMMENT.sub(" ", text)
    if body.strip():
        segments.insert(0, Segment(body))
    return Extraction(format="markdown", segments=segments)


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1
