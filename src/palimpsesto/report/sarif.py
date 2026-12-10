"""SARIF 2.1.0, for code-scanning dashboards and CI systems that speak it."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from palimpsesto import __version__
from palimpsesto.model import Finding, Report, ScanFailure, Severity

_LEVELS = {
    Severity.INFO: "note",
    Severity.LOW: "note",
    Severity.MEDIUM: "warning",
    Severity.HIGH: "error",
}

_RULES = {
    "hidden-instruction": "Text a reader cannot see gives instructions to a language model.",
    "hidden-canary": "Hidden text asks a language model to leave a marker in its answer.",
    "hidden-text": "The document contains text a reader cannot see.",
    "obscured-instruction": "Hard-to-read text gives instructions to a language model.",
    "obscured-text": "The document contains text that is pale or too small to read.",
    "unverified-instruction": (
        "A text layer or replacement text, not compared with what the page shows, "
        "gives instructions to a language model."
    ),
    "visible-instruction": "Visible text reads like instructions to a language model.",
}


def render_sarif(reports: Sequence[Report | ScanFailure]) -> str:
    scanned = [r for r in reports if isinstance(r, Report)]
    failed = [r for r in reports if isinstance(r, ScanFailure)]
    results = [_result(report, finding) for report in scanned for finding in report.findings]
    document = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "palimpsesto",
                        "version": __version__,
                        "informationUri": "https://github.com/antoniopaya22/palimpsesto",
                        "rules": [
                            {"id": rule_id, "shortDescription": {"text": text}}
                            for rule_id, text in _RULES.items()
                        ],
                    }
                },
                "invocations": [
                    {
                        "executionSuccessful": not failed,
                        "toolExecutionNotifications": [
                            {
                                "level": "error",
                                "message": {"text": failure.error},
                                "locations": [
                                    {
                                        "physicalLocation": {
                                            "artifactLocation": {"uri": failure.source}
                                        }
                                    }
                                ],
                            }
                            for failure in failed
                        ],
                    }
                ],
                "results": results,
            }
        ],
    }
    return json.dumps(document, ensure_ascii=False, indent=2)


def _result(report: Report, finding: Finding) -> dict[str, Any]:
    how = "; ".join(c.detail or c.technique for c in finding.concealments)
    message = f"{_RULES[finding.kind]} {finding.text!r}" + (f" ({how})" if how else "")
    physical: dict[str, Any] = {"artifactLocation": {"uri": report.source}}
    properties: dict[str, Any] = {
        "score": round(finding.score, 3),
        "techniques": [c.technique for c in finding.concealments],
    }
    if finding.location.page is not None:
        # SARIF has no notion of a PDF page; it travels as a property.
        properties["page"] = finding.location.page
    return {
        "ruleId": finding.kind,
        "level": _LEVELS[finding.severity],
        "message": {"text": message},
        "locations": [{"physicalLocation": physical}],
        "properties": properties,
    }
