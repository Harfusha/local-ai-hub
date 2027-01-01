"""Stage a pinned offline Decision candidate package without activation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from local_ai_hub.decision_artifact_package import _MAX_PACKAGE, stage_decision_candidate


def _read_bounded(path: Path) -> bytes:
    with path.open("rb") as stream:
        value = stream.read(_MAX_PACKAGE + 1)
    if not value or len(value) > _MAX_PACKAGE:
        raise ValueError("candidate package is empty or exceeds its size limit")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--sha256", required=True, help="operator-pinned package SHA-256")
    args = parser.parse_args(argv)
    try:
        result = stage_decision_candidate(
            args.state_dir.expanduser(),
            _read_bounded(args.package.expanduser()),
            expected_sha256=args.sha256,
        )
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Candidate staging failed: {type(exc).__name__}\n")
    print(json.dumps({
        "candidate_id": result["candidate_id"],
        "role": result["role"],
        "reused": result["reused"],
        "status": result["status"],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
