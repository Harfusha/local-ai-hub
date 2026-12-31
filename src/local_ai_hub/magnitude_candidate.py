"""Offline identity checks for explicitly selected Magnitude candidates."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import time
from typing import Any, Callable


def _check_inspection(deadline: float | None, should_stop: Callable[[], bool] | None) -> None:
    if (should_stop is not None and should_stop()) or (deadline is not None and time.monotonic() >= deadline):
        raise InterruptedError("Magnitude candidate inspection cancelled or expired")


def _digest(path: Path, *, deadline: float | None = None,
            should_stop: Callable[[], bool] | None = None) -> str:
    digest = hashlib.sha256()
    _check_inspection(deadline, should_stop)
    with path.open("rb") as stream:
        while True:
            _check_inspection(deadline, should_stop)
            chunk = stream.read(8 * 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    _check_inspection(deadline, should_stop)
    return digest.hexdigest()


def _identity(path: Path) -> tuple[int, ...]:
    from .model_file_identity import model_file_stat_identity
    return model_file_stat_identity(path)


def _unique_manifest_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    installation: dict[str, Any] = {}
    for key, value in pairs:
        if key in installation:
            raise ValueError("Duplicate key in Magnitude installation manifest")
        installation[key] = value
    return installation


def inspect_magnitude_candidate(
    model: Path, executable: Path, manifest: Path, *, revision: str, expected_sha256: str,
    deadline: float | None = None, should_stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Read and hash explicit local inputs. Never start a runtime or load a model.

    The revision is operator-declared. The model digest binds the local bytes;
    this function cannot independently establish upstream revision provenance.
    """
    if not re.fullmatch(r"[0-9a-fA-F]{40}", revision):
        raise ValueError("A full model revision is required")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
        raise ValueError("A full model SHA-256 is required")
    paths = (model, executable, manifest)
    if any(not path.is_absolute() for path in paths):
        raise ValueError("Candidate paths must be absolute")
    model, executable, manifest = (path.resolve(strict=True) for path in paths)
    if not all(path.is_file() for path in (model, executable, manifest)):
        raise ValueError("Candidate inputs must be regular files")
    if executable.parent != manifest.parent / "bin":
        raise ValueError("Executable must belong to the selected installation")
    before = tuple(_identity(path) for path in (model, executable, manifest))
    with model.open("rb") as stream:
        if stream.read(4) != b"GGUF":
            raise ValueError("Candidate model is not a GGUF file")
    if before[2][2] > 65536:
        raise ValueError("Installation manifest exceeds size limit")
    installation = json.loads(manifest.read_text(encoding="utf-8-sig"),
                              object_pairs_hook=_unique_manifest_keys)
    if (not isinstance(installation, dict)
            or type(installation.get("schemaVersion")) is not int
            or installation["schemaVersion"] != 1
            or not isinstance(installation.get("nativeBuild"), str)
            or not installation["nativeBuild"].strip()):
        raise ValueError("Unsupported Magnitude installation manifest")
    model_digest = _digest(model, deadline=deadline, should_stop=should_stop)
    if model_digest != expected_sha256.lower():
        raise ValueError("Model SHA-256 mismatch")
    executable_digest = _digest(executable, deadline=deadline, should_stop=should_stop)
    manifest_digest = _digest(manifest, deadline=deadline, should_stop=should_stop)
    if before != tuple(_identity(path) for path in (model, executable, manifest)):
        raise ValueError("Candidate changed during inspection")
    return {
        "schema": "magnitude-candidate/1",
        "model": str(model), "declared_revision": revision.lower(),
        "model_sha256": model_digest, "model_bytes": before[0][2],
        "executable": str(executable), "executable_sha256": executable_digest,
        "manifest": str(manifest), "manifest_sha256": manifest_digest,
        "native_build": installation["nativeBuild"],
        "runtime_verified": False,
    }


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Inspect local Magnitude candidate identity without inference")
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--executable", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--sha256", required=True, help="Expected SHA-256 of the entire GGUF file")
    args = parser.parse_args()
    try:
        result = inspect_magnitude_candidate(args.model, args.executable, args.manifest,
                                             revision=args.revision, expected_sha256=args.sha256)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Candidate inspection failed: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
