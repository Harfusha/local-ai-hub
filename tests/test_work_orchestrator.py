from __future__ import annotations

import hashlib
import concurrent.futures
import json
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.response_protocol import project_response
from local_ai_hub.app import LocalAIApp
from local_ai_hub import http_server
from local_ai_hub.services import LocalAIServices
from local_ai_hub.work_orchestrator import WorkOrchestrator, _patch_changes, _patch_paths, _stable_toposort_steps
from local_ai_hub.work_contracts import _WORK_CANCEL_EVENT, _WORK_DEADLINE, WorkModelCallBudget, effective_work_deadline
from local_ai_hub.work_contracts import _certain_work_model_response
from local_ai_hub.work_contracts import monotonic_deadline_from_epoch


def test_truncated_model_input_cannot_be_a_certain_work_response():
    assert not _certain_work_model_response({"success": True, "prompt_budget": {"truncated": True}})
    assert not _certain_work_model_response({"success": True, "prompt_budget": {"truncated": "false"}})
    assert _certain_work_model_response({"success": True, "prompt_budget": {"truncated": False}})
import local_ai_hub.work_orchestrator as work_orchestrator_module
from local_ai_hub.execution_pool import ExecutionPool
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskStatus, TaskStore
from local_ai_hub.agent_verification import VerificationStore
from local_ai_hub.project_config import resolve_project_context


def test_preview_postimages_recounts_hunk_line_counts(tmp_path):
    root = init_repo(tmp_path)
    target = root / "a.txt"
    before = target.read_bytes()
    target.write_text("new\nsame\n", encoding="utf-8")
    generated = subprocess.run(
        ["git", "-C", str(root), "diff"], capture_output=True, text=True, check=True
    ).stdout
    patch = generated.replace("@@ -1 +1,2 @@", "@@ -1,1 +1,1 @@", 1)
    assert patch != generated
    entry = SimpleNamespace(path="a.txt", existed=True, data=before)
    postimages = WorkOrchestrator._preview_postimages(patch, [entry])

    assert len(postimages) == 1
    newline = b"\r\n" if b"\r\n" in before else b"\n"
    assert postimages[0].data == newline.join((b"new", b"same")) + newline


def test_work_order_inventory_is_root_scoped_paged_and_metadata_only(tmp_path):
    import sqlite3

    repo = tmp_path / "repo"
    other = tmp_path / "other"
    repo.mkdir()
    other.mkdir()
    orchestrator = WorkOrchestrator(
        {"hardware": {"profile": "balanced"}, "work_orchestrator": {"enabled": True}, "models": {"fast_code": "fixture-model"}}, tmp_path / "state",
        SimpleNamespace(), SimpleNamespace(), FakeLeases(), FakeArtifacts(),
    )
    with closing(sqlite3.connect(orchestrator.path)) as db:
        for work_id, root, state, created in (
            ("wo-new", repo, "queued", 30.0),
            ("wo-old", repo, "complete", 20.0),
            ("wo-other", other, "queued", 40.0),
        ):
            db.execute(
                "INSERT INTO work_orders(work_id,root,task,state,payload_json,result_json,cancel_requested,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,0,?,?)",
                (work_id, str(root), "private task", state,
                 '{"private":"payload","task_id":"task-123"}' if work_id == "wo-new" else '{"private":"payload"}',
                 '{"private":"result"}', created, created),
            )
        db.commit()

    first = orchestrator.inventory(str(repo), limit=1)
    second = orchestrator.inventory(str(repo), limit=1, offset=1)
    queued = orchestrator.inventory(str(repo), status="queued", limit=25)
    sorted_rows = orchestrator.inventory(str(repo), sort="state", descending=False, limit=25)

    assert first == {"success": True, "work_orders": [
        {"work_id": "wo-new", "state": "queued", "created_at": 30.0,
         "updated_at": 30.0, "cancel_requested": False, "task_id": "task-123"},
    ], "has_more": True, "next_offset": 1, "total": 2}
    assert second["work_orders"][0]["work_id"] == "wo-old"
    assert second["has_more"] is False and second["total"] == 2
    assert [row["work_id"] for row in queued["work_orders"]] == ["wo-new"]
    assert [row["work_id"] for row in sorted_rows["work_orders"]] == ["wo-old", "wo-new"]
    assert "task" not in first["work_orders"][0] and "result" not in first["work_orders"][0]
    orchestrator.close()


def test_http_work_order_inventory_contract_is_bounded_and_exact(tmp_path):
    valid = {"action": "inventory", "root": str(tmp_path), "status": "queued", "limit": 25,
             "offset": 0, "sort": "updated_at", "descending": True}
    http_server.Handler._validate_payload("/api/work-orders", valid)
    for payload in (
        {**valid, "extra": "not accepted"},
        {**valid, "root": ""},
        {**valid, "limit": True},
        {**valid, "limit": 101},
        {**valid, "offset": -1},
        {**valid, "status": " queued"},
        {**valid, "sort": "task"},
        {**valid, "descending": "true"},
    ):
        with pytest.raises(http_server.RequestBodyError):
            http_server.Handler._validate_payload("/api/work-orders", payload)


def test_bounded_submit_validates_task_without_holding_work_order_write_lock(tmp_path, monkeypatch):
    import sqlite3

    from local_ai_hub import agent_tasks

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("value = 1\n", encoding="utf-8")
    state_dir = tmp_path / "state"
    record = SimpleNamespace(status=TaskStatus.ACTIVE, owner="operator")
    task_store = SimpleNamespace()
    orchestrator = WorkOrchestrator(
        {"hardware": {"profile": "balanced"}, "work_orchestrator": {"enabled": True}, "models": {"fast_code": "fixture-model"}},
        state_dir,
        SimpleNamespace(),
        SimpleNamespace(),
        FakeLeases(),
        FakeArtifacts(),
        verification_store=SimpleNamespace(task_store=task_store),
    )
    orchestrator._ensure_workers = lambda: None
    monkeypatch.setattr(agent_tasks, "_task_matches_scope", lambda *_args: True)
    monkeypatch.setattr(agent_tasks, "_task_scope_root", lambda _record: str(repo))

    def get_task(_task_id):
        # A second process must be able to acquire the database write lock while
        # task validation reads the independent Agent OS task store.
        con = sqlite3.connect(orchestrator.path, timeout=0.05)
        try:
            con.execute("BEGIN IMMEDIATE")
            con.rollback()
        finally:
            con.close()
        return record

    task_store.get = get_task
    result = orchestrator.submit({
        "root": str(repo),
        "task": "bounded task",
        "work_id": "bounded-lock-test",
        "task_id": "task-1",
        "mode": "bounded",
        "approved_commands": ["python -m pytest -q"],
        "acceptance_criteria": ["The bounded task is accepted."],
        "permissions": {"edit": True, "tests": True, "build": True},
        "budget": {"max_steps": 1, "max_seconds": 30, "max_commands": 1},
    })

    assert result["success"] is True
    assert result["status"] == "queued"
    orchestrator.close()


class FakeArtifacts:
    def __init__(self): self.data = {}
    def put(self, text, *, kind):
        key = "art_" + hashlib.sha256((kind + "\0" + text).encode("utf-8")).hexdigest()[:24]
        self.data[key] = {"text": text, "kind": kind}
        return key
    def get(self, artifact_id, *, max_chars=50_000):
        artifact = self.data.get(artifact_id)
        if artifact is None:
            return {"success": False, "artifact_id": artifact_id}
        return {
            "success": True,
            "artifact_id": artifact_id,
            "kind": artifact["kind"],
            "text": artifact["text"][:max_chars],
            "next_offset": None,
        }


class FakeLeases:
    def claim_batch(self, owner, root, paths, ttl_seconds=900, purpose="", *, coordination_id=None):
        self.coordination_id = coordination_id
        return {"success": True, "lease_id": "lease1", "paths": paths}
    def release(self, *, owner, lease_id=""):
        return {"success": True}


class FakeServices:
    def __init__(self, patch: str, validation_ok: bool = True):
        self.patch = patch
        self.validation_ok = validation_ok
        self.delegate_calls = 0
        self.delegate_complexities = []
        self.delegate_task_types = []
        self.delegate_requests = []
        self.verify_calls = 0

    def _battery_context_budget_factor(self): return 1.0
    def _available_vram_mb(self): return None
    def repo_profile(self, root): return {"success": True, "validation_commands": ["git diff --check"]}
    def repo_map(self, root, max_symbols=80): return {"success": True, "files": ["a.txt"]}
    def test_matrix(self, root): return {"success": True, "commands": ["git diff --check"]}
    def deterministic_query(self, root, query, limit=24): return {"success": True, "facts": []}
    def code_query(self, root, query, limit=20): return {"success": True, "symbols": []}
    def fast_context(self, request): return {"success": True, "evidence": []}
    def repo_diff(self, root, base="HEAD", staged=False, max_tokens=5000):
        cp = subprocess.run(["git", "-C", root, "diff"], capture_output=True, text=True, check=False)
        return {"success": True, "diff": cp.stdout}
    def delegate_repo(self, args, *, cancel_event=None):
        self.delegate_calls += 1
        self.delegate_requests.append(dict(args))
        self.delegate_complexities.append(args.get("complexity"))
        self.delegate_task_types.append(args.get("task_type", "auto"))
        if self.delegate_calls == 1:
            plan = {
                "summary": "change a.txt safely", "needs_agent": False,
                "steps": [
                    {"id":"s1","kind":"inspect","task":"inspect a.txt","depends_on":[],"acceptance":[]},
                    {"id":"s2","kind":"edit","task":"change old to new","depends_on":["s1"],"acceptance":["a.txt contains new"]},
                    {"id":"s3","kind":"validate","task":"validate diff","depends_on":["s2"],"acceptance":["a.txt contains new"]},
                    {"id":"s4","kind":"review","task":"review integrated change","depends_on":["s3"],"acceptance":["a.txt contains new"]},
                ],
                "validation_commands": ["git diff --check"],
            }
            return {"success": True, "text": json.dumps(plan)}
        return {"success": True, "text": self.patch}
    def second_opinion(self, args, *, cancel_event=None):
        self.verify_calls += 1
        return {"success": True, "text": json.dumps({
            "passed": True, "summary": "verified", "criteria": [{"criterion":"a.txt contains new","passed":True}], "risks": []
        })}
    def command(self, args, *, request_cancel_event=None):
        if args.get("action") == "discover":
            return {"success": True, "validation_commands": ["git diff --check"]}
        return {"success": self.validation_ok, "exit_code": 0 if self.validation_ok else 1, "error": "" if self.validation_ok else "failed"}




def config(state: Path):
    return {"hardware": {"profile": "balanced"}, "models": {"fast_code": "fixture-model"}, "work_orchestrator": {"enabled": True, "max_steps": 16, "max_llm_steps": 10, "max_seconds": 60, "step_retry_limit": 0}}


def init_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"; root.mkdir()
    local_hub = root / ".local-ai-hub"
    local_hub.mkdir()
    (local_hub / "project.json").write_text(
        json.dumps({"schema_version": 1, "project_id": str(uuid.uuid4()), "mode": "shared"}),
        encoding="utf-8",
    )
    (local_hub / ".gitignore").write_text("local/\n", encoding="utf-8")
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "a.txt").write_text("old\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", ".gitignore", "a.txt", ".local-ai-hub"], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=T", "-c", "user.email=t@e", "commit", "-qm", "init"], check=True)
    return root


def owned_verification_context(
    tmp_path: Path, root: Path, artifacts: FakeArtifacts, task_id: str,
    *, acceptance_criteria=("work order verified",), evidence_types=None,
    verified_execution=None,
):
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite")
    tasks = TaskStore(state_store)
    coordination_id = resolve_project_context(str(root), tmp_path / "project-state").coordination_id
    declared_types = evidence_types or {}
    execution = {"version": 1, "units": {
        criterion: {"evidence_type": declared_types.get(criterion, "source_review")}
        for criterion in acceptance_criteria
    }}
    if verified_execution:
        updates = dict(verified_execution)
        execution["units"].update(updates.pop("units", {}))
        execution.update(updates)
    inventory = execution.get("inventory")
    if isinstance(inventory, dict):
        check_types = {item["evidence_type"] for item in execution["units"].values()}
        if len(check_types) == 1:
            for check in inventory.get("checks", []):
                check.setdefault("evidence_type", next(iter(check_types)))
    tasks.create(
        GoalContract(
            goal="verified work order",
            acceptance_criteria=list(acceptance_criteria),
            slo_profile={"verified_execution": execution},
        ),
        ScopeContext(repository_id=coordination_id),
        task_id=task_id,
        actor="work-order-owner",
        repo_root=str(root),
    )
    tasks.transition(task_id, TaskStatus.ACTIVE, reason="start bounded work",
                     actor="work-order-owner", idempotency_key="start-bounded-work")
    return VerificationStore(state_store, task_store=tasks, artifact_store=artifacts)


def test_work_order_records_criterion_scoped_source_review_receipt(tmp_path: Path):
    from local_ai_hub.execution_inventory import repository_resources

    root = init_repo(tmp_path)
    patch = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"
    artifacts = FakeArtifacts()
    criterion = "review: a.txt"
    resources = repository_resources(str(root))
    criteria = tuple(f"review: {path}" for path in resources)
    verification_store = owned_verification_context(
        tmp_path, root, artifacts, "scoped-source-review",
        acceptance_criteria=criteria, evidence_types={item: "source_review" for item in criteria},
        verified_execution={"inventory": {
            "scope": "repository", "resources": resources,
            "checks": [{"name": "review"}],
        }},
    )
    class ReviewServices(FakeServices):
        def second_opinion(self, args, *, cancel_event=None):
            self.verify_calls += 1
            if "Review exactly one acceptance obligation" in args["question"]:
                result = {"criterion": criterion, "passed": True, "summary": "scoped review"}
            else:
                raise AssertionError("source review must not request a generic verdict")
            return {"success": True, "text": json.dumps(result)}

        def repo_diff(self, root, base="HEAD", staged=False, max_tokens=5000, *, path=None):
            result = super().repo_diff(root, base, staged, max_tokens)
            result.update(truncated=False, paths_complete=True)
            return result

    wo = WorkOrchestrator(
        config(tmp_path), tmp_path / "state", ReviewServices(patch), None,
        FakeLeases(), artifacts, verification_store=verification_store,
    )
    try:
        submitted = wo.submit({
            "root": str(root.resolve()), "task": "change old to new",
            "task_id": "scoped-source-review", "acceptance_criteria": [criterion],
            "response_profile": "debug",
        })
        result = wait_terminal(wo, submitted["work_id"])

        assert result["status"] == "complete", result
        source_receipts = [
            receipt for receipt in result["verification_receipts"]
            if receipt["evidence_type"] == "source_review"
        ]
        assert len(source_receipts) == 1
        proof = json.loads(artifacts.data[source_receipts[0]["evidence_id"]]["text"])
        assert proof["criteria"] == [criterion]
        assert proof["criterion_input_sha256"] == {
            criterion: {
                path: hashlib.sha256((root / path).read_bytes()).hexdigest()
                for path in (".gitignore", "a.txt")
            },
        }
        assert "verification" not in proof
    finally:
        wo.close()


def wait_terminal(wo: WorkOrchestrator, wid: str, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        res = wo.get(wid, profile="debug")
        if res.get("status") in {"complete", "failed", "cancelled", "needs_agent", "partial"}:
            return res
        time.sleep(0.05)
    raise AssertionError(wo.get(wid, profile="debug"))




def test_planner_dag_is_stably_toposorted_and_cycles_fail_closed():
    steps = [
        {"id": "review", "depends_on": ["validate"]},
        {"id": "edit", "depends_on": ["inspect"]},
        {"id": "inspect", "depends_on": []},
        {"id": "validate", "depends_on": ["edit"]},
    ]
    ordered = _stable_toposort_steps(steps)
    assert [step["id"] for step in ordered] == ["inspect", "edit", "validate", "review"]

    with pytest.raises(ValueError, match="cyclic step dependencies"):
        _stable_toposort_steps([
            {"id": "a", "depends_on": ["b"]},
            {"id": "b", "depends_on": ["a"]},
        ])

    with pytest.raises(ValueError, match="unknown step dependencies"):
        _stable_toposort_steps([{"id": "edit", "depends_on": ["missing"]}])

    with pytest.raises(ValueError, match="self dependency"):
        _stable_toposort_steps([{"id": "edit", "depends_on": ["edit"]}])

    with pytest.raises(ValueError, match="duplicate planner step ids"):
        _stable_toposort_steps([{"id": "edit", "depends_on": []}, {"id": "edit", "depends_on": []}])


def test_planner_rejects_unknown_step_kind_and_missing_acceptance(tmp_path):
    class UnknownKindServices(FakeServices):
        def delegate_repo(self, args, *, cancel_event=None):
            return {"success": True, "text": json.dumps({
                "summary": "unknown planner kind",
                "steps": [{"id": "s1", "kind": "unknown", "task": "inspect", "depends_on": [], "acceptance": []}],
            })}

    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", UnknownKindServices(""), None, FakeLeases(), FakeArtifacts())
    try:
        with pytest.raises(ValueError, match="explicit acceptance criteria"):
            wo._plan(str(tmp_path), "inspect", {"budget": {"max_steps": 16}, "acceptance_criteria": []}, {})
        with pytest.raises(ValueError, match="unknown planner step kind"):
            wo._plan(str(tmp_path), "inspect", {"budget": {"max_steps": 16}, "acceptance_criteria": ["inspect result"]}, {})
    finally:
        wo.close()


def test_planner_enforces_edit_and_command_budgets_and_retains_acceptance(tmp_path):
    class BudgetPlanServices(FakeServices):
        def delegate_repo(self, args, *, cancel_event=None):
            return {"success": True, "text": json.dumps({
                "summary": "bounded plan",
                "steps": [
                    {"id": "inspect", "kind": "inspect", "task": "inspect", "depends_on": [], "acceptance": []},
                    {"id": "edit", "kind": "edit", "task": "edit", "depends_on": ["inspect"], "acceptance": []},
                ],
                "validation_commands": ["python -m pytest -q"],
            })}

    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", BudgetPlanServices(""), None, FakeLeases(), FakeArtifacts())
    try:
        base = {"budget": {"max_steps": 2, "max_edits": 0, "max_commands": 1}, "acceptance_criteria": ["result remains correct"]}
        for name, value in (
            ("max_steps", True), ("max_steps", 1.5),
            ("max_tokens", True), ("max_tokens", 1.5),
            ("max_edits", True), ("max_edits", 1.5),
            ("max_commands", True), ("max_commands", 1.5),
        ):
            invalid_budget = {"budget": {"max_steps": 2, "max_edits": 1, "max_commands": 1, "max_tokens": 1400}, "acceptance_criteria": ["result remains correct"]}
            invalid_budget["budget"][name] = value
            with pytest.raises(ValueError, match=f"{name} budget must be an integer"):
                wo._plan(str(tmp_path), "bounded change", invalid_budget, {})

        with pytest.raises(ValueError, match="edit-step budget"):
            wo._plan(str(tmp_path), "bounded change", base, {})

        command_limited = {"budget": {"max_steps": 2, "max_edits": 1, "max_commands": 0}, "acceptance_criteria": ["result remains correct"]}
        with pytest.raises(ValueError, match="command budget"):
            wo._plan(str(tmp_path), "bounded change", command_limited, {})

        step_limited = {"budget": {"max_steps": 1}, "acceptance_criteria": ["result remains correct"]}
        with pytest.raises(ValueError, match="more than the 1 step budget"):
            wo._plan(str(tmp_path), "bounded change", step_limited, {})

        accepted = {"budget": {"max_steps": 2, "max_edits": 1, "max_commands": 1}, "acceptance_criteria": ["result remains correct"]}
        plan = wo._plan(str(tmp_path), "bounded change", accepted, {})
        assert plan["acceptance_criteria"] == ["result remains correct"]
        assert all(step["acceptance"] == ["result remains correct"] for step in plan["steps"])
        assert plan["validation_commands"] == ["python -m pytest -q"]
    finally:
        wo.close()


def test_planner_rejects_duplicate_ids_instead_of_sanitizing(tmp_path):
    class OddPlanServices(FakeServices):
        def delegate_repo(self, args, *, cancel_event=None):
            return {"success": True, "text": json.dumps({
                "summary": "odd planner output",
                "steps": [
                    {"id": "dup", "kind": "inspect", "task": "first", "depends_on": [], "acceptance": "not-a-list"},
                    {"id": "dup", "kind": "review", "task": "second", "depends_on": [], "acceptance": []},
                    {"id": "   ", "kind": "unknown", "task": "", "depends_on": [], "acceptance": []},
                ],
            })}
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", OddPlanServices(""), None, FakeLeases(), FakeArtifacts())
    try:
        payload = {"budget": {"max_steps": 16}, "acceptance_criteria": ["keep explicit acceptance"], "constraints": []}
        with pytest.raises(ValueError, match="duplicate planner step ids"):
            wo._plan(str(tmp_path), "inspect", payload, {})
    finally:
        wo.close()


def test_work_id_is_bounded_before_persistence(tmp_path):
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    root = init_repo(tmp_path)
    try:
        result = wo.submit({"root": str(root.resolve()), "task": "inspect", "work_id": "x" * 129})
        assert result["success"] is False
        assert "128" in result["error"]
        assert wo.stats()["states"] == {}
    finally:
        wo.close()


@pytest.mark.parametrize("extra", [
    {"acceptance_criteria": ["done"], "budget": {"max_steps": 17}},
    {"acceptance_criteria": ["done"], "budget": {"max_steps": True}},
    {"acceptance_criteria": ["done"], "budget": []},
    {"acceptance_criteria": ["done"], "budget": None},
    {"acceptance_criteria": ["done"], "budget": {"max_tokens": True}},
    {"acceptance_criteria": ["done"], "budget": {"max_steps": 2, "max_edits": 3}},
    {"acceptance_criteria": ["done"], "budget": {"max_commands": -1}},
    {"acceptance_criteria": ["done"], "budget": {"max_llm_calls": False}},
    {"acceptance_criteria": ["done"], "budget": {"max_llm_calls": 0}},
    {"acceptance_criteria": ["done"], "budget": {"max_llm_calls": None}},
    {"acceptance_criteria": ["done"], "budget": {"max_seconds": 29}},
    {"acceptance_criteria": ["done"], "budget": {"max_seconds": 7201}},
    {"acceptance_criteria": ["done"], "budget": {"max_seconds": 1.5}},
    {"acceptance_criteria": ["done"], "budget": {"max_time": 50}},
    {"acceptance_criteria": [42]},
    {"acceptance_criteria": ["done"], "permissions": {"edit": "false"}},
    {"acceptance_criteria": ["done"], "permissions": {"network": 0}},
    {"acceptance_criteria": ["done"], "permissions": {"unknown": False}},
    {"acceptance_criteria": ["done"], "permissions": None},
    {"acceptance_criteria": ["done"], "mode": False},
    {"acceptance_criteria": ["done"], "mode": None},
    {"acceptance_criteria": ["done"], "mode": ""},
    {"acceptance_criteria": ["done"], "permissions": {"read": False}},
    {"acceptance_criteria": ["done"], "keep_failed_workspace": "false"},
    {"acceptance_criteria": ["done"], "keep_failed_workspace": None},
    {"acceptance_criteria": ["done"], "keep_failed_workspace": 0},
])
def test_submit_rejects_invalid_contract_before_enqueue(tmp_path, monkeypatch, extra):
    wo = WorkOrchestrator({"hardware": {"profile": "balanced"}, "work_orchestrator": {"enabled": True}, "models": {"fast_code": "fixture-model"}}, tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(wo, "_ensure_workers", lambda: None)
    try:
        result = wo.submit({"root": str(tmp_path.resolve()), "task": "inspect", **extra})
        assert result["success"] is False
        assert result.get("terminal") is True
        assert wo.stats()["states"] == {}
    finally:
        wo.close()


def test_submit_default_step_budget_is_accepted_by_planner(tmp_path, monkeypatch):
    wo = WorkOrchestrator({"hardware": {"profile": "balanced"}, "work_orchestrator": {"enabled": True}, "models": {"fast_code": "fixture-model"}}, tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(wo, "_ensure_workers", lambda: None)
    try:
        result = wo.submit({"root": str(tmp_path.resolve()), "task": "inspect", "acceptance_criteria": ["done"]})
        assert result["success"] is True
        payload = json.loads(wo._row(result["work_id"])["payload_json"])
        assert 1 <= payload["budget"]["max_steps"] <= 16
        assert wo._plan(str(tmp_path), "inspect", payload, {})["steps"]
    finally:
        wo.close()


@pytest.mark.parametrize('task', [None, False, 123, [], 'bad\x00task', 'x' * 24001], ids=['null', 'bool', 'number', 'list', 'nul', 'oversized'])
def test_submit_rejects_invalid_task_before_enqueue(tmp_path, monkeypatch, task):
    wo = WorkOrchestrator({"hardware": {"profile": "balanced"}, "work_orchestrator": {"enabled": True}, "models": {"fast_code": "fixture-model"}}, tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(wo, "_ensure_workers", lambda: None)
    try:
        result = wo.submit({"root": str(tmp_path.resolve()), "task": task, "acceptance_criteria": ["done"]})
        assert result["success"] is False
        assert wo.stats()["states"] == {}
    finally:
        wo.close()


def test_submit_preserves_explicit_planner_budgets(tmp_path, monkeypatch):
    wo = WorkOrchestrator({"hardware": {"profile": "balanced"}, "work_orchestrator": {"enabled": True}, "models": {"fast_code": "fixture-model"}}, tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(wo, "_ensure_workers", lambda: None)
    budget = {"max_steps": 8, "max_edits": 0, "max_commands": 1, "max_tokens": 512, "max_llm_calls": 2, "max_seconds": 60}
    try:
        result = wo.submit({"root": str(tmp_path.resolve()), "task": "inspect", "acceptance_criteria": ["done"], "budget": budget})
        assert result["success"] is True
        stored = json.loads(wo._row(result["work_id"])["payload_json"])["budget"]
        assert all(stored[key] == value for key, value in budget.items())
    finally:
        wo.close()


def test_submit_preserves_explicit_permission_denial(tmp_path, monkeypatch):
    wo = WorkOrchestrator({"hardware": {"profile": "balanced"}, "work_orchestrator": {"enabled": True}, "models": {"fast_code": "fixture-model"}}, tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(wo, '_ensure_workers', lambda: None)
    try:
        result = wo.submit({'root':str(tmp_path.resolve()), 'task':'inspect', 'acceptance_criteria':['done'], 'permissions':{'edit':False}})
        assert result['success'] is True
        payload = json.loads(wo._row(result['work_id'])['payload_json'])
        assert payload['permissions']['edit'] is False
    finally:
        wo.close()


def test_plan_only_accepts_disabled_validation_permissions(tmp_path, monkeypatch):
    wo = WorkOrchestrator({"hardware": {"profile": "balanced"}, "work_orchestrator": {"enabled": True}, "models": {"fast_code": "fixture-model"}}, tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(wo, '_ensure_workers', lambda: None)
    try:
        result = wo.submit({'root':str(tmp_path.resolve()), 'task':'inspect', 'acceptance_criteria':['done'], 'mode':'plan', 'permissions':{'tests':False, 'build':False}})
        assert result['success'] is True
    finally:
        wo.close()


@pytest.mark.parametrize("permissions", [{"tests": False}, {"build": False}, {"tests": False, "build": False}])
def test_execute_accepts_selective_validation_permissions(tmp_path, monkeypatch, permissions):
    wo = WorkOrchestrator({"hardware": {"profile": "balanced"}, "work_orchestrator": {"enabled": True}, "models": {"fast_code": "fixture-model"}}, tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(wo, "_ensure_workers", lambda: None)
    try:
        result = wo.submit({"root": str(tmp_path.resolve()), "task": "inspect", "mode": "execute",
                            "acceptance_criteria": ["done"], "permissions": permissions})
        assert result["success"] is True
        stored = wo._row(result["work_id"])
        actual = json.loads(stored["payload_json"])["permissions"]
        assert all(actual[key] is value for key, value in permissions.items())
    finally:
        wo.close()


@pytest.mark.parametrize("command,kind,permissions,allowed", [
    ("git diff --check", "read", {"tests": False, "build": False}, True),
    ("python -m pytest", "validation", {"tests": False, "build": True}, False),
    ("python -m pytest", "validation", {"tests": True, "build": False}, True),
    ("cargo build", "build", {"tests": True, "build": False}, False),
    ("cargo build", "build", {"tests": False, "build": True}, True),
    ("unknown", "unknown", {"tests": False, "build": False}, False),
])
def test_work_validation_respects_selective_permissions(command, kind, permissions, allowed):
    from local_ai_hub.work_executor import _check_work_validation_permissions
    from types import SimpleNamespace

    broker = SimpleNamespace(classify=lambda _: {"class": kind, "allowed": kind != "unknown"})
    if allowed:
        _check_work_validation_permissions(command, permissions, broker)
    else:
        with pytest.raises(PermissionError):
            _check_work_validation_permissions(command, permissions, broker)


@pytest.mark.parametrize('permissions, error', [
    ({'read':False, 'edit':True, 'tests':True, 'build':True, 'network':False, 'git_commit':False, 'create':True, 'delete':True}, 'read permission'),
    ({'read':True, 'edit':True, 'tests':'false', 'build':True, 'network':False, 'git_commit':False, 'create':True, 'delete':True}, 'contract is invalid'),
    ({'read':True}, 'contract is invalid'),
])
def test_resumed_work_rechecks_permissions_before_repository_access(tmp_path, permissions, error):
    wo = object.__new__(WorkOrchestrator)
    row = {'work_id':'work', 'root':str(tmp_path), 'task':'inspect', 'payload_json':json.dumps({'budget':{}, 'mode':'execute', 'permissions':permissions, 'keep_failed_workspace':False})}
    with pytest.raises(PermissionError, match=error):
        wo._execute_fenced(row, None, 10)


def test_resumed_work_rejects_nonstring_mode_before_repository_access(tmp_path):
    wo = object.__new__(WorkOrchestrator)
    permissions = {'read':True, 'edit':True, 'tests':True, 'build':True, 'network':False, 'git_commit':False, 'create':True, 'delete':True}
    row = {'work_id':'work', 'root':str(tmp_path), 'task':'inspect', 'payload_json':json.dumps({'budget':{}, 'mode':[], 'permissions':permissions, 'keep_failed_workspace':False})}
    with pytest.raises(PermissionError, match='contract is invalid'):
        wo._execute_fenced(row, None, 10)


def test_resumed_work_rejects_nonboolean_retention_before_repository_access(tmp_path):
    wo = object.__new__(WorkOrchestrator)
    permissions = {'read':True, 'edit':True, 'tests':True, 'build':True, 'network':False, 'git_commit':False, 'create':True, 'delete':True}
    row = {'work_id':'work', 'root':str(tmp_path), 'task':'inspect', 'payload_json':json.dumps({'budget':{}, 'mode':'execute', 'permissions':permissions, 'keep_failed_workspace':'false'})}
    with pytest.raises(PermissionError):
        wo._execute_fenced(row, None, 10)


def test_mcp_work_preserves_explicit_null_budget_for_server_validation(monkeypatch):
    from local_ai_hub import mcp_server
    calls = []
    client = mcp_server.HubClient(auto_start=False)
    monkeypatch.setattr(mcp_server.FEATURES, 'work_orchestrator', True)
    monkeypatch.setattr(mcp_server.FEATURES, 'hardware_profile', 'high')
    monkeypatch.setattr(mcp_server.FEATURES, 'bounded_work_enabled', True)
    monkeypatch.setattr(mcp_server, 'CLIENT', client)
    monkeypatch.setattr(client, 'post', lambda endpoint, payload, **kwargs: calls.append(payload) or {'success':False, 'error':'invalid budget'})
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, 'record', lambda event: None)
    token = mcp_server._CURRENT_MCP_CALL_ARGUMENTS.set(('local_ai_work', {'action':'submit', 'budget':None}))
    try:
        mcp_server.local_ai_work(action='submit', budget=None)
    finally:
        mcp_server._CURRENT_MCP_CALL_ARGUMENTS.reset(token)
    assert calls[0]['budget'] is None


@pytest.mark.parametrize('field', ['budget', 'permissions'])
def test_explicit_null_object_is_rejected_at_registered_mcp_boundary(tmp_path, monkeypatch, field):
    import asyncio
    import mcp.types as mcp_types
    from local_ai_hub import mcp_server
    wo = WorkOrchestrator({"hardware": {"profile": "balanced"}, "work_orchestrator": {"enabled": True}, "models": {"fast_code": "fixture-model"}}, tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(wo, '_ensure_workers', lambda: None)
    client = mcp_server.HubClient(auto_start=False)
    monkeypatch.setattr(mcp_server.FEATURES, 'work_orchestrator', True)
    monkeypatch.setattr(mcp_server, 'CLIENT', client)
    monkeypatch.setattr(client, 'post', lambda endpoint, payload, **kwargs: wo.submit(payload))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, 'record', lambda event: None)
    request = mcp_types.CallToolRequest(method='tools/call', params=mcp_types.CallToolRequestParams(
        name='local_ai_work', arguments={'action':'submit', 'root':str(tmp_path.resolve()), 'task':'inspect', 'acceptance_criteria':['done'], field:None}))
    try:
        result = asyncio.run(mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root
        assert result.structuredContent['success'] is False
        assert wo.stats()['states'] == {}
    finally:
        wo.close()


def test_mcp_work_does_not_promote_scalar_acceptance_criteria(tmp_path, monkeypatch):
    from local_ai_hub import mcp_server
    wo = WorkOrchestrator({"hardware": {"profile": "balanced"}, "work_orchestrator": {"enabled": True}, "models": {"fast_code": "fixture-model"}}, tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(wo, '_ensure_workers', lambda: None)
    client = mcp_server.HubClient(auto_start=False)
    monkeypatch.setattr(mcp_server.FEATURES, 'work_orchestrator', True)
    monkeypatch.setattr(mcp_server, 'CLIENT', client)
    monkeypatch.setattr(client, 'post', lambda endpoint, payload, **kwargs: wo.submit(payload))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, 'record', lambda event: None)
    try:
        result = mcp_server.local_ai_work(action='submit', root=str(tmp_path.resolve()), task='inspect', acceptance_criteria='done')
        assert result['success'] is False
        assert wo.stats()['states'] == {}
    finally:
        wo.close()


def test_fallback_plan_inspects_the_actual_task(tmp_path, monkeypatch):
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(wo, "_ask", lambda *_args, **_kwargs: {"success": True, "text": "not a plan"})
    try:
        task = "Add --output to the CSV export CLI"
        plan = wo._plan(str(tmp_path), task, {"acceptance_criteria": ["output is saved"]}, {})
        assert plan["steps"][0]["kind"] == "inspect"
        assert plan["steps"][0]["task"] == task
        assert [step["kind"] for step in plan["steps"]] == ["inspect", "edit", "review"]
        approved = wo._plan(str(tmp_path), task, {"acceptance_criteria": ["output is saved"], "approved_commands": ["python -m pytest"]}, {})
        assert [step["kind"] for step in approved["steps"]] == ["inspect", "edit", "validate", "review"]
    finally:
        wo.close()


def test_patch_paths_rejects_traversal_and_absolute_paths():
    with pytest.raises(ValueError):
        _patch_paths("--- a/../secret\n+++ b/../secret\n@@ -1 +1 @@\n-x\n+y\n")
    with pytest.raises(ValueError):
        _patch_paths("--- a/x\n+++ C:/temp/x\n@@ -1 +1 @@\n-x\n+y\n")
    assert _patch_paths("--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-x\n+y\n") == ["x.py"]


def test_patch_paths_handles_rename_and_header_like_hunk_content():
    rename = "--- a/old.txt\n+++ b/new.txt\n@@ -1 +1 @@\n-old\n+new\n"
    assert _patch_paths(rename) == ["old.txt", "new.txt"]
    paths, creates, deletes = _patch_changes(rename)
    assert paths == ["old.txt", "new.txt"]
    assert creates == {"new.txt"} and deletes == {"old.txt"}
    tricky = "--- a/x.txt\n+++ b/x.txt\n@@ -1 +1 @@\n--- looks-like-header\n+++ still-hunk-content\n"
    assert _patch_paths(tricky) == ["x.txt"]


def test_rename_cannot_bypass_create_delete_permissions(tmp_path):
    root = init_repo(tmp_path)
    patch = "--- a/a.txt\n+++ b/renamed.txt\n@@ -1 +1 @@\n-old\n+new\n"
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", FakeServices(patch), None, FakeLeases(), FakeArtifacts())
    try:
        with pytest.raises(PermissionError, match="creation disabled"):
            wo._apply_patch(root, patch, "wo1", [], permissions={"create": False, "delete": True})
        with pytest.raises(PermissionError, match="deletion disabled"):
            wo._apply_patch(root, patch, "wo1", [], permissions={"create": True, "delete": False})
        assert (root / "a.txt").read_text(encoding="utf-8") == "old\n"
        assert not (root / "renamed.txt").exists()
    finally:
        wo.close()


def test_response_projection_is_field_selectable_and_bounded():
    value = {"success": True, "status": "complete", "work_id": "wo1", "summary": "x" * 3000, "steps": list(range(100)), "plan": {"summary": "requested detail"}, "secret": "not requested"}
    compact = project_response(value, profile="compact", return_fields=["summary"], max_output_tokens=100)
    assert compact["success"] is True and compact["work_id"] == "wo1"
    assert "secret" not in compact and "steps" not in compact
    assert len(json.dumps(compact)) < 1000
    minimal = project_response(value, profile="minimal")
    assert set(minimal) <= {"success", "status", "work_id", "task_id", "handoff_id", "artifact_id", "error", "needs_agent"}
    explicit = project_response(value, profile="compact", return_fields=["plan"], max_output_tokens=100)
    assert explicit["plan"]["summary"] == "requested detail"
    assert "summary" not in explicit


def test_validation_summary_distinguishes_not_run_from_passed_and_failed():
    from local_ai_hub.work_executor import _work_validation_summary

    assert _work_validation_summary([]) == {"passed": None, "state": "not_run", "commands": 0}
    assert _work_validation_summary([{"success": True}]) == {"passed": True, "state": "passed", "commands": 1}
    assert _work_validation_summary([{"success": False}]) == {"passed": False, "state": "failed", "commands": 1}


@pytest.mark.parametrize("permissions", [{}, {"tests": False}, {"build": False}, {"tests": False, "build": False}])
def test_work_order_executes_patch_validates_and_handoffs(tmp_path, permissions):
    root = init_repo(tmp_path)
    patch = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"
    artifacts = FakeArtifacts(); services = FakeServices(patch)
    task_id = "work-order-success"
    verification_store = owned_verification_context(
        tmp_path, root, artifacts, task_id, acceptance_criteria=("a.txt contains new",),
    )
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), artifacts, verification_store=verification_store)
    try:
        sub = wo.submit({"root": str(root.resolve()), "task": "change old to new", "task_id": task_id, "acceptance_criteria": ["a.txt contains new"], "response_profile": "compact", "permissions": permissions, "approved_commands": ["git diff --check"]})
        res = wait_terminal(wo, sub["work_id"], timeout=30)
        assert res["status"] == "needs_agent", res.get("error") or res
        assert (root / "a.txt").read_text(encoding="utf-8") == "new\n"
        assert res["verification_receipts"] == []
        assert res["verification"]["receipt_gate"]["complete"] is False
        assert res["changed_files"] == ["a.txt"]
        assert res["validation"]["passed"] is True
        assert res["artifact_id"] in artifacts.data
        handoff_report = json.loads(artifacts.data[res["artifact_id"]]["text"])
        assert handoff_report["verification_receipts"] == res["verification_receipts"]
        journal_dir = tmp_path / "state" / "work_journals"
        cleanup_deadline = time.monotonic() + 2.0
        while list(journal_dir.glob("*.json")) and time.monotonic() < cleanup_deadline:
            time.sleep(0.01)
        assert not list(journal_dir.glob("*.json"))
    finally:
        wo.close()






def test_execute_missing_receipt_preserves_patch_for_primary_review(tmp_path):
    root = init_repo(tmp_path)

    class Services(FakeServices):
        def command(self, *args, **kwargs):
            raise AssertionError("a model-planned command was not approved")

        def __init__(self):
            super().__init__("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")

        def delegate_repo(self, args, *, cancel_event=None):
            response = super().delegate_repo(args, cancel_event=cancel_event)
            if self.delegate_calls == 1:
                plan = json.loads(response["text"])
                plan["validation_commands"] = ["pytest -q tests"]
                response["text"] = json.dumps(plan)
            return response

        def second_opinion(self, args, *, cancel_event=None):
            return {"success": True, "text": json.dumps({"passed": True, "summary": "checked",
                    "criteria": [{"criterion": "pytest suite", "passed": True}], "risks": []})}

    artifacts = FakeArtifacts()
    task_id = "work-order-needs-broker-receipt"
    store = owned_verification_context(
        tmp_path, root, artifacts, task_id,
        acceptance_criteria=("pytest suite",), evidence_types={"pytest suite": "test"},
    )
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", Services(), None,
                          FakeLeases(), artifacts, verification_store=store)
    try:
        submitted = wo.submit({"root": str(root), "task": "change old to new", "task_id": task_id,
                               "acceptance_criteria": ["pytest suite"], "response_profile": "debug"})
        result = wait_terminal(wo, submitted["work_id"], timeout=30)
        assert result["status"] == "needs_agent", json.dumps(result, indent=2)
        assert result["requires_primary_review"] is True
        assert result["validation"]["state"] == "not_run"
        assert result["verification"]["receipt_gate"]["complete"] is False
        assert result["verification_receipts"] == []
        assert (root / "a.txt").read_text(encoding="utf-8") == "new\n"
    finally:
        wo.close()


@pytest.mark.parametrize("response", [
    {"success": True, "exit_code": 0, "cleanup_unconfirmed": True},
    {"success": True, "exit_code": 0, "outcome_unknown": True},
    {"success": True},
    {"success": True, "exit_code": 1},
    {"success": False, "exit_code": 0},
    {"success": "true", "exit_code": 0},
    {"success": False, "exit_code": 1, "policy_blocked": True, "native_fallback_allowed": True},
    {"success": True, "exit_code": 0, "execution_authorized": False},
])
def test_execute_rejects_ambiguous_validation_without_repair(tmp_path, response):
    root = init_repo(tmp_path)

    class Services(FakeServices):
        validation_calls = 0

        def command(self, args, *, request_cancel_event=None):
            if args.get("action") == "discover":
                return {"success": True, "validation_commands": ["git diff --check"]}
            self.validation_calls += 1
            return dict(response)

    services = Services("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    artifacts = FakeArtifacts()
    task_id = "execute-uncertain-validation"
    store = owned_verification_context(
        tmp_path, root, artifacts, task_id, acceptance_criteria=("a.txt contains new",),
    )
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None,
                          FakeLeases(), artifacts, verification_store=store)
    try:
        submitted = wo.submit({"root": str(root), "task": "change old to new", "task_id": task_id,
                               "acceptance_criteria": ["a.txt contains new"], "response_profile": "debug",
                               "approved_commands": ["git diff --check"]})
        result = wait_terminal(wo, submitted["work_id"], timeout=30)
        assert result["status"] == "failed", result
        assert services.validation_calls == 1
        assert (root / "a.txt").read_text(encoding="utf-8") == "old\n"
        report = json.loads(artifacts.data[result["artifact_id"]]["text"])
        assert report["validation"][0]["success"] is False
        if response.get("policy_blocked") or response.get("execution_authorized") is False:
            assert report["validation"][0]["policy_blocked"] is True
            assert report["validation"][0]["native_fallback_allowed"] is False
            assert "blocked by command policy" in report["error"]
    finally:
        wo.close()


def test_work_order_rolls_back_when_validation_fails(tmp_path):
    root = init_repo(tmp_path)
    patch = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"
    state_dir = tmp_path / "state"
    artifacts = FakeArtifacts(); services = FakeServices(patch, validation_ok=False)
    wo = WorkOrchestrator(config(tmp_path), state_dir, services, None, FakeLeases(), artifacts)
    try:
        sub = wo.submit({"root": str(root.resolve()), "task": "change old to new", "acceptance_criteria": ["a.txt contains new"], "response_profile": "debug", "approved_commands": ["git diff --check"]})
        res = wait_terminal(wo, sub["work_id"])
        assert res["status"] == "failed"
        assert (root / "a.txt").read_text(encoding="utf-8") == "old\n"
        assert "rolled back" in res["summary"]
    finally:
        wo.close()

    restarted = WorkOrchestrator(config(tmp_path), state_dir, services, None, FakeLeases(), artifacts)
    try:
        after_restart = restarted.get(sub["work_id"], profile="debug")
        assert after_restart["status"] == "failed", after_restart
        assert after_restart["error"] == res["error"]
        assert (root / "a.txt").read_text(encoding="utf-8") == "old\n"
    finally:
        restarted.close()


@pytest.mark.parametrize("failure_artifact_unavailable", [False, True])
def test_edit_retries_stop_at_configured_attempt_limit(tmp_path, failure_artifact_unavailable):
    root = init_repo(tmp_path)
    services = FakeServices("")
    class FailureArtifacts(FakeArtifacts):
        def put(self, text, *, kind):
            if failure_artifact_unavailable and kind == "work-failure":
                raise OSError("artifact storage unavailable")
            return super().put(text, kind=kind)

    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FailureArtifacts())
    wo.step_retry_limit = 1
    try:
        submitted = wo.submit({
            "root": str(root.resolve()),
            "task": "change old to new",
            "acceptance_criteria": ["a.txt contains new"],
            "response_profile": "debug",
        })
        result = wait_terminal(wo, submitted["work_id"])

        assert result["status"] == "failed", result
        assert "no unified diff after heavy-code retry" in result.get("error", "")
        if failure_artifact_unavailable:
            stored = json.loads(wo._row(submitted["work_id"])["result_json"])
            assert stored["artifact_status"] == "unavailable"
            assert "no unified diff after heavy-code retry" in stored["inline_report"]["error"]
        assert services.delegate_calls == 3  # one plan and exactly two edit attempts
        assert services.delegate_complexities == ["auto", "auto", "heavy"]
        assert services.delegate_task_types == ["auto", "code", "code"]
        assert services.verify_calls == 0
        assert (root / "a.txt").read_text(encoding="utf-8") == "old\n"
    finally:
        wo.close()


def test_execute_mode_shares_deadline_cancellation_with_nested_model_call(tmp_path, monkeypatch):
    root = init_repo(tmp_path)
    services = FakeServices("")
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FakeArtifacts())
    observed = {}

    def intercept_execution(row, attempt, attempt_ttl):
        observed["deadline"] = _WORK_DEADLINE.get()
        observed["cancel_event"] = _WORK_CANCEL_EVENT.get()
        response = wo._ask(str(root), "nested call", "context")
        observed["response"] = response
        raise RuntimeError("intercepted after nested call")

    def nested_model_call(args, *, cancel_event=None):
        observed["nested_cancel_event"] = cancel_event
        return {"success": True, "text": "ok"}

    monkeypatch.setattr(wo, "_execute_fenced", intercept_execution)
    monkeypatch.setattr(services, "delegate_repo", nested_model_call)
    try:
        submitted = wo.submit({
            "root": str(root.resolve()),
            "task": "bounded duration example",
            "acceptance_criteria": ["request completes"],
            "mode": "execute",
            "budget": {"max_seconds": 30, "max_llm_calls": 1},
        })
        result = wait_terminal(wo, submitted["work_id"])

        assert result["status"] == "failed"
        assert observed["deadline"] is not None
        assert observed["cancel_event"] is not None
        assert observed["nested_cancel_event"] is observed["cancel_event"]
    finally:
        wo.close()


def test_cancel_during_edit_context_prevents_nested_retry_call(tmp_path, monkeypatch):
    root = init_repo(tmp_path)
    services = FakeServices("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FakeArtifacts())
    submitted = {}
    work_id_ready = threading.Event()

    def cancel_during_context(request):
        assert work_id_ready.wait(timeout=10)
        wo.cancel(submitted["work_id"])
        return {"success": True, "evidence": []}

    monkeypatch.setattr(services, "fast_context", cancel_during_context)
    try:
        submitted.update(wo.submit({
            "root": str(root.resolve()),
            "task": "change old to new",
            "acceptance_criteria": ["a.txt contains new"],
            "mode": "execute",
            "budget": {"max_seconds": 30, "max_llm_calls": 4},
        }))
        work_id_ready.set()
        result = wait_terminal(wo, submitted["work_id"])

        assert result["status"] == "cancelled"
        assert services.delegate_calls == 1  # planning only; cancelled edit was never retried
    finally:
        wo.close()


@pytest.mark.parametrize("parallel", [1, 2])
@pytest.mark.parametrize("shared_pool", [False, True])
def test_cancel_during_inspection_does_not_wait_for_nested_future(tmp_path, monkeypatch, parallel, shared_pool):
    root = init_repo(tmp_path)
    services = FakeServices("")
    inspect_started = threading.Event()
    release_inspect = threading.Event()
    observed_context = {}

    def blocked_query(root, query, limit=24):
        observed_context["cancel_event"] = _WORK_CANCEL_EVENT.get()
        observed_context["deadline"] = _WORK_DEADLINE.get()
        inspect_started.set()
        release_inspect.wait(timeout=20)
        return {"success": True, "facts": []}

    monkeypatch.setattr(services, "deterministic_query", blocked_query)
    cfg = config(tmp_path)
    cfg["work_orchestrator"]["parallel_deterministic_steps"] = parallel
    pool = ExecutionPool(cpu_workers=1, io_workers=1, inference_workers=1) if shared_pool else None
    wo = WorkOrchestrator(cfg, tmp_path / "state", services, None, FakeLeases(), FakeArtifacts(), execution_pool=pool)
    try:
        submitted = wo.submit({
            "root": str(root.resolve()),
            "task": "inspect before editing",
            "acceptance_criteria": ["inspection completes"],
            "mode": "execute",
            "budget": {"max_seconds": 30, "max_llm_calls": 4},
        })
        assert inspect_started.wait(timeout=10)
        assert observed_context["cancel_event"] is not None
        assert observed_context["deadline"] is not None
        assert wo.cancel(submitted["work_id"])["status"] == "cancelling"
        result = wait_terminal(wo, submitted["work_id"], timeout=5)

        assert result["status"] == "cancelled"
    finally:
        release_inspect.set()
        wo.close()
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)


def test_parallel_inspection_preserves_timeout_raised_by_query(tmp_path, monkeypatch):
    root = init_repo(tmp_path)
    services = FakeServices("")

    def failed_query(root, query, limit=24):
        raise TimeoutError("inspection query timed out")

    monkeypatch.setattr(services, "deterministic_query", failed_query)
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FakeArtifacts())
    try:
        submitted = wo.submit({
            "root": str(root.resolve()),
            "task": "inspect before editing",
            "acceptance_criteria": ["inspection completes"],
            "mode": "execute",
            "budget": {"max_seconds": 30, "max_llm_calls": 4},
        })
        result = wait_terminal(wo, submitted["work_id"])

        assert result["status"] == "failed"
        assert "inspection query timed out" in result["error"]
    finally:
        wo.close()


def test_cancel_during_initial_context_retrieval_does_not_block_worker(tmp_path, monkeypatch):
    root = init_repo(tmp_path)
    services = FakeServices("")
    profile_started = threading.Event()
    work_id_ready = threading.Event()
    release_profile = threading.Event()

    def blocked_profile(root):
        profile_started.set()
        assert work_id_ready.wait(timeout=10)
        release_profile.wait(timeout=20)
        return {"success": True}

    monkeypatch.setattr(services, "repo_profile", blocked_profile)
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FakeArtifacts())
    try:
        submitted = wo.submit({
            "root": str(root.resolve()),
            "task": "inspect before editing",
            "acceptance_criteria": ["inspection completes"],
            "mode": "execute",
            "budget": {"max_seconds": 30, "max_llm_calls": 4},
        })
        work_id_ready.set()
        assert profile_started.wait(timeout=10)
        assert wo.cancel(submitted["work_id"])["status"] == "cancelling"
        assert wo._active_cancellations[submitted["work_id"]].is_set()
        result = wait_terminal(wo, submitted["work_id"], timeout=5)

        assert result["status"] == "cancelled"
        assert services.delegate_calls == 0
    finally:
        release_profile.set()
        wo.close()


@pytest.mark.parametrize("shared_pool", [False, True])
def test_budgeted_context_query_inherits_deadline_context(tmp_path, monkeypatch, shared_pool):
    root = init_repo(tmp_path)
    services = FakeServices("")
    observed = {}

    def capture_context(root):
        observed["cancel_event"] = _WORK_CANCEL_EVENT.get()
        observed["deadline"] = _WORK_DEADLINE.get()
        return {"success": True}

    monkeypatch.setattr(services, "repo_profile", capture_context)
    pool = ExecutionPool(cpu_workers=1, io_workers=1, inference_workers=1) if shared_pool else None
    wo = WorkOrchestrator(
        config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FakeArtifacts(), execution_pool=pool,
    )
    try:
        submitted = wo.submit({
            "root": str(root.resolve()),
            "task": "plan inspection",
            "acceptance_criteria": ["inspection completes"],
            "mode": "plan",
            "budget": {"max_seconds": 30, "max_llm_calls": 4},
        })
        result = wait_terminal(wo, submitted["work_id"])

        assert result["status"] == "complete"
        assert observed["cancel_event"] is not None
        assert observed["deadline"] is not None
    finally:
        wo.close()
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)


@pytest.mark.parametrize("mode", ["bounded", "execute", "plan", "plan_only", "dry_run"])
def test_effective_work_deadline_preserves_ingress_deadline_for_every_mode(mode):
    del mode  # all valid modes share the work-order ingress deadline
    ingress_deadline = 42.0
    assert effective_work_deadline(started=30.0, max_seconds=30, inherited=ingress_deadline) == ingress_deadline
    assert effective_work_deadline(started=30.0, max_seconds=30, inherited=70.0) == 60.0
    assert effective_work_deadline(started=30.0, max_seconds=30, inherited=None) == 60.0


def test_model_call_budget_persists_across_attempt_instances_and_concurrent_reservations(tmp_path):
    state = tmp_path / "state"
    wo = WorkOrchestrator(config(tmp_path), state, FakeServices(""), None, FakeLeases(), FakeArtifacts())
    work_id = "durable-model-budget"
    try:
        now = time.time()
        with closing(wo._connect()) as con:
            con.execute(
                "INSERT INTO work_orders(work_id,root,task,state,payload_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (work_id, str(tmp_path), "task", "queued", "{}", now, now),
            )

        reserve = lambda count: wo._reserve_work_model_calls(work_id, 2, count)
        release = lambda count: wo._release_work_model_calls(work_id, count)
        first_attempt = WorkModelCallBudget(2, reserve_callback=reserve, release_callback=release)
        assert first_attempt.reserve()
        row = wo._row(work_id)
        stored = json.loads(row["payload_json"])
        assert stored["_work_model_calls_used"] == 1

        resumed_attempt = WorkModelCallBudget(
            2, initial_used=stored["_work_model_calls_used"],
            reserve_callback=reserve, release_callback=release,
        )
        assert resumed_attempt.reserve()
        assert resumed_attempt.release()
        stored = json.loads(wo._row(work_id)["payload_json"])
        assert stored["_work_model_calls_used"] == 1
        assert resumed_attempt.reserve()
        assert not resumed_attempt.reserve()

        other_id = "concurrent-model-budget"
        with closing(wo._connect()) as con:
            con.execute(
                "INSERT INTO work_orders(work_id,root,task,state,payload_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (other_id, str(tmp_path), "task", "queued", "{}", now, now),
            )
        concurrent_budgets = [
            WorkModelCallBudget(1, reserve_callback=lambda count: wo._reserve_work_model_calls(other_id, 1, count))
            for _ in range(2)
        ]
        gate = threading.Barrier(3)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(lambda budget=budget: (gate.wait(), budget.reserve())[1]) for budget in concurrent_budgets]
            gate.wait()
            results = [future.result(timeout=5) for future in futures]
        assert sorted(results) == [False, True]
        concurrent_payload = json.loads(wo._row(other_id)["payload_json"])
        assert concurrent_payload["_work_model_calls_used"] == 1
    finally:
        wo.close()


def test_work_deadline_survives_retry_and_reanchors_to_monotonic_clock(tmp_path, monkeypatch):
    state = tmp_path / "state"
    wo = WorkOrchestrator(config(tmp_path), state, FakeServices(""), None, FakeLeases(), FakeArtifacts())
    work_id = "durable-work-deadline"
    wall = [1000.0]
    monkeypatch.setattr(work_orchestrator_module, "time", SimpleNamespace(time=lambda: wall[0]))
    try:
        now = wall[0]
        with closing(wo._connect()) as con:
            con.execute(
                "INSERT INTO work_orders(work_id,root,task,state,payload_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (work_id, str(tmp_path), "task", "queued", "{}", now, now),
            )
        deadline_first_attempt = wo._ensure_work_deadline_epoch(work_id, 30)
        first_monotonic_deadline = monotonic_deadline_from_epoch(
            deadline_first_attempt, wall_time=1000.0, monotonic_time=10.0,
        )

        wall[0] = 1015.0  # later retry/recovery must reuse, not recreate, deadline
        deadline_recovered_attempt = wo._ensure_work_deadline_epoch(work_id, 30)
        recovered_monotonic_deadline = monotonic_deadline_from_epoch(
            deadline_recovered_attempt, wall_time=1015.0, monotonic_time=50.0,
        )

        assert deadline_recovered_attempt == deadline_first_attempt == 1030.0
        assert first_monotonic_deadline - 10.0 == 30.0
        assert recovered_monotonic_deadline - 50.0 == 15.0
        assert recovered_monotonic_deadline == 65.0
    finally:
        wo.close()


@pytest.mark.parametrize(
    ("finalizer", "initial_state"),
    [("_complete_if_not_cancelled", "verifying"), ("_set_terminal_if_not_cancelled", "planning")],
)
def test_final_handoff_timeout_commits_failure_without_discarding_work(
    tmp_path, monkeypatch, finalizer, initial_state,
):
    root = init_repo(tmp_path)
    (root / "a.txt").write_text("already changed\n", encoding="utf-8")
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", FakeServices(""), None,
                          FakeLeases(), FakeArtifacts())
    monkeypatch.setattr(
        work_orchestrator_module, "time",
        SimpleNamespace(time=lambda: 2000.0, monotonic=lambda: 11.0),
    )
    work_id = "final-handoff-deadline"
    try:
        with closing(wo._connect()) as con:
            con.execute(
                "INSERT INTO work_orders(work_id,root,task,state,payload_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (work_id, str(root), "finish handoff", initial_state, "{}", 2000.0, 2000.0),
            )

        finalize = getattr(wo, finalizer)
        result = {"summary": "work complete"}
        budget_result = {"deadline_at": 10.0, "timeout_result": {"summary": "timed out", "timed_out": True}}
        committed = (
            finalize(work_id, result, expected_state=initial_state, **budget_result)
            if finalizer == "_complete_if_not_cancelled" else
            finalize(work_id, "needs_agent", result, **budget_result)
        )
        assert committed

        result = wo.get(work_id, profile="debug")
        assert result["status"] == "failed"
        assert result["timed_out"] is True
        assert (root / "a.txt").read_text(encoding="utf-8") == "already changed\n"
    finally:
        wo.close()


@pytest.mark.parametrize("fault_point", ["none", "task_commit", "result_update", "retry_once", "retry_exhausted", "retry_race", "journal_clear"])
def test_bounded_task_fence_releases_before_timeout_waiters_are_notified(
    tmp_path, monkeypatch, fault_point,
):
    from local_ai_hub.execution_inventory import repository_resources

    root = init_repo(tmp_path)
    task_id = "bounded-handoff-deadline"
    criterion = "review: a.txt"
    criteria = tuple(f"review: {path}" for path in repository_resources(str(root)))
    deadline_advance = [0.0]
    original_monotonic = time.monotonic()
    monkeypatch.setattr(
        work_orchestrator_module, "time",
        SimpleNamespace(
            time=time.time,
            monotonic=lambda: original_monotonic + deadline_advance[0],
            perf_counter=time.perf_counter,
        ),
    )

    class SlowHandoffArtifacts(FakeArtifacts):
        def put(self, text, *, kind):
            artifact_id = super().put(text, kind=kind)
            if kind == "work-handoff":
                deadline_advance[0] += 31.0
            return artifact_id

    artifacts = SlowHandoffArtifacts()
    verification_store = owned_verification_context(
        tmp_path, root, artifacts, task_id,
        acceptance_criteria=criteria,
        evidence_types={item: "source_review" for item in criteria},
        verified_execution={"inventory": {
            "scope": "repository", "resources": list(repository_resources(str(root))),
            "checks": [{"name": "review"}],
        }},
    )
    from local_ai_hub.agent_verification import VerificationReceipt
    task_owner = verification_store.task_store.get(task_id).owner
    prior_receipt = VerificationReceipt.create(
        task_id=task_id, criterion=criterion, passed=False, owner=task_owner,
        evidence_type="source_review", mutation_generation=0,
        details={"summary": "prior verification attempt"},
    )
    verification_store.record(prior_receipt, update_task=False)

    class ScopedReviewServices(FakeServices):
        def second_opinion(self, args, *, cancel_event=None):
            self.verify_calls += 1
            if "Review exactly one acceptance obligation" in args.get("question", ""):
                result = {"criterion": criterion, "passed": True, "summary": "source reviewed", "risks": []}
            else:
                result = {"passed": True, "summary": "verified",
                          "criteria": [{"criterion": criterion, "passed": True}], "risks": []}
            return {"success": True, "text": json.dumps(result)}

        def repo_diff(self, root, base="HEAD", staged=False, max_tokens=5000, *, path=None):
            result = super().repo_diff(root, base, staged, max_tokens)
            result.update(truncated=False, paths_complete=True)
            return result

    wo = WorkOrchestrator(
        config(tmp_path), tmp_path / "state",
        ScopedReviewServices("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"),
        None, FakeLeases(), artifacts, verification_store=verification_store,
    )
    if fault_point == "result_update":
        import local_ai_hub.work_executor as work_executor_module

        dump = work_executor_module.json_dumps

        def fail_released_handoff_dump(value, *args, **kwargs):
            if isinstance(value, dict) and value.get("task_barrier_status") == "released" and value.get("timed_out"):
                raise RuntimeError("simulated post-barrier result update interruption")
            return dump(value, *args, **kwargs)

        monkeypatch.setattr(work_executor_module, "json_dumps", fail_released_handoff_dump)
    scheduled_retries = []
    retry_scheduled = threading.Event()
    if fault_point in {"retry_once", "retry_exhausted", "retry_race"}:
        from local_ai_hub.work_fencing import LeaseUnavailableError

        claim_attempt = wo.fencing_store.claim_attempt
        failures_left = [2 if fault_point in {"retry_exhausted", "retry_race"} else 1]

        def claim_with_one_transient_failure(*args, **kwargs):
            owner_id = str(args[2] if len(args) > 2 else kwargs.get("owner_id", ""))
            if owner_id.startswith("terminal-recovery:") and failures_left[0]:
                failures_left[0] -= 1
                raise LeaseUnavailableError("injected transient terminal-recovery lease conflict")
            return claim_attempt(*args, **kwargs)

        monkeypatch.setattr(wo.fencing_store, "claim_attempt", claim_with_one_transient_failure)
        monkeypatch.setattr(
            wo, "_schedule_terminal_task_recovery_retry_once",
            lambda work_id: (scheduled_retries.append(work_id), retry_scheduled.set()),
        )
    if fault_point == "journal_clear":
        clear_journal = wo._clear_journal
        clear_failed = [False]

        def fail_journal_clear_once(work_id, *, attempt=None):
            if not clear_failed[0]:
                clear_failed[0] = True
                raise OSError("simulated journal cleanup failure")
            return clear_journal(work_id, attempt=attempt)

        monkeypatch.setattr(wo, "_clear_journal", fail_journal_clear_once)
    barrier_entered = threading.Event()
    release_barrier = threading.Event()
    recovery_entered = threading.Event()
    release_recovery = threading.Event()
    task_store = verification_store.task_store
    commit_update = task_store._commit_update
    target_work = {"id": ""}
    failed_once = [False]

    def pause_final_barrier(current, updated, event, **kwargs):
        if event.kind == "task.fenced_work_finalized" and target_work["id"]:
            row = wo._row(target_work["id"])
            result = json.loads(str(row["result_json"] or "{}")) if row is not None else {}
            if row is not None and row["state"] in {"failed", "needs_agent"} and result.get("task_barrier_status") == "pending_finalization":
                barrier_entered.set()
                if fault_point in {"task_commit", "retry_once", "retry_exhausted", "retry_race"}:
                    if not failed_once[0]:
                        failed_once[0] = True
                        raise RuntimeError("simulated task barrier commit interruption")
                elif fault_point in {"none", "journal_clear"}:
                    assert release_barrier.wait(timeout=20)
        return commit_update(current, updated, event, **kwargs)

    monkeypatch.setattr(task_store, "_commit_update", pause_final_barrier)
    report_barriers = wo._report_terminal_task_barriers

    def pause_recovery(**kwargs):
        if fault_point != "none" and not recovery_entered.is_set():
            recovery_entered.set()
            assert release_recovery.wait(timeout=20)
        return report_barriers(**kwargs)

    monkeypatch.setattr(wo, "_report_terminal_task_barriers", pause_recovery)
    try:
        submitted = wo.submit({
            "root": str(root.resolve()), "task": "change old to new", "task_id": task_id,
            "acceptance_criteria": [criterion], "mode": "bounded",
            "allowed_paths": ["a.txt"], "approved_commands": ["git diff --check"],
            "permissions": {"edit": True, "tests": True, "build": True},
            "budget": {"max_steps": 4, "max_edits": 1, "max_commands": 1,
                       "max_llm_calls": 8, "max_seconds": 30},
            "response_profile": "debug",
        })
        target_work["id"] = submitted["work_id"]
        event = wo._event(submitted["work_id"])
        assert barrier_entered.wait(timeout=40), wo.get(submitted["work_id"], profile="debug")
        event.clear()  # Ignore queued/planning wakeups; observe only terminal publication.

        intermediate = wo.get(submitted["work_id"], profile="debug")
        task_state = task_store.get(task_id).checkpoint.state_data
        assert intermediate["status"] == "finalizing", intermediate
        assert intermediate["timed_out"] is True
        assert intermediate["task_barrier_status"] == "pending_finalization"
        assert "_pending_fenced_work" in task_state
        if fault_point not in {"none", "journal_clear"}:
            assert recovery_entered.wait(timeout=20)
            row = wo._row(submitted["work_id"])
            pending_result = json.loads(str(row["result_json"] or "{}"))
            journal = wo._load_journal(submitted["work_id"])
            assert journal
            manifest = wo._handoff_postimage_manifest(journal)
            assert manifest == pending_result["_task_handoff_manifest"]
            assert hashlib.sha256((root / "a.txt").read_bytes()).hexdigest() == manifest["files"][0]["sha256"]
            if fault_point in {"task_commit", "retry_once", "retry_exhausted", "retry_race"}:
                assert "_pending_fenced_work" in task_store.get(task_id).checkpoint.state_data
            else:
                assert "_pending_fenced_work" not in task_store.get(task_id).checkpoint.state_data
            release_recovery.set()
        else:
            assert not event.is_set()
            release_barrier.set()
            if fault_point == "journal_clear":
                assert recovery_entered.wait(timeout=20)
                released_result = wo.get(submitted["work_id"], profile="debug")
                assert released_result["status"] == "failed"
                assert released_result["task_barrier_status"] == "released"
                assert wo._load_journal(submitted["work_id"])
                release_recovery.set()
                worker_deadline = time.monotonic() + 20
                while wo._load_journal(submitted["work_id"]) and time.monotonic() < worker_deadline:
                    time.sleep(0.01)
        if fault_point in {"retry_once", "retry_exhausted", "retry_race"}:
            assert retry_scheduled.wait(timeout=10), {
                "status": wo.get(submitted["work_id"], profile="debug"),
                "retry_requested": wo._recovery_retry_requested,
                "task_state": task_store.get(task_id).checkpoint.state_data,
            }
            assert scheduled_retries == [submitted["work_id"]]
            assert "_pending_fenced_work" in task_store.get(task_id).checkpoint.state_data
            if fault_point == "retry_once":
                report_barriers(work_ids={submitted["work_id"]})  # one bounded retry, as the timer callback would do
            elif fault_point == "retry_exhausted":
                wo._retry_terminal_task_recovery_once(submitted["work_id"])
            else:
                mark_started = threading.Event()
                resume_mark = threading.Event()
                mark_reconciliation = wo._mark_terminal_barrier_reconciliation_required

                def synchronized_mark(work_id):
                    mark_started.set()
                    assert resume_mark.wait(timeout=20)
                    return mark_reconciliation(work_id)

                monkeypatch.setattr(wo, "_mark_terminal_barrier_reconciliation_required", synchronized_mark)
                retry_thread = threading.Thread(
                    target=wo._retry_terminal_task_recovery_once,
                    args=(submitted["work_id"],), daemon=True,
                )
                retry_thread.start()
                assert mark_started.wait(timeout=20)
                report_barriers(work_ids={submitted["work_id"]})  # concurrent successful recovery wins
                resume_mark.set()
                retry_thread.join(timeout=20)
                assert not retry_thread.is_alive()
        result = wait_terminal(wo, submitted["work_id"])
        task_state = task_store.get(task_id).checkpoint.state_data
        assert result["status"] == "failed"
        assert result["timed_out"] is True
        if fault_point == "retry_exhausted":
            assert result["task_barrier_status"] == "reconciliation_required", result
            assert result["task_barrier_error"] == "terminal_recovery_attempt_exhausted"
            assert wo.status(submitted["work_id"])["status"] == "failed"
            waited = wo.wait(submitted["work_id"], timeout_seconds=1)
            assert waited["status"] == "failed"
            assert waited["task_barrier_status"] == "reconciliation_required"
            assert "_pending_fenced_work" in task_state
            journal = wo._load_journal(submitted["work_id"])
            assert journal
            manifest = wo._handoff_postimage_manifest(journal)
            assert manifest == result["_task_handoff_manifest"]
            assert hashlib.sha256((root / "a.txt").read_bytes()).hexdigest() == manifest["files"][0]["sha256"]
        else:
            assert result["task_barrier_status"] == "released", result
            assert "_pending_fenced_work" not in task_state
        receipt_history = verification_store.receipt_history_page(task_id, offset=0, limit=10)
        assert prior_receipt.receipt_id in {item["receipt_id"] for item in receipt_history["receipts"]}
        assert (root / "a.txt").read_text(encoding="utf-8") == "new\n"
    finally:
        release_barrier.set()
        release_recovery.set()
        wo.close()


def test_work_deadline_counts_submit_validation_overhead(tmp_path, monkeypatch):
    root = init_repo(tmp_path)
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    wall = [3000.0]
    monkeypatch.setattr(work_orchestrator_module, "time", SimpleNamespace(time=lambda: wall[0]))
    real_begin = work_orchestrator_module.begin_write_transaction

    def delayed_admission(*args, **kwargs):
        wall[0] += 7.0  # time used for validation/transaction entry is pre-acceptance
        return real_begin(*args, **kwargs)

    monkeypatch.setattr(work_orchestrator_module, "begin_write_transaction", delayed_admission)
    monkeypatch.setattr(wo, "_ensure_workers", lambda: None)
    try:
        submitted = wo.submit({
            "root": str(root.resolve()), "task": "inspect only", "mode": "plan",
            "acceptance_criteria": ["inspection completes"],
            "budget": {"max_seconds": 30, "max_llm_calls": 4},
        })
        assert submitted["success"] is True
        row = wo._row(submitted["work_id"])
        assert row is not None
        assert row["created_at"] == 3000.0
        assert wo._ensure_work_deadline_epoch(submitted["work_id"], 30) == 3030.0
        assert 3030.0 - wall[0] == 23.0
    finally:
        wo.close()


def test_work_order_expiring_in_queue_dispatches_no_context_or_model_calls(tmp_path, monkeypatch):
    root = init_repo(tmp_path)
    services = FakeServices("")
    profile_calls = []
    monkeypatch.setattr(services, "repo_profile", lambda *_args, **_kwargs: profile_calls.append(True))
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FakeArtifacts())
    wall = [2000.0]
    monotonic = [100.0]
    monkeypatch.setattr(
        work_orchestrator_module, "time",
        SimpleNamespace(time=lambda: wall[0], monotonic=lambda: monotonic[0]),
    )
    monkeypatch.setattr(wo, "_ensure_workers", lambda: None)
    try:
        submitted = wo.submit({
            "root": str(root.resolve()), "task": "inspect only", "mode": "execute",
            "acceptance_criteria": ["inspection completes"],
            "budget": {"max_seconds": 30, "max_llm_calls": 4},
        })
        assert submitted["status"] == "queued"
        wall[0] = 2031.0  # time spent queued consumes the work-order deadline
        monotonic[0] = 131.0
        with closing(wo._connect()) as con:
            con.execute("UPDATE work_orders SET state='planning' WHERE work_id=?", (submitted["work_id"],))

        wo._execute(wo._row(submitted["work_id"]))
        result = wo.get(submitted["work_id"], profile="debug")

        assert result["status"] == "failed"
        assert profile_calls == []
        assert services.delegate_calls == 0
    finally:
        wo.close()


def test_cancel_during_review_diff_does_not_dispatch_nested_verifier(tmp_path, monkeypatch):
    root = init_repo(tmp_path)
    services = FakeServices("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    diff_started = threading.Event()
    work_id_ready = threading.Event()
    release_diff = threading.Event()

    def blocked_diff(root, base="HEAD", staged=False, max_tokens=5000, *, path=None):
        diff_started.set()
        assert work_id_ready.wait(timeout=10)
        release_diff.wait(timeout=20)
        return {"success": True, "diff": ""}

    monkeypatch.setattr(services, "repo_diff", blocked_diff)
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FakeArtifacts())
    try:
        submitted = wo.submit({
            "root": str(root.resolve()),
            "task": "change old to new",
            "acceptance_criteria": ["a.txt contains new"],
            "mode": "execute",
            "budget": {"max_seconds": 30, "max_llm_calls": 4},
        })
        work_id_ready.set()
        assert diff_started.wait(timeout=10)
        assert wo.cancel(submitted["work_id"])["status"] == "cancelling"
        result = wait_terminal(wo, submitted["work_id"], timeout=5)

        assert result["status"] == "cancelled"
        assert services.verify_calls == 0
    finally:
        release_diff.set()
        wo.close()


def test_patch_failure_retry_includes_exact_current_file_contents(tmp_path):
    root = init_repo(tmp_path)
    bad_patch = "--- a/a.txt\n+++ b/a.txt\n@@ -4 +4 @@\n-nope\n+new\n"
    services = FakeServices(bad_patch)
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FakeArtifacts())
    wo.step_retry_limit = 1
    try:
        submitted = wo.submit({
            "root": str(root.resolve()),
            "task": "change old to new",
            "acceptance_criteria": ["a.txt contains new"],
            "response_profile": "debug",
        })
        result = wait_terminal(wo, submitted["work_id"])

        assert result["status"] == "failed", result
        assert services.delegate_calls == 3
        retry_prompt = services.delegate_requests[2]["task"]
        assert "PREVIOUS PATCH ERROR" in retry_prompt
        assert "CURRENT SOURCE FOR FAILED PATCH PATHS" in retry_prompt
        assert ("old\r\n" in retry_prompt or "old\n" in retry_prompt)
        assert (root / "a.txt").read_text(encoding="utf-8") == "old\n"
    finally:
        wo.close()


def test_failed_patch_source_skips_private_key_material(tmp_path):
    root = init_repo(tmp_path)
    private_path = root / "keys" / "private.pem"
    private_path.parent.mkdir()
    private_path.write_text("PRIVATE KEY MATERIAL\n", encoding="utf-8")
    patch = "--- a/keys/private.pem\n+++ b/keys/private.pem\n@@ -1 +1 @@\n-PRIVATE KEY MATERIAL\n+changed\n"

    source = WorkOrchestrator._failed_patch_source(root, patch)

    assert source == ""


def test_cancel_after_receipt_collection_preserves_receipts_and_rolls_back(tmp_path, monkeypatch):
    root = init_repo(tmp_path)
    patch = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"

    class BlockingVerificationServices(FakeServices):
        def __init__(self):
            super().__init__(patch)
            self.verification_started = threading.Event()
            self.release_verification = threading.Event()

        def second_opinion(self, args, *, cancel_event=None):
            self.verify_calls += 1
            return {"success": True, "text": json.dumps({
                "passed": True, "summary": "verified",
                "criteria": [{"criterion": "a.txt contains new", "passed": True}], "risks": [],
            })}

    services = BlockingVerificationServices()
    artifacts = FakeArtifacts()
    task_id = "work-order-cancelled"
    verification_store = owned_verification_context(
        tmp_path, root, artifacts, task_id,
        acceptance_criteria=("a.txt contains new",),
    )
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), artifacts, verification_store=verification_store)
    persist_receipts = wo._persist_handoff_receipts

    def block_after_receipt_collection(work_id, receipts, validation, *, attempt=None):
        services.verification_started.set()
        if not services.release_verification.wait(timeout=20):
            raise AssertionError("receipt handoff wait expired")
        return persist_receipts(work_id, receipts, validation, attempt=attempt)

    monkeypatch.setattr(wo, "_persist_handoff_receipts", block_after_receipt_collection)
    try:
        submitted = wo.submit({
            "root": str(root.resolve()),
            "task": "change old to new",
            "task_id": task_id,
            "acceptance_criteria": ["a.txt contains new"],
            "response_profile": "debug",
        })
        assert services.verification_started.wait(timeout=30), {
            "verify_calls": services.verify_calls,
            "delegate_calls": services.delegate_calls,
            "work": wo.get(submitted["work_id"], profile="debug"),
        }
        cancellation = wo.cancel(submitted["work_id"])
        services.release_verification.set()
        result = wait_terminal(wo, submitted["work_id"])

        assert cancellation["status"] == "cancelling"
        assert result["status"] == "cancelled", result
        assert (root / "a.txt").read_text(encoding="utf-8") == "old\n"
        assert result.get("rolled_back") is True
        assert result.get("verification_receipts") == []
    finally:
        services.release_verification.set()
        wo.close()


def test_final_validation_cannot_create_receipt_from_command_id_alone(tmp_path):
    root = init_repo(tmp_path)

    class NoChangeTestServices(FakeServices):
        def __init__(self):
            super().__init__("")
            self.validation_runs = []

        def delegate_repo(self, args, *, cancel_event=None):
            self.delegate_calls += 1
            if self.delegate_calls == 1:
                return {"success": True, "text": json.dumps({
                    "summary": "verify existing repository",
                    "needs_agent": False,
                    "steps": [
                        {"id": "inspect", "kind": "inspect", "task": "inspect", "depends_on": [], "acceptance": []},
                        {"id": "review", "kind": "review", "task": "confirm suite remains valid", "depends_on": ["inspect"], "acceptance": []},
                    ],
                    "validation_commands": ["pytest -q tests"],
                })}
            return {"success": True, "text": "{}"}

        def second_opinion(self, args, *, cancel_event=None):
            raise AssertionError("execution criteria must not require a generic model verdict")

        def command(self, args, *, request_cancel_event=None):
            if args.get("action") == "discover":
                return {"success": True, "validation_commands": ["pytest -q tests"]}
            self.validation_runs.append(args["command"])
            revision = subprocess.run(
                ["git", "-C", str(root), "rev-parse", "HEAD"],
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            return {
                "success": True, "exit_code": 0, "execution_id": "pytest-run-1",
                "repository_revision": revision,
            }

    services = NoChangeTestServices()
    artifacts = FakeArtifacts()
    task_id = "work-order-final-validation"
    verification_store = owned_verification_context(
        tmp_path, root, artifacts, task_id,
        acceptance_criteria=("pytest suite",), evidence_types={"pytest suite": "test"},
    )
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), artifacts, verification_store=verification_store)
    try:
        submitted = wo.submit({
            "root": str(root.resolve()),
            "task": "verify the existing test suite",
            "approved_commands": ["pytest -q tests"],
            "task_id": task_id,
            "acceptance_criteria": ["pytest suite"],
            "response_profile": "debug",
        })
        result = wait_terminal(wo, submitted["work_id"])

        assert result["status"] != "complete", result
        assert result["changed_files"] == []
        assert services.validation_runs == ["pytest -q tests"]
        assert result.get("verification_receipts", []) == []
        assert result["verification"]["receipt_gate"]["complete"] is False
    finally:
        wo.close()


def test_integrated_profile_contains_notebook_safe_limits():
    from local_ai_hub.hardware import profile_overrides
    p = profile_overrides("integrated", {"gpus": [{"vendor":"intel","integrated":True}]})
    assert p["scheduler"]["max_parallel"] == 1
    assert p["scheduler"]["max_queue"] == 32
    assert "max_queued_per_tenant" not in p["scheduler"]
    assert "max_inflight_per_tenant" not in p["scheduler"]
    assert p["async_jobs"]["max_pending"] == 16
    assert p["prewarm"]["enabled"] is False
    assert p["preprocessing"]["idle_grace_seconds"] == 30.0
    assert p["code_intelligence"]["max_sessions_per_backend"] == 2
    assert p["headless"]["max_sessions_per_backend"] == 2
    assert "debug_traces" not in p
    assert p["work_orchestrator"]["max_pending_work_orders"] == 8
    assert p["work_orchestrator"]["worker_idle_seconds"] == 30


def test_work_worker_is_lazy_until_submit(tmp_path):
    patch = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", FakeServices(patch), None, FakeLeases(), FakeArtifacts())
    try:
        assert wo.stats()["active_workers"] == 0
    finally:
        wo.close()


def test_idle_worker_retires_cleanly_and_can_restart(tmp_path):
    patch = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"
    root = init_repo(tmp_path)
    services = FakeServices(patch)
    artifacts = FakeArtifacts()
    task_id = "work-order-restarted-worker"
    verification_store = owned_verification_context(
        tmp_path, root, artifacts, task_id, acceptance_criteria=("a.txt contains new",),
    )
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), artifacts, verification_store=verification_store)
    try:
        wo.worker_idle_seconds = 0.05
        wo._ensure_workers()
        deadline = time.time() + 2
        while time.time() < deadline and wo.stats()["active_workers"]:
            time.sleep(0.02)
        assert wo.stats()["active_workers"] == 0
        with wo._lock:
            assert not wo._workers
        sub = wo.submit({"root": str(root.resolve()), "task": "change old to new", "task_id": task_id, "acceptance_criteria": ["a.txt contains new"]})
        final = wait_terminal(wo, sub["work_id"])
        assert final["status"] == "needs_agent"
        assert final["verification_receipts"] == []
        assert (root / "a.txt").read_text(encoding="utf-8") == "new\n"
    finally:
        wo.close()


class BlockingReviewServices(FakeServices):
    def __init__(self, patch: str):
        super().__init__(patch)
        self.prompts = []
        self.block_once = True

    def delegate_repo(self, args, *, cancel_event=None):
        self.prompts.append(str(args.get("task", "")))
        if "PLAN A CODING WORK ORDER" in str(args.get("task", "")):
            self.delegate_calls += 1
            plan = {
                "summary": "change a.txt safely", "needs_agent": False,
                "steps": [
                    {"id":"s1","kind":"edit","task":"change old to new","depends_on":[],"acceptance":["a.txt contains new"]},
                    {"id":"s2","kind":"validate","task":"validate","depends_on":["s1"],"acceptance":["a.txt contains new"]},
                    {"id":"s3","kind":"review","task":"review","depends_on":["s2"],"acceptance":["a.txt contains new"]},
                ],
                "validation_commands": ["git diff --check"],
            }
            return {"success": True, "text": json.dumps(plan)}
        self.delegate_calls += 1
        return {"success": True, "text": self.patch}

    def second_opinion(self, args, *, cancel_event=None):
        if self.block_once:
            self.block_once = False
            return {"success": True, "text": json.dumps({
                "passed": False, "summary": "need API-shape decision", "criteria": [], "risks": [],
                "needs_agent": True, "question": "Preserve API shape?",
            })}
        return super().second_opinion(args, cancel_event=cancel_event)


def test_missing_scoped_review_preserves_patch_for_primary_agent(tmp_path):
    root = init_repo(tmp_path)
    patch = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"
    services = BlockingReviewServices(patch)
    artifacts = FakeArtifacts()
    task_id = "work-order-continued"
    verification_store = owned_verification_context(
        tmp_path, root, artifacts, task_id, acceptance_criteria=("a.txt contains new",),
    )
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), artifacts, verification_store=verification_store)
    try:
        sub = wo.submit({"root": str(root.resolve()), "task": "change old to new", "task_id": task_id, "acceptance_criteria": ["a.txt contains new"], "response_profile": "debug"})
        blocked = wait_terminal(wo, sub["work_id"])
        assert blocked["status"] == "needs_agent"
        assert blocked["requires_primary_review"] is True
        assert blocked["verification"]["receipt_gate"]["complete"] is False
        assert blocked["verification_receipts"] == []
        assert (root / "a.txt").read_text(encoding="utf-8") == "new\n"
        assert services.block_once  # No unscoped model verdict was requested.
    finally:
        wo.close()


def test_bounded_work_order_continuation_rejects_unknown_outcome_without_mutation(tmp_path):
    import sqlite3

    root = tmp_path / "repo"
    root.mkdir()
    work_id = "work-order-unknown"
    payload = {
        "root": str(root), "task": "apply the change", "task_id": "task-unknown",
        "acceptance_criteria": ["change is verified"], "mode": "bounded",
    }
    result = {"outcome_unknown": True, "task_barrier_status": "held"}
    wo = WorkOrchestrator(
        config(tmp_path), tmp_path / "state", FakeServices(""), None,
        FakeLeases(), FakeArtifacts(),
    )
    try:
        with closing(sqlite3.connect(wo.path)) as db:
            db.execute(
                "INSERT INTO work_orders(work_id,root,task,state,payload_json,result_json,cancel_requested,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,0,1,1)",
                (work_id, str(root), payload["task"], "needs_agent", json.dumps(payload), json.dumps(result)),
            )
            db.commit()
        response = wo.continue_work(work_id, "try again")
        assert response["outcome_unknown"] is True
        assert "unknown" in response["error"]
        row = wo._row(work_id)
        assert row["state"] == "needs_agent"
        assert json.loads(row["payload_json"]) == payload
        assert json.loads(row["result_json"]) == result
    finally:
        wo.close()


class RepairServices(FakeServices):
    def __init__(self):
        super().__init__("")
        self.run_calls = 0

    def delegate_repo(self, args, *, cancel_event=None):
        self.delegate_calls += 1
        if self.delegate_calls == 1:
            return {"success": True, "text": json.dumps({
                "summary": "repairable change", "needs_agent": False,
                "steps": [
                    {"id":"s1","kind":"edit","task":"change old to new","depends_on":[],"acceptance":["a.txt contains fixed"]},
                    {"id":"s2","kind":"validate","task":"validate","depends_on":["s1"],"acceptance":["a.txt contains fixed"]},
                ],
                "validation_commands": ["git diff --check"],
            })}
        if self.delegate_calls == 2:
            return {"success": True, "text": "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"}
        return {"success": True, "text": "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-new\n+fixed\n"}

    def command(self, args, *, request_cancel_event=None):
        if args.get("action") == "discover":
            return {"success": True, "validation_commands": ["git diff --check"]}
        self.run_calls += 1
        if self.run_calls == 1:
            return {"success": False, "exit_code": 1, "error": "new evidence: expected fixed"}
        return {"success": True, "exit_code": 0, "error": ""}

    def second_opinion(self, args, *, cancel_event=None):
        return {"success": True, "text": json.dumps({
            "passed": True, "summary": "verified after bounded repair",
            "criteria": [{"criterion":"a.txt contains fixed","passed":True}], "risks": []
        })}


def test_validation_failure_uses_bounded_repair_then_revalidates(tmp_path):
    root = init_repo(tmp_path)
    services = RepairServices()
    artifacts = FakeArtifacts()
    task_id = "work-order-repair"
    verification_store = owned_verification_context(
        tmp_path, root, artifacts, task_id, acceptance_criteria=("a.txt contains fixed",),
    )
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), artifacts, verification_store=verification_store)
    try:
        sub = wo.submit({"root": str(root.resolve()), "task": "make a.txt fixed", "task_id": task_id, "acceptance_criteria": ["a.txt contains fixed"], "response_profile": "debug", "approved_commands": ["git diff --check"]})
        final = wait_terminal(wo, sub["work_id"])
        assert final["status"] == "needs_agent", final
        assert (root / "a.txt").read_text(encoding="utf-8") == "fixed\n"
        assert services.delegate_calls >= 3
        assert services.run_calls >= 2
    finally:
        wo.close()


def test_work_order_http_post_transport_routes_to_orchestrator(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f'''[local_ai_hub]
config_schema_version = 1

[server]
bind = "127.0.0.1"
port = 11435
state_dir = "{state_dir.as_posix()}"
auto_start_ollama = false

[hardware]
profile = "balanced"
auto_tune = false

[prewarm]
enabled = false

[preprocessing]
enabled = false

[resilience]
watchdog_enabled = false

[code_intelligence]
enabled = false

[background_gpu]
enabled = false

[observability]
enabled = false

[work_orchestrator]
enabled = true

[features]
bounded_local_work = true
tasks = true
local_models = true

[ollama]
enabled = true

[models]
fast_code = "fixture-model"
''',
        encoding="utf-8",
    )
    from local_ai_hub import hardware
    monkeypatch.setattr(hardware, "detect_hardware", lambda *a, **k: {
        "platform": "linux", "arch": "x86_64", "profile": "balanced", "cpu": {"name": "fixture"},
        "ram": {"total_gb": 32}, "gpus": [{"vendor": "nvidia", "name": "fixture", "vram_mb": 8192}], "npus": [],
    })
    app = LocalAIApp(str(cfg))
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/work-orders",
            data=json.dumps({"action": "status", "work_id": "missing"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as not_found:
            urllib.request.urlopen(request, timeout=3)
        payload = json.loads(not_found.value.read().decode("utf-8"))
        assert not_found.value.code == 404
        assert payload["success"] is False
        assert payload["work_id"] == "missing"
        assert "not found" in payload["error"]
        submit = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/work-orders",
            data=json.dumps({"action": "submit", "mode": "bounded", "root": str(tmp_path), "task": "bounded task", "allowed_paths": ["../outside"]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as rejected:
            urllib.request.urlopen(submit, timeout=3)
        rejection = json.loads(rejected.value.read().decode("utf-8"))
        assert rejected.value.code == 400, rejection
        assert rejection["error"] == "invalid bounded work path"
        assert rejection.get("error_code") != "hardware_profile_too_low"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        http_server.APP = previous
        app.close()


def test_work_order_http_schema_rejects_oversized_identifier():
    from local_ai_hub.http_server import Handler, RequestBodyError

    with pytest.raises(RequestBodyError, match="work_id"):
        Handler._validate_payload("/api/work-orders", {"action": "status", "work_id": "x" * 129})


def test_direct_http_model_routes_do_not_require_a_qualified_hardware_tier():
    from local_ai_hub.http_server import _http_hardware_capability_error

    models = {"fast_code": "fixture-model"}
    low = {"hardware": {"profile": "low"}, "models": models}
    balanced = {"features": {"local_semantic_analysis": True}, "hardware": {"profile": "balanced"}, "models": models}

    assert _http_hardware_capability_error("/api/reason", {}, low) is None
    assert _http_hardware_capability_error("/api/reason", {}, balanced) is None
    assert _http_hardware_capability_error("/api/second-opinion", {}, balanced) is None
    assert _http_hardware_capability_error("/api/delegate/repo", {}, balanced) is None
    assert _http_hardware_capability_error("/api/delegate/repo", {}, low) is None
    high = {"features": {"local_semantic_analysis": True}, "hardware": {"profile": "high"}, "models": models}
    assert _http_hardware_capability_error("/api/solve/repo", {}, balanced) is None
    assert _http_hardware_capability_error("/api/solve/repo", {}, high) is None
    assert _http_hardware_capability_error("/api/async-jobs", {"action": "submit", "job_action": "review_diff"}, balanced) is None
    assert _http_hardware_capability_error("/api/async-jobs", {"action": "submit", "job_action": "review_diff"}, low) is None
    assert _http_hardware_capability_error("/api/async-jobs", {"action": "status"}, low) is None
    assert _http_hardware_capability_error("/api/task/automation", {}, high)["status_code"] == 403
    automation = {"automation": {"enabled": True}, "hardware": {"profile": "cpu"}}
    assert _http_hardware_capability_error("/api/task/automation", {}, automation) is None
    assert _http_hardware_capability_error("/api/work-orders", {"action": "status"}, low) is None
    mode_error = _http_hardware_capability_error(
        "/api/work-orders", {"action": "submit", "mode": "execute"}, {"hardware": {"profile": "high"}}
    )
    assert mode_error["error_code"] == "bounded_mode_required"
    assert mode_error["status_code"] == 400


def test_http_work_order_requires_enabled_bounded_orchestrator_feature():
    from local_ai_hub.http_server import _http_hardware_capability_error

    config = {
        "features": {"bounded_local_work": True, "work_orchestrator": False},
        "hardware": {"profile": "high"},
    }

    result = _http_hardware_capability_error(
        "/api/work-orders", {"action": "submit", "mode": "bounded"}, config,
    )

    assert result is not None
    assert result["success"] is False
    assert result["status_code"] == 403
    assert result["error_code"] == "bounded_work_disabled"
    assert "disabled in configuration" in result["error"]
    assert result["terminal"] is True
    assert result["retryable"] is False

def test_orchestrator_uses_verification_store_from_services(tmp_path):
    services = FakeServices("")
    services.verification_store = object()

    orchestrator = WorkOrchestrator(
        config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FakeArtifacts()
    )

    assert orchestrator.verification_store is services.verification_store

def test_stale_verification_receipt_cannot_complete_work_order(tmp_path):
    from local_ai_hub.agent_verification import VerificationReceipt
    from local_ai_hub.project_identity import project_scope_id, repository_snapshot_id, worktree_scope_id

    root = init_repo(tmp_path)
    patch = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"
    criterion = "review: a.txt"

    class RevisionServices(FakeServices):
        def __init__(self, patch):
            super().__init__(patch)
            self.run_args = []

        def command(self, args, *, request_cancel_event=None):
            result = super().command(args)
            if args.get("action") == "run":
                self.run_args.append(dict(args))
                revision = subprocess.run(
                    ["git", "-C", str(args["cwd"]), "rev-parse", "--verify", "HEAD"],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.strip()
                result.update(execution_id="cmd-test-1", repository_revision=revision)
            return result

        def second_opinion(self, args, *, cancel_event=None):
            if "Review exactly one acceptance obligation" in args.get("question", ""):
                return {"success": True, "text": json.dumps({
                    "criterion": criterion, "passed": True,
                    "summary": "scoped source review", "risks": [],
                })}
            return {"success": True, "text": json.dumps({
                "passed": True, "summary": "whole task verified",
                "criteria": [{"criterion": criterion, "passed": True}], "risks": [],
            })}

        def repo_diff(self, root, base="HEAD", staged=False, max_tokens=5000, *, path=None):
            result = super().repo_diff(root, base, staged, max_tokens)
            result.update(truncated=False, paths_complete=True)
            return result

    class RecordingVerificationStore:
        def __init__(self, task_store):
            self.records = []
            self.task_store = task_store

        def record(self, receipt, *, update_task=True):
            self.records.append((receipt, update_task))
            return receipt

    artifacts = FakeArtifacts()
    from types import SimpleNamespace

    task_id = "task-source-review-1"
    task_owner = "repository-task-owner"

    class TaskStore:
        @staticmethod
        def get(requested_task_id):
            if requested_task_id != task_id:
                return None
            return SimpleNamespace(
                task_id=task_id,
                owner=task_owner,
                contract=SimpleNamespace(slo_profile={"verified_execution": {"version": 1, "units": {
                    criterion: {"evidence_type": "source_review"},
                }, "inventory": {
                    "scope": "repository", "resources": ["a.txt"],
                    "checks": [{"name": "review"}],
                }}}),
                checkpoint=SimpleNamespace(state_data={
                    "_agent_task_scope": {
                        "version": 4,
                        "project_id": project_scope_id(root),
                        "worktree_id": worktree_scope_id(root),
                        "repo_root": str(root.resolve()),
                        "snapshot_id": repository_snapshot_id(root),
                    },
                }),
            )

    verification_store = RecordingVerificationStore(TaskStore())
    services = RevisionServices(patch)
    wo = WorkOrchestrator(
        config(tmp_path), tmp_path / "state", services, None, FakeLeases(), artifacts,
        verification_store=verification_store,
    )
    persist_receipts = wo._persist_handoff_receipts
    stale_receipt_generations = []

    def stale_receipts(work_id, receipts, validation, *, attempt=None):
        transformed = []
        for receipt in receipts:
            proof = json.loads(artifacts.data[receipt.evidence_id]["text"])
            assert proof["criterion_input_sha256"] == {
                criterion: {"a.txt": hashlib.sha256((root / "a.txt").read_bytes()).hexdigest()},
            }
            proof["mutation_generation"] = 0
            evidence_id = artifacts.put(json.dumps(proof), kind="source_review")
            transformed.append(VerificationReceipt.create(
                task_id=receipt.task_id,
                criterion=receipt.criterion,
                owner=receipt.owner,
                evidence_id=evidence_id,
                repository_revision=receipt.repository_revision,
                mutation_generation=0,
                evidence_type="source_review",
            ))
            stale_receipt_generations.append(transformed[-1].mutation_generation)
        persisted = persist_receipts(work_id, transformed, validation, attempt=attempt)
        return persisted

    wo._persist_handoff_receipts = stale_receipts
    try:
        submitted = wo.submit({
            "root": str(root.resolve()),
            "task": "change old to new",
            "approved_commands": ["git diff --check"],
            "task_id": task_id,
            "acceptance_criteria": [criterion],
            "response_profile": "debug",
        })
        result = wait_terminal(wo, submitted["work_id"])
        receipt_gate = result.get("verification", {}).get("receipt_gate", {})

        assert result["status"] != "complete", result
        assert "receipt" in result.get("error", "").lower()
        assert criterion in result.get("error", "")
        assert receipt_gate["complete"] is False
        assert receipt_gate["stale_criteria"] == [criterion]
        stale_review_receipts = [
            item for item in result["verification_receipts"]
            if item.get("evidence_type") == "source_review"
        ]
        assert stale_review_receipts
        assert stale_receipt_generations == [0]
        for item in stale_review_receipts:
            proof = json.loads(artifacts.data[item["evidence_id"]]["text"])
            assert set(proof["criterion_input_sha256"][criterion]) == {"a.txt"}
            assert len(proof["criterion_input_sha256"][criterion]["a.txt"]) == 64
        assert verification_store.records
        assert all(update_task is False for _receipt, update_task in verification_store.records)
        assert services.run_args
        assert all(call["record_verification"] is False for call in services.run_args)
    finally:
        wo.close()

def test_local_service_forwards_receipt_opt_out_and_keeps_work_id():
    class Broker:
        def authorize_auxiliary_action(self, action, *, endpoint, task_id=""):
            return {"allowed": True}

        def run(self, *args, **kwargs):
            self.args = args
            self.kwargs = kwargs
            return {"success": True}

    broker = Broker()
    services = object.__new__(LocalAIServices)
    services.config = {}
    services.commands = broker
    services.agent_state = None

    result = services.command({
        "action": "run",
        "command": "python -m pytest -q",
        "cwd": ".",
        "task_id": "work-order-1",
        "criterion": "tests pass",
        "record_verification": False,
    })

    assert result["success"] is True
    assert broker.kwargs["record_verification"] is False
    assert broker.kwargs["task_id"] == "work-order-1"


def test_work_order_claim_uses_bounded_write_transaction(tmp_path, monkeypatch):
    from contextlib import closing
    import sqlite3

    from local_ai_hub import work_orchestrator

    database = tmp_path / "work-orders.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute(
            "CREATE TABLE work_orders (work_id TEXT PRIMARY KEY, state TEXT NOT NULL, "
            "created_at REAL NOT NULL, updated_at REAL NOT NULL)"
        )
        con.execute(
            "INSERT INTO work_orders VALUES (?, ?, ?, ?)",
            ("work-1", "queued", 1.0, 1.0),
        )
        con.commit()

    orchestrator = object.__new__(WorkOrchestrator)
    orchestrator._features = SimpleNamespace(operation_enabled=lambda *_args: True)

    def connect():
        con = sqlite3.connect(database)
        con.row_factory = sqlite3.Row
        return con

    orchestrator._connect = connect
    transaction_calls = []
    write_transaction = work_orchestrator.write_transaction

    def tracked_write_transaction(con, **kwargs):
        transaction_calls.append(kwargs)
        return write_transaction(con, **kwargs)

    monkeypatch.setattr(
        work_orchestrator, "write_transaction", tracked_write_transaction
    )

    claimed = orchestrator._next()

    assert claimed is not None
    assert claimed["work_id"] == "work-1"
    assert claimed["state"] == "queued"
    assert transaction_calls == [
        {"max_duration_seconds": 5.0, "rollback_label": "work-order queue claim"}
    ]
    with closing(sqlite3.connect(database)) as con:
        state = con.execute(
            "SELECT state FROM work_orders WHERE work_id = ?", ("work-1",)
        ).fetchone()[0]
    assert state == "planning"


@pytest.mark.parametrize("mode", ["bounded", "execute", "plan", "plan_only", "dry_run"])
def test_work_planner_rejects_uncertain_model_output_in_every_mode(tmp_path, mode):
    services = FakeServices("")
    services.delegate_repo = lambda *_args, **_kwargs: {
        "success": True,
        "prompt_budget": {"truncated": True},
        "text": json.dumps({"steps": [{"id": "s1", "kind": "inspect", "task": "inspect"}]}),
    }
    wo = WorkOrchestrator(config(tmp_path), tmp_path / f"state-{mode}", services, None, FakeLeases(), FakeArtifacts())
    try:
        with pytest.raises(ValueError, match="uncertain response: prompt_budget.truncated"):
            wo._plan(
                str(tmp_path), "inspect repository",
                {
                    "mode": mode,
                    "acceptance_criteria": ["inspection is complete"],
                    "budget": {"max_steps": 4, "max_tokens": 350},
                    "permissions": {"edit": False},
                },
                {},
            )
    finally:
        wo.close()


def test_execute_does_not_apply_uncertain_edit_response(tmp_path):
    root = init_repo(tmp_path)

    class TruncatedEditServices(FakeServices):
        def delegate_repo(self, args, *, cancel_event=None):
            response = super().delegate_repo(args, cancel_event=cancel_event)
            if self.delegate_calls > 1:
                response["prompt_budget"] = {"truncated": True}
            return response

    services = TruncatedEditServices("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FakeArtifacts())
    try:
        submitted = wo.submit({
            "root": str(root.resolve()),
            "task": "change old to new",
            "acceptance_criteria": ["a.txt contains new"],
            "mode": "execute",
            "budget": {"max_seconds": 30, "max_llm_calls": 8},
        })
        result = wait_terminal(wo, submitted["work_id"], timeout=30)

        assert result["status"] == "failed", result
        assert "prompt_budget.truncated" in result.get("error", "")
        assert (root / "a.txt").read_text(encoding="utf-8") == "old\n"
    finally:
        wo.close()

def test_untracked_execute_does_not_require_model_review(tmp_path, monkeypatch):
    class NoReviewServices(FakeServices):
        def command(self, *args, **kwargs):
            raise AssertionError("unrequested validation command")

        def second_opinion(self, *args, **kwargs):
            raise AssertionError("unrequested model review")

    root = init_repo(tmp_path)
    patch = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n"
    services = NoReviewServices(patch)
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FakeArtifacts())
    def no_receipt_write(*args, **kwargs):
        raise AssertionError("untracked work must not persist empty receipts")

    monkeypatch.setattr(wo, "_persist_handoff_receipts", no_receipt_write)
    try:
        submitted = wo.submit({"root": str(root), "task": "change old to new", "mode": "execute"})
        assert submitted["success"], submitted
        result = wait_terminal(wo, submitted["work_id"], timeout=30)
        assert result["status"] == "complete", str(result.get("error") or result.get("summary"))
        assert result["verification"]["state"] == "not_requested"
        assert result["verification"]["receipt_gate"]["status"] == "not_requested"
        assert result["verification"]["passed"] is None
        assert (root / "a.txt").read_text(encoding="utf-8") == "new\n"
    finally:
        wo.close()

@pytest.mark.parametrize("mode", ["plan", "plan_only", "dry_run"])
def test_untracked_planning_accepts_no_formal_criteria(tmp_path, mode):
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", FakeServices(""), None, FakeLeases(), FakeArtifacts())
    try:
        plan = wo._plan(str(tmp_path), "inspect parser", {
            "mode": mode, "acceptance_criteria": [], "budget": {"max_steps": 8},
        }, {})
        assert plan["steps"]
    finally:
        wo.close()

def test_task_linked_work_without_criteria_does_not_invent_receipts(tmp_path, monkeypatch):
    class NoReviewServices(FakeServices):
        def second_opinion(self, *args, **kwargs):
            raise AssertionError("no formal acceptance was requested")

    root = init_repo(tmp_path)
    artifacts = FakeArtifacts()
    task_id = "routine-work"
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite")
    tasks = TaskStore(state_store)
    coordination_id = resolve_project_context(str(root), tmp_path / "project-state").coordination_id
    tasks.create(GoalContract(goal="change old to new"), ScopeContext(repository_id=coordination_id),
                 task_id=task_id, actor="work-order-owner", repo_root=str(root))
    tasks.transition(task_id, TaskStatus.ACTIVE, reason="start work",
                     actor="work-order-owner", idempotency_key="start-work")
    store = VerificationStore(state_store, task_store=tasks, artifact_store=artifacts)
    services = NoReviewServices("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None,
                          FakeLeases(), artifacts, verification_store=store)
    def no_receipt_write(*args, **kwargs):
        raise AssertionError("no formal receipt requested")

    monkeypatch.setattr(wo, "_persist_handoff_receipts", no_receipt_write)
    try:
        submitted = wo.submit({"root": str(root), "task": "change old to new",
                               "task_id": task_id, "mode": "execute"})
        assert submitted["success"], submitted
        result = wait_terminal(wo, submitted["work_id"], timeout=30)
        assert result["status"] == "complete", str(result.get("error") or result.get("summary"))
        assert result["verification"]["state"] == "not_requested"
        assert result["verification_receipts"] == []
        assert (root / "a.txt").read_text(encoding="utf-8") == "new\n"
    finally:
        wo.close()

def test_task_linked_work_inherits_real_contract_criteria(tmp_path, monkeypatch):
    root = init_repo(tmp_path)
    artifacts = FakeArtifacts()
    task_id = "formal-work"
    store = owned_verification_context(tmp_path, root, artifacts, task_id,
                                       acceptance_criteria=("a.txt contains new",))
    services = FakeServices("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None,
                          FakeLeases(), artifacts, verification_store=store)
    seen = []
    original_plan = wo._plan

    def plan(root, task, payload, context):
        seen.append(list(payload["acceptance_criteria"]))
        return original_plan(root, task, payload, context)

    monkeypatch.setattr(wo, "_plan", plan)
    try:
        submitted = wo.submit({"root": str(root), "task": "change old to new", "task_id": task_id})
        assert submitted["success"], submitted
        result = wait_terminal(wo, submitted["work_id"], timeout=30)
        assert seen == [["a.txt contains new"]], str(result.get("error"))
        assert result["status"] in {"complete", "needs_agent"}, str(result.get("error"))
        assert (root / "a.txt").read_text(encoding="utf-8") == "new\n"
    finally:
        wo.close()

def test_task_criteria_without_formal_execution_do_not_require_typed_receipts(tmp_path):
    class NoReviewServices(FakeServices):
        def command(self, *args, **kwargs):
            raise AssertionError("unrequested validation command")

        def second_opinion(self, *args, **kwargs):
            raise AssertionError("ordinary criteria do not authorize a model verdict")

    root = init_repo(tmp_path)
    artifacts = FakeArtifacts()
    state = AgentStateStore(tmp_path / "agent_state.sqlite")
    tasks = TaskStore(state)
    scope = resolve_project_context(str(root), tmp_path / "project-state").coordination_id
    task_id = "ordinary-criteria"
    tasks.create(GoalContract(goal="change old to new", acceptance_criteria=["a.txt contains new"]),
                 ScopeContext(repository_id=scope), task_id=task_id,
                 actor="work-order-owner", repo_root=str(root))
    tasks.transition(task_id, TaskStatus.ACTIVE, reason="start work",
                     actor="work-order-owner", idempotency_key="start-work")
    store = VerificationStore(state, task_store=tasks, artifact_store=artifacts)
    services = NoReviewServices("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None,
                          FakeLeases(), artifacts, verification_store=store)
    try:
        submitted = wo.submit({"root": str(root), "task": "change old to new", "task_id": task_id})
        assert submitted["success"], submitted
        result = wait_terminal(wo, submitted["work_id"], timeout=30)
        assert result["status"] == "complete", str(result.get("error") or result.get("summary"))
        assert result["verification"]["state"] == "unverified"
        assert result["verification"]["receipt_gate"]["status"] == "not_requested"
        assert result["verification_receipts"] == []
        assert (root / "a.txt").read_text(encoding="utf-8") == "new\n"
    finally:
        wo.close()

def test_untracked_explicit_criteria_handoff_without_model_verdict(tmp_path):
    class NoReviewServices(FakeServices):
        def second_opinion(self, *args, **kwargs):
            raise AssertionError("criteria do not require a model verdict")

    root = init_repo(tmp_path)
    services = NoReviewServices("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None, FakeLeases(), FakeArtifacts())
    try:
        submitted = wo.submit({"root": str(root), "task": "change old to new",
                               "acceptance_criteria": ["a.txt contains new"]})
        assert submitted["success"], submitted
        result = wait_terminal(wo, submitted["work_id"], timeout=30)
        assert result["status"] == "needs_agent", str(result.get("error") or result.get("summary"))
        assert result["verification"]["state"] == "pending_primary_review"
        assert result["verification_receipts"] == []
        assert (root / "a.txt").read_text(encoding="utf-8") == "new\n"
    finally:
        wo.close()

def test_untracked_criteria_do_not_bypass_task_scope(tmp_path):
    root = init_repo(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    foreign = init_repo(other)
    state = AgentStateStore(tmp_path / "agent_state.sqlite")
    tasks = TaskStore(state)
    scope = resolve_project_context(str(foreign), tmp_path / "project-state").coordination_id
    tasks.create(GoalContract(goal="change foreign repository"), ScopeContext(repository_id=scope),
                 task_id="foreign-task", actor="owner", repo_root=str(foreign))
    tasks.transition("foreign-task", TaskStatus.ACTIVE, reason="start",
                     actor="owner", idempotency_key="start-foreign")
    artifacts = FakeArtifacts()
    store = VerificationStore(state, task_store=tasks, artifact_store=artifacts)
    services = FakeServices("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None,
                          FakeLeases(), artifacts, verification_store=store)
    try:
        submitted = wo.submit({"root": str(root), "task": "change old to new", "task_id": "foreign-task"})
        assert submitted["success"], submitted
        result = wait_terminal(wo, submitted["work_id"], timeout=30)
        assert result["status"] == "failed"
        assert services.delegate_calls == 0
        assert (root / "a.txt").read_text(encoding="utf-8") == "old\n"
    finally:
        wo.close()


def test_bounded_order_does_not_invent_acceptance_criteria(tmp_path):
    root = init_repo(tmp_path)
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", FakeServices(""), None,
                          FakeLeases(), FakeArtifacts())
    wo._ensure_workers = lambda: None
    try:
        submitted = wo.submit({"root": str(root), "task": "change old to new",
                               "mode": "bounded", "allowed_paths": ["a.txt"]})
        assert submitted["success"], submitted
        payload = json.loads(wo._row(submitted["work_id"])["payload_json"])
        assert payload["acceptance_criteria"] == []
    finally:
        wo.close()


def test_bounded_untracked_work_hands_off_without_invented_review(tmp_path):
    class NoReviewServices(FakeServices):
        def second_opinion(self, *args, **kwargs):
            raise AssertionError("unrequested model review")

    root = init_repo(tmp_path)
    services = NoReviewServices("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None,
                          FakeLeases(), FakeArtifacts())
    try:
        submitted = wo.submit({"root": str(root), "task": "change old to new",
                               "mode": "bounded", "allowed_paths": ["a.txt"]})
        assert submitted["success"], submitted
        result = wait_terminal(wo, submitted["work_id"], timeout=30)
        assert result["status"] == "needs_agent", str(result.get("error") or result.get("summary"))
        assert result["verification"]["state"] == "pending_primary_review"
        assert result["verification"]["receipt_gate"]["unsatisfied_criteria"] == []
        assert result["verification_receipts"] == []
        assert (root / "a.txt").read_text(encoding="utf-8") == "new\n"
    finally:
        wo.close()


def test_unchanged_work_reuses_successful_validation(tmp_path):
    class Services(FakeServices):
        def __init__(self, patch):
            super().__init__(patch)
            self.commands_run = []

        def delegate_repo(self, args, *, cancel_event=None):
            result = super().delegate_repo(args, cancel_event=cancel_event)
            if self.delegate_calls == 1:
                plan = json.loads(result["text"])
                plan["steps"].insert(3, {"id": "s5", "kind": "validate", "task": "check again",
                                         "depends_on": ["s3"], "acceptance": []})
                plan["steps"][-1]["depends_on"] = ["s5"]
                result["text"] = json.dumps(plan)
            return result

        def command(self, args, *, request_cancel_event=None):
            if args.get("action") == "run":
                self.commands_run.append(args["command"])
            return super().command(args, request_cancel_event=request_cancel_event)

    root = init_repo(tmp_path)
    services = Services("--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n")
    wo = WorkOrchestrator(config(tmp_path), tmp_path / "state", services, None,
                          FakeLeases(), FakeArtifacts())
    try:
        submitted = wo.submit({"root": str(root), "task": "change old to new", "approved_commands": ["git diff --check"]})
        assert submitted["success"], submitted
        result = wait_terminal(wo, submitted["work_id"], timeout=30)
        assert result["status"] == "complete", str(result.get("error") or result.get("summary"))
        assert services.commands_run == ["git diff --check"]
    finally:
        wo.close()
