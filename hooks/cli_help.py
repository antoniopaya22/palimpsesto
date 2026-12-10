"""MkDocs hook: the help of each `palimpsesto` command, taken from the parser itself.

A line `<!-- cli-help: scan -->` in a page becomes the output of
`palimpsesto scan --help`, so the reference cannot drift from the code.
`<!-- cli-help -->` alone is the help of `palimpsesto` itself.
"""

from __future__ import annotations

import argparse
import os
import re
from typing import Any

_MARK = re.compile(r"^<!-- cli-help(?:: (?P<command>[a-z-]+))? -->$", re.MULTILINE)


def on_page_markdown(markdown: str, **_: Any) -> str:
    if "<!-- cli-help" not in markdown:
        return markdown
    return _MARK.sub(lambda m: _block(m.group("command")), markdown)


def _block(command: str | None) -> str:
    return "```text\n" + _help(command).rstrip() + "\n```"


def _help(command: str | None) -> str:
    # The same width wherever the site is built, and no colours (Python 3.14).
    os.environ["COLUMNS"] = "88"
    os.environ["NO_COLOR"] = "1"
    from palimpsesto.cli import _parser

    parser = _parser()
    if command is None:
        return parser.format_help()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction) and command in action.choices:
            return action.choices[command].format_help()
    raise KeyError(f"palimpsesto has no command {command!r}")
