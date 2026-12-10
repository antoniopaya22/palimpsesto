from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Sequence

from palimpsesto.model import Report, ScanFailure


def render_json(reports: Sequence[Report | ScanFailure]) -> str:
    """One report as an object, several as an array.

    The shape of the object is described in docs/reports.md and versioned by
    its `schema` field. A document that could not be scanned is an object with
    `verdict` set to `error` and the reason in `error`.
    """
    payload = [r.to_dict() for r in reports]
    return json.dumps(payload[0] if len(payload) == 1 else payload, ensure_ascii=False, indent=2)


def render_jsonl(reports: Sequence[Report | ScanFailure]) -> str:
    """One report per line, the same objects as `render_json`."""
    return "".join(stream_jsonl(reports)).rstrip("\n")


def stream_jsonl(reports: Iterable[Report | ScanFailure]) -> Iterator[str]:
    for report in reports:
        yield json.dumps(report.to_dict(), ensure_ascii=False) + "\n"
