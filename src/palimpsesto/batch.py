"""Many documents at once: finding them in directories, and scanning them in parallel."""

from __future__ import annotations

import multiprocessing
import os
from collections.abc import Iterable, Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from palimpsesto.config import Config, ConfigError
from palimpsesto.extract import SUFFIXES, ExtractionError
from palimpsesto.intent.base import DetectorUnavailable
from palimpsesto.model import Report, ScanFailure
from palimpsesto.pipeline import Scanner


def documents(paths: Iterable[Path], suffixes: Iterable[str] | None = None) -> Iterator[Path]:
    """The paths given, with each directory replaced by the documents under it.

    A directory is walked to the bottom, in name order, skipping names that
    start with a dot, and contributes the files whose extension palimpsesto
    reads (or one of `suffixes`, given as ".pdf" or "pdf"). Any other path is
    passed on as it is, whatever its extension, so a file named outright is
    always scanned, and one that does not exist is reported as such.
    """
    wanted = SUFFIXES if suffixes is None else frozenset(_suffix(s) for s in suffixes)
    for path in paths:
        if not path.is_dir():
            yield path
            continue
        for root, dirs, files in os.walk(path):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for name in sorted(files):
                if not name.startswith(".") and Path(name).suffix.lower() in wanted:
                    yield Path(root) / name


def _suffix(text: str) -> str:
    text = text.strip().lower()
    return text if text.startswith(".") else "." + text


def scan_paths(
    paths: Iterable[Path], config: Config | None = None, jobs: int = 1
) -> Iterator[Report | ScanFailure]:
    """A report for each path, or what kept it from being scanned, in the order given.

    With `jobs` above one, documents are scanned that many at a time, each
    worker in a fresh process with a scanner of its own. Results still come
    back in order, each as soon as it and those before it are done.
    """
    if jobs <= 1:
        scanner = Scanner(config)
        for path in paths:
            yield _scan_one(scanner, path)
        return
    # A fresh interpreter for each worker: a fork would share the state of
    # libraries that do not expect it, such as PDFium's or a model's.
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(jobs, context, initializer=_start_worker, initargs=(config,)) as pool:
        yield from pool.map(_scan_in_worker, paths)


def _scan_one(scanner: Scanner, path: Path) -> Report | ScanFailure:
    try:
        return scanner.scan(path)
    except (ConfigError, DetectorUnavailable):
        raise  # the same for every document: stop
    except ExtractionError as exc:
        return ScanFailure(str(path), str(exc))
    except OSError as exc:
        return ScanFailure(str(path), exc.strerror or str(exc))
    except Exception as exc:
        # A bug, but one document should not end a scan of thousands.
        return ScanFailure(
            str(path), f"internal error, please report it: {type(exc).__name__}: {exc}"
        )


_worker: Scanner | Exception | None = None


def _start_worker(config: Config | None) -> None:
    global _worker
    try:
        _worker = Scanner(config)
    except Exception as exc:
        _worker = exc


def _scan_in_worker(path: Path) -> Report | ScanFailure:
    # A detector that cannot start is reported as it is without workers.
    if isinstance(_worker, Exception):
        raise _worker
    assert _worker is not None
    return _scan_one(_worker, path)
