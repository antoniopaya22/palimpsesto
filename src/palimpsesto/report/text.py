from __future__ import annotations

import textwrap
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence

from palimpsesto.model import Finding, Report, ScanFailure

_TITLES = {
    "hidden-instruction": "hidden instruction",
    "hidden-canary": "hidden canary",
    "hidden-text": "hidden text",
    "obscured-instruction": "hard-to-read instruction",
    "obscured-text": "hard-to-read text",
    "unverified-instruction": "instruction in text that was not checked against the page",
    "visible-instruction": "instruction in plain sight",
}
_INDENT = " " * 10
_QUOTE_LIMIT = 300


def render_text(reports: Sequence[Report | ScanFailure]) -> str:
    return "\n\n".join(_one(report) for report in reports)


def stream_text(reports: Iterable[Report | ScanFailure]) -> Iterator[str]:
    """The text of `render_text`, one document at a time, each with its line end."""
    for index, report in enumerate(reports):
        yield ("\n" if index else "") + _one(report) + "\n"


def _one(report: Report | ScanFailure) -> str:
    if isinstance(report, ScanFailure):
        return f"{report.source}: ERROR\n  {report.error}"
    counts = Counter(f.severity.name.lower() for f in report.findings)
    tally = ", ".join(f"{n} {name}" for name, n in counts.items())
    head = f"{report.source}: {report.verdict.upper()}"
    lines = [f"{head} ({tally})" if tally else head]
    for finding in report.findings:
        lines.extend(_finding(finding))
    lines.extend(f"  warning: {warning}" for warning in report.warnings)
    return "\n".join(lines)


def _finding(finding: Finding) -> list[str]:
    title = _TITLES.get(finding.kind, finding.kind)
    lines = [f"  {finding.severity.name.lower():<7} {title}, {finding.location.describe()}"]
    for concealment in finding.concealments:
        lines.append(f"{_INDENT}{concealment.technique}: {concealment.detail}")
    quote = finding.text if len(finding.text) <= _QUOTE_LIMIT else finding.text[:_QUOTE_LIMIT] + "…"
    lines.extend(
        textwrap.wrap(
            f"“{quote}”", width=96, initial_indent=_INDENT, subsequent_indent=_INDENT + " "
        )
    )
    if finding.signals:
        evidence = ", ".join(f"{s.rule or s.detector} ({s.score:.2f})" for s in finding.signals[:6])
        lines.append(f"{_INDENT}matched: {evidence}")
    return lines
