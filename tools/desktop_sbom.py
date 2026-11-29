"""Bind and verify platform-specific CycloneDX desktop release SBOMs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any

MAX_SBOM_BYTES = 32 * 1024 * 1024
RUST_TARGETS = {
    ("Linux", "X64"): "x86_64-unknown-linux-gnu",
    ("Windows", "X64"): "x86_64-pc-windows-msvc",
    ("macOS", "ARM64"): "aarch64-apple-darwin",
    ("macOS", "X64"): "x86_64-apple-darwin",
}
_PROPERTY_PREFIX = "local-ai-hub:"


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate SBOM JSON key")
        result[key] = value
    return result


def _load(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_SBOM_BYTES:
        raise ValueError("Missing, linked or oversized desktop SBOM")
    try:
        document = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError("Invalid desktop SBOM JSON") from exc
    if (
        not isinstance(document, dict)
        or document.get("bomFormat") != "CycloneDX"
        or document.get("specVersion") != "1.5"
    ):
        raise ValueError("Unsupported desktop SBOM format")
    metadata = document.get("metadata")
    component = metadata.get("component") if isinstance(metadata, dict) else None
    components = document.get("components")
    if (
        not isinstance(component, dict)
        or component.get("name") != "local-ai-hub-desktop"
        or not isinstance(components, list)
        or not components
        or any(not isinstance(item, dict) or not item.get("name") or not item.get("version") for item in components)
    ):
        raise ValueError("Desktop SBOM lacks application or dependency components")
    return document


def _properties(document: dict[str, Any]) -> dict[str, str]:
    properties = document["metadata"].get("properties", [])
    if not isinstance(properties, list):
        raise ValueError("Invalid desktop SBOM properties")
    result: dict[str, str] = {}
    for item in properties:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("name"), str)
            or not isinstance(item.get("value"), str)
        ):
            raise ValueError("Invalid desktop SBOM property")
        if item["name"].startswith(_PROPERTY_PREFIX):
            if item["name"] in result:
                raise ValueError("Duplicate desktop SBOM identity property")
            result[item["name"]] = item["value"]
    return result


def _identity(*, binary: bytes, cargo_lock: Path, revision: str, target: str) -> dict[str, str]:
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Expected exact repository revision")
    if target not in RUST_TARGETS.values():
        raise ValueError("Unsupported desktop Rust target")
    if len(binary) > 64 * 1024 * 1024 or not binary:
        raise ValueError("Missing or oversized desktop binary")
    if cargo_lock.is_symlink() or not cargo_lock.is_file() or cargo_lock.stat().st_size > MAX_SBOM_BYTES:
        raise ValueError("Missing, linked or oversized desktop Cargo.lock")
    lock_bytes = cargo_lock.read_bytes()
    return {
        "repository_revision": revision,
        "target": target,
        "cargo_lock_sha256": hashlib.sha256(lock_bytes).hexdigest(),
        "binary_sha256": hashlib.sha256(binary).hexdigest(),
    }


def bind_sbom(
    path: Path,
    *,
    binary_path: Path,
    cargo_lock: Path,
    revision: str,
    target: str,
) -> None:
    document = _load(path)
    if (
        binary_path.is_symlink()
        or not binary_path.is_file()
        or not binary_path.stat().st_size
        or binary_path.stat().st_size > 64 * 1024 * 1024
    ):
        raise ValueError("Missing, linked or oversized desktop binary")
    identity = _identity(binary=binary_path.read_bytes(), cargo_lock=cargo_lock, revision=revision, target=target)
    expected = {f"{_PROPERTY_PREFIX}{key}": value for key, value in identity.items()}
    properties = _properties(document)
    if any(key in properties and properties[key] != value for key, value in expected.items()):
        raise ValueError("Desktop SBOM is already bound to different release inputs")
    metadata = document["metadata"]
    entries = metadata.setdefault("properties", [])
    entries.extend({"name": key, "value": value} for key, value in expected.items() if key not in properties)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temp_path = Path(stream.name)
        json.dump(document, stream, sort_keys=True, separators=(",", ":"))
        stream.write("\n")
    os.replace(temp_path, path)


def verify_sbom(
    path: Path,
    *,
    binary: bytes,
    cargo_lock: Path,
    revision: str,
    target: str,
) -> None:
    document = _load(path)
    identity = _identity(binary=binary, cargo_lock=cargo_lock, revision=revision, target=target)
    properties = _properties(document)
    for key, value in identity.items():
        if properties.get(f"{_PROPERTY_PREFIX}{key}") != value:
            raise ValueError(f"Desktop SBOM {key} does not match release inputs")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sbom", required=True, type=Path)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--cargo-lock", required=True, type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--target", required=True)
    args = parser.parse_args()
    bind_sbom(
        args.sbom, binary_path=args.binary, cargo_lock=args.cargo_lock, revision=args.revision, target=args.target
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
