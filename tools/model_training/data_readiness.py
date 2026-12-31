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
    counts = {role: {"stages": {}, "approved_groups": set(), "unbound_approved_examples": 0}
              for role in targets}
    # Select only role and review flags. Sample text and labels never leave SQLite.
    query = """
        SELECT e.stage, e.task_types, e.group_id,
               json_extract(c.event_json, '$.task'),
               json_type(c.event_json, '$.teacher_verified') = 'true',
               json_type(a.event_json, '$.approved_proposal'),
               json_extract(a.event_json, '$.approved_proposal.task'),
               json_type(a.event_json, '$.human_approved') = 'true',
               (json_type(a.event_json, '$.reviewer') = 'text'
                AND length(trim(json_extract(a.event_json, '$.reviewer'))) > 0
                AND json_type(a.event_json, '$.reason') = 'text'
                AND length(trim(json_extract(a.event_json, '$.reason'))) > 0
                AND json_type(a.event_json, '$.label') = 'text'
                AND length(trim(json_extract(a.event_json, '$.label'))) > 0)
        FROM examples e
        LEFT JOIN example_events c ON c.seq = (
            SELECT MAX(seq) FROM example_events WHERE record_id=e.record_id AND stage='candidate')
        LEFT JOIN example_events a ON a.seq = (
            SELECT MAX(seq) FROM example_events WHERE record_id=e.record_id AND stage='approved')
    """
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for stage, tasks, group, task, verified, proposal_type, chosen_task, human, reviewed in db.execute(query):
            bound_task = chosen_task if proposal_type not in (None, "null") else task
            bound = verified and reviewed and (proposal_type in (None, "null") or human)
            for role in set(json.loads(tasks)) & targets.keys():
                entry = counts[role]
                entry["stages"][stage] = entry["stages"].get(stage, 0) + 1
                if stage == "approved":
                    if bound and bound_task == role:
                        entry["approved_groups"].add(group)
                    else:
                        entry["unbound_approved_examples"] += 1
    for role, entry in counts.items():
        entry["approved_groups"] = len(entry["approved_groups"])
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
