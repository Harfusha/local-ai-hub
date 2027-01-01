"""Prepare reviewed package data from signed recipe bundles. Never activates models."""

import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from local_ai_hub.recipe_release_catalog import build_recipe_release_catalog


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", action="append", required=True, type=Path)
    parser.add_argument("--trusted-public-key", action="append", required=True)
    parser.add_argument("--output", required=True, type=Path, help="New absolute package-data directory")
    args = parser.parse_args()
    try:
        if len(args.bundle) > 64:
            raise ValueError("recipe_release_bundle_count_invalid")
        bundles = []
        for path in args.bundle:
            with path.open("rb") as stream:
                raw = stream.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("recipe_release_bundle_too_large")
            bundles.append(json.loads(raw))
        result = build_recipe_release_catalog(bundles, tuple(args.trusted_public_key), args.output)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
