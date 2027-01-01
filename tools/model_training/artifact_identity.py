"""Shared, deterministic identity for model files eligible for distribution."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


PUBLISH_ARTIFACT_ALLOWLIST = frozenset({
    "adapter_model.safetensors",
    "adapter_config.json",
    "model.safetensors",
    "model.safetensors.index.json",
    "config.json",
    "generation_config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "added_tokens.json",
    "vocab.json",
    "merges.txt",
    "tokenizer.model",
    "spiece.model",
})


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_pinned_json(path: Path, expected_sha256: str) -> dict:
    """Parse exactly the bytes whose identity was approved."""
    if (not isinstance(expected_sha256, str) or len(expected_sha256) != 64
            or any(c not in "0123456789abcdef" for c in expected_sha256)):
        raise ValueError("invalid pinned JSON SHA-256")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("pinned JSON identity mismatch")
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("pinned JSON must be an object")
    return value


def artifact_sha256_map(artifact_dir: Path) -> dict[str, str]:
    if not artifact_dir.is_dir() or artifact_dir.is_symlink():
        raise ValueError("candidate artifact directory is unavailable")
    if any(path.is_symlink() for path in artifact_dir.iterdir() if path.name in PUBLISH_ARTIFACT_ALLOWLIST):
        raise ValueError("allowlisted model artifacts must not be symlinks")
    files = {
        path.name: sha256_file(path)
        for path in artifact_dir.iterdir()
        if path.is_file() and path.name in PUBLISH_ARTIFACT_ALLOWLIST
    }
    if not any(name.endswith(".safetensors") for name in files):
        raise ValueError("no allowlisted safetensors model artifact found")
    return files


def artifact_bundle_sha256(files: dict[str, str]) -> str:
    canonical = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()
