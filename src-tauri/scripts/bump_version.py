#!/usr/bin/env python3
"""Bump the version and propagate it to every packaging file.

`VERSION` is PEP 440 (`1.0.0a22`) while npm, Tauri and Cargo want semver
(`1.0.0-alpha.22`), so each file gets the flavour its toolchain expects.

Usage:
  bump_version.py             bump VERSION by one and print the new version
  bump_version.py --set VER   write VER to every file instead of bumping

Run by `make publish_beta` (bump) and `make sync_versions` (set)."""

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent

VERSION_FILE = ROOT / "VERSION"
PACKAGE_JSON = ROOT / "webclient" / "package.json"
PKGBUILD = ROOT / "packaging" / "archlinux" / "PKGBUILD"
CARGO_TOML = ROOT / "src-tauri" / "Cargo.toml"
CARGO_LOCK = ROOT / "src-tauri" / "Cargo.lock"

STAGES = {"a": "alpha", "alpha": "alpha", "b": "beta", "beta": "beta", "c": "rc", "rc": "rc", "dev": "dev"}

VERSION_RE = re.compile(r"^(\d+(?:\.\d+)*)(?:(a|alpha|b|beta|c|rc|dev)\.?(\d+))?$", re.IGNORECASE)


def parse_version(version: str) -> tuple[str, str, int]:
    """Split a PEP 440 version into (release, stage, number); stage is "" when final."""
    match = VERSION_RE.fullmatch(version)
    if not match:
        raise SystemExit(f"bump_version: {version!r} is not a supported version")
    release, stage, number = match.groups()
    return release, stage or "", int(number) if number else 0


def bump_version(version: str) -> str:
    """Return the next pre-release: 1.0.0a22 -> 1.0.0a23."""
    release, stage, number = parse_version(version)
    if not stage:
        raise SystemExit(f"bump_version: {version!r} has no pre-release stage (aN, bN, rcN) to bump")
    return f"{release}{stage}{number + 1}"


def to_semver(version: str) -> str:
    """Convert a PEP 440 version to the semver Tauri and Cargo require: 1.0.0a22 -> 1.0.0-alpha.22."""
    release, stage, number = parse_version(version)
    parts = release.split(".")
    while len(parts) < 3:
        parts.append("0")
    if not stage:
        return ".".join(parts)
    return ".".join(parts) + f"-{STAGES[stage.lower()]}.{number}"


def replace_first(pattern: str, replacement: str, content: str, path: Path) -> str:
    updated, count = re.subn(pattern, replacement, content, count=1, flags=re.MULTILINE)
    if count != 1:
        raise SystemExit(f"bump_version: cannot rewrite {path.relative_to(ROOT)}")
    return updated


def cargo_toml_content(path: Path, semver: str) -> str:
    """Replace the version of the `[package]` section, leaving dependencies alone."""
    lines = path.read_text().splitlines(keepends=True)
    in_package = False
    for index, line in enumerate(lines):
        if line.strip().startswith("["):
            in_package = line.strip() == "[package]"
        elif in_package and re.match(r"^version\s*=", line):
            lines[index] = f'version = "{semver}"\n'
            return "".join(lines)
    raise SystemExit("bump_version: no version found in the [package] section of Cargo.toml")


def cargo_lock_content(path: Path, semver: str) -> str:
    """Replace the version of the lock entry for the workspace `renardo` package."""
    pattern = r'(^\[\[package\]\]\nname = "renardo"\nversion = ")[^"]*(")'
    return replace_first(pattern, r"\g<1>" + semver + r"\g<2>", path.read_text(), path)


def main(argv: list[str]) -> None:
    if len(argv) == 3 and argv[1] == "--set":
        new_version = argv[2]
    elif len(argv) == 1:
        new_version = bump_version(VERSION_FILE.read_text().strip())
    else:
        raise SystemExit("usage: bump_version.py [--set <version>]")

    semver = to_semver(new_version)
    # Build every file's content before writing any of them, so a failure leaves the tree untouched.
    contents = {
        VERSION_FILE: f"{new_version}\n",
        PACKAGE_JSON: replace_first(r'^(\s*"version": ")[^"]*(")', rf"\g<1>{new_version}\g<2>", PACKAGE_JSON.read_text(), PACKAGE_JSON),
        PKGBUILD: replace_first(r"^pkgver=.*$", f"pkgver={new_version}", PKGBUILD.read_text(), PKGBUILD),
        CARGO_TOML: cargo_toml_content(CARGO_TOML, semver),
        CARGO_LOCK: cargo_lock_content(CARGO_LOCK, semver),
    }
    for path, content in contents.items():
        path.write_text(content)
    print(new_version)


if __name__ == "__main__":
    main(sys.argv)
