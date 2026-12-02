"""Prompt injection detector for documents."""

__version__ = "0.1.0"

from palimpsesto.config import Config, ConfigError, load_config
from palimpsesto.extract import ExtractionError
from palimpsesto.model import Finding, Report, Severity, Visibility
from palimpsesto.pipeline import Scanner, scan, scan_bytes

__all__ = [
    "Config",
    "ConfigError",
    "ExtractionError",
    "Finding",
    "Report",
    "Scanner",
    "Severity",
    "Visibility",
    "__version__",
    "load_config",
    "scan",
    "scan_bytes",
]
