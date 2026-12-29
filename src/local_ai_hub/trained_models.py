"""Pinned, integrity-checked downloads for the selected public Hub models."""
from __future__ import annotations

import hashlib
import os
import re
import stat
from itertools import islice
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import BinaryIO, Mapping, cast


TRAINED_MODEL_FILES: dict[str, list[str]] = {
    "Harfusha/local-ai-hub-laya-run-expanded": [
        "model.safetensors", "rl_agent_config.json", "encoder/config.json",
        "tokenizer/tokenizer.json", "tokenizer/tokenizer_config.json",
        "README.md", "LICENSE",
    ],
    "Harfusha/local-ai-hub-bge-small-en-v1-5-code": [
        "*.json", "*.safetensors", "1_Pooling/*.json", "README.md",
    ],
    "BAAI/bge-reranker-v2-m3": [
        "config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json",
        "sentencepiece.bpe.model", "special_tokens_map.json", "README.md",
    ],
}


TRAINED_BGE_EMBEDDER = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
TRAINED_BGE_REVISION = "7bdcdf89c776fadc557b189c42b754d89d7832d1"
TRAINED_BGE_WEIGHT_SHA256 = "1498c33b81574971cbbd14fb29a6a4936db2a87729fb417744055ea33ea79851"
_TRAINED_BGE_WEIGHT_BYTES = 133_462_128


def local_trained_bge_weight_bytes() -> int | None:
    return pinned_local_weight_bytes(TRAINED_BGE_EMBEDDER, TRAINED_BGE_REVISION,
                                    TRAINED_BGE_WEIGHT_SHA256, _TRAINED_BGE_WEIGHT_BYTES)


def pinned_local_weight_bytes(repo_id: str, revision: str, weight_sha256: str, weight_size: int) -> int | None:
    """Metadata-only capacity estimate for one exact known single-weight pin.

    The physical owner still verifies its configured hash before loading.
    Unknown, ambiguous or changed-size sources must not admit execution.
    """
    from .reparse_points import _is_symlink_or_reparse_point

    if (not isinstance(repo_id, str) or repo_id not in TRAINED_MODEL_FILES or not _pinned_revision(revision)
            or not isinstance(weight_sha256, str) or re.fullmatch(r"[a-f0-9]{64}", weight_sha256) is None
            or type(weight_size) is not int or weight_size <= 0):
        return None
    try:
        from huggingface_hub import snapshot_download

        # Advisory sizing needs only the pinned local weight; a complete HF
        # repository snapshot is unnecessary and may intentionally be partial.
        snapshot = Path(snapshot_download(repo_id=repo_id, revision=revision,
                                          allow_patterns=["model.safetensors"], local_files_only=True))
        repo = snapshot.parent.parent
        if (snapshot.name != revision or snapshot.parent.name != "snapshots"
                or repo.name != "models--" + repo_id.replace("/", "--")
                or any(not item.is_dir() or _is_symlink_or_reparse_point(item)
                       for item in (repo, snapshot.parent, snapshot))):
            return None
        repository = repo.resolve(strict=True)
        root = snapshot.resolve(strict=True)
        if root != repository / "snapshots" / revision:
            return None
        entries = list(islice(root.iterdir(), 33))
        if (len(entries) > 32 or any(item.name != "model.safetensors"
                and item.suffix.lower() in {".safetensors", ".bin", ".pt", ".pth"} for item in entries)):
            return None
        source = root / "model.safetensors"
        weight = source
        if weight.is_symlink():
            # Only the standard, content-addressed HF blob link is unambiguous.
            # Never follow a junction, arbitrary filename, or out-of-repo target.
            blobs = repository / "blobs"
            if _is_symlink_or_reparse_point(blobs):
                return None
            target = weight.resolve(strict=True)
            if target != blobs / weight_sha256:
                return None
            weight = target
        if _is_symlink_or_reparse_point(weight):
            return None
        info = weight.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != weight_size:
            return None
        # A concurrent replacement must not turn a verified estimate into a
        # smaller, unrelated file. No digest/loaded-model claim is made here.
        current = weight.lstat()
        if (source.resolve(strict=True) != weight or _is_symlink_or_reparse_point(weight)
                or (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != (
                    current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns)):
            return None
        return weight_size
    except (ImportError, OSError, RuntimeError, TypeError, ValueError):
        return None


def _pinned_revision(revision: object) -> bool:
    return isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{40}", revision) is not None


def _valid_hash_manifest(hashes: Mapping[str, str]) -> bool:
    if not hashes:
        return False
    for relative, digest in hashes.items():
        if not isinstance(relative, str) or not relative or "\x00" in relative:
            return False
        posix_path = PurePosixPath(relative)
        windows_path = PureWindowsPath(relative)
        if (
            posix_path.is_absolute() or posix_path.root
            or windows_path.is_absolute() or windows_path.root or windows_path.drive
            or ".." in posix_path.parts or ".." in windows_path.parts
        ):
            return False
        if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            return False
    return True


def verify_hash_manifest(directory: str | Path, hashes: Mapping[str, str]) -> dict[str, str]:
    """Verify every declared artifact and return its observed SHA-256 digest."""
    if not isinstance(hashes, Mapping) or not _valid_hash_manifest(hashes):
        raise ValueError("trained model hash manifest is invalid")
    root = Path(directory).resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError("trained model snapshot is not a directory")
    verified: dict[str, str] = {}
    for relative, expected in sorted(hashes.items()):
        path = root / relative
        if not path.is_file():
            raise FileNotFoundError(f"required trained model file is absent: {relative}")
        actual = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                actual.update(chunk)
        observed = actual.hexdigest()
        if observed != expected:
            raise ValueError(f"trained model SHA-256 mismatch: {relative}")
        verified[relative] = observed
    return verified


_FileObservation = tuple[str, str, tuple[int, ...]]


def observe_hash_manifest(directory: str | Path, hashes: Mapping[str, str]) -> tuple[_FileObservation, ...]:
    """Cheap exact metadata for declared artifact identities, no content hashing."""
    from .model_file_identity import model_file_stat_identity

    if not isinstance(hashes, Mapping) or not _valid_hash_manifest(hashes):
        raise ValueError("trained model hash manifest is invalid")
    root = Path(directory).resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError("trained model snapshot is not a directory")
    observations = []
    for relative in sorted(hashes):
        path = root / relative
        resolved = path.resolve(strict=True)
        if not stat.S_ISREG(resolved.stat().st_mode):
            raise FileNotFoundError(f"required trained model file is absent: {relative}")
        observations.append((relative, str(resolved), model_file_stat_identity(resolved)))
    return tuple(observations)


def _hash_manifest_cache_key(root: Path, hashes: Mapping[str, str], identity: tuple[str, ...]) -> tuple[str, str, tuple[str, ...], tuple[tuple[str, str], ...]]:
    return ("hash-manifest", str(root), identity, tuple(sorted(hashes.items())))


def verified_hash_manifest_receipt(directory: str | Path, hashes: Mapping[str, str], *,
                                   identity: tuple[str, ...] = ()) -> tuple[dict[str, str], tuple[tuple[str, str, tuple[int, ...]], ...] | None]:
    """Actual verified hashes and the exact observation bound to their proof.

    No observation means the filesystem could not support reuse: recipients
    must independently verify rather than treating an unavailable receipt as a proof.
    """
    from .model_file_identity import MODEL_VERIFICATION_CACHE

    if not isinstance(hashes, Mapping) or not _valid_hash_manifest(hashes):
        raise ValueError("trained model hash manifest is invalid")
    expected = dict(hashes)
    root = Path(directory).resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError("trained model snapshot is not a directory")
    key = _hash_manifest_cache_key(root, expected, identity)
    result, metadata = MODEL_VERIFICATION_CACHE.verify_with_observation(
        key, observe=lambda: observe_hash_manifest(root, expected),
        verify=lambda: verify_hash_manifest(root, expected))
    return dict(result), metadata


def verify_hash_manifest_once(directory: str | Path, hashes: Mapping[str, str], *,
                              identity: tuple[str, ...] = ()) -> dict[str, str]:
    """Re-use actual verification for model loads, not explicit integrity checks."""
    result, _ = verified_hash_manifest_receipt(directory, hashes, identity=identity)
    return result


def selected_model_revision(revision: object) -> str:
    """Return a configured immutable Hugging Face commit, rejecting moving refs."""
    if not _pinned_revision(revision):
        raise ValueError("trained model revision must be a pinned Hugging Face commit")
    return cast(str, revision)


def laya_checkpoint_configuration(config: Mapping[str, object]) -> tuple[str | None, tuple[str, ...]]:
    """Report the selected checkpoint source and invalid or missing fields without opening files."""
    checkpoint_path = config.get("checkpoint_path", "")
    revision = config.get("revision", "")
    hashes = config.get("expected_sha256", {})
    if checkpoint_path != "" or revision != "" or hashes != {}:
        path = Path(checkpoint_path) if isinstance(checkpoint_path, str) and "\x00" not in checkpoint_path else None
        valid_hashes = (
            isinstance(hashes, dict)
            and _valid_hash_manifest(hashes)
            and {"model.safetensors", "tokenizer/tokenizer.json"}.issubset(hashes)
        )
        fields = {
            "checkpoint_path": path is not None and path.is_absolute() and 0 < len(path.name) <= 128,
            "revision": revision == "" or (
                isinstance(revision, str) and path is not None and path.name == revision
            ),
            "expected_sha256": hashes == {} or valid_hashes,
        }
        return "local", tuple(field for field, valid in fields.items() if not valid)

    repo_id = config.get("hf_repo_id", "")
    revision = config.get("hf_revision", "")
    hashes = config.get("hf_sha256", {})
    if repo_id != "" or revision != "" or hashes != {}:
        has_model_identity = (
            isinstance(hashes, dict)
            and _valid_hash_manifest(hashes)
            and {"model.safetensors", "tokenizer/tokenizer.json"}.issubset(hashes)
        )
        fields = {
            "hf_repo_id": isinstance(repo_id, str) and repo_id == "Harfusha/local-ai-hub-laya-run-expanded",
            "hf_revision": revision == "" or _pinned_revision(revision),
            "hf_sha256": hashes == {} or has_model_identity,
        }
        return "hf", tuple(field for field, valid in fields.items() if not valid)
    return None, ("checkpoint_path", "revision", "expected_sha256")


def _seed_local_laya_discovery(root: Path, hashes: Mapping[str, str], identity: tuple[str, ...],
                               observations: tuple[_FileObservation, ...]) -> None:
    """Reuse only discovery bytes bound to the exact strong load observation."""
    from .model_file_identity import MODEL_VERIFICATION_CACHE

    def current() -> tuple[_FileObservation, ...]:
        metadata = observe_hash_manifest(root, hashes)
        if metadata != observations:
            raise ValueError("Laya checkpoint changed during local discovery")
        return metadata

    try:
        MODEL_VERIFICATION_CACHE.verify_with_observation(
            _hash_manifest_cache_key(root, hashes, identity), observe=current,
            verify=lambda: dict(hashes), require_reliable_observation=True,
        )
    except (OSError, RuntimeError, ValueError):
        # Discovery still supplies the original observed digest contract.
        # The physical loader performs its independent verification when a
        # strong current identity could not bind those bytes to the cache.
        pass


def _observe_local_laya_hashes(directory: Path, *, hf_cache: bool = False,
                               cache_identity: tuple[str, ...] | None = None) -> dict[str, str]:
    """Identify an operator-selected local snapshot for the worker handoff."""
    root = directory.resolve(strict=True)
    required = {"rl_agent_config.json", "model.safetensors", "tokenizer/tokenizer.json"}
    optional = {"encoder/config.json", "tokenizer/tokenizer_config.json"}
    observed: dict[str, str] = {}
    # Only the complete explicitly unpinned local selection can prime the
    # later load. Preserve independent verification for a partial inventory,
    # an HF selection, or any unavailable/changeable source observation.
    observations: list[_FileObservation] | None = None
    if cache_identity is not None and not hf_cache:
        from .model_file_identity import model_file_stat_identity

        try:
            if all((root / relative).is_file() for relative in optional):
                observations = []
        except OSError:
            pass

    def same_descriptor(source: BinaryIO, identity: tuple[int, ...]) -> bool:
        try:
            info = os.fstat(source.fileno())
            return stat.S_ISREG(info.st_mode) and (
                info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
            ) == identity[:5]
        except (OSError, ValueError):
            return False

    for relative in sorted(required | optional):
        path = root / relative
        if relative in optional and not path.exists():
            observations = None
            continue
        if not path.is_file():
            raise FileNotFoundError("installed Laya checkpoint is incomplete")
        resolved = path.resolve(strict=True)
        blob_root = root.parent.parent / "blobs"
        in_cache = (
            hf_cache and root.parent.name == "snapshots" and _pinned_revision(root.name)
            and blob_root.is_dir() and resolved.is_relative_to(blob_root.resolve(strict=True))
        )
        if not resolved.is_relative_to(root) and not in_cache:
            raise ValueError("local Laya checkpoint contains an external file link")
        before = None
        if observations is not None:
            try:
                before = model_file_stat_identity(resolved)
            except (OSError, RuntimeError, ValueError):
                observations = None
        digest = hashlib.sha256()
        bytes_read = 0
        with path.open("rb") as source:
            if observations is not None and (before is None or not same_descriptor(source, before)):
                observations = None
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
                if observations is not None:
                    bytes_read += len(chunk)
            if observations is not None:
                if before is None or bytes_read != before[2] or not same_descriptor(source, before):
                    observations = None
                else:
                    observations.append((relative, str(resolved), before))
        observed[relative] = digest.hexdigest()
    if not required.issubset(observed):
        raise FileNotFoundError("installed Laya checkpoint is incomplete")
    if observations is not None and cache_identity is not None and set(observed) == required | optional:
        _seed_local_laya_discovery(root, observed, cache_identity, tuple(observations))
    return observed


def download_trained_model(
    repo_id: str,
    revision: str,
    expected_sha256: str | Mapping[str, str],
    *,
    allow_download: bool = False,
    required_files: tuple[str, ...] = (),
) -> Path:
    """Use an exact installed pin first; acquire only genuinely missing bytes."""
    patterns = TRAINED_MODEL_FILES.get(repo_id)
    if patterns is None:
        raise ValueError(f"trained model repository is not allowlisted: {repo_id}")
    if not _pinned_revision(revision):
        raise ValueError("trained model revision must be a pinned Hugging Face commit")
    if type(allow_download) is not bool:
        raise ValueError("allow_download must be a boolean")
    if isinstance(expected_sha256, str):
        expected = {"model.safetensors": expected_sha256}
    elif isinstance(expected_sha256, Mapping):
        expected = dict(expected_sha256)
    else:
        raise ValueError("trained model hash manifest is invalid")
    if not expected:
        raise ValueError("trained model artifact hashes are required")
    if not _valid_hash_manifest(expected):
        raise ValueError("trained model hash manifest is invalid")
    if "model.safetensors" not in expected:
        raise ValueError("trained model hash manifest must include model.safetensors")
    if (not isinstance(required_files, tuple)
            or any(not isinstance(name, str) or not _valid_hash_manifest({name: "0" * 64})
                   for name in required_files)):
        raise ValueError("invalid required trained model file list")
    from huggingface_hub import snapshot_download

    def resolve(local_only: bool) -> Path:
        snapshot = Path(snapshot_download(
            repo_id=repo_id,
            revision=revision,
            allow_patterns=patterns,
            local_files_only=local_only,
        ))
        # A corrupt declared weight must not be hidden by another missing
        # bundle member and an implicit external repair attempt.
        try:
            verify_hash_manifest_once(snapshot, expected, identity=(repo_id, revision))
        except FileNotFoundError:
            if local_only and allow_download and len(expected) > 1:
                # The full receipt observes every member before hashing. A missing
                # sidecar can therefore hide corruption in the remaining files.
                present = {name: digest for name, digest in expected.items() if (snapshot / name).is_file()}
                if present:
                    verify_hash_manifest_once(snapshot, present, identity=(repo_id, revision))
            raise
        for filename in required_files:
            if not (snapshot / filename).is_file():
                raise FileNotFoundError(f"missing trained model file: {filename}")
        return snapshot

    try:
        return resolve(True)
    except FileNotFoundError as exc:
        # huggingface_hub LocalEntryNotFoundError is also FileNotFoundError.
        # Only true absence can trigger the one explicitly allowed acquisition;
        # hash mismatch, permission/network/other errors remain visible.
        if not allow_download:
            raise FileNotFoundError(
                f"Missing local model {repo_id}@{revision}, downloads disabled: {exc}"
            ) from exc
    return resolve(False)


def resolve_runtime_trained_model(
    repo_id: str, revision: str, expected_sha256: str | Mapping[str, str], *, allow_download: bool = False,
) -> Path:
    """Use a local snapshot without requiring manually supplied pins.

    Downloads still require the explicit pinned, verified artifact contract.
    An explicitly supplied hash is always checked.
    """
    if repo_id not in TRAINED_MODEL_FILES:
        raise ValueError(f"trained model repository is not allowlisted: {repo_id}")
    if revision and not _pinned_revision(revision):
        raise ValueError("trained model revision must be a pinned Hugging Face commit")
    if revision and expected_sha256:
        if (allow_download is True or repo_id == "BAAI/bge-reranker-v2-m3") and repo_id in {
            "Harfusha/local-ai-hub-bge-small-en-v1-5-code",
            "BAAI/bge-reranker-v2-m3",
        }:
            # CUDA workers receive a local directory. A cached weights file
            # alone does not guarantee that the tokenizer and modules exist.
            required = ["config.json", "tokenizer.json", "tokenizer_config.json"]
            if repo_id == "Harfusha/local-ai-hub-bge-small-en-v1-5-code":
                required.extend(["modules.json", "1_Pooling/config.json"])
            else:
                # Stock BGE is a native sequence classifier, not a SentenceTransformer module bundle.
                required.extend(["sentencepiece.bpe.model", "special_tokens_map.json"])
            return download_trained_model(
                repo_id, revision, expected_sha256, allow_download=allow_download,
                required_files=tuple(required),
            )
        return download_trained_model(repo_id, revision, expected_sha256, allow_download=allow_download)
    from huggingface_hub import snapshot_download

    snapshot = Path(snapshot_download(
        repo_id=repo_id, revision=revision or None, allow_patterns=TRAINED_MODEL_FILES[repo_id],
        local_files_only=True,
    ))
    if expected_sha256:
        hashes = ({"model.safetensors": expected_sha256} if isinstance(expected_sha256, str)
                  else expected_sha256)
        verify_hash_manifest_once(snapshot, hashes, identity=(repo_id, revision))
    return snapshot


def laya_downloads_allowed(models_cfg: Mapping[str, object]) -> bool:
    return models_cfg.get("allow_laya_downloads") is True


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
        path = Path(cast(str, runtime_cfg["checkpoint_path"]))
        revision = cast(str, runtime_cfg.get("revision") or path.name)
        hashes = cast(dict[str, str], runtime_cfg.get("expected_sha256", {}))
        if not hashes:
            hashes = _observe_local_laya_hashes(
                path, cache_identity=("Harfusha/local-ai-hub-laya-run-expanded", revision),
            )
        return str(path), revision, hashes

    repo_id = cast(str, runtime_cfg["hf_repo_id"])
    hf_revision = cast(str, runtime_cfg.get("hf_revision", ""))
    hf_sha256 = cast(dict[str, str], runtime_cfg.get("hf_sha256", {}))
    if hf_revision and hf_sha256:
        checkpoint = download_trained_model(
            repo_id, hf_revision, hf_sha256, allow_download=laya_downloads_allowed(models_cfg),
        )
        return str(checkpoint), hf_revision, hf_sha256
    # An unpinned selection may use an existing local snapshot only. Observe
    # its actual identity and retain any explicitly supplied integrity checks.
    checkpoint = resolve_runtime_trained_model(repo_id, hf_revision, hf_sha256, allow_download=False)
    actual_revision = checkpoint.name
    if not _pinned_revision(actual_revision) or (hf_revision and actual_revision != hf_revision):
        raise ValueError("local Laya snapshot has no matching immutable revision")
    observed = _observe_local_laya_hashes(checkpoint, hf_cache=True)
    observed.update(hf_sha256)
    return str(checkpoint), actual_revision, observed
