"""Read-only aggregate counts for planning local annotation work."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def readiness(database: Path, targets: dict[str, int]) -> dict:
    if not targets or any(not isinstance(role, str) or not role or type(count) is not int or count < 1
                          for role, count in targets.items()):
        raise ValueError("targets must map task types to positive group counts")
    from local_ai_hub.pipeline_readiness import role_review_counts

    counts = role_review_counts(database, targets)
    for role, entry in counts.items():
        entry["target_groups"] = targets[role]
        entry["missing_groups"] = max(0, targets[role] - entry["approved_groups"])
    return {"roles": counts, "qualification": "not_assessed",
            "group_count_note": "Role-bound review metadata only; label validation and split leakage checks still required."}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--targets", type=Path, required=True, help="JSON mapping task types to required group counts")
    args = parser.parse_args()
    print(json.dumps(readiness(args.database, json.loads(args.targets.read_text(encoding="utf-8"))), indent=2))


if __name__ == "__main__":
    main()
