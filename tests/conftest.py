"""Pytest configuration: make the src layout importable without installing."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
TESTS = Path(__file__).resolve().parent

for entry in (str(SRC), str(TESTS)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def project_root() -> Path:
    return ROOT


@pytest.fixture
def policy_file(tmp_path):
    """Write a .stepdiff.toml with the given body and return its path."""

    def _write(body: str) -> Path:
        path = tmp_path / "policy.toml"
        path.write_text(body, encoding="utf-8")
        return path

    return _write
