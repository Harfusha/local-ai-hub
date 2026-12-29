import hashlib
import json
from contextlib import closing

import pytest

from local_ai_hub import laya_candidates
from test_laya_candidates import _capture_and_verify, candidate_env


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def test_changed_label_requires_explicit_operator_reconfirmation(candidate_env):
    repo, _state, task_store, store = candidate_env
    cid = _capture_and_verify(store, repo, task_store, "task-1", "session-1", "Label binding fixture", "one")
    with closing(store._connect(task_store)) as con:
        candidate = json.loads(con.execute(
            "SELECT candidate_json FROM laya_candidates WHERE candidate_id=?", (cid,),
        ).fetchone()[0])
        category = candidate["category"]
        candidate["targets"] = {category: "smart"}
        candidate["label_provenance"]["target_sha256"] = hashlib.sha256(
            _canonical(candidate["targets"]).encode(),
        ).hexdigest()
        # Only the label changes. Sorting positional choices would also invalidate the captured evidence.
        con.execute("UPDATE laya_candidates SET candidate_json=? WHERE candidate_id=?",
                    (laya_candidates._canonical_json(candidate), cid))
        con.commit()

    with pytest.raises(ValueError, match="explicit operator re-review"):
        store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    with pytest.raises(ValueError, match="existing allowed label"):
        store.handle({"action": "label", "candidate_id": cid, "target": "fast"}, root=str(repo), task_store=task_store)
    result = store.handle({"action": "label", "candidate_id": cid, "target": "smart"}, root=str(repo), task_store=task_store)
    assert result["status"] == "verified"
    assert store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)["snapshot_id"]
    with closing(store._connect(task_store)) as con:
        events = con.execute(
            "SELECT metadata_json FROM laya_candidate_events WHERE candidate_id=? AND action='label' ORDER BY rowid",
            (cid,),
        ).fetchall()
    assert len(events) == 2
    assert json.loads(events[-1][0])["target_sha256"] == candidate["label_provenance"]["target_sha256"]


@pytest.mark.parametrize("split", ["train", "test"])
def test_snapshot_rejects_missing_bound_label_event(candidate_env, monkeypatch, split):
    repo, _state, task_store, store = candidate_env
    cid = _capture_and_verify(store, repo, task_store, "task-1", "session-1", "Snapshot label fixture", "one")
    monkeypatch.setattr(laya_candidates, "_split_for_group", lambda _group: split)
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    with closing(store._connect(task_store)) as con:
        row = con.execute(
            "SELECT metadata_json FROM laya_candidate_events WHERE candidate_id=? AND action='label'", (cid,),
        ).fetchone()
        metadata = json.loads(row[0])
        metadata.pop("target_sha256")
        con.execute(
            "UPDATE laya_candidate_events SET metadata_json=? WHERE candidate_id=? AND action='label'",
            (_canonical(metadata), cid),
        )
        con.commit()
    with pytest.raises(ValueError, match="explicit operator re-review"):
        store.handle({"action": "evaluate_snapshot", "snapshot_id": snapshot["snapshot_id"]},
                     root=str(repo), task_store=task_store)
