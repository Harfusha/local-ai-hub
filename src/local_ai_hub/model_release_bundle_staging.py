"""Local, pinned CAS staging for model release bundles."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .managed_artifact_store import ManagedArtifactStore
from .model_release_bundle import (
    MAX_MANIFEST_BYTES, BundleError, ModelReleaseBundle, load_model_release_bundle,
    stage_model_release_bundle_members,
)

MODEL_ROOT = Path("C:/AI/models")


class ModelReleaseBundleStagingError(ValueError):
    """Fixed safe diagnostics for a local model bundle staging request."""


def _under_root(path: Path, root: Path, *, strict: bool) -> Path:
    try:
        resolved = path.resolve(strict=strict)
        resolved.relative_to(root)
    except (OSError, ValueError, RuntimeError):
        raise ModelReleaseBundleStagingError("model_bundle_path_outside_canonical_store") from None
    if any(part.casefold() == "watsapp" for part in resolved.parts):
        raise ModelReleaseBundleStagingError("model_bundle_path_outside_canonical_store")
    return resolved


def load_local_model_release_bundle(*, manifest_path: str, manifest_sha256: str) -> ModelReleaseBundle:
    """Read and verify a local manifest without importing members or writing files."""
    if type(manifest_path) is not str or not Path(manifest_path).is_absolute():
        raise ModelReleaseBundleStagingError("model_bundle_request_invalid")
    if not MODEL_ROOT.is_dir():
        raise ModelReleaseBundleStagingError("model_bundle_canonical_store_unavailable")
    root = MODEL_ROOT.resolve(strict=True)
    manifest = _under_root(Path(manifest_path), root, strict=True)
    try:
        if not manifest.is_file() or not 0 < manifest.stat().st_size <= MAX_MANIFEST_BYTES:
            raise ModelReleaseBundleStagingError("model_bundle_manifest_invalid")
        raw = manifest.read_bytes()
        return load_model_release_bundle(raw, expected_sha256=manifest_sha256)
    except ModelReleaseBundleStagingError:
        raise
    except (BundleError, OSError, RuntimeError, TypeError, ValueError):
        raise ModelReleaseBundleStagingError("model_bundle_manifest_invalid") from None


def stage_model_release_bundle_from_paths(
    *, manifest_path: str, manifest_sha256: str, source_locations: Mapping[str, str],
    artifact_store_root: str, staging_authorized: bool,
) -> dict[str, Any]:
    """Stage local pinned bytes into shared CAS. Never downloads, qualifies, or activates."""
    if staging_authorized is not True:
        raise ModelReleaseBundleStagingError("model_bundle_staging_authorization_required")
    if (type(manifest_path) is not str or not Path(manifest_path).is_absolute()
            or type(artifact_store_root) is not str or not Path(artifact_store_root).is_absolute()
            or not isinstance(source_locations, Mapping) or len(source_locations) > 64
            or any(type(name) is not str or type(path) is not str or not Path(path).is_absolute()
                   for name, path in source_locations.items())):
        raise ModelReleaseBundleStagingError("model_bundle_request_invalid")
    if not MODEL_ROOT.is_dir():
        raise ModelReleaseBundleStagingError("model_bundle_canonical_store_unavailable")
    root = MODEL_ROOT.resolve(strict=True)
    store_root = _under_root(Path(artifact_store_root), root, strict=False)
    if store_root == root:
        raise ModelReleaseBundleStagingError("model_bundle_store_root_invalid")
    sources = {
        name: str(_under_root(Path(path), root, strict=True))
        for name, path in source_locations.items()
    }
    manifest = _under_root(Path(manifest_path), root, strict=True)
    try:
        if not manifest.is_file() or not 0 < manifest.stat().st_size <= MAX_MANIFEST_BYTES:
            raise ModelReleaseBundleStagingError("model_bundle_manifest_invalid")
        raw = manifest.read_bytes()
        store = ManagedArtifactStore(store_root)
    except ModelReleaseBundleStagingError:
        raise
    except (OSError, RuntimeError, TypeError, ValueError):
        raise ModelReleaseBundleStagingError("model_bundle_manifest_invalid") from None
    try:
        return stage_model_release_bundle_members(
            raw, expected_sha256=manifest_sha256, source_locations=sources, artifact_store=store,
        )
    except BundleError:
        raise
    except (OSError, RuntimeError, TypeError, ValueError):
        raise ModelReleaseBundleStagingError("model_bundle_stage_failed") from None
