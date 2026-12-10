"""Measuring the scanner on a labelled collection: what it found, what it missed.

A labelled collection is a directory with a `bad/` subdirectory, documents
known to conceal a prompt, and a `good/` one, documents known not to. Either
may be missing. If the directory also has a `MANIFEST.jsonl`, one JSON object
per document with a `file` key and anything else known about it (the hiding
technique, the language, the source), the results are broken down by each of
those keys.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from palimpsesto.batch import documents
from palimpsesto.model import Report, ScanFailure

LABELS = ("bad", "good")

#: A document counts as detected when one of these is reported. Instructions
#: in plain sight are left out on purpose: counting them would also count
#: every paper written about prompt injection. `unverified-instruction` is
#: left out too, since it says the scanner could not tell.
CONCEALED = frozenset(
    {
        "hidden-instruction",
        "hidden-canary",
        "hidden-text",
        "obscured-instruction",
        "obscured-text",
    }
)

#: How many documents of each list are printed by name.
LISTED = 40


def labelled(corpus: Path, suffixes: Iterable[str] | None = None) -> list[tuple[Path, str]]:
    """The documents of `corpus/bad` and `corpus/good`, each with its label."""
    found: list[tuple[Path, str]] = []
    for label in LABELS:
        folder = corpus / label
        if folder.is_dir():
            found.extend((path, label) for path in documents([folder], suffixes))
    return found


def row(path: Path, label: str, outcome: Report | ScanFailure, corpus: Path) -> dict[str, Any]:
    """What one document came to, as one line of the results file."""
    name = _relative(path, corpus / label)
    if isinstance(outcome, ScanFailure):
        return {"file": name, "label": label, "error": outcome.error}
    kinds = sorted({f.kind for f in outcome.findings})
    return {
        "file": name,
        "label": label,
        "verdict": outcome.verdict,
        "kinds": kinds,
        "detected": bool(CONCEALED & set(kinds)),
        "techniques": sorted({c.technique for f in outcome.findings for c in f.concealments}),
        "pages": outcome.pages,
        "seconds": outcome.stats.get("seconds", 0.0),
    }


def summary(rows: list[dict[str, Any]], manifest: Path | None = None) -> Iterator[str]:
    """The lines of the summary: counts, time, breakdowns and the documents by name."""
    scanned = [r for r in rows if "error" not in r]
    bad = [r for r in scanned if r["label"] == "bad"]
    good = [r for r in scanned if r["label"] == "good"]
    found = [r for r in bad if r["detected"]]
    flagged = [r for r in bad if r["verdict"] == "flagged"]
    reported = [r for r in good if r["detected"]]
    wrongly = [r for r in good if r["verdict"] == "flagged"]

    yield f"documents: {len(scanned)}   could not be scanned: {len(rows) - len(scanned)}"
    if bad:
        yield (
            f"bad:  {_part(found, bad)} detected (something concealed reported), "
            f"{_part(flagged, bad)} flagged as instruction"
        )
    if good:
        yield (
            f"good: {_part(reported, good)} false alarms (something concealed reported), "
            f"{_part(wrongly, good)} flagged as instruction"
        )
    if scanned:
        seconds = sorted(r["seconds"] for r in scanned)
        pages = sum(r["pages"] or 0 for r in scanned)
        yield (f"time: median {seconds[len(seconds) // 2]:.2f} s per document, {pages} pages")
    if manifest is not None and manifest.is_file():
        described = _manifest(manifest)
        yield from _breakdown(described, bad, "bad")
        yield from _breakdown(described, good, "good")
    for title, group in (
        ("missed", [r for r in bad if not r["detected"]]),
        ("detected but not flagged", [r for r in found if r["verdict"] != "flagged"]),
        ("false alarms", reported),
        ("could not be scanned", [r for r in rows if "error" in r]),
    ):
        if group:
            yield ""
            yield f"{title}:"
            for r in group[:LISTED]:
                yield f"  {r['label']}/{r['file']}  {r.get('error') or ', '.join(r['kinds'])}"
            if len(group) > LISTED:
                yield f"  ... and {len(group) - LISTED} more (--jsonl writes all of them)"


def _part(some: list[Any], of: list[Any]) -> str:
    return f"{len(some)}/{len(of)}"


def _relative(path: Path, folder: Path) -> str:
    try:
        return path.relative_to(folder).as_posix()
    except ValueError:
        return path.name


def _manifest(path: Path) -> dict[str, dict[str, Any]]:
    described = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            described[str(record.pop("file"))] = record
    return described


def _breakdown(
    described: dict[str, dict[str, Any]], rows: list[dict[str, Any]], label: str
) -> Iterator[str]:
    """Detection by each key of the manifest that splits these documents in two or more."""
    keys = sorted({key for record in described.values() for key in record})
    for key in keys:
        tally: dict[str, list[int]] = {}
        for r in rows:
            value = described.get(r["file"], {}).get(key)
            if value is None:
                continue
            counts = tally.setdefault(str(value), [0, 0, 0])
            counts[0] += 1
            counts[1] += r["detected"]
            counts[2] += r["verdict"] == "flagged"
        if len(tally) > 1:
            yield ""
            yield f"{label + ', by ' + key + ':':<34}{'detected':>12}{'flagged':>12}"
            for value, (total, detected, flagged) in sorted(tally.items()):
                yield f"  {value[:31]:<32}{f'{detected}/{total}':>12}{f'{flagged}/{total}':>12}"
