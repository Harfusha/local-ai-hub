from types import SimpleNamespace

import pytest

from local_ai_hub.execution_problems import project_problems, record_problem


def test_report_lifecycle_is_derived_from_new_valid_receipt():
    report = {"id": "issue", "title": "contradiction", "criterion": "review"}
    state = record_problem({}, report, criteria=("review",), receipt_ids={"review": "old"}, reporter="agent", now=10)
    old = SimpleNamespace(receipt_id="old", observed_at=11)
    assert project_problems(state, satisfied=("review",), receipts={"review": old})["blocking_open"] == 1
    preexisting = SimpleNamespace(receipt_id="different", observed_at=9)
    assert project_problems(state, satisfied=("review",), receipts={"review": preexisting})["blocking_open"] == 1
    fresh = SimpleNamespace(receipt_id="new", observed_at=12)
    assert project_problems(state, satisfied=("review",), receipts={"review": fresh})["resolved"] == 1
    assert project_problems(state, satisfied=(), receipts={"review": fresh})["blocking_open"] == 1
    replay = record_problem(state, report, criteria=("review",), receipt_ids={"review": "new"}, reporter="agent", now=20)
    assert replay == state


def test_nonblocking_report_without_criterion_remains_visible():
    state = record_problem({}, {"id": "issue", "title": "possible issue", "blocking": False},
                           criteria=(), receipt_ids={}, reporter="agent", now=10)
    result = project_problems(state, satisfied=(), receipts={})
    assert result["open"] == 1
    assert result["blocking_open"] == 0


def test_reject_unverified_agent_resolution_flag():
    with pytest.raises(ValueError):
        record_problem({}, {"id": "issue", "title": "issue", "criterion": "review", "resolved": True},
                       criteria=("review",), receipt_ids={}, reporter="agent", now=10)


def test_confirmation_requires_distinct_fresh_evidence_after_primary():
    report = {"id": "issue", "title": "mismatch", "criterion": "repair",
              "resolution_criterion": "verify"}
    state = record_problem({}, report, criteria=("repair", "verify"), receipt_ids={},
                           reporter="agent", now=10)

    def proof(receipt_id, evidence_id, observed_at):
        return SimpleNamespace(receipt_id=receipt_id, evidence_id=evidence_id, observed_at=observed_at)

    primary = proof("repair-id", "repair-evidence", 12)
    result = project_problems(state, satisfied=("repair",), receipts={"repair": primary})
    assert result["blocking_criteria"] == ["verify"]
    assert result["open_preview"][0]["resolution_status"] == "awaiting_confirmation"
    for invalid in (
        proof("verify-id", "verify-evidence", 11),
        proof("verify-id", "repair-evidence", 13),
        proof("repair-id", "verify-evidence", 13),
    ):
        result = project_problems(state, satisfied=("repair", "verify"),
                                  receipts={"repair": primary, "verify": invalid})
        assert result["blocking_open"] == 1
    confirmation = proof("verify-id", "verify-evidence", 13)
    assert project_problems(state, satisfied=("repair", "verify"),
                            receipts={"repair": primary, "verify": confirmation})["resolved"] == 1
    assert project_problems(state, satisfied=("repair",),
                            receipts={"repair": primary, "verify": confirmation})["blocking_open"] == 1


@pytest.mark.parametrize("resolution", ["repair", "missing", "", None])
def test_reject_invalid_resolution_criterion(resolution):
    with pytest.raises(ValueError, match="resolution criterion"):
        record_problem({}, {"id": "issue", "title": "mismatch", "criterion": "repair",
                            "resolution_criterion": resolution},
                       criteria=("repair", "verify"), receipt_ids={}, reporter="agent", now=10)


def test_reject_confirmation_that_is_transitive_prerequisite_of_primary():
    from local_ai_hub.execution_problems import validate_resolution_order

    config = {"units": {"repair": {"depends_on": ["middle"]},
                        "middle": {"depends_on": ["verify"]}}}
    with pytest.raises(ValueError, match="prerequisite"):
        validate_resolution_order({"criterion": "repair", "resolution_criterion": "verify"}, config)
    validate_resolution_order({"criterion": "verify", "resolution_criterion": "repair"}, config)


def test_reject_cycles_across_multiple_confirmation_reports():
    from local_ai_hub.execution_problems import validate_resolution_order

    state = record_problem({}, {"id": "one", "title": "one", "criterion": "a",
                               "resolution_criterion": "b"},
                           criteria=("a", "b"), receipt_ids={}, reporter="agent", now=10)
    with pytest.raises(ValueError, match="prerequisite"):
        validate_resolution_order({"criterion": "b", "resolution_criterion": "a"}, {}, state)


def test_distinct_owner_confirmation_is_optional_and_requires_valid_receipts():
    report = {"id": "issue", "title": "mismatch", "criterion": "repair",
              "resolution_criterion": "verify", "require_distinct_owner": True}
    state = record_problem({}, report, criteria=("repair", "verify"), receipt_ids={},
                           reporter="implementer", now=10)
    repair = SimpleNamespace(receipt_id="repair", evidence_id="repair-proof",
                             observed_at=12, owner="implementer")
    for owner in ("", "implementer"):
        confirmation = SimpleNamespace(receipt_id="verify", evidence_id="verify-proof",
                                       observed_at=13, owner=owner)
        result = project_problems(state, satisfied=("repair", "verify"),
                                  receipts={"repair": repair, "verify": confirmation})
        assert result["blocking_open"] == 1
        assert result["open_preview"][0]["resolution_status"] == "awaiting_distinct_owner"
    confirmation = SimpleNamespace(receipt_id="verify", evidence_id="verify-proof",
                                   observed_at=13, owner="reviewer")
    assert project_problems(state, satisfied=("repair", "verify"),
                            receipts={"repair": repair, "verify": confirmation})["resolved"] == 1
    assert project_problems(state, satisfied=("repair",),
                            receipts={"repair": repair, "verify": confirmation})["blocking_open"] == 1


@pytest.mark.parametrize("fields", [
    {"require_distinct_owner": True},
    {"require_distinct_owner": "true", "resolution_criterion": "verify"},
])
def test_invalid_distinct_owner_confirmation(fields):
    with pytest.raises(ValueError, match="distinct owner"):
        record_problem({}, {"id": "issue", "title": "issue", "criterion": "repair", **fields},
                       criteria=("repair", "verify"), receipt_ids={}, reporter="agent", now=10)


def test_execution_problem_dispositions_never_waive_evidence():
    import base64
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from local_ai_hub.execution_problems import record_disposition

    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw,
    )
    keys = {"reviewer": base64.b64encode(public).decode("ascii")}
    from local_ai_hub.execution_problems import disposition_signing_payload, record_disposition

    def signed(raw):
        unsigned = {**raw, "reviewer_id": "reviewer"}
        signature = base64.b64encode(private.sign(disposition_signing_payload(
            task_id="task-1", repository_id="project-1", decision=unsigned,
        ))).decode("ascii")
        return {**unsigned, "signature": signature}

    state = record_problem({}, {"id": "issue", "title": "issue", "criterion": "review"},
                           criteria=("review",), receipt_ids={}, reporter="author", now=10)
    defer = {"id": "issue", "decision_id": "d1", "action": "defer", "reason": "needs input"}
    signed_defer = signed(defer)
    deferred = record_disposition(state, signed_defer, task_id="task-1", repository_id="project-1",
                                  reviewer_public_keys=keys, now=11)
    assert "dispositions" not in state["issue"]
    result = project_problems(deferred, satisfied=(), receipts={})
    assert result["deferred_open"] == result["blocking_open"] == 1
    published = record_disposition(
        deferred, signed({"id": "issue", "decision_id": "share-1", "action": "publish",
                          "reason": "independent knowledge review"}),
        task_id="task-1", repository_id="project-1", reviewer_public_keys=keys, now=11.5,
    )
    assert project_problems(published, satisfied=(), receipts={})["deferred_open"] == 1
    assert record_disposition(deferred, signed_defer, task_id="task-1", repository_id="project-1",
                              reviewer_public_keys=keys, now=12) == deferred
    with pytest.raises(ValueError, match="already used"):
        record_disposition(deferred, signed({**defer, "reason": "different"}), task_id="task-1",
                           repository_id="project-1", reviewer_public_keys=keys, now=12)
    reject = {"id": "issue", "decision_id": "d2", "action": "reject", "reason": "false positive"}
    rejected = record_disposition(deferred, signed(reject), task_id="task-1", repository_id="project-1",
                                  reviewer_public_keys=keys, now=13)
    assert project_problems(rejected, satisfied=(), receipts={})["blocking_open"] == 1
    for owner, observed in (("author", 14), ("reviewer", 12)):
        proof = SimpleNamespace(receipt_id="proof", observed_at=observed, owner=owner)
        result = project_problems(rejected, satisfied=("review",), receipts={"review": proof})
        assert result["rejection_pending_evidence"] == 1
        assert result["rejected_verified"] == 0
    proof = SimpleNamespace(receipt_id="proof", observed_at=14, owner="reviewer")
    result = project_problems(rejected, satisfied=("review",), receipts={"review": proof})
    assert result["rejected_verified"] == result["resolved"] == 1
    assert project_problems(rejected, satisfied=(), receipts={"review": proof})["blocking_open"] == 1
    resumed = record_disposition(rejected, signed({**defer, "decision_id": "d3", "action": "resume"}),
                                 task_id="task-1", repository_id="project-1",
                                 reviewer_public_keys=keys, now=15)
    assert len(resumed["issue"]["dispositions"]) == 3
    assert project_problems(resumed, satisfied=(), receipts={})["deferred_open"] == 0


def test_problem_disposition_requires_independent_ed25519_reviewer_authentication():
    import base64
    import hashlib
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from local_ai_hub.execution_problems import disposition_signing_payload, record_disposition

    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw,
    )
    keys = {"reviewer-2": base64.b64encode(public).decode("ascii")}
    state = record_problem({}, {"id": "issue", "title": "issue", "criterion": "review"},
                           criteria=("review",), receipt_ids={}, reporter="author", now=10)
    unsigned = {"id": "issue", "decision_id": "decision-1", "action": "reject",
                "reason": "reviewed false positive", "reviewer_id": "reviewer-2"}
    signature = base64.b64encode(private.sign(disposition_signing_payload(
        task_id="task-1", repository_id="project-1", decision=unsigned,
    ))).decode("ascii")
    decision = {**unsigned, "signature": signature}

    rejected = record_disposition(
        state, decision, task_id="task-1", repository_id="project-1",
        reviewer_public_keys=keys, now=11,
    )

    entry = rejected["issue"]["dispositions"][0]
    assert entry["actor"] == "reviewer-2"
    assert entry["authentication"]["scheme"] == "ed25519"
    assert entry["authentication"]["signature_sha256"]
    forged_signature = base64.b64encode(bytes(64)).decode("ascii")
    forged_auth = {**entry["authentication"], "signature": forged_signature,
                   "signature_sha256": hashlib.sha256(base64.b64decode(forged_signature)).hexdigest()}
    tampered_state = {"issue": {**rejected["issue"], "dispositions": [
        {**entry, "authentication": forged_auth}
    ]}}
    with pytest.raises(ValueError, match="authentication"):
        project_problems(tampered_state, satisfied=(), receipts={})
    with pytest.raises(ValueError, match="authentication"):
        record_disposition(state, {**unsigned}, task_id="task-1", repository_id="project-1",
                           reviewer_public_keys=keys, now=11)
    with pytest.raises(ValueError, match="authentication failed"):
        record_disposition(state, {**decision, "reason": "tampered"}, task_id="task-1",
                           repository_id="project-1", reviewer_public_keys=keys, now=11)
    with pytest.raises(ValueError, match="authentication failed"):
        record_disposition(state, decision, task_id="task-2", repository_id="project-1",
                           reviewer_public_keys=keys, now=11)
    self_report = record_problem({}, {"id": "issue", "title": "self review", "criterion": "review"},
                                 criteria=("review",), receipt_ids={}, reporter="reviewer-2", now=10)
    with pytest.raises(ValueError, match="independent reviewer"):
        record_disposition(self_report, decision, task_id="task-1", repository_id="project-1",
                           reviewer_public_keys=keys, now=11)


def test_related_execution_problem_leads_require_explicit_publication_and_checkout_scope(tmp_path):
    from local_ai_hub.execution_problems import PROBLEM_STATE_KEY
    from local_ai_hub.execution_related import related_problem_leads

    identity = {"repository_id": "repo", "clone_id": "clone", "worktree_id": "tree", "branch": "main"}

    def task(task_id, *, root=tmp_path, context=None, registry=None):
        return SimpleNamespace(
            task_id=task_id, context=SimpleNamespace(**(context or identity)),
            contract=SimpleNamespace(acceptance_criteria=("review",)),
            checkpoint=SimpleNamespace(state_data={
                "_agent_task_scope": {
                    "version": 4, "repo_root": str(root), "project_id": identity["repository_id"],
                    "worktree_id": identity["worktree_id"], "snapshot_id": "fixture-snapshot",
                },
                PROBLEM_STATE_KEY: registry or {},
            }),
        )

    base = {"id": "issue", "title": "known issue", "criterion": "review",
            "evidence_ids": ["private-artifact"]}
    shared = record_problem({}, {**base, "share_repository": True}, criteria=("review",),
                            receipt_ids={}, reporter="agent", now=1)
    private = record_problem({}, base, criteria=("review",),
                             receipt_ids={}, reporter="agent", now=1)
    other = tmp_path / "other"
    other.mkdir()
    current = task("current")
    candidates = [
        current, task("private", registry=private),
        task("foreign-checkout", root=other, registry=shared),
        task("foreign-branch", context={**identity, "branch": "dev"}, registry=shared),
        task("published", registry=shared),
        task("duplicate", registry=shared),
    ]

    def list_tasks(**kwargs):
        assert kwargs["repo_root"] == str(tmp_path)
        assert kwargs["limit"] == 32
        return SimpleNamespace(tasks=tuple(candidates))

    store = SimpleNamespace(list_tasks=list_tasks)
    request = SimpleNamespace(root=str(tmp_path), scoped_task_only=False, **identity)
    assert related_problem_leads(store, current, request) == [{
        "source_task_id": "published", "problem_id": "issue", "title": "known issue",
        "criterion": "review", "reported_at": 1.0, "status": "historical_unverified",
    }]
    request.scoped_task_only = True
    assert related_problem_leads(store, current, request) == []
    request.scoped_task_only = False
    request.repository_id = "foreign"
    assert related_problem_leads(store, current, request) == []


def test_execution_portable_problem_preview_apply_and_clone_retrieval(tmp_path):
    import base64
    import json
    import subprocess
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from local_ai_hub.execution_portable import (
        build_publication_candidate, portable_leads, publication_candidates,
    )
    from local_ai_hub.execution_problems import (
        PROBLEM_STATE_KEY, disposition_signing_payload, record_disposition,
    )
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_knowledge_management import manage_repository_knowledge

    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    (root / ".gitattributes").write_text("*.json text eol=lf\n", encoding="utf-8")

    def git(path, *args):
        return subprocess.check_output(["git", "-c", "core.longpaths=true", "-C", str(path), *args], text=True).strip()

    git(root, "init")
    git(root, "config", "core.longpaths", "true")
    git(root, "config", "user.email", "fixture@example.invalid")
    git(root, "config", "user.name", "Fixture")
    git(root, "add", ".")
    git(root, "commit", "-m", "initialize knowledge project")
    shared = {"id": "issue", "title": "Unexpected mismatch", "criterion": "review",
              "share_repository": True, "evidence_ids": ["private-artifact"]}
    registry = record_problem({}, shared, criteria=("review",), receipt_ids={},
                              reporter="author", now=1)
    registry = record_problem(registry, {"id": "private", "title": "Private observation",
                                       "criterion": "review"}, criteria=("review",),
                              receipt_ids={}, reporter="author", now=2)
    identity = {"repository_id": project, "clone_id": "one", "worktree_id": "one", "branch": "main"}

    def fixture_task(path, scope, reports):
        return SimpleNamespace(task_id="local-task", context=SimpleNamespace(**scope),
                               contract=SimpleNamespace(acceptance_criteria=("review",)),
                               checkpoint=SimpleNamespace(state_data={
                                   "_agent_task_scope": {
                                       "version": 4, "repo_root": str(path), "project_id": scope["repository_id"],
                                       "worktree_id": scope["worktree_id"], "snapshot_id": "fixture-snapshot",
                                   },
                                   PROBLEM_STATE_KEY: reports,
                               }))

    task = fixture_task(root, identity, registry)
    request = SimpleNamespace(root=str(root), scoped_task_only=False, **identity)
    store = SimpleNamespace(get=lambda task_id: task if task_id == task.task_id else None)
    assert publication_candidates(task, request) == []
    reviewer = Ed25519PrivateKey.generate()
    public = reviewer.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    approval = {"id": "issue", "decision_id": "share-approval", "action": "publish",
                "reason": "Reviewed and approved for this repository", "reviewer_id": "reviewer"}
    approval["signature"] = base64.b64encode(reviewer.sign(disposition_signing_payload(
        task_id=task.task_id, repository_id=project, decision=approval,
    ))).decode("ascii")
    registry = record_disposition(
        registry, approval, task_id=task.task_id, repository_id=project,
        reviewer_public_keys={"reviewer": base64.b64encode(public).decode("ascii")}, now=3,
    )
    task.checkpoint.state_data[PROBLEM_STATE_KEY] = registry
    candidates = publication_candidates(task, request)
    assert len(candidates) == 1
    assert "private-artifact" not in json.dumps(candidates)
    assert "local-task" not in json.dumps(candidates)
    assert candidates[0]["provenance"]["origin_kind"] == "human_review"
    assert candidates[0]["provenance"]["review_ref"].startswith("review-")
    assert "reviewer" not in json.dumps(candidates)
    with pytest.raises(ValueError, match="private data"):
        build_publication_candidate({**shared, "title": "password=very-secret-value"}, project)
    preview_request = {"action": "preview_execution_problem", "root": str(root),
                       "task_id": task.task_id, "problem_id": "issue", "expected_revision": ""}
    preview = manage_repository_knowledge({}, preview_request, authorize_operator_write=lambda: False,
                                          task_store=store)
    assert preview["success"] and preview["after"] == candidates[0]
    assert not (root / ".local-ai-hub/local").exists()
    assert manage_repository_knowledge({}, {**preview_request, "problem_id": "private"},
                                       authorize_operator_write=lambda: False, task_store=store)["status_code"] == 404
    apply = {**preview_request, "action": "save_execution_problem",
             "preview_digest": preview["preview_digest"], "operation_id": "publish", "apply": True}
    assert manage_repository_knowledge({}, apply, authorize_operator_write=lambda: False,
                                       task_store=store)["status_code"] == 403
    assert manage_repository_knowledge({}, {**apply, "preview_digest": "0" * 64},
                                       authorize_operator_write=lambda: True, task_store=store)["status_code"] == 409
    applied = manage_repository_knowledge({}, apply, authorize_operator_write=lambda: True,
                                          task_store=store)
    assert applied["success"], applied
    record = RepoKnowledgeStore(root).get("observation", candidates[0]["id"])
    assert record["freshness"] == "unknown"
    git(root, "add", ".")
    git(root, "commit", "-m", "share historical observation")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", str(root), str(clone))
    clone_identity = {**identity, "clone_id": "two", "worktree_id": "two"}
    new_task = fixture_task(clone, clone_identity, {})
    clone_request = SimpleNamespace(root=str(clone), scoped_task_only=False, **clone_identity)
    leads = portable_leads(new_task, clone_request)
    assert len(leads) == 1 and leads[0]["status"] == "historical_unverified"
    assert leads[0]["title"] == shared["title"]
    assert leads[0]["record_revision"] == record["revision"]
    assert not (clone / ".local-ai-hub/local").exists()
    clone_request.scoped_task_only = True
    assert portable_leads(new_task, clone_request) == []
