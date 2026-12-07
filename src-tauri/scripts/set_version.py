#!/usr/bin/env python3
"""Write the version from VERSION into the Tauri/Rust packaging files.

Tauri and Cargo require semver, while VERSION is PEP 440: `1.0.0a22` becomes
`1.0.0-alpha.22`.

Usage: set_version.py <pep-440-version>
Run by `make publish_beta`; updates the `[package]` version in Cargo.toml, the
`renardo` entry in Cargo.lock and, if the key is still there, `version` in
tauri.conf.json (Tauri falls back to Cargo.toml when it is absent).
"""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TAURI_DIR = HERE.parent
CARGO_TOML = TAURI_DIR / "Cargo.toml"
CARGO_LOCK = TAURI_DIR / "Cargo.lock"
TAURI_CONF = TAURI_DIR / "tauri.conf.json"

STAGES = {"a": "alpha", "alpha": "alpha", "b": "beta", "beta": "beta", "c": "rc", "rc": "rc", "dev": "dev"}

PEP440_RE = re.compile(r"^(\d+(?:\.\d+)*)(?:[.-]?(a|alpha|b|beta|c|rc|dev)\.?(\d+))?$", re.IGNORECASE)


def to_semver(version):
    """Convert a PEP 440 version (`1.0.0a22`) to semver (`1.0.0-alpha.22`)."""
    if re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", version):
        return version
    match = PEP440_RE.fullmatch(version)
    if not match:
        raise SystemExit(f"set_version: cannot convert {version!r} to semver")
    base, stage, number = match.groups()
    release = base.split(".")
    while len(release) < 3:
        release.append("0")
    if stage is None:
        return ".".join(release)
    return ".".join(release) + f"-{STAGES[stage.lower()]}.{number}"


def set_cargo_toml_version(content, version):
    """Replace the version of the `[package]` section, leaving dependencies alone."""
    lines = content.splitlines(keepends=True)
    in_package = False
    for index, line in enumerate(lines):
        if line.strip().startswith("["):
            in_package = line.strip() == "[package]"
        elif in_package and re.match(r"^version\s*=", line):
            lines[index] = f'version = "{version}"\n'
            return "".join(lines)
    raise SystemExit("set_version: no version found in the [package] section of Cargo.toml")


def set_cargo_lock_version(content, name, version):
    """Replace the version of the lock entry for `name` (the workspace package)."""
    pattern = re.compile(
        r'(^\[\[package\]\]\nname = "' + re.escape(name) + r'"\nversion = ")[^"]*(")',
        re.MULTILINE,
    )
    updated, count = pattern.subn(r"\g<1>" + version + r"\g<2>", content)
    if count != 1:
        raise SystemExit(f"set_version: {count} entries for {name!r} in Cargo.lock, expected 1")
    return updated


def set_tauri_conf_version(path, version):
    """Keep tauri.conf.json in sync when it still declares a top-level version."""
    if not path.exists():
        return False
    content = path.read_text()
    if "version" not in json.loads(content):
        return False
    updated, count = re.subn(r'("version":\s*")[^"]*(")', r"\g<1>" + version + r"\g<2>", content, count=1)
    if count != 1:
        raise SystemExit("set_version: cannot rewrite version in tauri.conf.json")
    path.write_text(updated)
    return True


def main(argv):
    if len(argv) != 2:
        raise SystemExit("usage: set_version.py <pep-440-version>")
    version = to_semver(argv[1])
    CARGO_TOML.write_text(set_cargo_toml_version(CARGO_TOML.read_text(), version))
    CARGO_LOCK.write_text(set_cargo_lock_version(CARGO_LOCK.read_text(), "renardo", version))
    set_tauri_conf_version(TAURI_CONF, version)
    print(f"Tauri/Cargo version set to {version}")


if __name__ == "__main__":
    main(sys.argv)
