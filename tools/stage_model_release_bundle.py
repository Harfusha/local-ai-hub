"""Explicitly stage a pinned model release bundle into the central model CAS."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from local_ai_hub.model_release_bundle import BundleError
from local_ai_hub.model_release_bundle_staging import ModelReleaseBundleStagingError


class BundleStageCLIError(ValueError):
    """Fixed safe diagnostic for invalid local staging requests."""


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
    from local_ai_hub import model_release_bundle_staging

    try:
        return model_release_bundle_staging.stage_model_release_bundle_from_paths(
            manifest_path=request["manifest_path"], manifest_sha256=request["manifest_sha256"],
            source_locations=request["source_locations"], artifact_store_root=request["artifact_store_root"],
            staging_authorized=True,
        )
    except ModelReleaseBundleStagingError as exc:
        raise BundleStageCLIError(str(exc)) from None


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
