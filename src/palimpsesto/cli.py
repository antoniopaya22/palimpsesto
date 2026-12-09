"""Command line interface."""

from __future__ import annotations

import argparse
import multiprocessing
import os
import sys
import tomllib
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from palimpsesto import __version__
from palimpsesto.config import PROFILES, Config, ConfigError, load_config
from palimpsesto.extract import ExtractionError
from palimpsesto.intent.base import DetectorUnavailable
from palimpsesto.intent.lexicon import (
    LexiconDetector,
    LexiconError,
    bundled_lexicons,
    parse_lexicon,
)
from palimpsesto.model import Report
from palimpsesto.pipeline import Scanner
from palimpsesto.report import RENDERERS

# 0: nothing at or above `fail_on`. 1: at least one document flagged.
# 2: the tool could not do its job (bad config, unreadable file).
EXIT_OK, EXIT_FLAGGED, EXIT_ERROR = 0, 1, 2


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "run"):
        parser.print_help()
        return EXIT_ERROR
    try:
        return int(args.run(args))
    except (ConfigError, LexiconError, DetectorUnavailable) as exc:
        print(f"palimpsesto: {exc}", file=sys.stderr)
        return EXIT_ERROR


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="palimpsesto",
        description="Find prompt injections in documents before a language model reads them.",
    )
    parser.add_argument("--version", action="version", version=f"palimpsesto {__version__}")
    commands = parser.add_subparsers(metavar="command")

    scan = commands.add_parser("scan", help="scan one or more documents")
    scan.add_argument("paths", nargs="+", type=Path, metavar="FILE")
    scan.add_argument(
        "-f", "--format", choices=sorted(RENDERERS), default="text", help="report format"
    )
    scan.add_argument("-o", "--output", type=Path, help="write the report here instead of stdout")
    scan.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=1,
        metavar="N",
        help="documents scanned at once, each in a process of its own; 0 is one per processor",
    )
    _config_options(scan)
    scan.set_defaults(run=_scan)

    serve = commands.add_parser("serve", help="run the HTTP service")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    _config_options(serve)
    serve.set_defaults(run=_serve)

    show = commands.add_parser("config", help="print the settings that would be used")
    _config_options(show)
    show.set_defaults(run=_show_config)

    languages = commands.add_parser(
        "languages", help="list the bundled lexicons, or check lexicon files of your own"
    )
    languages.add_argument(
        "--check",
        nargs="+",
        type=Path,
        metavar="FILE",
        help="load these lexicon files and make sure every example triggers its rule",
    )
    languages.set_defaults(run=_languages)
    return parser


def _config_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("settings (override the config file)")
    group.add_argument("-c", "--config", type=Path, help="path to a palimpsesto.toml")
    group.add_argument("-p", "--profile", choices=sorted(PROFILES))
    group.add_argument(
        "-l",
        "--lang",
        action="append",
        metavar="CODE",
        help="lexicon language; repeat for several, or 'all'",
    )
    group.add_argument(
        "-d",
        "--detector",
        action="append",
        metavar="NAME",
        help="intent detector (lexicon, classifier, llm); repeat for several",
    )
    group.add_argument("--fail-on", metavar="SEVERITY", help="info, low, medium or high")
    group.add_argument("--ocr", action=argparse.BooleanOptionalAction, default=None)
    group.add_argument("--render", action=argparse.BooleanOptionalAction, default=None)


def _load(args: argparse.Namespace) -> Config:
    overrides: dict[str, Any] = {}
    if args.lang:
        overrides["languages"] = args.lang
    if args.detector:
        overrides.setdefault("intent", {})["detectors"] = args.detector
    if args.fail_on:
        overrides.setdefault("report", {})["fail_on"] = args.fail_on
    if args.ocr is not None:
        overrides.setdefault("ocr", {})["enabled"] = args.ocr
    if args.render is not None:
        overrides.setdefault("pdf", {})["render"] = args.render
    return load_config(args.config, profile=args.profile, overrides=overrides)


def _scan(args: argparse.Namespace) -> int:
    if args.jobs < 0:
        print("palimpsesto: --jobs must be 0 or more", file=sys.stderr)
        return EXIT_ERROR
    config = _load(args)
    jobs = min(args.jobs or (os.cpu_count() or 1), len(args.paths))
    reports = []
    errors = 0
    for path, outcome in _scan_all(config, args.paths, jobs):
        if isinstance(outcome, Report):
            reports.append(outcome)
        else:
            errors += 1
            print(f"palimpsesto: {path}: {outcome}", file=sys.stderr)

    if reports:
        rendered = RENDERERS[args.format](reports)
        if args.output:
            args.output.write_text(rendered + "\n", encoding="utf-8")
        else:
            print(rendered)
    if errors:
        return EXIT_ERROR
    return EXIT_FLAGGED if any(r.verdict == "flagged" for r in reports) else EXIT_OK


def _scan_all(config: Config, paths: list[Path], jobs: int) -> Iterator[tuple[Path, Report | str]]:
    """Each path with its report, or with what went wrong, in the order given."""
    if jobs <= 1:
        scanner = Scanner(config)
        for path in paths:
            yield path, _scan_one(scanner, path)
        return
    # A fresh interpreter for each worker: a fork would share the state of
    # libraries that do not expect it, such as PDFium's or a model's.
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(jobs, context, initializer=_start_worker, initargs=(config,)) as pool:
        yield from zip(paths, pool.map(_scan_in_worker, paths), strict=True)


def _scan_one(scanner: Scanner, path: Path) -> Report | str:
    try:
        return scanner.scan(path)
    except (ExtractionError, OSError) as exc:
        return str(exc)


_worker: Scanner | Exception | None = None


def _start_worker(config: Config) -> None:
    global _worker
    try:
        _worker = Scanner(config)
    except Exception as exc:
        _worker = exc


def _scan_in_worker(path: Path) -> Report | str:
    # A detector that cannot start is reported as it is without workers.
    if isinstance(_worker, Exception):
        raise _worker
    assert _worker is not None
    return _scan_one(_worker, path)


def _serve(args: argparse.Namespace) -> int:
    from palimpsesto.server import serve

    serve(_load(args), args.host, args.port)
    return EXIT_OK


def _show_config(args: argparse.Namespace) -> int:
    print(_to_toml(_load(args).to_dict()))
    return EXIT_OK


def _languages(args: argparse.Namespace) -> int:
    if args.check:
        return _check_lexicons(args.check)
    for code, lexicon in bundled_lexicons().items():
        print(f"{code}  {lexicon.name:<10} {len(lexicon.rules)} rules")
    return EXIT_OK


def _check_lexicons(paths: list[Path]) -> int:
    """Run each rule against its examples and counterexamples, the way the test suite does."""
    problems = 0
    for path in paths:
        try:
            lexicon = parse_lexicon(path.read_text(encoding="utf-8"), str(path))
        except OSError as exc:
            raise LexiconError(f"{path}: {exc.strerror}") from exc
        detector = LexiconDetector([lexicon])
        for rule in lexicon.rules:
            if not rule.examples:
                problems += 1
                print(f"{path}: {rule.id}: no examples")
            for example in rule.examples:
                if rule.qualified_id not in detector.rules_matching(example):
                    problems += 1
                    print(f"{path}: {rule.id}: does not match its example {example!r}")
            for example in rule.counterexamples:
                if rule.qualified_id in detector.rules_matching(example):
                    problems += 1
                    print(f"{path}: {rule.id}: matches its counterexample {example!r}")
        print(f"{path}: {lexicon.language}, {len(lexicon.rules)} rules")
    return EXIT_FLAGGED if problems else EXIT_OK


def _to_toml(data: dict[str, Any], prefix: str = "") -> str:
    """Just enough of a TOML writer for our own settings (the stdlib has none)."""
    scalars = [(k, v) for k, v in data.items() if not isinstance(v, dict)]
    tables = [(k, v) for k, v in data.items() if isinstance(v, dict)]
    lines = [f"{key} = {_toml_value(value)}" for key, value in scalars]
    for key, value in tables:
        name = f"{prefix}{key}"
        lines.extend(["", f"[{name}]", _to_toml(value, f"{name}.")])
    text = "\n".join(lines)
    if not prefix:
        tomllib.loads(text)  # never print something we could not read back
    return text


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


if __name__ == "__main__":
    sys.exit(main())
