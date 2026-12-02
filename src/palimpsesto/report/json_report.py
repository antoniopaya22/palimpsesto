from __future__ import annotations

import json

from palimpsesto.model import Report


def render_json(reports: list[Report]) -> str:
    """One report as an object, several as an array.

    The shape of the object is described in docs/report-format.md and versioned
    by its `schema` field.
    """
    payload = [r.to_dict() for r in reports]
    return json.dumps(payload[0] if len(payload) == 1 else payload, ensure_ascii=False, indent=2)
