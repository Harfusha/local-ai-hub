"""Explicitly stage a pinned model release bundle into the central model CAS."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from local_ai_hub.managed_artifact_store import ManagedArtifactStore
from local_ai_hub.model_release_bundle import (
    MAX_MANIFEST_BYTES, BundleError, stage_model_release_bundle_members,
)

MODEL_ROOT = Path("C:/AI/models")


class BundleStageCLIError(ValueError):
    """Fixed safe diagnostic for invalid local staging requests."""


def _under_root(path: Path, root: Path, *, strict: bool) -> Path:
    try:
        resolved = path.resolve(strict=strict)
        resolved.relative_to(root)
    except (OSError, ValueError, RuntimeError):
        raise BundleStageCLIError("model_bundle_path_outside_canonical_store") from None
    if any(part.casefold() == "watsapp" for part in resolved.parts):
        raise BundleStageCLIError("model_bundle_path_outside_canonical_store")
    return resolved


def stage_request(request_path: Path, *, staging_authorized: bool) -> dict[str, Any]:
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        raise BundleStageCLIError("model_bundle_request_invalid") from None
    keys = {"manifest_path", "manifest_sha256", "source_locations", "artifact_store_root"}
    if type(request) is not dict or set(request) != keys:
        raise BundleStageCLIError("model_bundle_request_invalid")
    if staging_authorized is not True:
        raise BundleStageCLIError("model_bundle_staging_authorization_required")
    if not MODEL_ROOT.is_dir():
        raise BundleStageCLIError("model_bundle_canonical_store_unavailable")
    root = MODEL_ROOT.resolve(strict=True)
    manifest_path = request.get("manifest_path")
    store_path = request.get("artifact_store_root")
    source_locations = request.get("source_locations")
    if (type(manifest_path) is not str or not Path(manifest_path).is_absolute()
            or type(store_path) is not str or not Path(store_path).is_absolute()
            or type(source_locations) is not dict
            or any(type(name) is not str or type(path) is not str or not Path(path).is_absolute()
                   for name, path in source_locations.items())):
        raise BundleStageCLIError("model_bundle_request_invalid")
    store_root = _under_root(Path(store_path), root, strict=False)
    if store_root == root:
        raise BundleStageCLIError("model_bundle_store_root_invalid")
    sources = {
        name: str(_under_root(Path(path), root, strict=True))
        for name, path in source_locations.items()
    }
    manifest = Path(manifest_path)
    try:
        if not manifest.is_file() or not 0 < manifest.stat().st_size <= MAX_MANIFEST_BYTES:
            raise BundleStageCLIError("model_bundle_manifest_invalid")
        raw = manifest.read_bytes()
    except OSError:
        raise BundleStageCLIError("model_bundle_manifest_invalid") from None
    try:
        return stage_model_release_bundle_members(
            raw, expected_sha256=request["manifest_sha256"], source_locations=sources,
            artifact_store=ManagedArtifactStore(store_root),
        )
    except BundleError:
        raise
    except (OSError, RuntimeError, TypeError, ValueError):
        raise BundleStageCLIError("model_bundle_stage_failed") from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True, type=Path, help="JSON staging request")
    parser.add_argument("--authorize-staging", action="store_true", help="authorize immutable CAS staging")
    args = parser.parse_args(argv)
    try:
        result = {"success": True, **stage_request(args.request, staging_authorized=args.authorize_staging)}
        code = 0
    except (BundleStageCLIError, BundleError) as exc:
        result = {"success": False, "error": str(exc)}
        code = 2
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
