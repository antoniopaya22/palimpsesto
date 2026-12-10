"""Report writers. Each one turns a list of reports into a string.

The list may hold, besides reports, the documents that could not be scanned
(`ScanFailure`). The formats in STREAMS can also be written one document at a
time, as each is done, which is what a scan of thousands needs.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence

from palimpsesto.model import Report, ScanFailure
from palimpsesto.report.json_report import render_json, render_jsonl, stream_jsonl
from palimpsesto.report.sarif import render_sarif
from palimpsesto.report.text import render_text, stream_text

RENDERERS: dict[str, Callable[[Sequence[Report | ScanFailure]], str]] = {
    "text": render_text,
    "json": render_json,
    "jsonl": render_jsonl,
    "sarif": render_sarif,
}

STREAMS: dict[str, Callable[[Iterable[Report | ScanFailure]], Iterator[str]]] = {
    "text": stream_text,
    "jsonl": stream_jsonl,
}

__all__ = [
    "RENDERERS",
    "STREAMS",
    "render_json",
    "render_jsonl",
    "render_sarif",
    "render_text",
    "stream_jsonl",
    "stream_text",
]
