from __future__ import annotations

import pytest

from palimpsesto import Config, Report, load_config
from palimpsesto.pipeline import Scanner


@pytest.fixture(scope="session")
def scanner() -> Scanner:
    # An explicit profile, so that a palimpsesto.toml lying around in the
    # working directory cannot change what the tests see.
    return Scanner(_isolated("standard"))


@pytest.fixture(scope="session")
def minimal_scanner() -> Scanner:
    return Scanner(_isolated("minimal"))


def _isolated(profile: str) -> Config:
    config = load_config(profile=profile)
    assert config.intent.detectors == ["lexicon"]
    return config


def kinds(report: Report) -> list[str]:
    return [finding.kind for finding in report.findings]


def techniques(report: Report) -> set[str]:
    return {c.technique for finding in report.findings for c in finding.concealments}
