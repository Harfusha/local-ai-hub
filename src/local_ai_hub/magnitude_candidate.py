"""Offline identity checks for explicitly selected Magnitude candidates."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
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


def _runtime_files(
    installation: dict[str, Any], manifest_root: Path, executable: Path, *,
    deadline: float | None, should_stop: Callable[[], bool] | None,
) -> tuple[list[dict[str, Any]], bool, str | None]:
    """Verify explicit installed runtime members; declarations never prove native qualification."""
    raw_files = installation.get("files")
    if raw_files is None:
        return [], False, None
    if not isinstance(raw_files, list) or not raw_files or len(raw_files) > 4096:
        raise ValueError("Invalid Magnitude runtime file closure")
    root = manifest_root.resolve(strict=True)
    executable_relative = executable.relative_to(root).as_posix()
    seen: set[str] = set()
    verified: list[dict[str, Any]] = []
    closure_members: list[dict[str, Any]] = []
    for row in raw_files:
        if (not isinstance(row, dict) or set(row) != {"path", "sha256", "sizeBytes"}
                or not isinstance(row["path"], str) or not isinstance(row["sha256"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", row["sha256"])
                or type(row["sizeBytes"]) is not int or row["sizeBytes"] < 0):
            raise ValueError("Invalid Magnitude runtime file closure member")
        relative = PurePosixPath(row["path"])
        if (relative.is_absolute() or relative.as_posix() != row["path"] or "\\" in row["path"] or ":" in row["path"]
                or any(part in {"", ".", ".."} for part in relative.parts)):
            raise ValueError("Invalid Magnitude runtime closure path")
        if row["path"] in seen:
            raise ValueError("Duplicate Magnitude runtime closure path")
        seen.add(row["path"])
        candidate_path = root.joinpath(*relative.parts)
        try:
            resolved = candidate_path.resolve(strict=True)
        except OSError as exc:
            raise ValueError("Magnitude runtime closure member is missing") from exc
        if (candidate_path.is_symlink() or not resolved.is_relative_to(root) or not resolved.is_file()):
            raise ValueError("Magnitude runtime closure member escapes installation")
        before = _identity(resolved)
        if before[2] != row["sizeBytes"]:
            raise ValueError("Magnitude runtime closure size mismatch")
        digest = _digest(resolved, deadline=deadline, should_stop=should_stop)
        if before != _identity(resolved):
            raise ValueError("Magnitude runtime closure member changed during inspection")
        if digest != row["sha256"]:
            raise ValueError("Magnitude runtime closure SHA-256 mismatch")
        verified.append({"path": str(resolved), "sha256": digest, "size_bytes": before[2]})
        closure_members.append({"path": row["path"], "sha256": digest, "sizeBytes": before[2]})
    if executable_relative not in seen:
        raise ValueError("Magnitude runtime closure omits executable")
    verified.sort(key=lambda item: item["path"])
    closure_members.sort(key=lambda item: item["path"])
    closure_bytes = json.dumps(closure_members, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return verified, True, hashlib.sha256(closure_bytes).hexdigest()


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
    runtime_files, runtime_closure_verified, runtime_closure_sha256 = _runtime_files(
        installation, manifest.parent, executable, deadline=deadline, should_stop=should_stop)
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
        "runtime_files": runtime_files,
        "runtime_closure_verified": runtime_closure_verified,
        "runtime_closure_sha256": runtime_closure_sha256,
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
