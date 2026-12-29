"""Verify ownership changes against the broker's persisted, original proof."""
import hashlib
import json

import pytest

from local_ai_hub.agent_events import AgentEvent, AgentStateStore
from local_ai_hub.agent_verification import _adopted_proof_owners
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.project_identity import project_scope_id
from test_agent_task_query import _contract, live_api  # noqa: F401


def test_broker_proof_and_record_survive_only_contiguous_adoption(live_api, tmp_path):
    app, client = live_api
    root = tmp_path / "project"
    (root / ".local-ai.toml").write_text(
        '[commands]\ntest = "python -m pytest -q test_proof.py"\n'
        '[verification_rules]\nrequired_commands = ["test"]\n', encoding="utf-8",
    )
    (root / "test_proof.py").write_text(
        'from pathlib import Path\ndef test_fixture():\n    assert Path("README.md").is_file()\n',
        encoding="utf-8",
    )
    task_id = "immutable-broker-proof"
    store = app.agent_tasks
    task = store.create(
        _contract(task_id, "test"),
        ScopeContext(repository_id=project_scope_id(root), task_id=task_id),
        task_id=task_id, actor=client.agent, root=str(root),
    )
    run = app.commands.run_project_command(
        "test", str(root), task_id=task_id, criterion="test", timeout=30, force=True,
    )
    assert run.get("success") and run.get("verification_receipt"), run
    receipt = run["verification_receipt"]
    command_id = receipt["command_id"]
    evidence_id = run["verification_evidence_id"]
    proof = app.artifacts.get(evidence_id)["text"]
    assert json.loads(proof)["owner"] == task.owner
    assert evidence_id == "art_" + hashlib.sha256(
        ("command_verification\0" + proof).encode("utf-8")
    ).hexdigest()[:24]
    record_path = app.commands._command_execution_record_path(command_id)
    original = record_path.read_bytes()
    record = json.loads(original)
    digest = record.pop("record_sha256")
    assert digest == hashlib.sha256(
        json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    def completion():
        return app.agent_verification.completion(task_id, current_revision=receipt["repository_revision"])

    assert completion().complete
    for owner in ("second", "third"):
        assert store.claim(task_id, owner, actor=owner).owner == owner
        assert record_path.read_bytes() == original
        assert app.artifacts.get(evidence_id)["text"] == proof
        persisted = app.commands.get_command_execution_record(
            command_id, task_id=task_id, repository_root=str(root),
        )
        assert persisted == {**record, "record_sha256": digest}
        assert persisted["owner"] == task.owner
        assert completion().complete

    # A disconnected event breaks the chain even if its destination is the current owner.
    store.state_store.append(AgentEvent.create(
        stream_id=f"task:{task_id}", kind="task.claimed", actor="third",
        payload={"task_id": task_id, "previous_owner": "unrelated", "new_owner": "third",
                 "approval_basis": "authorized_task_claim"},
    ))
    assert not completion().complete


@pytest.mark.parametrize(("changes", "current_owner"), [
    ({"previous_owner": "unrelated"}, "second"),
    ({"new_owner": "another"}, "second"),
    ({"task_id": "different"}, "second"),
    ({"approval_basis": "missing"}, "second"),
    ({"previous_owner": []}, "second"),
    ({}, "another"),
])
def test_claim_must_match_origin_scope_and_destination(tmp_path, changes, current_owner):
    state = AgentStateStore(tmp_path / "events.sqlite")
    origin = {"task_id": "scope", "owner": "original"}
    claim = {"task_id": "scope", "previous_owner": "original", "new_owner": "second",
             "approval_basis": "authorized_task_claim", **changes}
    for kind, payload in (("task.created", origin), ("task.claimed", claim)):
        state.append(AgentEvent.create(stream_id="task:scope", kind=kind, payload=payload))
    assert _adopted_proof_owners(state, "scope", current_owner) == set()
