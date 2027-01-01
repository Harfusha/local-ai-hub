"""Read-only preflight for an existing exact installed Nomic CPU runtime."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.config import load_config
from local_ai_hub.nomic_cpu_candidate_registration import preview_nomic_cpu_heldout_registration


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-root", required=True, type=Path)
    parser.add_argument("--config-path", required=True, type=Path)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--approved-runtime-manifest-sha256", required=True)
    args = parser.parse_args()
    try:
        # A foreign or ambiguous config is not an install owner's registration.
        if (not args.config_path.is_absolute() or args.config_path.resolve(strict=True) != args.config_path
                or not args.config_path.is_file() or args.config_path.parent != args.install_root):
            raise ValueError("nomic_cpu_candidate_config_path")
        config = load_config(args.config_path, probe_hardware=True, include_capability_evidence=False)
        result = preview_nomic_cpu_heldout_registration(
            config, install_root=args.install_root, model_dir=args.model_dir, url=args.url,
            approved_runtime_manifest_sha256=args.approved_runtime_manifest_sha256)
    except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
        # Existing verifier exceptions may contain a private path; report only
        # our structured fixed codes or the error class.
        reason = str(exc)
        if not reason.startswith("nomic_cpu_candidate_") or len(reason) > 100 or not reason.replace("_", "").isalnum():
            reason = type(exc).__name__
        print(json.dumps({"status": "hold", "reason": reason, "candidate_only": True,
                          "activation_allowed": False, "settings_written": False}))
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
