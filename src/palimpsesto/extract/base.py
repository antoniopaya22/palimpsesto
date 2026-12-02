"""What every extractor shares."""

from __future__ import annotations


class ExtractionError(Exception):
    """The document could not be read. The message is safe to show to the user."""
