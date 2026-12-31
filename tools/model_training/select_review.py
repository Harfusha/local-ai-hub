"""Select local examples for review without exporting their content."""
import argparse
from collections import deque
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3


def select(records, limit):
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be positive")
    queues = {}
    for record in records:
        if record["stage"] not in {"raw", "normalized", "candidate"}:
            continue
        sample = record["sample"]
        quality = sample.get("quality") or {}
        feedback = sample.get("feedback") or {}
        quality = quality if isinstance(quality, dict) else {}
        feedback = feedback if isinstance(feedback, dict) else {}
        result = sample.get("result")
        result = result if isinstance(result, dict) else {}
        proposal = record.get("proposal") or {}
        confidence = proposal.get("confidence", quality.get("confidence", result.get("confidence")))
        reasons = []
        if type(confidence) in (float, int) and math.isfinite(confidence) and 0 <= confidence < .6:
            reasons.append("low_confidence")
        if quality.get("disagreement") is True:
            reasons.append("disagreement")
        if feedback.get("corrected") is True:
            reasons.append("user_correction")
        if sample.get("repair") is not None:
            reasons.append("repair_present")
        if quality.get("error") or feedback.get("incorrect") is True:
            reasons.append("observed_error")
        for role in record["task_types"]:
            queues.setdefault(role, []).append((len(reasons), record["record_id"], record["group_id"], reasons))
    queues = {role: deque(sorted(queue, key=lambda item: (-item[0], item[1])))
              for role, queue in queues.items()}
    selected, groups = [], set()
    while queues and len(selected) < limit:
        for role in sorted(list(queues)):
            queue = queues[role]
            while queue and queue[0][2] in groups:
                queue.popleft()
            if not queue:
                del queues[role]
                continue
            _, record_id, group, reasons = queue.popleft()
            groups.add(group)
            selected.append({"record_id": record_id, "role": role, "reasons": reasons})
            if len(selected) == limit:
                break
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--confirm-local-review", action="store_true", required=True)
    args = parser.parse_args()
    uri = args.database.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        records = ({"record_id": rid, "group_id": group, "stage": stage,
                    "task_types": json.loads(tasks), "sample": json.loads(sample),
                    "proposal": json.loads(proposal) if proposal else {}}
                   for rid, group, stage, tasks, sample, proposal in db.execute(
                       "SELECT e.record_id, e.group_id, e.stage, e.task_types, e.sample_json, "
                       "(SELECT event_json FROM example_events v WHERE v.record_id=e.record_id "
                       "AND v.stage='candidate' ORDER BY v.seq DESC LIMIT 1) FROM examples e "
                       "WHERE e.stage IN ('raw','normalized','candidate')"))
        print(json.dumps(select(records, args.limit), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
