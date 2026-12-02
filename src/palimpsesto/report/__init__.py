"""Report writers. Each one turns a list of reports into a string."""

from __future__ import annotations

from collections.abc import Callable

from palimpsesto.model import Report
from palimpsesto.report.json_report import render_json
from palimpsesto.report.sarif import render_sarif
from palimpsesto.report.text import render_text

RENDERERS: dict[str, Callable[[list[Report]], str]] = {
    "text": render_text,
    "json": render_json,
    "sarif": render_sarif,
}

__all__ = ["RENDERERS", "render_json", "render_sarif", "render_text"]
