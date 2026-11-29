#!/usr/bin/env python3
"""Stamp a release version into the files that carry one.

The release tag is the version of record. The release workflow passes it to
the platform build scripts as IMMORTAL_ZIP_VERSION, and each script calls
this before packaging so that artifact names, package metadata and
``immortal-zip --version`` all report the same number.

Without IMMORTAL_ZIP_VERSION nothing is stamped and the in-tree values
stand, which is what local builds use.

Downstream consumers deliberately read the stamped value rather than
repeating it: ``build/immortal-zip.spec`` parses ``__init__.py`` for the
macOS bundle version, and the build scripts derive their VERSION from
``immortal_zip.__version__``.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# Accepts 1.2.3 plus common suffixes (1.2.3rc1, 1.2.3-beta.1, 1.2.3+build5).
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+.]?[0-9A-Za-z][0-9A-Za-z.-]*)?$")

# (path, pattern, replacement template). Each pattern must match exactly once:
# a silent zero-match stamp is how an artifact ends up mislabelled, which is
# the whole problem this script exists to prevent.
TARGETS = (
    (
        Path("immortal_zip/__init__.py"),
        r'^__version__ = "[^"]*"$',
        '__version__ = "{version}"',
    ),
    (
        Path("pyproject.toml"),
        r'^version = "[^"]*"$',
        'version = "{version}"',
    ),
)


def stamp(version: str, root: Path, dry_run: bool = False) -> list[str]:
    changed: list[str] = []
    for rel_path, pattern, template in TARGETS:
        path = root / rel_path
        if not path.is_file():
            raise SystemExit(f"stamp_version: file not found: {path}")
        original = path.read_text(encoding="utf-8")
        updated, count = re.subn(
            pattern, template.format(version=version), original, flags=re.M
        )
        if count != 1:
            raise SystemExit(
                f"stamp_version: expected exactly one match for {pattern!r} "
                f"in {rel_path}, found {count}"
            )
        if updated != original and not dry_run:
            path.write_text(updated, encoding="utf-8")
        if updated != original:
            changed.append(str(rel_path))
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "version",
        help="Version to stamp, with or without a leading 'v' (e.g. v1.0.14).",
    )
    parser.add_argument(
        "--root",
        default=str(Path(__file__).resolve().parent.parent),
        help="Repository root (default: the parent of build/).",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    version = args.version.strip()
    if version.startswith("v"):
        version = version[1:]
    if not VERSION_RE.match(version):
        raise SystemExit(
            f"stamp_version: {args.version!r} is not a recognised version string"
        )

    changed = stamp(version, Path(args.root), dry_run=args.dry_run)
    if changed:
        print(f"Stamped version {version} into: {', '.join(changed)}")
    else:
        print(f"Version already {version}; nothing to stamp.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
