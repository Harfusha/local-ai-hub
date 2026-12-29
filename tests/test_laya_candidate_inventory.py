import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from local_ai_hub.laya_candidates import _split_for_group
from local_ai_hub.laya_decisions import DecisionInput, DecisionMode, DecisionRequest, DecisionResult
from test_laya_candidates import _evidence_store, candidate_env


def test_shadow_inventory_tracks_live_counts_without_changing_frozen_evaluation(candidate_env):
    repo, _, task_store, store = candidate_env
    scope = store._repo_scope(str(repo))
    tasks = {}
    task_store.get = tasks.get
    context = dict(root=str(repo), task_store=task_store, evidence_store=_evidence_store())
    runtime = SimpleNamespace(
        runtime_version="fixture", model_id="laya", revision="fixture", provider="mock",
        device="cpu", device_class="cpu", device_name="mock", parameter_device="cpu",
        execution_verification="NOT_VERIFIED", quality_status="NOT_EVALUATED",
        latency_ms=3.0, input_tokens=12, output_tokens=2, fallback_reason="",
    )

    def capture(task_id, session_id, case):
        tasks[task_id] = SimpleNamespace(
            task_id=task_id, is_stale=False, context=SimpleNamespace(session_id=session_id),
        )
        digest = hashlib.sha256(case.encode()).hexdigest()
        evidence_id = "E" + digest[:20]
        request = DecisionRequest.from_mapping(
            {"category": "model_route", "evidence_ids": [evidence_id], "options": ["fast", "smart"]},
            decision_id=case, mode=DecisionMode.ADVISORY, repository_id="repo-1",
            task_id=task_id, session_id=session_id,
        )
        decision = DecisionResult.from_mapping(request, {
            "success": True, "status": "success", "suggestion": "smart",
            "reason_codes": ["EVIDENCE_SUFFICIENT"],
        })
        state = DecisionInput.from_mapping({"state": {"case": digest}, "training_content": {}})
        result = store.capture_runtime_outcome(
            request, state, SimpleNamespace(decision=decision, runtime=runtime),
            baseline={"method": "model_router_classify", "suggestion": "fast", "evidence_id": evidence_id},
            **context,
        )
        return result["candidate_id"]

    # Select fixture identities for all three real hash buckets, independent of tmp_path.
    groups = {}
    for index in range(1000):
        task, session = f"task-{index}", f"session-{index}"
        group = "grp_" + hashlib.sha256(f"{scope}\0{task}\0{session}".encode()).hexdigest()[:32]
        groups.setdefault(_split_for_group(group), (task, session))
        if len(groups) == 3:
            break
    ids = {split: capture(*identity, split) for split, identity in groups.items()}
    extra = capture(*groups["test"], "second-test")
    pending = store.handle({"action": "prepare_splits"}, **context)
    assert pending["snapshot_id"] is None
    assert pending["status_counts"] == {"pending": 4}
    for cid in [*ids.values(), extra]:
        review = store.handle({"action": "get", "candidate_id": cid}, **context)
        assert not {"model_output", "targets", "label_provenance"} & review["candidate"].keys()
        store.handle({"action": "label", "candidate_id": cid, "target": "fast"}, **context)

    snapshot = store.handle({"action": "prepare_splits"}, **context)
    assert snapshot["split_counts"] == {"train": 1, "calibration": 1, "test": 2}
    assert snapshot["independent_group_counts"]["test"] == 1
    snapshot_id = snapshot["snapshot_id"]
    exported = store.handle({"action": "export", "snapshot_id": snapshot_id}, **context)
    row = json.loads(Path(exported["output_path"]).read_text(encoding="utf-8"))
    assert row["provenance"]["candidate_id"] == ids["train"]
    assert row["expected"] == {"model_route": "fast"}
    evaluation = store.handle({"action": "evaluate_snapshot", "snapshot_id": snapshot_id}, **context)
    assert evaluation["paired_rows"] == evaluation["test_rows"] == 2
    assert evaluation["categories"]["model_route"]["deterministic_accuracy"] == 1
    assert evaluation["categories"]["model_route"]["laya_accuracy"] == 0
    assert evaluation["promotion_status"] == "NOT_EVALUATED"

    capture("new-task", "new-session", "unreviewed")
    reused = store.handle({"action": "prepare_splits"}, **context)
    assert reused["reused"] and reused["snapshot_id"] == snapshot_id
    assert reused["status_counts_at_snapshot"] == {"verified": 4}
    assert reused["status_counts"] == {"pending": 1, "verified": 3, "exported": 1}
    assert reused["candidate_count"] == 4
