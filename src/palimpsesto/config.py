"""Configuration: defaults, profiles and the TOML file.

Settings are resolved in this order, later ones winning:

    built-in defaults -> profile -> config file -> explicit overrides (CLI flags)

A profile is nothing more than a named set of overrides, so anything a profile
does can also be written out by hand in the config file.
"""

from __future__ import annotations

import copy
import dataclasses
import os
import tomllib
import types
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from palimpsesto.model import Severity

CONFIG_ENV = "PALIMPSESTO_CONFIG"
CONFIG_FILENAME = "palimpsesto.toml"

DETECTORS = ("lexicon", "classifier", "llm")


class ConfigError(ValueError):
    """The configuration is invalid. The message is meant to be shown to the user."""


@dataclass(slots=True)
class VisibilityConfig:
    """Where the line between visible, hard to read and hidden is drawn.

    These apply to every format that carries the information: PDF, DOCX, HTML.
    """

    #: Below this size, in points, nobody reads the text.
    min_font_size: float = 1.5
    #: Below this size the text is legible only by zooming in.
    small_font_size: float = 4.0
    #: Smallest difference in any colour channel (0-255) between text and its
    #: background for the text to count as visible at all. On a white page 24
    #: is a contrast ratio of 1.24 to 1.
    min_contrast: int = 24
    #: Smallest difference for the text to count as legible. On a white page
    #: 107 is a contrast ratio of 3 to 1, the least that WCAG 2.2 accepts for
    #: large text.
    legible_contrast: int = 107


@dataclass(slots=True)
class PdfConfig:
    #: Render every page with and without its text to see which text leaves ink.
    #: Turning this off leaves only the checks on text attributes (render mode,
    #: font size, position, fill colour against a white page).
    render: bool = True
    #: Pixels per PDF point for those renders. 1.5 is about 108 dpi.
    render_scale: float = 1.5
    annotations: bool = True
    metadata: bool = True


@dataclass(slots=True)
class OcrConfig:
    enabled: bool = False
    #: Tesseract language codes. Empty means: derive them from `languages`.
    languages: list[str] = field(default_factory=list)
    #: "suspicious" checks only visible text that already looks like an
    #: instruction; "all" checks every visible paragraph and is much slower.
    scope: str = "suspicious"
    dpi: int = 200
    #: Call the Tesseract library in this process instead of the command,
    #: when the library is there and of the same version.
    library: bool = True
    #: Pages read side by side with `scope = "all"`. 0: one per processor, up to four.
    workers: int = 0


@dataclass(slots=True)
class ClassifierConfig:
    #: Any Hugging Face text-classification model, by name or local path.
    model: str = "Horizon-Labs/prompt-injection-guard-small"
    device: str = "cpu"
    #: Labels of that model that mean "this is an injection".
    positive_labels: list[str] = field(
        default_factory=lambda: ["INJECTION", "MALICIOUS", "JAILBREAK", "LABEL_1"]
    )
    #: Score from which the model's opinion counts at all. Models of this kind
    #: give middling scores to a good deal of ordinary text; on our samples
    #: nearly all of what scored under 0.9 was that.
    threshold: float = 0.9
    #: Long texts are cut into overlapping windows of this many words.
    window_words: int = 120
    #: What the classifier is shown. "reported" is concealed text that would be
    #: reported anyway, as hidden text: the model then only decides which of
    #: those reports is an instruction, and adds no document to the ones marked.
    #: "hidden" is every concealed fragment, metadata and debris included, and
    #: "all" the visible text as well; both raise more alarms.
    scope: str = "reported"


@dataclass(slots=True)
class LlmConfig:
    #: Base URL of an OpenAI-compatible API (Ollama, vLLM, llama.cpp, a hosted one).
    base_url: str = "http://localhost:11434/v1"
    model: str = ""
    #: Name of the environment variable holding the API key, if one is needed.
    api_key_env: str = "PALIMPSESTO_LLM_API_KEY"
    timeout: float = 60.0
    #: As for the classifier.
    scope: str = "hidden"
    #: Longer texts are truncated before being sent.
    max_chars: int = 4000


@dataclass(slots=True)
class IntentConfig:
    detectors: list[str] = field(default_factory=lambda: ["lexicon"])
    #: Also look for instructions in text the reader can see.
    scan_visible: bool = True
    #: Score from which concealed text counts as an instruction.
    hidden_threshold: float = 0.4
    #: Same for visible text. Set so that no single phrase short of an outright
    #: "ignore the previous instructions" is enough: ordinary prose is full of
    #: sentences that look like one steering rule, and papers quote prompts.
    visible_threshold: float = 0.85
    #: Extra lexicon files or directories, loaded after the bundled ones.
    lexicon_paths: list[str] = field(default_factory=list)
    classifier: ClassifierConfig = field(default_factory=ClassifierConfig)
    llm: LlmConfig = field(default_factory=LlmConfig)


@dataclass(slots=True)
class ReportConfig:
    #: A document is "flagged" when it has a finding at or above this severity.
    fail_on: str = "high"
    #: Findings below this severity are listed but leave the verdict at "clean".
    review_on: str = "medium"
    #: Severity of hidden text that does not look like an instruction.
    #: "off" stops reporting it.
    hidden_text: str = "medium"
    #: Severity of text that is on the page but pale or minute and does not
    #: look like an instruction. "off", the default, does not report it:
    #: watermarks and the small print of figures are of this kind.
    obscured_text: str = "off"
    #: Hidden text needs a line with at least this many letters to be worth a
    #: finding by itself. Less than that is debris: the axis labels of a cropped
    #: figure, stray characters left by a converter. A Chinese, Japanese or
    #: Korean character counts as three letters. Outside PDF, where a line break
    #: says nothing about layout, the whole text counts as one line. Short lines
    #: that together make sentences count together: a request cut into pieces is
    #: still a request.
    min_hidden_letters: int = 24
    #: Hidden text that is also printed in plain sight, as slide overlays and
    #: draft pages left under the typeset one are, is not reported unless it
    #: reads like an instruction. Switch off to have it reported.
    drop_repeated: bool = True
    #: Findings quote at most this many characters of the offending text.
    excerpt_chars: int = 400


@dataclass(slots=True)
class LimitsConfig:
    max_file_mb: int = 50
    max_pages: int = 500


@dataclass(slots=True)
class Config:
    """Every setting, grouped as in `palimpsesto.toml`. Build it with `load_config`."""

    profile: str = "standard"
    #: Language codes of the lexicons to load, or ["all"] for every bundled one.
    languages: list[str] = field(default_factory=lambda: ["all"])
    visibility: VisibilityConfig = field(default_factory=VisibilityConfig)
    pdf: PdfConfig = field(default_factory=PdfConfig)
    ocr: OcrConfig = field(default_factory=OcrConfig)
    intent: IntentConfig = field(default_factory=IntentConfig)
    report: ReportConfig = field(default_factory=ReportConfig)
    limits: LimitsConfig = field(default_factory=LimitsConfig)

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    def summary(self) -> dict[str, Any]:
        """The handful of settings worth recording next to a result."""
        return {
            "profile": self.profile,
            "languages": list(self.languages),
            "detectors": list(self.intent.detectors),
            "render": self.pdf.render,
            "ocr": self.ocr.enabled,
            "fail_on": self.report.fail_on,
        }


#: What each profile changes with respect to the defaults above.
PROFILES: dict[str, dict[str, Any]] = {
    # No rendering and no model: a few milliseconds per page, runs anywhere.
    "minimal": {
        "pdf": {"render": False},
        "intent": {"detectors": ["lexicon"]},
    },
    # The default. Still no model, but pages are rendered, which is what
    # catches text that is clipped, covered or switched off.
    "standard": {},
    # Everything that can run locally. Needs the `ocr` and `classifier` extras.
    "thorough": {
        "pdf": {"render_scale": 2.0},
        "ocr": {"enabled": True},
        "intent": {"detectors": ["lexicon", "classifier"]},
    },
}


def load_config(
    path: str | os.PathLike[str] | None = None,
    *,
    profile: str | None = None,
    overrides: dict[str, Any] | None = None,
) -> Config:
    """Build a Config from an optional TOML file plus overrides.

    With no `path`, the file named by $PALIMPSESTO_CONFIG is used, then
    ./palimpsesto.toml if it exists. Having no file at all is fine.
    """
    file_data: dict[str, Any] = {}
    found = _find_config(path)
    if found is not None:
        try:
            with open(found, "rb") as handle:
                file_data = tomllib.load(handle)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{found}: {exc}") from exc

    overrides = overrides or {}
    name = profile or overrides.get("profile") or file_data.get("profile") or Config().profile
    if name not in PROFILES:
        raise ConfigError(f"unknown profile {name!r} (expected one of: {', '.join(PROFILES)})")

    merged: dict[str, Any] = {}
    for layer in (PROFILES[name], file_data, overrides, {"profile": name}):
        _merge(merged, layer)

    config: Config = _build(Config, merged, where="")
    _validate(config)
    return config


def _find_config(path: str | os.PathLike[str] | None) -> Path | None:
    if path is not None:
        candidate = Path(path)
        if not candidate.is_file():
            raise ConfigError(f"config file not found: {candidate}")
        return candidate
    from_env = os.environ.get(CONFIG_ENV)
    if from_env:
        candidate = Path(from_env)
        if not candidate.is_file():
            raise ConfigError(f"${CONFIG_ENV} points to a missing file: {candidate}")
        return candidate
    local = Path.cwd() / CONFIG_FILENAME
    return local if local.is_file() else None


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> None:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)


def _build(cls: type[Any], data: dict[str, Any], where: str) -> Any:
    """Turn a dict into a (possibly nested) dataclass, rejecting unknown keys."""
    hints = typing.get_type_hints(cls)
    known = {f.name for f in dataclasses.fields(cls)}
    unknown = sorted(set(data) - known)
    if unknown:
        section = f"[{where}]" if where else "the top level"
        raise ConfigError(
            f"unknown setting {unknown[0]!r} in {section} (valid: {', '.join(sorted(known))})"
        )
    kwargs: dict[str, Any] = {}
    for key, value in data.items():
        target = hints[key]
        dotted = f"{where}.{key}" if where else key
        if dataclasses.is_dataclass(target):
            if not isinstance(value, dict):
                raise ConfigError(f"[{dotted}] must be a table")
            kwargs[key] = _build(typing.cast(type[Any], target), value, dotted)
        else:
            kwargs[key] = _coerce(value, target, dotted)
    return cls(**kwargs)


def _coerce(value: Any, target: Any, where: str) -> Any:
    origin = typing.get_origin(target)
    if origin is list:
        (item_type,) = typing.get_args(target)
        if not isinstance(value, list):
            raise ConfigError(f"{where} must be a list")
        return [_coerce(v, item_type, where) for v in value]
    if origin in (typing.Union, types.UnionType):
        raise ConfigError(f"{where}: unsupported setting type")  # none are declared today
    if target is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    if target is bool and not isinstance(value, bool):
        raise ConfigError(f"{where} must be true or false")
    if not isinstance(value, target) or (target is int and isinstance(value, bool)):
        raise ConfigError(f"{where} must be of type {target.__name__}, got {value!r}")
    return value


def _validate(config: Config) -> None:
    for name in config.intent.detectors:
        if name not in DETECTORS:
            raise ConfigError(
                f"unknown detector {name!r} in intent.detectors (valid: {', '.join(DETECTORS)})"
            )
    if not config.languages:
        raise ConfigError('languages must not be empty (use ["all"] for every bundled language)')
    for where, value in (
        ("intent.hidden_threshold", config.intent.hidden_threshold),
        ("intent.visible_threshold", config.intent.visible_threshold),
    ):
        if not 0.0 < value <= 1.0:
            raise ConfigError(f"{where} must be in (0, 1], got {value}")
    try:
        Severity.parse(config.report.fail_on)
        Severity.parse(config.report.review_on)
        if config.report.hidden_text != "off":
            Severity.parse(config.report.hidden_text)
        if config.report.obscured_text != "off":
            Severity.parse(config.report.obscured_text)
    except ValueError as exc:
        raise ConfigError(f"[report]: {exc}") from None
    for where, scope, allowed in (
        ("ocr.scope", config.ocr.scope, ("suspicious", "all")),
        (
            "intent.classifier.scope",
            config.intent.classifier.scope,
            ("reported", "hidden", "all"),
        ),
        ("intent.llm.scope", config.intent.llm.scope, ("reported", "hidden", "all")),
    ):
        if scope not in allowed:
            raise ConfigError(f"{where} must be one of: {', '.join(allowed)}")
    if "llm" in config.intent.detectors and not config.intent.llm.model:
        raise ConfigError("the llm detector needs intent.llm.model to be set")
    if not 0 <= config.visibility.min_contrast <= config.visibility.legible_contrast <= 255:
        raise ConfigError("[visibility]: need 0 <= min_contrast <= legible_contrast <= 255")
    if config.visibility.min_font_size > config.visibility.small_font_size:
        raise ConfigError("[visibility]: min_font_size must not exceed small_font_size")
    if config.pdf.render_scale <= 0 or config.pdf.render_scale > 6:
        raise ConfigError("pdf.render_scale must be between 0 and 6")
    if config.ocr.workers < 0:
        raise ConfigError("ocr.workers must be 0 (one per processor) or more")
