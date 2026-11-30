from local_ai_hub.change_ledger import ChangeLedger


def _record_broker_transition_then_exit(root, state):
    import os
    from pathlib import Path
    from types import SimpleNamespace

    ledger = ChangeLedger(Path(state))
    ledger.record_broker_transitions(
        root, task_id="task", session_id="session", attempt_id="attempt", transaction_id="transaction",
        owner_id="agent", scope_id="project", lease_id="lease", fencing_token=1,
        authorized_paths=("a.py",),
        files={"a.py": (SimpleNamespace(content=b"old\n", mode=0o100644),
                         SimpleNamespace(content=b"new\n", mode=0o100644))},
    )
    os._exit(0)


def _plan(root, revision="1" * 64, atom="2" * 64, *, scope="unstaged", content_digest=None,
          observed_mode=None, preimage_blob_oid=None, postimage_blob_oid=None, endpoint_matchable=False):
    atom_record = {"atom_id": atom, "scope": scope}
    if content_digest is not None:
        atom_record["content_digest"] = content_digest
    if observed_mode is not None:
        atom_record["observed_mode"] = observed_mode
    if preimage_blob_oid is not None:
        atom_record["preimage_blob_oid"] = preimage_blob_oid
    if postimage_blob_oid is not None:
        atom_record["postimage_blob_oid"] = postimage_blob_oid
    if endpoint_matchable:
        atom_record["endpoint_matchable"] = True
    return {"success": True, "root": root, "observed_change_set_id": revision,
            "git_visible_observation_complete": True, "inventory_scope": "git_visible_changes",
            "clusters": [{"changes": [{"path": "a.py", "atoms": [atom_record]}]}]}


def test_declared_annotation_stales_and_does_not_cross_roots(tmp_path):
    import pytest

    ledger = ChangeLedger(tmp_path / "state")
    plan = _plan("/repo")
    record = {"atom_ids": ["2" * 64], "actor": "agent", "task_id": "task", "status": "reviewed"}
    assert ledger.annotate(plan, expected_revision="1" * 64, record=record)["success"]
    ledger = ChangeLedger(tmp_path / "state")
    ledger.attach(plan)
    assert plan["local_ledger"]["current_annotation_atoms"] == 1
    assert not plan["local_ledger"]["verification_reuse_authorized"]
    stale = _plan("/repo", revision="3" * 64)
    ledger.attach(stale)
    assert stale["local_ledger"]["current_annotation_atoms"] == 0
    stale_atom = stale["clusters"][0]["changes"][0]["atoms"][0]
    assert stale_atom["provenance"]["classification"] == "agent_declared"
    assert stale_atom["provenance"]["current_declaration"] is False
    other = _plan("/other")
    ledger.attach(other)
    assert other["local_ledger"]["current_annotation_atoms"] == 0
    with pytest.raises(ValueError, match="changed"):
        ledger.annotate(stale, expected_revision="1" * 64, record=record)


def test_provenance_labels_unknown_declared_and_conflicting_atoms(tmp_path):
    ledger = ChangeLedger(tmp_path / "state")
    plan = _plan("/repo")
    atom = plan["clusters"][0]["changes"][0]["atoms"][0]

    ledger.attach(plan)
    assert atom["provenance"] == {
        "observation": "git_atom_observed",
        "classification": "unknown",
        "declaration_count": 0,
        "current_declaration": False,
        "authorship_proven": False,
        "verification_reuse_authorized": False,
    }

    ledger.annotate(plan, expected_revision="1" * 64, record={
        "atom_ids": ["2" * 64], "actor": "agent-a", "task_id": "task-a", "status": "reviewed",
    })
    ledger.attach(plan)
    assert atom["provenance"]["classification"] == "agent_declared"
    assert atom["provenance"]["current_declaration"] is True
    assert atom["provenance"]["authorship_proven"] is False

    ledger.annotate(plan, expected_revision="1" * 64, record={
        "atom_ids": ["2" * 64], "actor": "agent-b", "task_id": "task-b", "status": "assigned",
    })
    ledger.attach(plan)
    assert atom["provenance"]["classification"] == "conflicting_declarations"
    assert atom["provenance"]["declaration_count"] == 2
    assert atom["provenance"]["current_declaration"] is True
    assert atom["provenance"]["authorship_proven"] is False
    assert not plan["local_ledger"]["verification_reuse_authorized"]


def test_annotation_updates_at_retention_limit(tmp_path, monkeypatch):
    import pytest
    from local_ai_hub import change_ledger

    monkeypatch.setattr(change_ledger, "_MAX_RETAINED", 1)
    ledger = ChangeLedger(tmp_path / "state")
    plan = _plan("/repo")
    record = {"atom_ids": ["2" * 64], "actor": "agent", "task_id": "task", "status": "assigned"}
    ledger.annotate(plan, expected_revision="1" * 64, record=record)
    record["status"] = "reviewed"
    ledger.annotate(plan, expected_revision="1" * 64, record=record)
    ledger.attach(plan)
    atom = plan["clusters"][0]["changes"][0]["atoms"][0]
    assert atom["local_annotations"][0]["status"] == "reviewed"
    with pytest.raises(ValueError, match="retention"):
        ledger.annotate(plan, expected_revision="1" * 64, record={**record, "actor": "other"})


def test_watcher_correlation_is_path_scoped_and_not_authority():
    import time
    from unittest.mock import MagicMock
    from local_ai_hub.change_ledger import attach_watcher_candidates

    plan = _plan("/repo")
    preprocessor = MagicMock()
    preprocessor.recent_change_events.return_value = {
        "a.py": {"event": "modified", "observed_at": time.time()},
        "unrelated.py": {"event": "created", "observed_at": time.time()},
    }
    attach_watcher_candidates(plan, preprocessor)
    preprocessor.recent_change_events.assert_called_once_with("/repo", ["a.py"])
    change = plan["clusters"][0]["changes"][0]
    assert change["watcher_candidate"]["relation"] == "recent_same_path_only"
    assert plan["watcher_context"]["candidate_path_count"] == 1
    assert not plan["watcher_context"]["coverage_complete"]
    assert not plan["watcher_context"]["authorship_proven"]
    assert not plan["watcher_context"]["verification_reuse_authorized"]
    assert not _plan("/other").get("watcher_context")


def test_broker_transition_links_exact_untracked_atom_without_claiming_authorship(tmp_path):
    import hashlib
    import stat
    from types import SimpleNamespace

    repo = tmp_path / "repo"
    repo.mkdir()
    path = repo / "a.py"
    path.write_bytes(b"broker content")
    root = str(repo.resolve())
    ledger = ChangeLedger(tmp_path / "state")
    after = SimpleNamespace(content=path.read_bytes(), mode=path.stat().st_mode)
    before = SimpleNamespace(content=None, mode=None)
    identities = dict(task_id="task", session_id="session-owned", attempt_id="attempt", transaction_id="transaction",
                      owner_id="agent-session", scope_id="project:repo", lease_id="lease",
                      fencing_token=7, authorized_paths=("a.py",))
    assert ledger.record_broker_transitions(
        root, **identities, files={"a.py": (before, after)}
    ) == 1
    plan = _plan(root, scope="untracked", content_digest=hashlib.sha256(after.content).hexdigest(),
                 observed_mode=stat.S_IMODE(after.mode))
    ledger.observe(plan)
    ledger.attach(plan)
    ledger.attach_broker_transitions(plan)
    atom = plan["clusters"][0]["changes"][0]["atoms"][0]
    transition = atom["trusted_instrumentation"]
    assert transition["relation"] == "exact_untracked_atom_endpoints"
    assert transition["task_id"] == "task"
    assert transition["session_id"] == "session-owned"
    assert transition["attempt_id"] == "attempt"
    assert transition["scope_id"] == "project:repo"
    assert transition["lease_id"] == "lease"
    assert transition["fencing_token"] == 7
    assert transition["preimage"] == "absent"
    assert transition["postimage_digest"] == hashlib.sha256(after.content).hexdigest()
    assert not transition["authorship_proven"]
    assert atom["provenance"]["classification"] == "unknown"
    assert atom["provenance"]["instrumentation_status"] == "exact_fenced_broker_transition"
    assert not plan["broker_transition_context"]["authorship_proven"]
    assert not plan["broker_transition_context"]["verification_reuse_authorized"]
    path.write_bytes(b"native content")
    changed = _plan(root)
    ledger.attach_broker_transitions(changed)
    assert changed["broker_transition_context"]["matched_path_count"] == 0
    other = tmp_path / "other"
    other.mkdir()
    (other / "a.py").write_bytes(after.content)
    outside = _plan(str(other.resolve()))
    ledger.attach_broker_transitions(outside)
    assert outside["broker_transition_context"]["matched_path_count"] == 0
    # A subsequent deletion invalidates prior evidence even if a native edit
    # later restores identical content.
    assert ledger.record_broker_transitions(
        root, **identities,
        files={"a.py": (after, SimpleNamespace(content=None, mode=None))}
    ) == 1
    path.write_bytes(after.content)
    recreated = _plan(root)
    ledger.attach_broker_transitions(recreated)
    assert recreated["broker_transition_context"]["matched_path_count"] == 0


def test_broker_transition_rejects_paths_outside_fenced_scope(tmp_path):
    import pytest
    from types import SimpleNamespace

    ledger = ChangeLedger(tmp_path / "state")
    snapshot = SimpleNamespace(content=b"bytes", mode=0o100644)
    with pytest.raises(ValueError, match="authorized path scope"):
        ledger.record_broker_transitions(
            str(tmp_path.resolve()), task_id="task", session_id="session", attempt_id="attempt", transaction_id="transaction",
            owner_id="agent", scope_id="project", lease_id="lease", fencing_token=1,
            authorized_paths=("inside.py",), files={"outside.py": (snapshot, snapshot)},
        )


def test_broker_transition_links_exact_tracked_patch_blob_endpoints(tmp_path):
    import hashlib
    from types import SimpleNamespace

    def git_blob(data):
        return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()

    before = SimpleNamespace(content=b"old\n", mode=0o100644)
    after = SimpleNamespace(content=b"new\n", mode=0o100644)
    root = str(tmp_path.resolve())
    ledger = ChangeLedger(tmp_path / "state")
    assert ledger.record_broker_transitions(
        root, task_id="task", session_id="session", attempt_id="attempt", transaction_id="transaction",
        owner_id="agent", scope_id="project", lease_id="lease", fencing_token=1,
        authorized_paths=("a.py",), files={"a.py": (before, after)},
    ) == 1
    plan = _plan(root, scope="unstaged", preimage_blob_oid=git_blob(before.content),
                 postimage_blob_oid=git_blob(after.content), endpoint_matchable=True)

    ledger.observe(plan)
    ledger.attach(plan)
    ledger.attach_broker_transitions(plan)

    atom = plan["clusters"][0]["changes"][0]["atoms"][0]
    assert atom["trusted_instrumentation"]["relation"] == "exact_tracked_atom_endpoints"
    assert atom["trusted_instrumentation"]["preimage_blob_oid"] == git_blob(before.content)
    assert atom["trusted_instrumentation"]["postimage_blob_oid"] == git_blob(after.content)
    assert atom["provenance"]["classification"] == "unknown"
    assert atom["provenance"]["instrumentation_status"] == "exact_fenced_broker_transition"
    assert not atom["trusted_instrumentation"]["authorship_proven"]
    assert not atom["provenance"]["authorship_proven"]


def test_broker_transition_survives_writer_process_exit_and_relinks_from_new_process(tmp_path):
    import hashlib
    import multiprocessing

    root = str((tmp_path / "repo").resolve())
    state = tmp_path / "state"
    state.mkdir()
    process = multiprocessing.get_context("spawn").Process(
        target=_record_broker_transition_then_exit, args=(root, str(state)),
    )
    process.start()
    process.join(15)
    if process.is_alive():
        process.terminate()
        process.join()
        raise AssertionError("broker transition writer process did not exit")
    assert process.exitcode == 0

    def git_blob(data):
        return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()

    plan = _plan(
        root, scope="unstaged", preimage_blob_oid=git_blob(b"old\n"),
        postimage_blob_oid=git_blob(b"new\n"), endpoint_matchable=True,
    )
    reopened = ChangeLedger(state)
    reopened.attach(plan)
    reopened.attach_broker_transitions(plan)

    atom = plan["clusters"][0]["changes"][0]["atoms"][0]
    assert atom["trusted_instrumentation"]["transaction_id"] == "transaction"
    assert atom["provenance"]["instrumentation_status"] == "exact_fenced_broker_transition"
    assert atom["provenance"]["authorship_proven"] is False
    assert plan["broker_transition_context"]["verification_reuse_authorized"] is False


def test_patch_atom_endpoints_exclude_mode_changes_and_abbreviated_objects():
    from local_ai_hub.change_atoms import _patch_blob_endpoints

    old, new = "a" * 40, "b" * 40
    assert _patch_blob_endpoints(f"index {old}..{new} 100644\n".encode()) == (old, new)
    assert _patch_blob_endpoints(
        f"old mode 100644\nnew mode 100755\nindex {old}..{new} 100644\n".encode()
    ) is None
    assert _patch_blob_endpoints(b"index abc..def 100644\n") is None
