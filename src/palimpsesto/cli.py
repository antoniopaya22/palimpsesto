"""Command line interface."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
import tomllib
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import IO, Any

from palimpsesto import __version__
from palimpsesto.batch import documents, scan_paths
from palimpsesto.config import PROFILES, Config, ConfigError, load_config
from palimpsesto.evaluate import labelled, row, summary
from palimpsesto.intent.base import DetectorUnavailable
from palimpsesto.intent.lexicon import (
    LexiconDetector,
    LexiconError,
    bundled_lexicons,
    parse_lexicon,
)
from palimpsesto.model import Report, ScanFailure
from palimpsesto.report import RENDERERS, STREAMS

# 0: nothing at or above `fail_on`. 1: at least one document flagged, even if
# others could not be scanned. 2: nothing flagged, and the tool could not do
# all of its job (bad config, unreadable file).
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

    scan = commands.add_parser(
        "scan",
        help="scan documents, or every document in a directory",
        description=(
            "Scan documents. A directory is walked to the bottom for the formats "
            "palimpsesto reads; a file named outright is always scanned."
        ),
    )
    scan.add_argument("paths", nargs="*", type=Path, metavar="PATH", help="file or directory")
    scan.add_argument(
        "-T",
        "--files-from",
        type=Path,
        metavar="LIST",
        help="also scan the paths in this file, one per line ('-' for standard input)",
    )
    scan.add_argument(
        "--ext",
        action="append",
        metavar="EXT",
        help="in directories, only files with this extension, such as pdf; repeat for several",
    )
    scan.add_argument(
        "-f",
        "--format",
        choices=sorted(RENDERERS),
        default="text",
        help="report format; text and jsonl are written as each document is done",
    )
    scan.add_argument("-o", "--output", type=Path, help="write the report here instead of stdout")
    scan.add_argument(
        "-q", "--quiet", action="store_true", help="no progress line and no summary at the end"
    )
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

    evaluate = commands.add_parser(
        "evaluate",
        help="measure the scanner on documents whose answer you know",
        description=(
            "Scan DIR/bad (documents that conceal a prompt) and DIR/good (documents "
            "that do not), and count what was found, missed and wrongly reported. "
            "With DIR/MANIFEST.jsonl, break the counts down by what it says of each file."
        ),
    )
    evaluate.add_argument("corpus", type=Path, metavar="DIR")
    evaluate.add_argument(
        "--jsonl", type=Path, metavar="FILE", help="write one line per document here"
    )
    evaluate.add_argument(
        "--ext",
        action="append",
        metavar="EXT",
        help="only files with this extension, such as pdf; repeat for several",
    )
    evaluate.add_argument("-j", "--jobs", type=int, default=1, metavar="N", help="as for scan")
    evaluate.add_argument("-q", "--quiet", action="store_true", help="no progress line")
    _config_options(evaluate)
    evaluate.set_defaults(run=_evaluate)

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
    paths = _paths(args)
    if not paths:
        print("palimpsesto: no documents to scan", file=sys.stderr)
        return EXIT_ERROR
    config = _load(args)
    jobs = min(args.jobs or (os.cpu_count() or 1), len(paths))
    status = _Status(len(paths), shown=not args.quiet and len(paths) > 1)
    outcomes = status.follow(scan_paths(paths, config, jobs))
    with _opened(args.output) as out:
        if args.format in STREAMS:
            for chunk in STREAMS[args.format](outcomes):
                status.clear()
                out.write(chunk)
                out.flush()
        else:
            out.write(RENDERERS[args.format](list(outcomes)) + "\n")
    status.finish()
    if status.verdicts["flagged"]:
        return EXIT_FLAGGED
    return EXIT_ERROR if status.verdicts["error"] else EXIT_OK


def _paths(args: argparse.Namespace) -> list[Path]:
    given = list(args.paths)
    if args.files_from:
        given.extend(_listed(args.files_from))
    found = []
    for path in given:
        inside = list(documents([path], args.ext))
        if path.is_dir() and not inside:
            print(f"palimpsesto: {path}: no documents in this directory", file=sys.stderr)
        found.extend(inside)
    return found


def _listed(source: Path) -> list[Path]:
    try:
        text = sys.stdin.read() if str(source) == "-" else source.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"{source}: {exc.strerror or exc}") from exc
    lines = (line.strip() for line in text.splitlines())
    return [Path(line) for line in lines if line and not line.startswith("#")]


class _opened:
    """The output file, or standard output left open."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.stream: IO[str] = sys.stdout

    def __enter__(self) -> IO[str]:
        if self.path is not None:
            self.stream = self.path.open("w", encoding="utf-8")
        return self.stream

    def __exit__(self, *exc: object) -> None:
        if self.path is not None:
            self.stream.close()


class _Status:
    """Errors as they happen; a progress line and a closing tally on standard error.

    The progress line is only drawn on a terminal, and is wiped before
    anything else is written, so that it never ends up in the middle of a report.
    """

    def __init__(self, total: int, shown: bool) -> None:
        self.total = total
        self.shown = shown
        self.live = shown and sys.stderr.isatty()
        self.verdicts: Counter[str] = Counter()
        self.started = time.monotonic()
        self.drawn = False

    def follow(self, outcomes: Iterable[Report | ScanFailure]) -> Iterator[Report | ScanFailure]:
        self._draw(0, "")
        for done, outcome in enumerate(outcomes, 1):
            self.clear()
            self.verdicts[outcome.verdict] += 1
            if isinstance(outcome, ScanFailure):
                print(f"palimpsesto: {outcome.source}: {outcome.error}", file=sys.stderr)
            yield outcome
            self._draw(done, outcome.source)

    def clear(self) -> None:
        if self.drawn:
            sys.stderr.write("\r\x1b[K")
            sys.stderr.flush()
            self.drawn = False

    def finish(self) -> None:
        self.clear()
        if not self.shown:
            return
        done = sum(self.verdicts.values())
        parts = [
            f"{self.verdicts[v]} {name}"
            for v, name in (
                ("clean", "clean"),
                ("review", "review"),
                ("flagged", "flagged"),
                ("error", "could not be scanned"),
            )
            if self.verdicts[v] or v != "error"
        ]
        took = _duration(time.monotonic() - self.started)
        print(f"palimpsesto: {done} documents in {took}: {', '.join(parts)}", file=sys.stderr)

    def _draw(self, done: int, source: str) -> None:
        if not self.live:
            return
        elapsed = time.monotonic() - self.started
        line = f"{done}/{self.total}"
        if done:
            left = elapsed / done * (self.total - done)
            line += f", {_duration(elapsed)} so far, about {_duration(left)} left"
        if self.verdicts["flagged"]:
            line += f", {self.verdicts['flagged']} flagged"
        width = shutil.get_terminal_size().columns - 1
        if source and len(line) + 2 < width:
            room = width - len(line) - 2
            line += "  " + (source if len(source) <= room else "…" + source[-(room - 1) :])
        sys.stderr.write("\r\x1b[K" + line[:width])
        sys.stderr.flush()
        self.drawn = True


def _duration(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 60:
        return f"{seconds} s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} min {seconds:02d} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"


def _evaluate(args: argparse.Namespace) -> int:
    if args.jobs < 0:
        print("palimpsesto: --jobs must be 0 or more", file=sys.stderr)
        return EXIT_ERROR
    found = labelled(args.corpus, args.ext)
    if not found:
        print(
            f"palimpsesto: {args.corpus}: no documents in bad/ or good/ under it",
            file=sys.stderr,
        )
        return EXIT_ERROR
    config = _load(args)
    jobs = min(args.jobs or (os.cpu_count() or 1), len(found))
    status = _Status(len(found), shown=not args.quiet)
    outcomes = status.follow(scan_paths([path for path, _ in found], config, jobs))
    rows = [
        row(path, label, outcome, args.corpus)
        for (path, label), outcome in zip(found, outcomes, strict=True)
    ]
    status.finish()
    if args.jsonl:
        lines = (json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        args.jsonl.write_text("".join(lines), encoding="utf-8")
    profile = config.to_dict().get("profile", "custom")
    print(f"profile: {profile}")
    for line in summary(rows, args.corpus / "MANIFEST.jsonl"):
        print(line)
    return EXIT_OK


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
