"""Read-only aggregate counts for planning local annotation work."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3


def readiness(database: Path, targets: dict[str, int]) -> dict:
    if not targets or any(not isinstance(role, str) or not role or type(count) is not int or count < 1
                          for role, count in targets.items()):
        raise ValueError("targets must map task types to positive group counts")
    uri = database.resolve(strict=True).as_uri() + "?mode=ro"
    counts = {role: {"stages": {}, "approved_groups": set()} for role in targets}
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for stage, tasks, group in db.execute("SELECT stage, task_types, group_id FROM examples"):
            for role in set(json.loads(tasks)) & targets.keys():
                entry = counts[role]
                entry["stages"][stage] = entry["stages"].get(stage, 0) + 1
                if stage == "approved":
                    entry["approved_groups"].add(group)
    for role, entry in counts.items():
        entry["approved_groups"] = len(entry["approved_groups"])
        entry["target_groups"] = targets[role]
        entry["missing_groups"] = max(0, targets[role] - entry["approved_groups"])
    return {"roles": counts, "qualification": "not_assessed",
            "group_count_note": "Declared groups only; split leakage checks still required."}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--targets", type=Path, required=True, help="JSON mapping task types to required group counts")
    args = parser.parse_args()
    print(json.dumps(readiness(args.database, json.loads(args.targets.read_text(encoding="utf-8"))), indent=2))


if __name__ == "__main__":
    main()
