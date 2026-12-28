from contextlib import closing

import pytest

from local_ai_hub import laya_candidates
from test_laya_candidates import _capture_and_verify, candidate_env


@pytest.mark.parametrize("split", ["train", "calibration"])
@pytest.mark.parametrize("tamper", ["content", "scoped_hash"])
def test_snapshot_rejects_changed_non_test_candidates(candidate_env, monkeypatch, split, tamper):
    repo, _state, task_store, store = candidate_env
    candidate_id = _capture_and_verify(
        store, repo, task_store, "task-1", "session-1", "Frozen split fixture", "one",
    )
    monkeypatch.setattr(laya_candidates, "_split_for_group", lambda _group: split)
    snapshot = store.handle({"action": "prepare_splits"}, root=str(repo), task_store=task_store)
    operation = {"action": "evaluate_snapshot", "snapshot_id": snapshot["snapshot_id"]}
    assert store.handle(operation, root=str(repo), task_store=task_store)["test_rows"] == 0

    with closing(store._connect(task_store)) as con:
        if tamper == "content":
            con.execute(
                "UPDATE laya_candidates SET candidate_json=candidate_json || ' ' WHERE candidate_id=?",
                (candidate_id,),
            )
        else:
            con.execute("UPDATE laya_candidates SET content_hash=? WHERE candidate_id=?", ("0" * 64, candidate_id))
        con.commit()
    with pytest.raises(ValueError, match="non-test candidate content changed since snapshot"):
        store.handle(operation, root=str(repo), task_store=task_store)
