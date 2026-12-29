"""Verify the exact release publication inventory before generating checksums."""
from __future__ import annotations

import argparse
from pathlib import Path
import re


def expected_assets(version: str) -> frozenset[str]:
    component = r"(?:0|[1-9][0-9]*)"
    if not isinstance(version, str) or not re.fullmatch(rf"{component}\.{component}\.{component}", version):
        raise ValueError("Invalid release version")
    names = {
        f"local_ai_hub-{version}-py3-none-any.whl",
        f"local_ai_hub-{version}.tar.gz",
        "runtime-requirements.txt", "dependency-inventory.json",
        "sbom.cdx.json", "current-advisories.json", "wheel-mcp-smoke.json",
        "LocalAIHub-Setup.exe", "windows-setup-signing.json",
        "windows-setup-acceptance.json",
        "local-ai-hub-desktop-Windows-X64.authenticode.json",
    }
    for system, arch in (("Linux", "X64"), ("Windows", "X64"),
                         ("macOS", "ARM64"), ("macOS", "X64")):
        stem = f"local-ai-hub-desktop-{system}-{arch}"
        names.update((stem + ".zip", stem + ".sbom.cdx.json"))
        if system == "macOS":
            names.add(stem + ".app.zip")
    return frozenset(names)


def verify_assets(directory: Path, version: str) -> None:
    directory = directory.absolute()
    if (any(path.is_symlink() or getattr(path, "is_junction", lambda: False)()
            for path in (directory, *directory.parents)) or not directory.is_dir()):
        raise ValueError("Release asset directory contains a link or is not a directory")
    expected = expected_assets(version)
    entries = list(directory.iterdir())
    invalid = [p.name for p in entries if p.is_symlink() or not p.is_file() or p.stat().st_size == 0]
    actual = {p.name for p in entries}
    if invalid or actual != expected:
        raise ValueError(
            f"Release assets differ: missing={sorted(expected - actual)}, "
            f"unexpected={sorted(actual - expected)}, invalid={sorted(invalid)}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    verify_assets(args.directory, args.version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
