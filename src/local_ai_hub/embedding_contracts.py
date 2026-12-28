from __future__ import annotations

import hashlib
import os
import re
import stat
import threading
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any


_E5_MODEL = "intfloat/multilingual-e5-small"
_E5_REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
_E5_CUDA_PRECISION = "e5-torch-cuda-fp32-no-tf32-v1"
_E5_TOKENIZER_LOCK = threading.Lock()
_E5_TOKENIZER_HASHES = {
    "config.json": "69137736cab8b8903a07fe8afaafdda25aac55415a12a55d1bffa9f581abf959",
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    "tokenizer_config.json": "a1d6bc8734a6f635dc158508bef000f8e2e5a759c7d92f984b2c86e5ff53425b",
    "sentencepiece.bpe.model": "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865",
    "special_tokens_map.json": "d05497f1da52c5e09554c0cd874037a083e1dc1b9cfd48034d1c717f1afc07a7",
}


# Exact source checkpoint and SentenceTransformers metadata from the verified
# public revision. Tokenizer-only callers keep the much smaller contract above.
_E5_SOURCE_FILES: dict[str, tuple[int, str]] = {
    "model.safetensors": (470641600, "1a55775f53449dac10a2bcbc312469fac40b96d53198c407081a831f81c98477"),
    "modules.json": (387, "c6e29747481e8b5dd2b58401966aeac910de39092f90cda9a704b1545f902b04"),
    "1_Pooling/config.json": (200, "987f7a67a38fa564c849bb5d277c52ab9088a84368fc0be31a354125aebb12a0"),
    "sentence_bert_config.json": (57, "948201d8329907aae938fa62f9ceeed53f5694dacc2b87b9f3b78b37ee986529"),
    **{name: (size, _E5_TOKENIZER_HASHES[name]) for name, size in {
        "config.json": 655, "tokenizer.json": 17082730,
        "tokenizer_config.json": 443, "sentencepiece.bpe.model": 5069051,
        "special_tokens_map.json": 167,
    }.items()},
}


def _file_identity(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _source_observation(path: Path, repository: Path) -> tuple[Path, tuple[int, int, int, int]]:
    resolved = path.resolve(strict=True)
    if repository not in resolved.parents:
        raise ValueError("E5 snapshot artifact escapes its exact repository")
    info = resolved.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("E5 snapshot artifact is not a regular file")
    return resolved, _file_identity(info)


def _check_e5_source_layout(root: Path, repository: Path) -> None:
    # The loader may prefer an alternate cached IR or optional model config
    # over the verified source weights. Do not silently admit such artifacts.
    docs = {"README.md", "LICENSE", "LICENSE.txt", ".gitattributes"}
    expected_roots = {name.split("/", 1)[0] for name in _E5_SOURCE_FILES}
    for child in root.iterdir():
        if child.name in docs:
            _source_observation(child, repository)
        elif child.name not in expected_roots:
            raise ValueError(f"unverified E5 source artifact: {child.name}")
        elif child.name == "1_Pooling":
            if child.is_symlink() or not child.is_dir() or child.resolve(strict=True) != child:
                raise ValueError("unexpected E5 pooling directory")
            for entry in child.iterdir():
                if entry.name != "config.json":
                    raise ValueError("unverified E5 pooling artifact")


@dataclass(frozen=True)
class VerifiedE5Snapshot:
    path: Path
    repository: Path
    weight_digest: str
    observations: tuple[tuple[str, tuple[Path, tuple[int, int, int, int]]], ...]
    change_observations: tuple[tuple[Path, tuple[int, ...]], ...] = ()

    def still_matches(self) -> bool:
        from .model_file_identity import model_file_stat_identity

        try:
            _check_e5_source_layout(self.path, self.repository)
            return (all(_source_observation(self.path / name, self.repository) == identity
                        for name, identity in self.observations)
                    and all(model_file_stat_identity(path) == identity
                            for path, identity in self.change_observations))
        except (OSError, ValueError, RuntimeError):
            return False


def e5_cuda_precision_contract(config: dict[str, Any]) -> str | None:
    """Only the explicitly selected managed CUDA route gets this space marker."""
    models = config.get("models", {})
    if not isinstance(models, dict):
        return None
    marker = models.get("embedding_precision_contract")
    if marker is None:
        return None
    if (not isinstance(marker, str) or marker != _E5_CUDA_PRECISION or models.get("embedding") != _E5_MODEL
            or models.get("embedding_revision") != _E5_REVISION
            or models.get("embedding_digest") != _E5_SOURCE_FILES["model.safetensors"][1]
            or models.get("embedding_backend") != "sentence-transformers"
            or not isinstance(models.get("embedding_device"), str)
            or re.fullmatch(r"cuda:(?:0|[1-9][0-9]{0,2})", models["embedding_device"]) is None
            or models.get("embedding_dimension") != 384 or models.get("embedding_normalized") is not True
            or models.get("allow_hf_downloads") is not False
            or config.get("cpu_retrieval", {}).get("embedding_max_seq_length") != 512
            or config.get("cpu_retrieval", {}).get("embedding_trust_remote_code") is not False):
        raise ValueError("invalid managed E5 CUDA precision contract")
    return marker


def _local_e5_snapshot_path() -> tuple[Path, Path]:
    from huggingface_hub import snapshot_download

    snapshot = Path(snapshot_download(repo_id=_E5_MODEL, revision=_E5_REVISION, local_files_only=True))
    if (snapshot.name != _E5_REVISION or snapshot.parent.name != "snapshots"
            or snapshot.parent.parent.name != "models--intfloat--multilingual-e5-small" or snapshot.is_symlink()):
        raise ValueError("unexpected E5 snapshot identity")
    repository = snapshot.parent.parent.resolve(strict=True)
    root = snapshot.resolve(strict=True)
    if repository.name != "models--intfloat--multilingual-e5-small" or root != repository / "snapshots" / _E5_REVISION:
        raise ValueError("unexpected E5 snapshot directory")
    return root, repository


def local_e5_weight_bytes() -> int | None:
    """Pre-admission size estimate for this exact revision, not refs/main."""
    try:
        root, repository = _local_e5_snapshot_path()
        _, observed = _source_observation(root / "model.safetensors", repository)
        size = _E5_SOURCE_FILES["model.safetensors"][0]
        return size if observed[2] == size else None
    except (ImportError, OSError, ValueError, RuntimeError):
        return None


def verified_local_e5_snapshot(*, check: Callable[[], None] | None = None) -> VerifiedE5Snapshot:
    """Verify exact installed E5 once per identity in the long-lived Hub."""
    from .model_file_identity import MODEL_VERIFICATION_CACHE, model_file_stat_identity

    root, repository = _local_e5_snapshot_path()
    key = ("e5-source", str(root), _E5_MODEL, _E5_REVISION, tuple(sorted(_E5_SOURCE_FILES.items())))

    def observe() -> tuple[tuple[str, tuple[Path, tuple[int, int, int, int]], tuple[int, ...]], ...]:
        _check_e5_source_layout(root, repository)
        observations = []
        for name, (size, _) in sorted(_E5_SOURCE_FILES.items()):
            if check is not None:
                check()
            resolved, before = _source_observation(root / name, repository)
            if before[2] != size:
                raise ValueError(f"E5 source artifact size mismatch: {name}")
            observations.append((name, (resolved, before), model_file_stat_identity(resolved)))
        return tuple(observations)

    verified = MODEL_VERIFICATION_CACHE.verify(key, observe=observe,
        verify=lambda: _verify_local_e5_snapshot(root, repository, check=check))
    if not isinstance(verified, VerifiedE5Snapshot):
        raise ValueError("Invalid E5 verification result")
    return verified


def _verify_local_e5_snapshot(root: Path, repository: Path, *, check: Callable[[], None] | None = None) -> VerifiedE5Snapshot:
    from .model_file_identity import ModelFileChangeTimeUnavailable, model_file_stat_identity

    _check_e5_source_layout(root, repository)
    observations = []
    change_observations = []
    change_identity_available = True
    for name, (size, expected) in sorted(_E5_SOURCE_FILES.items()):
        if check is not None:
            check()
        path = root / name
        resolved, before = _source_observation(path, repository)
        if before[2] != size:
            raise ValueError(f"E5 source artifact size mismatch: {name}")
        try:
            change_before = model_file_stat_identity(resolved)
        except ModelFileChangeTimeUnavailable:
            change_before = None
            change_identity_available = False
        digest = hashlib.sha256()
        with resolved.open("rb") as handle:
            if _file_identity(os.fstat(handle.fileno())) != before:
                raise ValueError(f"E5 source artifact changed: {name}")
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                if check is not None:
                    check()
                digest.update(block)
            if _file_identity(os.fstat(handle.fileno())) != before:
                raise ValueError(f"E5 source artifact changed: {name}")
        if digest.hexdigest() != expected:
            raise ValueError(f"E5 source artifact SHA-256 mismatch: {name}")
        if _source_observation(path, repository) != (resolved, before):
            raise ValueError(f"E5 source artifact changed: {name}")
        observations.append((name, (resolved, before)))
        if change_before is not None:
            if model_file_stat_identity(resolved) != change_before:
                raise ValueError(f"E5 source artifact changed: {name}")
            change_observations.append((resolved, change_before))
    verified = VerifiedE5Snapshot(root, repository, _E5_SOURCE_FILES["model.safetensors"][1],
                                  tuple(observations), tuple(change_observations) if change_identity_available else ())
    if not verified.still_matches():
        raise ValueError("E5 source snapshot changed during verification")
    return verified


@lru_cache(maxsize=1)
def _cached_e5_tokenizer() -> Any:
    """Read only the already cached, verified tokenizer for the exact revision."""
    from huggingface_hub import snapshot_download
    from transformers import AutoTokenizer

    snapshot = Path(snapshot_download(repo_id=_E5_MODEL, revision=_E5_REVISION, local_files_only=True))
    if snapshot.name != _E5_REVISION:
        raise ValueError("unexpected tokenizer snapshot")
    for name, expected in _E5_TOKENIZER_HASHES.items():
        with (snapshot / name).open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                raise ValueError("tokenizer artifact mismatch")
    return AutoTokenizer.from_pretrained(snapshot, local_files_only=True, trust_remote_code=False)


def local_e5_tokenizer() -> Any:
    # Full-index workers and owned-model requests share one immutable tokenizer.
    with _E5_TOKENIZER_LOCK:
        return _cached_e5_tokenizer()
