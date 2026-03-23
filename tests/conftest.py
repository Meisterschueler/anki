"""Gemeinsame Test-Fixtures."""

from pathlib import Path

import pytest


@pytest.fixture
def content_dir() -> Path:
    return Path(__file__).parent.parent / "content"


@pytest.fixture
def output_dir() -> Path:
    return Path(__file__).parent.parent / "output"
