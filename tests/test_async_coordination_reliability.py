from __future__ import annotations

import os
import sqlite3
import sys
import threading
import time
from pathlib import Path
from unittest.mock import DEFAULT, MagicMock

import pytest

from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.agent_consistency import ConsistencyRequest
from local_ai_hub.agent_tasks import GoalContract
from local_ai_hub.client import HubClient
from local_ai_hub.command_broker import CommandBroker
from local_ai_hub.leases import ScopeLeaseStore, _norm_rel
from local_ai_hub.services import LocalAIServices
import local_ai_hub.mcp_server as mcp_mod
from local_ai_hub.agent_blackboard import BlackboardStore, scoped_board_id


class _Job:
    def __init__(self) -> None:
        self.id = 1
        self.done = threading.Event()
        self.error = None


class _Scheduler:
    config = {"models": {"heavy_code": "test-model"}}

    def __init__(self) -> None:
        self.calls = []

    def resource_status(self):
        return {"available": True, "pressure_level": "nominal", "context_budget_factor": 1.0}

    def enqueue(self, model, *, source, execute, priority=1, background=True):
        self.calls.append({"model": model, "source": source, "execute": execute, "priority": priority, "background": background})
        return _Job()


class _Artifacts:
    def put(self, _content, *, kind):
        return "artifact-1"


def test_async_jobs_do_not_replay_an_unknown_execution_failure(tmp_path: Path):
    call_count = 0
    request_ids = []

    def _fail_first(action, payload):
        nonlocal call_count
        call_count += 1
        request_ids.append(payload.get("request_id"))
        if call_count == 1:
            raise RuntimeError("transient worker crash")
        return {"success": True, "action": action}

    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path / "state")}, "models": {"reasoning": "test-model"},
         "async_jobs": {"max_attempts": 2}},
        _Scheduler(),
        _Artifacts(),
        _fail_first,
    )
    submitted = manager.submit("reason", {"request_id": "retry-job-001", "task": "retry-job"}, dispatch_delay_seconds=30.0)
    job_id = submitted["job_id"]

    # An exception may occur after dispatch, so the outcome is unknown.
    manager._execute(job_id)
    st = manager.status(job_id)
    assert st["state"] == "outcome_unknown"
    assert st["attempts"] == 1
    assert request_ids[0]

    # A second execution must not dispatch the operation again.
    manager._execute(job_id)
    st2 = manager.status(job_id)
    assert st2["state"] == "outcome_unknown"
    assert st2["attempts"] == 1
    assert request_ids == [request_ids[0]]
    manager.close()


def test_async_retry_dispatch_clears_stale_completion_event(tmp_path: Path):
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path / "state")}, "models": {"reasoning": "test-model"},
         "async_jobs": {"max_attempts": 2}},
        _Scheduler(),
        _Artifacts(),
        lambda _action, _payload: {"success": False, "retryable": True, "error": "retry"},
    )
    try:
        submitted = manager.submit("reason", {"task": "retry-event"}, dispatch_delay_seconds=30.0)
        job_id = submitted["job_id"]
        manager._execute(job_id)
        assert manager._event(job_id).is_set()

        manager.tick()

        assert not manager._event(job_id).is_set()
    finally:
        manager.close()


def test_async_jobs_tick_reclaims_stuck_running_job(tmp_path: Path):
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path / "state")}, "models": {"reasoning": "test-model"},
         "async_jobs": {"max_attempts": 2, "lease_seconds": 10}},
        _Scheduler(),
        _Artifacts(),
        lambda a, p, t: {"success": True},
    )
    submitted = manager.submit("reason", {"request_id": "stuck-job-001", "task": "stuck-job"}, dispatch_delay_seconds=30.0)
    job_id = submitted["job_id"]

    # Artificially set job to running with an expired lease
    from contextlib import closing
    with manager._lock, closing(manager._connect()) as con:
        con.execute(
            "UPDATE async_jobs SET state = 'running', lease_until = ? WHERE job_id = ?",
            (time.time() - 100, job_id),
        )
        con.commit()

    manager.tick()
    # Expired lease reclaimed -> re-queued
    st = manager.status(job_id)
    assert st["state"] == "queued"
    manager.close()


def test_windows_batch_requires_explicit_mutation_authorization(tmp_path: Path):
    if os.name != "nt":
        pytest.skip("Windows-specific batch execution test")

    bat_file = tmp_path / "test_echo.bat"
    marker_file = tmp_path / "batch_executed.marker"
    bat_file.write_text(
        f'@echo OFF\necho windows_batch_ok\necho executed>"{marker_file}"\n',
        encoding="utf-8",
    )

    broker = CommandBroker({"commands": {"allow_validation": True, "allow_read": True, "allow_unknown": True}})
    res = broker.run(f'"{bat_file}"', cwd=str(tmp_path))
    assert res.get("success") is False
    assert res.get("terminal") is True
    assert res.get("retryable") is False
    assert res.get("request_not_sent") is True
    assert res.get("execution_authorized") is False
    assert "mutation authorization" in res.get("error", "").lower()
    assert "windows_batch_ok" not in res.get("stdout", "")
    assert not marker_file.exists()


def test_client_mutating_endpoints_not_replay_safe():
    client = HubClient(auto_start=False)
    captured = []

    def mock_request(path, payload=None, timeout=None, replay_safe=False, *, cancel_event=None, cancel_on_disconnect=False):
        captured.append({"path": path, "payload": payload, "replay_safe": replay_safe})
        return {"success": True}

    client.request = mock_request

    # Mutating command
    client.post("/api/command", {"command": "pytest"})
    assert captured[-1]["replay_safe"] is False

    # Leases
    client.post("/api/leases/claim_batch", {"root": ".", "paths": ["a.py"]})
    assert captured[-1]["replay_safe"] is False

    # Mutating agent-state
    client.post("/api/agent-state/tasks", {"action": "create", "name": "t1"})
    assert captured[-1]["replay_safe"] is False

    # Non-mutating agent-state
    client.post("/api/agent-state/tasks", {"action": "get", "task_id": "1"})
    assert captured[-1]["replay_safe"] is True

    client.post("/api/agent-state/context", {"action": "compile", "task_id": "1"})
    assert captured[-1]["replay_safe"] is True

    # Root quoting in coord
    mock_get = MagicMock(return_value={"success": True})
    client.get = mock_get
    client.coord("leases", root="C:\\test dir\\project")
    mock_get.assert_called_once()
    called_url = mock_get.call_args[0][0]
    assert "C%3A" in called_url or "test%20dir" in called_url


def test_unchanged_context_delta_reuses_revision_and_keeps_pack_useful(tmp_path):
    class Snapshot:
        revision = "rev-1"
        changed_paths = ("src/routes.py",)

    class RepoTools:
        def git_snapshot(self, _root):
            return Snapshot()

        def git_diff(self, _root, base="HEAD", staged=False, max_tokens=10000):
            assert base == "HEAD" and staged is False and max_tokens > 0
            return {"success": True, "paths_complete": True, "revision": "rev-1", "changed_paths": ["src/routes.py"], "diff": ""}

        def context_pack(self, _root, _query, *, max_tokens, top_k):
            assert max_tokens > 0 and top_k > 0
            return {
                "success": True, "root": str(_root), "context": "route evidence",
                "evidence": [{"evidence_id": "route-1", "path": "src/routes.py"}],
            }

    class Deterministic:
        def context_pack(self, _root, _query, *, max_chars, max_raw_evidence):
            assert max_chars > 0 and max_raw_evidence > 0
            return {
                "success": True,
                "context": "route evidence",
                "evidence": [{"evidence_id": "route-1", "path": "src/routes.py"}],
            }

    class Guard:
        def diff_analysis_status(self, _diff):
            return "complete"

        def build_contract(self, request):
            return GoalContract(goal=request.query)

        def find_reuse_candidates(self, _request, _contract):
            return ()

        def build_contract_mappings(self, _request, _evidence):
            return (), ()

        def check_drift(self, _request, _contract, _changed_paths, _diff, *, reuse_candidates=()):
            return ()

        def diff_analysis_status(self, diff):
            return "complete" if diff.get("paths_complete") is True else "partial" if diff.get("success") is True else "unavailable"

    services = LocalAIServices.__new__(LocalAIServices)
    root = tmp_path / "repo"
    root.mkdir()
    services.config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "deterministic": {"context_max_chars": 5200, "context_raw_evidence": 5},
    }
    services.deterministic = Deterministic()
    services.code_index = None
    services.evidence_store = None
    services.repo_tools = RepoTools()
    services.preprocessor = None
    services.rag = None
    services.consistency_guard = Guard()
    # This focused fake intentionally omits the optional learner backend.
    services.learner = None
    services._repo_cached = lambda _op, _root, _params, compute: compute()

    result = services.adaptive_context_pack(
        ConsistencyRequest(root=str(root), query="route", task_id="task-1", phase="review"),
        mode="adaptive",
        since_hash="rev-1",
    )

    assert result["delta_from"] == "rev-1"
    assert result["since_hash"] == "rev-1"
    assert result["changed_paths"] == []
    assert result["context"] == "route evidence"
    assert result["evidence_ids"] == ["route-1"]


def test_legacy_context_validation_allows_omitted_guard_fields():
    assert mcp_mod._validate_context_pack_inputs(
        task_id="",
        session_id="",
        phase="",
        focus=None,
        preload_profile="",
        changed_paths=None,
        base="HEAD",
        staged=False,
        guarded=False,
        since_hash="",
        approval="",
        override_reason="",
        max_tokens=512,
        token_budget=0,
    ) is None

    invalid_phase = mcp_mod._validate_context_pack_inputs(
        task_id="", session_id="", phase="invented-phase", focus=None,
        preload_profile="", changed_paths=None, base="HEAD", staged=False,
        guarded=True, since_hash="", approval="", override_reason="",
        max_tokens=512, token_budget=0,
    )
    assert invalid_phase["success"] is False
    assert invalid_phase["status_code"] == 400


def test_mcp_server_client_root_normalization(monkeypatch):
    monkeypatch.setattr(mcp_mod, "_workspace", "C:/my/workspace")

    # Default "." or empty root resolves to client workspace
    assert mcp_mod._client_root(".") == "C:/my/workspace"
    assert mcp_mod._client_root("") == "C:/my/workspace"
    assert mcp_mod._client_root("   ") == "C:/my/workspace"

    # Specific root is preserved
    assert Path(mcp_mod._client_root("D:/other/project")) == Path("D:/other/project")


def test_leases_norm_rel_windows_drive_rejection():
    # Leading slash
    with pytest.raises(ValueError, match="lease path must be repository-relative"):
        _norm_rel("/etc/passwd")

    # Windows drive paths
    with pytest.raises(ValueError, match="lease path must be repository-relative"):
        _norm_rel("C:\\evil\\escape.txt")

    with pytest.raises(ValueError, match="lease path must be repository-relative"):
        _norm_rel("D:/evil/escape.txt")

    # Valid relative paths
    assert _norm_rel("src/main.py") == "src/main.py"
    assert _norm_rel("foo/bar/baz.txt") == "foo/bar/baz.txt"


def test_leases_release_and_renew_require_actual_task_owner(tmp_path: Path):
    store = ScopeLeaseStore(tmp_path)
    root = str(tmp_path)

    owner_a = "task-a"
    owner_b = "task-b"
    claim = store.claim(owner=owner_a, root=root, paths=["src/worker.py"], purpose="review")
    assert claim["success"] is True
    lease_id = claim["lease_id"]

    claim2 = store.claim(owner=owner_b, root=root, paths=["src/worker.py"], purpose="review")
    assert claim2["success"] is False

    assert store.release(owner=owner_b, lease_id=lease_id)["released_rows"] == 0
    assert store.renew(owner=owner_b, lease_id=lease_id)["success"] is False

    rel = store.release(owner=owner_a, lease_id=lease_id)
    assert rel["success"] is True
    assert rel["released_rows"] >= 1

    claim3 = store.claim(owner=owner_b, root=root, paths=["src/worker.py"], purpose="review")
    assert claim3["success"] is True


def test_agent_blackboard_retry_busy(tmp_path: Path, monkeypatch):
    board = BlackboardStore(tmp_path / "blackboard.sqlite3")
    board_id = scoped_board_id("task", tmp_path, "task-1")
    assert not board.has_board(board_id)
    connect = MagicMock(wraps=board._connect)
    connect.side_effect = [
        sqlite3.OperationalError("database is locked"), DEFAULT,
        sqlite3.OperationalError("database is locked"), DEFAULT,
        DEFAULT,
    ]
    monkeypatch.setattr(board, "_connect", connect)

    r1 = board.update(board_id, "plan", {"step": 1}, author="agent-a")
    assert r1["success"] is True
    assert connect.call_count == 2

    r2 = board.merge(board_id, {"plan": {
        "section": "plan",
        "content": {"step": 2}, "author": "agent-b", "clock": {"agent-a": 1, "agent-b": 1}, "version": 2,
    }})
    assert r2["success"] is True
    assert r2["merged_count"] == 1
    assert r2["sections"][0]["content"] == {"step": 2}
    assert connect.call_count == 4
    assert board.get(board_id, "plan")["section"]["content"] == {"step": 2}
