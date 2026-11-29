"""Tests for build/stamp_version.py.

The stamper decides what version every native artifact reports, so a silent
failure here is how a release ends up mislabelled. These cover the guards that
prevent that: the exactly-one-match requirement, version validation, and
idempotence.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STAMPER = REPO_ROOT / "build" / "stamp_version.py"


def _load_stamper():
    spec = importlib.util.spec_from_file_location("stamp_version", STAMPER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


stamp_version = _load_stamper()


@pytest.fixture()
def fake_repo(tmp_path: Path) -> Path:
    (tmp_path / "immortal_zip").mkdir()
    (tmp_path / "immortal_zip" / "__init__.py").write_text(
        '"""Docstring."""\n\n__version__ = "1.0.0"\n__all__ = ["__version__"]\n',
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "immortal-zip"\nversion = "1.0.0"\n'
        'requires-python = ">=3.9"\n',
        encoding="utf-8",
    )
    return tmp_path


def _init_text(root: Path) -> str:
    return (root / "immortal_zip" / "__init__.py").read_text(encoding="utf-8")


def _pyproject_text(root: Path) -> str:
    return (root / "pyproject.toml").read_text(encoding="utf-8")


def test_stamps_both_files(fake_repo: Path) -> None:
    changed = stamp_version.stamp("1.0.14", fake_repo)
    assert len(changed) == 2
    assert '__version__ = "1.0.14"' in _init_text(fake_repo)
    assert 'version = "1.0.14"' in _pyproject_text(fake_repo)


def test_leaves_other_content_intact(fake_repo: Path) -> None:
    stamp_version.stamp("2.5.0", fake_repo)
    init = _init_text(fake_repo)
    assert '"""Docstring."""' in init
    assert '__all__ = ["__version__"]' in init
    pyproject = _pyproject_text(fake_repo)
    assert 'name = "immortal-zip"' in pyproject
    # requires-python must not be mistaken for the project version.
    assert 'requires-python = ">=3.9"' in pyproject


def test_is_idempotent(fake_repo: Path) -> None:
    assert stamp_version.stamp("1.2.3", fake_repo) == [
        "immortal_zip/__init__.py",
        "pyproject.toml",
    ]
    assert stamp_version.stamp("1.2.3", fake_repo) == []


def test_dry_run_writes_nothing(fake_repo: Path) -> None:
    before_init = _init_text(fake_repo)
    before_pyproject = _pyproject_text(fake_repo)
    changed = stamp_version.stamp("9.9.9", fake_repo, dry_run=True)
    assert changed  # reports what it *would* change
    assert _init_text(fake_repo) == before_init
    assert _pyproject_text(fake_repo) == before_pyproject


def test_missing_file_is_fatal(fake_repo: Path) -> None:
    (fake_repo / "pyproject.toml").unlink()
    with pytest.raises(SystemExit, match="file not found"):
        stamp_version.stamp("1.0.14", fake_repo)


def test_unmatched_pattern_is_fatal(fake_repo: Path) -> None:
    # A file that no longer declares a version must fail loudly rather than
    # silently leaving the artifact to be named from a stale value.
    (fake_repo / "pyproject.toml").write_text(
        '[project]\nname = "immortal-zip"\n', encoding="utf-8"
    )
    with pytest.raises(SystemExit, match="expected exactly one match"):
        stamp_version.stamp("1.0.14", fake_repo)


def test_duplicate_declaration_is_fatal(fake_repo: Path) -> None:
    (fake_repo / "pyproject.toml").write_text(
        '[project]\nversion = "1.0.0"\n\n[tool.other]\nversion = "1.0.0"\n',
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="expected exactly one match"):
        stamp_version.stamp("1.0.14", fake_repo)


@pytest.mark.parametrize(
    "given,expected",
    [
        ("1.0.14", "1.0.14"),
        ("v1.0.14", "1.0.14"),
        ("  v2.0.0  ", "2.0.0"),
        ("1.0.0rc1", "1.0.0rc1"),
        ("1.2.3-beta.1", "1.2.3-beta.1"),
    ],
)
def test_cli_accepts_and_normalises(
    fake_repo: Path, given: str, expected: str
) -> None:
    assert stamp_version.main([given, "--root", str(fake_repo)]) == 0
    assert f'__version__ = "{expected}"' in _init_text(fake_repo)


@pytest.mark.parametrize("bad", ["", "not-a-version", "1.0", "latest", "v"])
def test_cli_rejects_malformed_versions(fake_repo: Path, bad: str) -> None:
    with pytest.raises(SystemExit):
        stamp_version.main([bad, "--root", str(fake_repo)])
    # The tree is left untouched by a rejected version.
    assert '__version__ = "1.0.0"' in _init_text(fake_repo)


def test_real_repo_files_are_stampable() -> None:
    """Guards against the real files drifting out of the stamper's reach."""
    changed = stamp_version.stamp("1.0.0", REPO_ROOT, dry_run=True)
    assert changed == []  # in-tree version is 1.0.0, so nothing would change
