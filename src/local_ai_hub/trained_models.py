"""Pinned, integrity-checked downloads for the selected public Hub models."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Mapping, cast


TRAINED_MODEL_FILES: dict[str, list[str]] = {
    "Harfusha/local-ai-hub-laya-run-expanded": [
        "model.safetensors", "rl_agent_config.json", "encoder/config.json",
        "tokenizer/tokenizer.json", "tokenizer/tokenizer_config.json",
        "README.md", "LICENSE",
    ],
    "Harfusha/local-ai-hub-bge-small-en-v1-5-code": [
        "*.json", "*.safetensors", "1_Pooling/*.json", "README.md",
    ],
    "Harfusha/local-ai-hub-bge-reranker-v2-m3-code": [
        "*.json", "*.safetensors", "README.md", "LICENSE",
    ],
    "Harfusha/local-ai-hub-preprocess-qwen25-coder-0-5b": [
        "*.gguf", "README.md", "LICENSE",
    ],
    "Harfusha/local-ai-hub-preprocess-qwen25-coder-1-5b": [
        "*.gguf", "README.md", "LICENSE",
    ],
}


def _pinned_revision(revision: object) -> bool:
    return isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{40}", revision) is not None


def _valid_hash_manifest(hashes: Mapping[str, str]) -> bool:
    return bool(hashes) and all(
        isinstance(relative, str)
        and bool(relative)
        and "\x00" not in relative
        and not Path(relative).is_absolute()
        and ".." not in Path(relative).parts
        and isinstance(digest, str)
        and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
        for relative, digest in hashes.items()
    )


def laya_checkpoint_configuration(config: Mapping[str, object]) -> tuple[str | None, tuple[str, ...]]:
    """Report the selected checkpoint source and invalid or missing fields without opening files."""
    checkpoint_path = config.get("checkpoint_path", "")
    revision = config.get("revision", "")
    hashes = config.get("expected_sha256", {})
    if checkpoint_path != "" or revision != "" or hashes != {}:
        path = Path(checkpoint_path) if isinstance(checkpoint_path, str) and "\x00" not in checkpoint_path else None
        fields = {
            "checkpoint_path": path is not None and path.is_absolute(),
            "revision": isinstance(revision, str) and bool(revision) and path is not None and path.name == revision,
            "expected_sha256": isinstance(hashes, dict) and _valid_hash_manifest(hashes),
        }
        return "local", tuple(field for field, valid in fields.items() if not valid)

    repo_id = config.get("hf_repo_id", "")
    revision = config.get("hf_revision", "")
    hashes = config.get("hf_sha256", {})
    if repo_id != "" or revision != "" or hashes != {}:
        fields = {
            "hf_repo_id": isinstance(repo_id, str) and repo_id in TRAINED_MODEL_FILES,
            "hf_revision": _pinned_revision(revision),
            "hf_sha256": isinstance(hashes, dict) and _valid_hash_manifest(hashes),
        }
        return "hf", tuple(field for field, valid in fields.items() if not valid)
    return None, ("checkpoint_path", "revision", "expected_sha256")


def download_trained_model(
    repo_id: str,
    revision: str,
    expected_sha256: str | Mapping[str, str],
    *,
    allow_download: bool = False,
) -> Path:
    """Resolve an allowlisted pinned model, downloading only when opted in."""
    patterns = TRAINED_MODEL_FILES.get(repo_id)
    if patterns is None:
        raise ValueError(f"trained model repository is not allowlisted: {repo_id}")
    if not _pinned_revision(revision):
        raise ValueError("trained model revision must be a pinned Hugging Face commit")
    if type(allow_download) is not bool:
        raise ValueError("allow_download must be a boolean")
    from huggingface_hub import snapshot_download

    snapshot = Path(snapshot_download(
        repo_id=repo_id,
        revision=revision,
        allow_patterns=patterns,
        local_files_only=not allow_download,
    ))
    expected = ({"model.safetensors": expected_sha256}
                if isinstance(expected_sha256, str) else dict(expected_sha256))
    if not expected:
        raise ValueError("trained model artifact hashes are required")
    if not _valid_hash_manifest(expected):
        raise ValueError("trained model hash manifest is invalid")
    for relative, digest in expected.items():
        path = snapshot / relative
        if not path.is_file():
            raise FileNotFoundError(f"required trained model file is absent: {relative}")
        actual = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                actual.update(chunk)
        if actual.hexdigest() != digest:
            raise ValueError(f"trained model SHA-256 mismatch: {relative}")
    return snapshot


def laya_downloads_allowed(models_cfg: Mapping[str, object]) -> bool:
    return models_cfg.get("allow_laya_downloads", models_cfg.get("allow_hf_downloads")) is True


def resolve_laya_checkpoint(
    runtime_cfg: Mapping[str, object], models_cfg: Mapping[str, object]
) -> tuple[str, str, dict[str, str]]:
    """Resolve pinned local Laya weights; network download needs explicit config opt-in."""
    source, missing = laya_checkpoint_configuration(runtime_cfg)
    if source is None:
        raise RuntimeError("Laya checkpoint is not configured")
    if missing:
        raise RuntimeError(f"Laya checkpoint fields are missing or invalid: {', '.join(missing)}")
    if source == "local":
        return (
            cast(str, runtime_cfg["checkpoint_path"]),
            cast(str, runtime_cfg["revision"]),
            cast(dict[str, str], runtime_cfg["expected_sha256"]),
        )

    repo_id = cast(str, runtime_cfg["hf_repo_id"])
    hf_revision = cast(str, runtime_cfg["hf_revision"])
    hf_sha256 = cast(dict[str, str], runtime_cfg["hf_sha256"])
    checkpoint = download_trained_model(
        repo_id,
        hf_revision,
        hf_sha256,
        allow_download=laya_downloads_allowed(models_cfg),
    )
    return str(checkpoint), hf_revision, hf_sha256
