"""Read-only, content-free role review counts for training status."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3

from .laya_decisions import DecisionCategory

TRAINING_ROLES = ("decision", "embedding", "preprocessing")


def role_review_counts(database: Path, roles=TRAINING_ROLES) -> dict:
    """Count role-bound review metadata. This does not qualify labels."""
    roles = tuple(roles)
    if not roles or any(type(role) is not str or not role for role in roles) or len(set(roles)) != len(roles):
        raise ValueError("distinct role names required")
    uri = Path(database).resolve(strict=True).as_uri() + "?mode=ro"
    counts = {role: {
        "stages": {}, "groups_by_stage": {}, "approved_groups": set(), "unbound_approved_examples": 0,
    } for role in roles}
    # Select only role and review flags. Sample text and labels never leave SQLite.
    query = """
        WITH latest AS (
            SELECT record_id, stage, MAX(seq) AS seq FROM example_events
            WHERE stage IN ('candidate', 'approved') GROUP BY record_id, stage
        )
        SELECT e.stage, e.task_types, e.group_id,
               json_extract(c.event_json, '$.task'),
               json_type(c.event_json, '$.teacher_verified') = 'true',
               json_type(a.event_json, '$.approved_proposal'),
               json_extract(a.event_json, '$.approved_proposal.task'),
               json_type(a.event_json, '$.human_approved') = 'true',
               json_extract(e.sample_json, '$.role'),
               json_type(a.event_json, '$.review_receipt') = 'object',
               json_extract(a.event_json, '$.decision'),
               (json_type(a.event_json, '$.reviewer') = 'text'
                AND length(trim(json_extract(a.event_json, '$.reviewer'))) > 0
                AND json_type(a.event_json, '$.reason') = 'text'
                AND length(trim(json_extract(a.event_json, '$.reason'))) > 0
                AND json_type(a.event_json, '$.label') = 'text'
                AND length(trim(json_extract(a.event_json, '$.label'))) > 0)
        FROM examples e
        LEFT JOIN latest lc ON lc.record_id=e.record_id AND lc.stage='candidate'
        LEFT JOIN example_events c ON c.seq=lc.seq
        LEFT JOIN latest la ON la.record_id=e.record_id AND la.stage='approved'
        LEFT JOIN example_events a ON a.seq=la.seq
    """
    with closing(sqlite3.connect(uri, uri=True)) as db:
        decision_roles = {category.value for category in DecisionCategory}
        for stage, tasks, group, task, verified, proposal_type, chosen_task, human, sample_role, receipt, decision, reviewed in db.execute(query):
            bound_task = chosen_task if proposal_type not in (None, "null") else task
            teacher_bound = bool(verified) and bool(human) and reviewed and proposal_type == "object" and bool(receipt)
            direct_decision = bool(human) and reviewed and not verified and proposal_type in (None, "null") and decision in (None, "human_approved")
            direct_embedding = reviewed and bool(human) and decision == "human_approved" and proposal_type in (None, "null")
            task_roles = set(json.loads(tasks))
            category = sample_role if sample_role in decision_roles and sample_role in task_roles else None
            if category:
                task_roles.add("decision")
            for role in task_roles & counts.keys():
                if role in decision_roles and role != category:
                    continue
                entry = counts[role]
                entry["stages"][stage] = entry["stages"].get(stage, 0) + 1
                if type(group) is str and group.strip():
                    entry["groups_by_stage"].setdefault(stage, set()).add(group)
                if stage == "approved":
                    expected_task = "decision" if role == category else role
                    if role == "preprocessing":
                        bound = teacher_bound
                    elif role == "embedding":
                        bound = direct_embedding or teacher_bound
                    elif role == "decision" or role in decision_roles:
                        bound = direct_decision or teacher_bound
                    else:
                        bound = direct_embedding or teacher_bound
                    if (bound and bound_task == expected_task
                            and isinstance(group, str) and group.strip()):
                        entry["approved_groups"].add(group)
                    else:
                        entry["unbound_approved_examples"] += 1
    for entry in counts.values():
        entry["approved_groups"] = len(entry["approved_groups"])
        entry["groups_by_stage"] = {stage: len(groups) for stage, groups in entry["groups_by_stage"].items()}
    return counts
