from __future__ import annotations

import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from local_ai_hub import mcp_server
from local_ai_hub.mcp_server import (
    FEATURES,
    _local_ai_repo_impl,
    local_ai_coord,
    local_ai_task,
    local_ai_artifact,
    local_ai_rag,
    local_ai_repo,
    local_ai_status,
    local_ai_work,
)

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_tasks import (
    GoalContract,
    TaskCheckpoint,
    TaskState,
    TaskStatus,
    TaskStore,
)
from local_ai_hub.agent_verification import VerificationReceipt, VerificationStore, _receipt_evidence_matches
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.operation_contracts import validate_operation_arguments, operation_contract
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.response_budget import budget_response, json_tokens
from local_ai_hub.features import FeatureSet


@pytest.fixture(autouse=True)
def _configured_local_capability_profile(monkeypatch):
    """Declare a high-profile text/vision route; tests mock the execution transport."""
    features = FeatureSet({
        "hardware": {"profile": "high"},
        "_hardware": {"profile": "high", "inventory_deferred": True},
        "ollama": {"enabled": True},
        "models": {"primary": "qwen2.5-coder:7b", "vision": "fixture:vision"},
        "automation": {"enabled": True},
    })
    assert features.tasks and features.has_any_model() and features.complex_text_enabled
    assert features.code_generation_enabled and features.vision and features.bounded_work_enabled
    assert {"compress", "review", "reason", "second_opinion", "explore", "complete_code"}.issubset(
        features.supported_task_actions()
    )
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setitem(globals(), "FEATURES", features)


@pytest.mark.parametrize("hardware,models", [
    ("high", {}),                       # No configured foreground route.
    ("low", {"primary": "fixture:3b"}),  # Configured bounded assistance only.
])
def test_complex_task_canonical_calls_stay_disabled_without_capability(monkeypatch, hardware, models):
    features = FeatureSet({
        "hardware": {"profile": hardware},
        "_hardware": {"profile": hardware, "inventory_deferred": True},
        "ollama": {"enabled": True}, "models": models,
    })
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    assert features.tasks is bool(models) and not features.complex_text_enabled
    calls = [
        ("review", {"code": "x = 1"}), ("reason", {"problem": "Why?"}),
        ("second_opinion", {"question": "Is this safe?", "candidate": "x = 1"}),
        ("explore", {"task": "Explain x"}), ("complete_code", {"prompt": "def x():"}),
    ]
    schema = mcp_server.operation_tool_input_schema("local_ai_task", features)
    actions = schema["properties"]["action"]["enum"]
    assert all(action not in actions for action, _ in calls)
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        for action, arguments in calls:
            rejected = local_ai_task(action=action, **arguments)
            assert rejected["success"] is False and rejected["status_code"] == 400
        diff = "--- a/foo.py\n+++ b/foo.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
        rejected = _local_ai_repo_impl(action="review_diff", root="/repo", diff=diff)
        assert rejected["success"] is False and rejected["status_code"] == 403
        assert rejected["operation_not_started"] is True
        assert all(call.args[0] == "/api/telemetry/tool-accounting" for call in mc.post.call_args_list)
        mc.reset_mock()
        mc.post.return_value = {"success": True, "findings": []}
        allowed = _local_ai_repo_impl(action="review_diff", root="/repo", diff=diff, mode="ast")
        assert allowed["success"] is True
        requests = [call for call in mc.post.call_args_list if call.args[0] == "/api/review/diff"]
        assert len(requests) == 1 and requests[0].args[1]["mode"] == "ast"
        assert requests[0].args[1]["diff"] == diff


def test_repo_tools_apply_patch_exact_crlf_and_whitespace(tmp_path: Path):
    """Point 4: Verify exact, CRLF-tolerant, and whitespace-tolerant patch behavior."""
    repo = tmp_path / "repo"
    repo.mkdir()
    rt = RepositoryTools({})

    # 1. Exact match with LF
    f_lf = repo / "code_lf.py"
    f_lf.write_bytes(b"def hello():\n    print('hello world')\n    return 42\n")
    res1 = rt.apply_patch(str(repo), "code_lf.py", "    print('hello world')\n    return 42", "    return 100")
    assert res1["success"] is True
    assert res1["matched_strategy"] == "exact"
    assert f_lf.read_bytes() == b"def hello():\n    return 100\n"

    # 2. CRLF file patched with LF string (normalization match)
    f_crlf = repo / "code_crlf.py"
    f_crlf.write_bytes(b"def foo():\r\n    x = 1\r\n    y = 2\r\n    return x + y\r\n")
    # Agent sends old_code with standard \n
    target_lf = "    x = 1\n    y = 2"
    repl_lf = "    x = 10\n    y = 20"
    res2 = rt.apply_patch(str(repo), "code_crlf.py", target_lf, repl_lf)
    assert res2["success"] is True
    assert res2["matched_strategy"] == "normalized_line_endings"
    # Preserves \r\n line endings!
    content_after = f_crlf.read_bytes()
    assert b"\r\n" in content_after
    assert b"x = 10\r\n    y = 20" in content_after

    # 3. Trailing whitespace tolerance
    f_ws = repo / "code_ws.py"
    # File has trailing whitespace on line "x = 1  \n"
    f_ws.write_bytes(b"def bar():\n    x = 1  \n    return x\n")
    # Agent sends clean line without trailing whitespace
    res3 = rt.apply_patch(str(repo), "code_ws.py", "    x = 1\n    return x", "    x = 99\n    return x * 2")
    assert res3["success"] is True
    assert res3["matched_strategy"] == "whitespace_tolerant"
    assert b"x = 99\n    return x * 2" in f_ws.read_bytes()

    # 4. Target not found
    res4 = rt.apply_patch(str(repo), "code_lf.py", "non_existent_code()", "something_else()")
    assert res4["success"] is False
    assert "not found" in res4["error"]

    # 5. Ambiguous duplicate target
    f_dup = repo / "code_dup.py"
    f_dup.write_bytes(b"foo = 1\nfoo = 1\n")
    res5 = rt.apply_patch(str(repo), "code_dup.py", "foo = 1", "foo = 2")
    assert res5["success"] is False
    assert "found 2 times" in res5["error"]


def test_task_adoption_and_claim(tmp_path: Path):
    """Point 2: Verify authorized task claiming and cross-agent adoption."""
    state_store = AgentStateStore(tmp_path / "state.sqlite3")
    store = TaskStore(state_store)
    artifact_store = ArtifactStore(tmp_path / "artifacts")
    verification_store = VerificationStore(
        state_store, task_store=store, artifact_store=artifact_store
    )
    store.verification_store = verification_store

    contract = GoalContract(
        goal="Feature development",
        acceptance_criteria=("criterion_a",),
        scope=AgentScope.TASK,
        slo_profile={"verified_execution": {"version": 1, "units": {
            "criterion_a": {"evidence_type": "source_review"},
        }}},
    )
    task = store.create(
        contract,
        ScopeContext(repository_id="repo-main", task_id="task-adopt-1"),
        actor="codex",
    )
    assert task.owner == "codex"

    # Mint receipt under original owner codex
    proof = {
        "passed": True,
        "kind": "work_command_verification",
        "task_id": task.task_id,
        "owner": "codex",
        "criterion": "criterion_a",
        "command_id": "a" * 32,
        "repository_revision": "rev-1",
        "mutation_generation": 0,
        "command": "pytest",
        "command_classification": "source_review",
        "output_summary": "ok",
        "exit_code": 0,
        "cached": False,
        "result": {"success": True, "exit_code": 0},
    }
    ev_id = artifact_store.put(json.dumps(proof), kind="command_verification")
    rcpt = VerificationReceipt.create(
        task_id=task.task_id,
        criterion="criterion_a",
        passed=True,
        command_id="a" * 32,
        evidence_id=ev_id,
        evidence_type="source_review",
        repository_revision="rev-1",
        mutation_generation=0,
        owner="codex",
        details={"command": "pytest", "native": True},
    )
    verification_store.record(rcpt)
    store.add_verification_receipt(task.task_id, "criterion_a", rcpt.receipt_id)

    # Agent Gemini adopts the task
    claimed = store.claim(task.task_id, "gemini", actor="gemini")
    assert claimed.owner == "gemini"
    assert claimed.task_id == task.task_id

    # Claiming with same owner is a clean no-op
    reclaimed = store.claim(task.task_id, "gemini", actor="gemini")
    assert reclaimed.owner == "gemini"

    # Verify task state in store reflects new owner
    fetched = store.get(task.task_id)
    assert fetched is not None
    assert fetched.owner == "gemini"

    # Verify that verification receipt and proof artifact remain immutable with original author codex, while completion accepts valid adoption lineage
    completion_result = verification_store.completion(task.task_id, current_revision="rev-1")
    assert completion_result.complete is True
    rebound_rcpt = completion_result.receipts[0]
    assert rebound_rcpt.owner == "codex"
    rebound_doc = artifact_store.get(ev_id)
    assert json.loads(rebound_doc["text"])["owner"] == "codex"


def test_dense_response_profile():
    """Point 3: Verify response_profile='dense' returns pure data without verbose envelopes."""
    raw = {
        "success": True,
        "results": [{"symbol": "run", "path": "main.py", "line": 42}],
        "path_hint_usage": {"used": True, "hints": ["main.py"]},
        "token_efficiency": {"avoided": 100},
    }
    budgeted = budget_response(
        raw,
        max_tokens=800,
        profile="dense",
        token_metadata={"protocol_tokens_est": 10},
    )
    assert isinstance(budgeted, dict)
    assert budgeted["success"] is True
    # In dense profile, internal token_efficiency is omitted to minimize token noise
    assert "token_efficiency" not in budgeted
    # response_budget is present with valid returned_tokens
    assert "response_budget" in budgeted
    assert budgeted["response_budget"]["returned_tokens"] == json_tokens(budgeted)


def test_schema_polymorphism_and_validation():
    """Point 1: Verify schema validation permits confidence, patch, call_graph, task_claim, and record_native_receipt."""
    # confidence in local_ai_coord memory_record
    coord_err = validate_operation_arguments(
        "local_ai_coord",
        "memory_record",
        {"key": "test_k", "value": "test_v", "confidence": 0.9,
         "root": str(Path.cwd().resolve()), "scope": "repository"},
    )
    assert coord_err == "repository memory must be published through /api/repo/knowledge/manage"

    # task_claim in local_ai_coord
    claim_err = validate_operation_arguments(
        "local_ai_coord",
        "task_claim",
        {"task_id": "t-1", "owner": "gemini", "root": "."},
    )
    assert claim_err is None

    # record_native_receipt in local_ai_coord
    rcpt_err = validate_operation_arguments(
        "local_ai_coord",
        "record_native_receipt",
        {"task_id": "t-1", "criterion": "crit-1", "command_id": "a" * 32, "root": "."},
    )
    assert rcpt_err is None

    # patch in local_ai_repo
    patch_err = validate_operation_arguments(
        "local_ai_repo",
        "patch",
        {"path": "foo.py", "old_code": "x = 1", "new_code": "x = 2", "root": "."},
    )
    assert patch_err is None

    # call_graph in local_ai_repo
    cg_err = validate_operation_arguments(
        "local_ai_repo",
        "call_graph",
        {"query": "my_function", "root": ".", "limit": 25, "depth": 2},
    )
    assert cg_err is None


def test_native_receipt_verification_integration(tmp_path: Path):
    """Point 5: Verify native receipt artifact generation and verification matching."""
    state_store = AgentStateStore(tmp_path / "state.sqlite3")
    task_store = TaskStore(state_store)
    artifact_store = ArtifactStore(tmp_path / "artifacts")
    verification_store = VerificationStore(
        state_store, task_store=task_store, artifact_store=artifact_store
    )

    contract = GoalContract(
        goal="Test native receipt",
        acceptance_criteria=("unit_tests",),
        scope=AgentScope.TASK,
        slo_profile={"verified_execution": {"version": 1, "units": {
            "unit_tests": {"evidence_type": "test"},
        }}},
    )
    task = task_store.create(
        contract,
        ScopeContext(repository_id="repo-main", task_id="task-native-1"),
        actor="gemini",
    )

    # Agent ran host-native command 'pytest -q' which passed
    command = "pytest -q tests/test_agent_ergonomics.py"
    revision = "rev-12345"
    command_id = hashlib.sha256(b"cmd_native_1").hexdigest()[:32]
    proof = {
        "passed": True,
        "kind": "work_command_verification",
        "task_id": task.task_id,
        "owner": task.owner,
        "criterion": "unit_tests",
        "command_id": command_id,
        "repository_revision": revision,
        "mutation_generation": 0,
        "command": command,
        "command_classification": "test",
        "output_summary": "5 passed in 0.42s",
        "exit_code": 0,
        "cached": False,
        "result": {"success": True, "exit_code": 0},
    }
    evidence_id = artifact_store.put(json.dumps(proof), kind="command_verification")

    receipt = VerificationReceipt.create(
        task_id=task.task_id,
        criterion="unit_tests",
        passed=True,
        command_id=command_id,
        evidence_id=evidence_id,
        evidence_type="test",
        repository_revision=revision,
        mutation_generation=0,
        owner=task.owner,
        details={"command": command, "native": True},
    )

    # Record receipt in verification store
    saved = verification_store.record(receipt)
    assert saved.receipt_id == receipt.receipt_id

    # Verify matching evidence against artifact store
    matches = _receipt_evidence_matches(
        receipt,
        artifact_store,
        expected_owner=task.owner,
        require_repository_revision=True,
    )
    assert matches is True

    # Link receipt to task
    task_with_receipt = task_store.add_verification_receipt(
        task.task_id, "unit_tests", saved.receipt_id
    )
    assert task_with_receipt.has_receipt("unit_tests") is True


def test_call_graph_structure():
    """Point 6: Verify call_graph returns structured hierarchy with callers and callees."""
    from unittest.mock import MagicMock
    from local_ai_hub.services import LocalAIServices

    services = LocalAIServices.__new__(LocalAIServices)
    services.code_find_declaration = MagicMock(return_value={
        "success": True,
        "declaration": {"path": "services.py", "line": 100, "kind": "function", "body": "private body"},
    })
    services.callers = MagicMock(return_value={"success": True, "callers": [{"symbol": "caller_a", "path": "app.py"}]})
    services.callees = MagicMock(return_value={"success": True, "callees": [{"symbol": "callee_b", "path": "utils.py"}]})

    res = services.call_graph(".", "my_func", depth=1)
    assert res["success"] is True
    assert res["symbol"] == "my_func"
    assert res["found_in"] == {"path": "services.py", "line": 100, "kind": "function"}
    assert len(res["callers"]) == 1
    assert len(res["callees"]) == 1
    assert res["caller_count"] == 1
    assert res["callee_count"] == 1
    assert res["depth"] == 1


def test_call_graph_counts_unique_expansions_and_reports_nested_limits():
    from unittest.mock import MagicMock
    from local_ai_hub.services import LocalAIServices

    service = LocalAIServices.__new__(LocalAIServices)
    service.code_find_declaration = MagicMock(return_value={"success": False})
    complete = {"success": True, "coverage": {"complete": True}, "freshness": {"status": "verified"}}
    service.callers = MagicMock(return_value={**complete, "callers": []})
    service.callees = MagicMock(side_effect=[
        {**complete, "callees": [{"callee": name} for name in ("root", "a", "a", "b", "c", "d")]},
        *({**complete, "callees": []} for _ in range(3)),
    ])
    graph = service.call_graph(".", "root", depth=2)
    assert graph["callee_count"] == 6
    assert [row["symbol"] for row in graph["hierarchy"]["expanded_callees"]] == ["a", "b", "c"]
    assert service.callees.call_count == 4
    assert graph["truncated"] and graph["partial"] and not graph["coverage"]["complete"]


def test_call_graph_reports_failed_and_truncated_second_hops():
    from unittest.mock import MagicMock
    from local_ai_hub.services import LocalAIServices

    service = LocalAIServices.__new__(LocalAIServices)
    service.code_find_declaration = MagicMock(return_value={"success": False})
    complete = {"success": True, "coverage": {"complete": True}, "freshness": {"status": "verified"}}
    service.callers = MagicMock(side_effect=[
        {**complete, "callers": [{"caller": "parent"}]},
        {"success": False, "error": "index unavailable"},
    ])
    service.callees = MagicMock(side_effect=[
        {**complete, "callees": [{"callee": "child"}]},
        {**complete, "callees": [{"callee": "leaf"}], "truncated": True, "stale": True},
    ])
    graph = service.call_graph(".", "root", depth=2)
    assert graph["subquery_errors"]["callers:parent"] == "index unavailable"
    assert graph["hierarchy"]["expanded_callees"][0]["calls"] == [{"callee": "leaf"}]
    assert not graph["success"] and graph["partial"] and not graph["coverage"]["complete"]
    assert graph["truncated"] and graph["stale"]


def test_call_graph_preserves_incomplete_index_metadata():
    from unittest.mock import MagicMock
    from local_ai_hub.services import LocalAIServices

    services = LocalAIServices.__new__(LocalAIServices)
    services.code_find_declaration = MagicMock(return_value={"success": True, "path": "target.py", "line": 1, "kind": "function"})
    services.callers = MagicMock(return_value={
        "success": True, "callers": [], "coverage": {"complete": False},
        "freshness": {"status": "not_checked"}, "index_available": True, "truncated": False,
    })
    services.callees = MagicMock(return_value={
        "success": True, "callees": [], "coverage": {"complete": False},
        "freshness": {"status": "not_checked"}, "index_available": True, "truncated": False,
    })

    result = services.call_graph(".", "target", depth=1)

    assert result["coverage"]["complete"] is False, result
    assert result["freshness"]["status"] == "not_checked", result
    assert result["index_available"] is True, result
    assert result["partial"] is True, result


def test_call_graph_does_not_hide_subquery_failure():
    from unittest.mock import MagicMock
    from local_ai_hub.services import LocalAIServices

    services = LocalAIServices.__new__(LocalAIServices)
    services.code_find_declaration = MagicMock(return_value={"success": True, "path": "target.py", "line": 1, "kind": "function"})
    services.callers = MagicMock(return_value={"success": False, "error": "index unavailable", "callers": []})
    services.callees = MagicMock(return_value={"success": True, "callees": []})

    result = services.call_graph(".", "target", depth=1)

    assert result["success"] is False, result
    assert result["partial"] is True, result
    assert result["subquery_errors"]["callers"] == "index unavailable", result


def test_repo_context_requires_query_field():
    """Context retrieval rejects task as an alias for query."""
    from unittest.mock import patch
    from local_ai_hub.mcp_server import local_ai_repo

    with patch("local_ai_hub.mcp_server._local_ai_repo_impl") as mock_impl:
        mock_impl.return_value = {"success": True}
        res = local_ai_repo(action="context", root=".", task="investigate issue")
        assert not mock_impl.called
        assert res["success"] is False
        res = local_ai_repo(action="context", root=".", query="investigate issue")
        assert mock_impl.called
        assert mock_impl.call_args.args[2] == "investigate issue"



import subprocess


def test_repo_git_status_and_revert(tmp_path: Path):
    """Points 6 & 8: Verify git_status and revert operations in repo_tools."""
    repo = tmp_path / "repo"
    repo.mkdir()
    # Init git repo
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=str(repo), check=True, capture_output=True)

    f1 = repo / "hello.py"
    f1.write_text("print('hello initial')\n", encoding="utf-8")
    subprocess.run(["git", "add", "hello.py"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

    rt = RepositoryTools({})

    # Clean state
    st_clean = rt.git_status(str(repo))
    assert st_clean["success"] is True
    assert st_clean["dirty"] is False
    assert len(st_clean["changed_paths"]) == 0
    assert len(st_clean["untracked_paths"]) == 0

    # Modify file and add untracked file
    f1.write_text("print('hello modified')\n", encoding="utf-8")
    f2 = repo / "untracked.py"
    f2.write_text("print('untracked')\n", encoding="utf-8")

    st_dirty = rt.git_status(str(repo))
    assert st_dirty["success"] is True
    assert st_dirty["dirty"] is True
    assert "hello.py" in st_dirty["changed_paths"]
    assert "untracked.py" in st_dirty["untracked_paths"]

    # Revert modified file
    rev_res = rt.git_revert_file(str(repo), "hello.py")
    assert rev_res["success"] is True
    assert rev_res["reverted"] is True
    assert f1.read_text(encoding="utf-8") == "print('hello initial')\n"

    # Status after revert
    st_after = rt.git_status(str(repo))
    assert "hello.py" not in st_after["changed_paths"]
    assert "untracked.py" in st_after["untracked_paths"]


def test_repo_git_revert_bounds_both_git_captures_and_returned_error(tmp_path: Path, monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import repo_tools_files

    repo = tmp_path / "repo"
    repo.mkdir()
    calls = []
    responses = [
        SimpleNamespace(returncode=1, stderr="first " + "x" * 2000),
        SimpleNamespace(returncode=1, stderr="second " + "y" * 2000),
    ]

    def fake_run_hidden(args, **kwargs):
        calls.append((args, kwargs))
        return responses.pop(0)

    monkeypatch.setattr(repo_tools_files, "run_hidden", fake_run_hidden)
    rt = RepositoryTools({})
    invalidated = []
    monkeypatch.setattr(rt, "invalidate_snapshot", invalidated.append)

    result = rt.git_revert_file(str(repo), "tracked.py")

    assert result["success"] is False
    assert len(result["error"]) <= 1000
    assert len(calls) == 2
    assert all(call[1]["max_output_bytes"] == 32_000 for call in calls)
    assert all(call[1]["timeout"] == 5 for call in calls)
    assert invalidated == []


def test_artifact_source_requires_explicit_action(tmp_path: Path):
    """Source reads use the canonical source action and fields."""
    from unittest.mock import patch
    from local_ai_hub.mcp_server import local_ai_artifact

    f1 = tmp_path / "a.py"
    f1.write_text("line1\nline2\nline3\n", encoding="utf-8")

    with patch("local_ai_hub.mcp_server._workspace", str(tmp_path)):
        res = local_ai_artifact(action="source", root=str(tmp_path), path="a.py", line_start=1, line_end=2)
        assert res["success"] is True
        assert "line1" in res.get("text", "")


def test_checkpoint_and_incident_canonical_inputs(tmp_path: Path):
    """Verify canonical nested checkpoint and incident-record inputs."""
    from unittest.mock import patch
    from local_ai_hub.mcp_server import local_ai_coord

    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    manifest = tmp_path / ".local-ai-hub" / "project.json"
    manifest.parent.mkdir()
    manifest.write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")

    with patch("local_ai_hub.mcp_server.CLIENT") as mock_client:
        mock_client.coord.return_value = {"success": True}
        mock_client.post.return_value = {"success": True}

        checkpoint_result = local_ai_coord(action="task_checkpoint", root=str(tmp_path), task_id="t1", checkpoint={
            "phase": "testing", "next_action": "pytest passed", "affected_paths": ["src/a.py"],
            "evidence_ids": [], "blockers": [], "state_data": {},
        })
        assert checkpoint_result["success"] is True
        assert mock_client.coord.called
        kwargs = mock_client.coord.call_args[1]
        assert kwargs["root"] == str(tmp_path)
        assert "checkpoint" in kwargs
        chk = kwargs["checkpoint"]
        assert chk["phase"] == "testing"
        assert chk["next_action"] == "pytest passed"
        assert chk["affected_paths"] == ["src/a.py"]

        records = [
            {
                "redacted_message": "bug in regex", "operation_class": "tool",
                "error_class": "ValueError", "signature_hash": "a" * 16,
                "affected_paths": ["src/re.py"], "resolved": False,
            },
            {
                "redacted_message": "bug in regex", "operation_class": "agent",
                "error_class": "ValueError", "signature_hash": "0123456789abcdef",
                "affected_paths": ["src/re.py"], "resolved": False,
            },
        ]
        results = [
            local_ai_coord(action="negative_knowledge_preview", record=record, root=str(tmp_path))
            for record in records
        ]
        assert all(result["success"] for result in results)
        incident_calls = [
            call for call in mock_client.post.call_args_list
            if call.args[0] == "/api/repo/knowledge/manage"
        ]
        assert len(incident_calls) == len(records)
        for call, expected in zip(incident_calls, records, strict=True):
            payload = call.args[1]
            assert payload["root"] == str(tmp_path)
            assert payload["action"] == "preview_batch"
            assert len(payload["records"]) == 1
            entry = payload["records"][0]
            assert entry["expected_revision"] == ""
            canonical = entry["record"]
            assert canonical["kind"] == "incident"
            assert canonical["project_id"] == project_id
            assert canonical["provenance"] == {"origin_kind": "agent_preview"}
            for key, value in expected.items():
                assert canonical["payload"][key] == value
        assert not any(call.args[0] == "/api/agent-state/incidents"
                       for call in mock_client.post.call_args_list)
        assert not (manifest.parent / "agent-os").exists()


def test_task_compress_and_review_use_canonical_inputs():
    """Semantic operations use their canonical source fields only."""
    from unittest.mock import patch
    from local_ai_hub.mcp_server import local_ai_task

    with patch("local_ai_hub.mcp_server.operational_mode_gate_error", return_value=None), \
         patch("local_ai_hub.mcp_server.CLIENT") as mock_client:
        mock_client.post.return_value = {"success": True, "text": "compressed"}

        local_ai_task(action="compress", text="test failure log output")
        compress_calls = [
            call for call in mock_client.post.call_args_list
            if call.args[0] == "/api/compress"
        ]
        assert compress_calls
        payload = compress_calls[-1].args[1]
        assert payload["text"] == "test failure log output"

        # Review with canonical code input
        mock_client.reset_mock()
        local_ai_task(action="review", code="def buggy(): return 1/0")
        review_calls = [
            call for call in mock_client.post.call_args_list
            if call.args[0] == "/api/review"
        ]
        assert review_calls
        payload_rev = review_calls[-1].args[1]
        assert payload_rev["code"] == "def buggy(): return 1/0"


def test_search_falls_back_when_enrichment_is_unavailable(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import patch
    from local_ai_hub import mcp_server

    with (
        patch.object(mcp_server, "FEATURES", SimpleNamespace(repo=True, search_summaries=False, enriched_search=False, supported_repo_actions=lambda: {"search"})),
        patch.object(mcp_server, "CLIENT") as client,
    ):
        client.post.return_value = {"success": True, "results": [{"path": "src/a.py"}]}
        result = mcp_server._local_ai_repo_impl(
            action="search", root=str(tmp_path), query="needle",
            include_code=True, summarize_results=False,
        )

    assert result["success"] is True
    assert result["degraded"] is True
    assert result["fallback_used"] is True
    assert client.post.call_args.args[0] == "/api/search"
    assert client.post.call_args.args[1]["enrich"] is False


def test_repo_find_files(tmp_path):
    """Phase 3 Point 6: Verify find_files and glob pattern matching."""
    from local_ai_hub.repo_tools import RepositoryTools
    from unittest.mock import patch
    from local_ai_hub.mcp_server import _local_ai_repo_impl

    # Test RepositoryTools directly
    rt = RepositoryTools({})
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "alpha.py").write_text("print(1)")
    (tmp_path / "src" / "beta.json").write_text("{}")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_alpha.py").write_text("assert True")

    res = rt.find_files(str(tmp_path), pattern="*.py")
    assert res["success"] is True
    assert "src/alpha.py" in res["files"]
    assert "tests/test_alpha.py" in res["files"]
    assert "src/beta.json" not in res["files"]
    assert res["count"] == 2

    # Test MCP routing for the canonical find_files action
    with patch("local_ai_hub.mcp_server.CLIENT") as mock_client:
        mock_client.post.return_value = {"success": True, "files": ["src/alpha.py"]}
        res_mcp = _local_ai_repo_impl(action="find_files", pattern="*.py", root=str(tmp_path))
        assert mock_client.post.called
        assert mock_client.post.call_args[0][0] == "/api/repo/find_files"
        assert mock_client.post.call_args[0][1]["pattern"] == "*.py"


def test_repo_patch_deletion_and_rejects_target_alias(tmp_path):
    """Phase 3 Point 7: Verify patch supports deletion with canonical fields."""
    from unittest.mock import patch
    from local_ai_hub.mcp_server import _local_ai_repo_impl

    with patch("local_ai_hub.mcp_server.CLIENT") as mock_client:
        mock_client.post.return_value = {"success": True, "patched": True}

        # 1. Code deletion (replacement="")
        _local_ai_repo_impl(action="patch", root=str(tmp_path), path="a.py", old_code="obsolete()", new_code="")
        assert mock_client.post.called
        assert mock_client.post.call_args[0][1]["new_code"] == ""

        with pytest.raises(TypeError, match="unexpected keyword argument 'target'"):
            _local_ai_repo_impl(action="patch", root=str(tmp_path), path="a.py", target="old()")


def test_git_log_and_empty_query_history(tmp_path):
    """Phase 3 Point 8: Verify git_log action and empty query git_history_search."""
    from unittest.mock import patch
    from local_ai_hub.mcp_server import _local_ai_repo_impl

    with patch("local_ai_hub.mcp_server.CLIENT") as mock_client:
        mock_client.post.return_value = {"success": True, "commits": [{"hash": "abc", "message": "feat: test"}]}

        # git_log
        _local_ai_repo_impl(action="git_log", root=str(tmp_path), limit=5)
        assert mock_client.post.called
        assert mock_client.post.call_args[0][0] == "/api/git/history_search"
        payload = mock_client.post.call_args[0][1]
        assert payload["query"] == ""
        assert payload["max_commits"] == 5

        # git_history_search with empty query
        mock_client.post.reset_mock()
        _local_ai_repo_impl(action="git_history_search", root=str(tmp_path), query="")
        assert mock_client.post.called
        assert mock_client.post.call_args[0][1]["query"] == ""


def test_coord_task_create_fail_and_list_use_canonical_fields():
    """Verify nested task creation, canonical task failure reason, and task-list filters."""
    from unittest.mock import patch
    from local_ai_hub.mcp_server import local_ai_coord

    with patch("local_ai_hub.mcp_server.CLIENT") as mock_client:
        mock_client.coord.return_value = {"success": True}

        # 1. task_create with the canonical nested contract
        local_ai_coord(action="task_create", task_id="t10", contract={"goal": "Build X", "acceptance_criteria": ["Tests pass"]})
        assert mock_client.coord.called
        kwargs = mock_client.coord.call_args[1]
        assert "contract" in kwargs
        contract = kwargs["contract"]
        assert contract["goal"] == "Build X"
        assert contract["acceptance_criteria"] == ["Tests pass"]

        # 2. task_fail with canonical reason
        mock_client.coord.reset_mock()
        local_ai_coord(action="task_fail", task_id="t10", reason="Build failed code 1")
        assert mock_client.coord.called
        assert mock_client.coord.call_args[1]["reason"] == "Build failed code 1"

        # 3. task_list with status and owner filter
        mock_client.coord.reset_mock()
        local_ai_coord(action="task_list", status="in_progress", owner="gemini")
        assert mock_client.coord.called
        list_kwargs = mock_client.coord.call_args[1]
        assert list_kwargs["status"] == "in_progress"
        assert list_kwargs["owner"] == "gemini"



def test_argument_suggestion_hints():
    """Phase 3 Point 9: Verify argument suggestions when close typos occur."""
    import asyncio
    from local_ai_hub import mcp_server

    # Call with a typo in argument name: e.g. 'pattrn' instead of 'pattern' in find_files
    response = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": "find_files", "pattrn": "*.py"}))
    assert response[1]["status_code"] == 400
    assert "argument_help" in response[1]
    # Check that suggestion is present and identifies 'pattern'
    assert "suggestion" in response[1]["argument_help"]
    assert "pattern" in response[1]["argument_help"]["suggestion"]



def test_memory_root_find_and_kind(tmp_path: Path):
    """Repository facts use Git knowledge; SQLite keeps only scoped projections."""
    from unittest.mock import patch
    from local_ai_hub.agent_memory import MemoryStore, MemoryRecord, MemoryKind
    from local_ai_hub.mcp_server import local_ai_coord

    state_store = AgentStateStore(tmp_path / "state.sqlite3")
    store = MemoryStore(state_store)

    rec1 = MemoryRecord(
        record_id="rec-1",
        key="naming_convention",
        value="use snake_case for functions",
        scope=AgentScope.REPOSITORY,
        scope_id="repo-1",
        kind=MemoryKind.CONVENTION,
    )
    rec2 = MemoryRecord(
        record_id="rec-2",
        key="architecture_fact",
        value="single owner PC architecture",
        scope=AgentScope.REPOSITORY,
        scope_id="repo-1",
        kind=MemoryKind.FACT,
    )
    with pytest.raises(ValueError, match="canonical Git knowledge"):
        store.record(rec1)
    with pytest.raises(ValueError, match="canonical Git knowledge"):
        store.record(rec2)
    assert store.find(scope=AgentScope.REPOSITORY, query="snake", scope_id="repo-1", semantic=False) == []

    # 2. Canonical memory_find and task_checkpoint inputs
    with patch("local_ai_hub.mcp_server.CLIENT") as mock_client:
        mock_client.coord.return_value = {"success": True, "results": []}

        local_ai_coord(action="memory_find", root=str(tmp_path), kind="convention")
        assert mock_client.coord.called
        kwargs = mock_client.coord.call_args[1]
        assert kwargs["action"] == "memory_find"
        assert kwargs["kind"] == "convention"
        assert kwargs["query"] == ""

        # Canonical nested checkpoint payload
        mock_client.coord.reset_mock()
        local_ai_coord(action="task_checkpoint", task_id="t1", checkpoint={
            "phase": "implementation", "next_action": "write code", "affected_paths": [],
            "evidence_ids": [], "blockers": [], "state_data": {},
        })
        assert mock_client.coord.called
        kwargs2 = mock_client.coord.call_args[1]
        assert kwargs2["action"] == "task_checkpoint"
        assert kwargs2["checkpoint"]["phase"] == "implementation"


def test_repo_file_info_and_stat(tmp_path: Path):
    """Phase 4 Points 5, 6, 7: Verify file_info/stat, read_file/source, and line aliases."""
    repo = tmp_path / "repo"
    repo.mkdir()
    test_file = repo / "hello.py"
    test_file.write_text("line 1\nline 2\nline 3\nline 4\nline 5\n", encoding="utf-8")

    rt = RepositoryTools({})

    # 1. file_info on existing file
    info = rt.file_info(str(repo), "hello.py")
    assert info["success"] is True
    assert info["exists"] is True
    assert info["is_file"] is True
    assert info["is_dir"] is False
    assert info["line_count"] == 5
    assert info["size_bytes"] > 0
    assert "mtime" in info

    # 2. file_info on directory
    sub_dir = repo / "subdir"
    sub_dir.mkdir()
    info_dir = rt.file_info(str(repo), "subdir")
    assert info_dir["success"] is True
    assert info_dir["exists"] is True
    assert info_dir["is_dir"] is True
    assert info_dir["line_count"] == 0

    # 3. file_info on non-existent path
    info_none = rt.file_info(str(repo), "non_existent.py")
    assert info_none["success"] is True
    assert info_none["exists"] is False

    # 4. MCP source with line boundaries
    from local_ai_hub.mcp_server import _local_ai_repo_impl
    res_slice = _local_ai_repo_impl(
        action="source",
        root=str(repo),
        path="hello.py",
        start_line=2,
        end_line=4,
    )
    assert res_slice["success"] is True
    assert "line 2" in res_slice["text"]
    assert "line 4" in res_slice["text"]
    assert "line 5" not in res_slice["text"]

    # 5. MCP source action
    res_source = _local_ai_repo_impl(
        action="source",
        root=str(repo),
        path="hello.py",
        start_line=1,
        end_line=2,
    )
    assert res_source["success"] is True
    assert "line 1" in res_source["text"]


def test_git_diff_base_head_and_status_path(tmp_path: Path):
    """Phase 4 Points 8, 9: Verify git_diff base/head and git_status path filtering."""
    from unittest.mock import patch
    from local_ai_hub.mcp_server import _local_ai_repo_impl

    with patch("local_ai_hub.mcp_server.CLIENT") as mock_client:
        mock_client.post.return_value = {"success": True, "diff": "test diff"}

        # git_diff with base and head
        _local_ai_repo_impl(action="git_diff", root=str(tmp_path), base="HEAD~2", head="HEAD")
        assert mock_client.post.called
        assert mock_client.post.call_args[0][0] == "/api/git/diff"
        payload = mock_client.post.call_args[0][1]
        assert payload["base"] == "HEAD~2"
        assert payload["head"] == "HEAD"

        # git_status with path filter
        mock_client.get.reset_mock()
        mock_client.get.return_value = {
            "success": True,
            "changed_paths": ["src/local_ai_hub/foo.py", "docs/bar.md"],
            "modified": ["src/local_ai_hub/foo.py", "docs/bar.md"],
        }
        res_status = _local_ai_repo_impl(action="git_status", root=str(tmp_path), path="src/local_ai_hub")
        assert mock_client.get.called
        assert "/api/git/status" in mock_client.get.call_args[0][0]
        assert res_status["changed_paths"] == ["src/local_ai_hub/foo.py"]


def test_rag_search_compress_and_brief_status(tmp_path: Path):
    """Verify canonical RAG search, compression, and compact status inputs."""
    from unittest.mock import patch
    from local_ai_hub.mcp_server import local_ai_rag, local_ai_task, local_ai_status, FEATURES

    with patch.object(FEATURES, "tasks", True), patch.object(FEATURES, "has_any_model", return_value=True), patch("local_ai_hub.mcp_server.CLIENT") as mock_client:
        mock_client.post.return_value = {"success": True, "text": "summary", "results": []}

        # 1. RAG uses the canonical search action and fields.
        local_ai_rag(action="search", query="architecture query", top_k=5, root=str(tmp_path))
        assert mock_client.post.called
        rag_calls = [c for c in mock_client.post.call_args_list if c[0][0] == "/api/rag/search"]
        assert len(rag_calls) >= 1
        rag_payload = rag_calls[0][0][1]
        assert rag_payload["query"] == "architecture query"
        assert rag_payload["top_k"] == 5

        # 2. Compression has its own canonical action.
        mock_client.post.reset_mock()
        mock_client.post.return_value = {"success": True, "text": "summary"}
        local_ai_task(action="compress", text="long verbose output")
        assert mock_client.post.called
        compress_calls = [c for c in mock_client.post.call_args_list if c[0][0] == "/api/compress"]
        assert len(compress_calls) >= 1

        # 3. Status is a compact readiness view; inventory stays elsewhere.
        mock_client.get.return_value = {"success": True, "hub_online": True}
        assert local_ai_status(detail="brief")["success"] is True
        mock_client.get.reset_mock()
        res_models = local_ai_status(detail="models")
        assert res_models["success"] is False
        assert "detail supports only brief" in res_models["error"]
        assert mock_client.get.called is False


# ===========================================================================
# Phase 5 agent ergonomics regression tests
# ===========================================================================

# 1. callers/callees use query=
# ---------------------------------------------------------------------------

def test_callers_uses_query(tmp_path):
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "callers": []}
        res = _local_ai_repo_impl(action="callers", root=str(tmp_path), query="MyClass.method")
        assert res.get("success") is True, f"callers with query failed: {res}"
        payload = mc.post.call_args[0][1]
        assert payload["symbol"] == "MyClass.method"


def test_callees_uses_query(tmp_path):
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "callees": []}
        res = _local_ai_repo_impl(action="callees", root=str(tmp_path), query="utils.parse")
        assert res.get("success") is True, f"callees with query failed: {res}"
        payload = mc.post.call_args[0][1]
        assert payload["symbol"] == "utils.parse"


def test_implementations_uses_query(tmp_path):
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "implementations": []}
        res = _local_ai_repo_impl(action="implementations", root=str(tmp_path), query="IParser")
        assert res.get("success") is True, f"implementations with query failed: {res}"
        payload = mc.post.call_args[0][1]
        assert payload["symbol"] == "IParser"


# ---------------------------------------------------------------------------
# 2. vision uses canonical artifact inputs
# ---------------------------------------------------------------------------

def test_vision_uses_canonical_image_artifact_id():
    with (
        patch.object(FEATURES, "tasks", True),
        patch.object(FEATURES, "vision", True),
        patch.object(FEATURES, "has_any_model", return_value=True),
        patch("local_ai_hub.mcp_server.CLIENT") as mc,
    ):
        # Vision success may carry a null error field from the HTTP service.
        # MCP must omit that empty field instead of turning a valid answer into
        # an output-contract failure.
        mc.post.return_value = {"success": True, "summary": "a red circle", "error": None}
        res = local_ai_task(
            action="vision",
            prompt="What is in this image?",
            image_artifact_id="artifact-image-1",
        )
        assert res.get("success") is True
        vision_calls = [c for c in mc.post.call_args_list if "/api/task/vision" in str(c)]
        assert len(vision_calls) >= 1
        payload = vision_calls[0][0][1]
        assert payload.get("image_artifact_id") == "artifact-image-1"


@pytest.mark.parametrize("alias", ["path", "image_path"])
def test_vision_rejects_image_path_aliases(alias):
    with pytest.raises(TypeError, match="unexpected keyword argument"):
        local_ai_task(action="vision", prompt="Describe image", **{alias: "artifact-image-1"})


# ---------------------------------------------------------------------------
# 3. transcribe uses candidate as its audio path
# ---------------------------------------------------------------------------

def test_transcribe_uses_candidate():
    with (
        patch.object(FEATURES, "tasks", True),
        patch.object(FEATURES, "transcription_enabled", True),
        patch.object(FEATURES, "transcription_task_enabled", True),
        patch.object(FEATURES, "has_any_model", return_value=True),
        patch("local_ai_hub.mcp_server.CLIENT") as mc,
    ):
        mc.post.return_value = {"success": True, "text": "hello world"}
        res = local_ai_task(action="transcribe", candidate="/recordings/meeting.mp3")
        assert res.get("success") is True
        transcribe_calls = [c for c in mc.post.call_args_list if "/api/task/transcribe" in str(c)]
        assert len(transcribe_calls) >= 1
        payload = transcribe_calls[0][0][1]
        assert payload.get("audio_path") == "/recordings/meeting.mp3"


@pytest.mark.parametrize("alias", ["audio_path", "path", "file"])
def test_transcribe_rejects_audio_path_aliases(alias):
    with pytest.raises(TypeError, match="unexpected keyword argument"):
        local_ai_task(action="transcribe", **{alias: "/recordings/meeting.mp3"})


# ---------------------------------------------------------------------------
# 4. complete_code: task= maps to prefix/context (not retired)
# ---------------------------------------------------------------------------

def test_complete_code_prompt_is_prefix():
    """complete_code sends prompt as prefix and candidate as suffix."""
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "completion": "    return x + y"}
        res = local_ai_task(action="complete_code", prompt="def add(x, y):\n", candidate="")
        assert res.get("success") is True, f"complete_code failed: {res}"
        comp_calls = [c for c in mc.post.call_args_list if "/api/complete" in str(c)]
        assert len(comp_calls) >= 1
        payload = comp_calls[0][0][1]
        assert payload.get("prefix") == "def add(x, y):\n"


# ---------------------------------------------------------------------------
# 5. callers arg error includes helpful suggestion
# ---------------------------------------------------------------------------

def test_callers_missing_query_gives_hint():
    """When agent calls callers without query, error should hint at query param."""
    with patch("local_ai_hub.mcp_server.CLIENT"):
        # Pass no query/symbol - should fail with hint
        res = _local_ai_repo_impl(action="callers", root="/repo")
        assert res.get("success") is False
        error_text = str(res.get("error", "")) + str(res.get("argument_help", ""))
        assert "query" in error_text or "symbol" in error_text, (
            f"Error should hint at query/symbol param: {res}"
        )


# ---------------------------------------------------------------------------
# 6. context_compile uses canonical paths
# ---------------------------------------------------------------------------

def test_context_compile_uses_canonical_paths():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {
            "success": True,
            "complete": True,
            "task_context": {"text": "compiled context", "complete": True, "success": True},
        }
        res = local_ai_coord(
            action="context_compile",
            task_id="task-123",
            root="/repo",
            paths=["src/foo.py", "src/bar.py"],
        )
        assert res.get("success") is True, f"context_compile with paths= failed: {res}"
        coord_calls = [c for c in mc.post.call_args_list if "/api/agent-state/context" in str(c)]
        assert len(coord_calls) >= 1
        payload = coord_calls[0][0][1]
        assert "src/foo.py" in payload.get("changed_paths", [])


# ---------------------------------------------------------------------------
# 7. review_diff accepts diff= string shortcut
# ---------------------------------------------------------------------------

def test_review_diff_accepts_diff_string():
    """Agents often want to review a diff string directly; diff= should be accepted."""
    diff_text = "--- a/foo.py\n+++ b/foo.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "findings": []}
        res = _local_ai_repo_impl(
            action="review_diff",
            root="/repo",
            diff=diff_text,
        )
        assert res.get("success") is True, f"review_diff should accept diff= string: {res}"
        rd_calls = [c for c in mc.post.call_args_list if "/api/review/diff" in str(c)]
        assert len(rd_calls) >= 1
        payload = rd_calls[0][0][1]
        # diff string should be forwarded as diff field
        assert payload.get("diff") == diff_text



# ===========================================================================
# PHASE 6 ERGONOMICS TESTS
# ===========================================================================

# ---------------------------------------------------------------------------
# 1. local_ai_task accepts code= and diff= for review
# ---------------------------------------------------------------------------

def test_task_review_uses_canonical_code():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "text": '{"verdict":"pass","findings":[]}'}
        res = local_ai_task(action="review", code="def foo(): pass")
        assert res.get("success") is True, f"review with code= failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/review" in str(c)]
        assert len(calls) >= 1
        assert calls[0][0][1].get("code") == "def foo(): pass"

        from local_ai_hub.mcp_server import operation_tool_input_schema
        assert "diff" not in operation_tool_input_schema("local_ai_task", FEATURES)["properties"]


# ---------------------------------------------------------------------------
# 2. local_ai_task accepts problem= and query= for reason
# ---------------------------------------------------------------------------

def test_task_reason_uses_canonical_problem():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "text": "analysis ok"}
        res = local_ai_task(action="reason", problem="Why does test X fail?")
        assert res.get("success") is True, f"reason with problem= failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/reason" in str(c)]
        assert len(calls) >= 1
        assert calls[0][0][1].get("problem") == "Why does test X fail?"

        from local_ai_hub.mcp_server import operation_tool_input_schema
        assert "query" not in operation_tool_input_schema("local_ai_task", FEATURES)["properties"]


# ---------------------------------------------------------------------------
# 3. local_ai_task accepts question= for second_opinion
# ---------------------------------------------------------------------------

def test_task_second_opinion_accepts_question():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "text": "verdict ok"}
        res = local_ai_task(action="second_opinion", question="Is this secure?", candidate="def login(): ...", model="qwen2.5-coder:7b", complexity="fast")
        assert res.get("success") is True, f"second_opinion with question= failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/second-opinion" in str(c)]
        assert len(calls) >= 1
        assert calls[0][0][1].get("question") == "Is this secure?"
        assert calls[0][0][1].get("candidate") == "def login(): ..."
        assert calls[0][0][1].get("model") == "qwen2.5-coder:7b"
        assert calls[0][0][1].get("complexity") == "fast"


# ---------------------------------------------------------------------------
# 4. local_ai_task accepts text= for compress
# ---------------------------------------------------------------------------

def test_task_compress_accepts_text():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc, \
         patch.object(FEATURES, "tasks", True), \
         patch.object(FEATURES, "has_any_model", return_value=True):
        mc.post.return_value = {"success": True, "text": "compressed"}
        res = local_ai_task(action="compress", text="Line 1\nLine 2\nLine 3")
        assert res.get("success") is True, f"compress with text= failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/compress" in str(c)]
        assert len(calls) >= 1
        assert calls[0][0][1].get("text") == "Line 1\nLine 2\nLine 3"


# ---------------------------------------------------------------------------
# 5. local_ai_task accepts query= for explore and delegate
# ---------------------------------------------------------------------------

def test_task_explore_uses_canonical_task():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "text": "exploration"}
        res = local_ai_task(action="explore", task="How does caching work?")
        assert res.get("success") is True, f"explore with query= failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/delegate" in str(c)]
        assert len(calls) >= 1
        assert calls[0][0][1].get("task") == "How does caching work?"


# ---------------------------------------------------------------------------
# 6. local_ai_artifact source reads require the explicit source action
# ---------------------------------------------------------------------------

def test_artifact_get_rejects_source_path(tmp_path):
    test_file = tmp_path / "app.py"
    test_file.write_text("def main(): pass\n", encoding="utf-8")
    with patch("local_ai_hub.mcp_server._workspace", str(tmp_path)):
        res = local_ai_artifact(action="get", path="app.py")
        assert res.get("success") is False
        assert "path is not valid" in res["error"]
        res = local_ai_artifact(action="get", artifact_id="artifact-1", line_start=2)
        assert res.get("success") is False
        assert "line_start is not valid" in res["error"]


# ---------------------------------------------------------------------------
# 7. local_ai_artifact uses artifact_id as its canonical identifier
# ---------------------------------------------------------------------------

def test_artifact_uses_artifact_id():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {
            "success": True,
            "artifact_id": "art-12345",
            "kind": "text",
            "text": "data",
            "offset": 0,
            "next_offset": None,
            "total_chars": 4,
            "sections": [],
        }
        res = local_ai_artifact(action="get", artifact_id="art-12345")
        assert res.get("success") is True, f"artifact with artifact_id= failed: {res}"
        assert res["text"] == "data"
        assert res["next_offset"] is None
        assert res.get("has_more") is not True
        calls = [c for c in mc.post.call_args_list if "/api/artifact/get" in str(c)]
        assert len(calls) >= 1
        assert calls[0][0][1].get("artifact_id") == "art-12345"


@pytest.mark.parametrize("text,next_offset", [
    ("", None),
    ("literal […truncated…]", None),
    ("příliš žluťoučký 🦊", 37),
])
def test_artifact_page_preserves_exact_text_and_source_cursor(text, next_offset):
    offset = 19
    raw = {
        "success": True, "artifact_id": "art-cursor", "kind": "text",
        "text": text, "offset": offset, "next_offset": next_offset,
        "total_chars": offset + len(text) + (5 if next_offset is not None else 0),
        "sections": [],
    }
    with patch("local_ai_hub.mcp_server.CLIENT") as client:
        client.post.return_value = raw
        result = local_ai_artifact(action="get", artifact_id="art-cursor", offset=offset)

    assert result["success"] is True
    assert result["text"] == text
    assert result["offset"] == offset
    assert result["next_offset"] == next_offset
    assert raw["text"] == text and raw["next_offset"] == next_offset


def test_artifact_page_budget_keeps_contiguous_text_through_eof(tmp_path):
    from local_ai_hub import mcp_server

    store = ArtifactStore(tmp_path / "artifacts")
    text = "příliš žluťoučký 🦊\n" * 12
    artifact_id = store.put(text, kind="text")
    cursor = 0
    pieces = []
    options = mcp_server._CURRENT_RESPONSE_OPTIONS.set({
        "tool": "local_ai_artifact", "action": "get", "max_response_tokens": 256,
        "response_profile": "compact",
    })
    try:
        for _ in range(len(text) + 1):
            raw = store.get(artifact_id, offset=cursor, max_chars=len(text))
            assert raw["next_offset"] is None
            result = mcp_server._compact(raw, "artifact")
            piece = result["text"]
            assert piece and text[cursor:cursor + len(piece)] == piece
            pieces.append(piece)
            if result["next_offset"] is None:
                assert cursor + len(piece) == len(text)
                assert result.get("has_more") is not True
                break
            assert result["next_offset"] == cursor + len(piece)
            assert result["partial"] is True and result["complete"] is False
            if "has_more" in result:
                assert result["has_more"] is True
            cursor = result["next_offset"]
        else:
            pytest.fail("artifact pagination did not reach EOF")
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(options)
    assert len(pieces) > 1
    assert "".join(pieces) == text


# ---------------------------------------------------------------------------
# 8. local_ai_coord uses canonical paths list
# ---------------------------------------------------------------------------

def test_coord_claim_uses_paths_list():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "lease_id": "lease_0123456789abcdef0123"}
        res = local_ai_coord(action="claim", root="/repo", paths=["src/main.py"], owner="agent")
        assert res.get("success") is True, f"claim with paths= failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/leases/claim_batch" in str(c)]
        assert len(calls) >= 1
        assert calls[0][0][1].get("paths") == ["src/main.py"]



# ---------------------------------------------------------------------------
# 9. local_ai_coord task_create requires the nested contract
# ---------------------------------------------------------------------------

def test_coord_task_create_rejects_flat_contract_aliases():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.coord.return_value = {"success": True, "task_id": "T1"}
        res = local_ai_coord(action="task_create", root="/repo", contract={
            "goal": "Fix memory leak", "acceptance_criteria": ["Leak no longer reproduces"],
        })
        assert res.get("success") is True, f"task_create with contract failed: {res}"
        assert mc.coord.call_count >= 1
        contract = mc.coord.call_args[1].get("contract", {})
        assert contract.get("goal") == "Fix memory leak"

        for name, value in (("goal", "Fix"), ("task", "Fix"), ("title", "Fix"),
                            ("description", "Fix"), ("acceptance_criteria", ["pass"]),
                            ("criteria", ["pass"]), ("criterion", "pass")):
            mc.reset_mock()
            rejected = local_ai_coord(action="task_create", root="/repo", **{name: value})
            assert rejected.get("success") is False, f"task_create accepted {name}="
            assert mc.coord.call_count == 0


# ---------------------------------------------------------------------------
# 10. local_ai_coord memory_record rejects content= and name=
# ---------------------------------------------------------------------------

def test_coord_memory_record_rejects_content_and_name():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        incomplete = local_ai_coord(
            action="memory_record",
            root=str(Path.cwd().resolve()),
            scope="repository",
            name="api_key_format",
            content="Starts with sk-",
        )
        aliased = local_ai_coord(
            action="memory_record",
            root=str(Path.cwd().resolve()),
            scope="repository",
            key="canonical-key",
            value="canonical-value",
            name="legacy-key",
            content="legacy-value",
        )
        assert incomplete.get("success") is False
        assert aliased.get("success") is False
        deletion = local_ai_coord(action="memory_delete", record_id="mem_fixture")
        promotion = local_ai_coord(action="memory_promote", record_id="mem_fixture")
        assert deletion.get("success") is False
        assert promotion.get("success") is False
        assert mc.coord.call_count == 0


def test_coord_memory_mutations_forward_only_canonical_arguments():
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True}) as post:
        root = str(Path.cwd().resolve())
        rejected = local_ai_coord(
            action="memory_record", root=root, scope="repository", key="test-key", value="value",
        )
        assert rejected.get("success") is False
        assert "/api/repo/knowledge/manage" in rejected["error"]
        assert not any(call.args[0] == "/api/agent-state/memory" for call in post.call_args_list)

        found = local_ai_coord(action="memory_find", root=root, kind="fact")
        assert found.get("success") is True
        memory_call = next(call for call in post.call_args_list if call.args[0] == "/api/agent-state/memory")
        assert memory_call.args[1]["action"] == "find"


# ---------------------------------------------------------------------------
# 11. local_ai_rag uses canonical docset and search actions
# ---------------------------------------------------------------------------

def test_rag_docset_search_uses_workspace_contract():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc, \
         patch.object(FEATURES, "rag", True):
        mc.post.return_value = {"success": True, "results": []}
        res = local_ai_rag(action="docset_search", workspace="developer_docs", query="architecture")
        assert res.get("success") is True, f"docset_search with workspace= failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/rag/docset/search" in str(c)]
        assert len(calls) >= 1
        assert calls[0][0][1].get("name") == "developer_docs"

        mc.reset_mock()
        res = local_ai_rag(action="search", root="C:\\fake_repo", query="how to run")
        assert res.get("success") is True, f"rag search failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/rag/search" in str(c)]
        assert len(calls) >= 1
        assert calls[0][0][1].get("query") == "how to run"


# ---------------------------------------------------------------------------
# 12. local_ai_repo rejects path aliases for single-file actions
# ---------------------------------------------------------------------------

def test_repo_rejects_file_and_changed_paths_aliases():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "tests": "def test_new(): pass"}
        res = _local_ai_repo_impl(action="generate_tests_for_diff", root="/repo", changed_paths=["src/logic.py"])
        assert res.get("success") is False
        assert "changed_paths" in res["error"]

        with pytest.raises(TypeError, match="unexpected keyword argument 'file'"):
            local_ai_repo(action="git_diff", root="/repo", file="src/model.py")


# ===========================================================================
# PHASE 7 ERGONOMICS TESTS
# ===========================================================================

# ---------------------------------------------------------------------------
# 1. local_ai_coord task_checkpoint requires the canonical nested payload
# ---------------------------------------------------------------------------

def test_coord_checkpoint_requires_canonical_nested_payload():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.coord.return_value = {"success": True, "task": {"task_id": "T1"}}
        res = local_ai_coord(
            action="task_checkpoint",
            task_id="T1",
            root="/repo",
            checkpoint={
                "phase": "build",
                "next_action": "run tests",
                "affected_paths": [],
                "evidence_ids": ["E100"],
                "blockers": ["PR pending"],
                "state_data": {},
            },
        )
        assert res.get("success") is True, f"task_checkpoint with nested payload failed: {res}"
        assert mc.coord.call_count == 1
        cp = mc.coord.call_args[1].get("checkpoint", {})
        assert cp.get("next_action") == "run tests"
        assert cp.get("blockers") == ["PR pending"]
        assert cp.get("evidence_ids") == ["E100"]


# ---------------------------------------------------------------------------
# 2. local_ai_coord uses task_id for task_get
# ---------------------------------------------------------------------------

def test_coord_task_get_uses_task_id():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.coord.return_value = {"success": True, "task": {"task_id": "T-456"}}
        res = local_ai_coord(action="task_get", root="/repo", task_id="T-456")
        assert res.get("success") is True, f"task_get with task_id= failed: {res}"
        assert mc.coord.call_count >= 1
        assert mc.coord.call_args[1].get("task_id") == "T-456"


# ---------------------------------------------------------------------------
# 3. local_ai_coord uses reason for task_complete
# ---------------------------------------------------------------------------

def test_coord_task_complete_uses_reason():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.coord.return_value = {"success": True, "task": {"task_id": "T1", "status": "completed"}}
        res = local_ai_coord(action="task_complete", root="/repo", task_id="T1", reason="All tests passed")
        assert res.get("success") is True, f"task_complete with reason= failed: {res}"
        assert mc.coord.call_count >= 1
        assert mc.coord.call_args[1].get("reason") == "All tests passed"


# ---------------------------------------------------------------------------
# 4. local_ai_coord uses timeout for wait_for_event
# ---------------------------------------------------------------------------

def test_coord_wait_for_event_uses_timeout():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.coord.return_value = {"success": True, "event": None}
        res = local_ai_coord(action="wait_for_event", root="/repo", topic="deploy", timeout=45.0)
        assert res.get("success") is True, f"wait_for_event with timeout= failed: {res}"
        assert mc.coord.call_count >= 1
        assert mc.coord.call_args[1].get("timeout") == 45.0


# ---------------------------------------------------------------------------
# 6. local_ai_artifact source reads use root=
# ---------------------------------------------------------------------------

def test_artifact_source_accepts_root(tmp_path):
    sub = tmp_path / "subrepo"
    sub.mkdir()
    f = sub / "test.py"
    f.write_text("print('hello')\n", encoding="utf-8")
    res = local_ai_artifact(action="source", root=str(sub), path="test.py")
    assert res.get("success") is True, f"artifact with root= failed: {res}"
    assert "hello" in res.get("text", "")


# ---------------------------------------------------------------------------
# 7. local_ai_repo structural_search uses query
# ---------------------------------------------------------------------------

def test_repo_structural_search_uses_query(tmp_path):
    from local_ai_hub.structural_search import search_structurally

    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = search_structurally(
            str(tmp_path), "console.log($A)", is_symlink_or_reparse_point=lambda p: p.is_symlink(),
        )
        res = local_ai_repo(action="structural_search", root=str(tmp_path), query="console.log($A)")
        assert res.get("success") is True, f"structural_search with query failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/repo/structural_search" in str(c)]
        assert len(calls) >= 1
        assert calls[0][0][1].get("pattern") == "console.log($A)"


# ---------------------------------------------------------------------------
# 8. local_ai_repo batch_replace requires the canonical edits list
# ---------------------------------------------------------------------------

def test_repo_batch_replace_accepts_edits_list():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc, \
         patch.object(FEATURES, "batch_replacement", True):
        mc.post.return_value = {"success": True, "applied": 1}
        res = local_ai_repo(action="batch_replace", root="/repo", edits=[{"path": "app.py", "old": "old_val", "new": "new_val"}])
        assert res.get("success") is True, f"batch_replace with edits failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/code/batch_replace" in str(c)]
        assert len(calls) >= 1
        edits = calls[0][0][1].get("edits", [])
        assert len(edits) == 1
        assert edits[0]["old"] == "old_val"
        assert edits[0]["new"] == "new_val"


# ---------------------------------------------------------------------------
# 9. local_ai_repo git_status path filtering
# ---------------------------------------------------------------------------

def test_repo_git_status_path_filtering():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.get.return_value = {
            "success": True,
            "branch": "master",
            "clean": False,
            "files": ["src/app.py", "src/util.py", "docs/guide.md"],
        }
        # Path filter for src/
        res = _local_ai_repo_impl(action="git_status", root="/repo", path="src/")
        assert res.get("success") is True
        assert len(res.get("files", [])) == 2
        assert "docs/guide.md" not in res.get("files", [])
        assert res.get("clean") is False

        # Path filter for tests/ (should be clean)
        res_empty = _local_ai_repo_impl(action="git_status", root="/repo", path="tests/")
        assert res_empty.get("success") is True
        assert len(res_empty.get("files", [])) == 0
        assert res_empty.get("clean") is True


# ---------------------------------------------------------------------------
# 10. local_ai_rag accepts text= for search and ingest_document
# ---------------------------------------------------------------------------

def test_rag_search_and_ingest_use_canonical_query_and_content():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc, \
         patch.object(FEATURES, "rag", True):
        mc.post.return_value = {"success": True, "results": []}
        res = local_ai_rag(action="search", root="C:\\fake_repo", query="authentication flow")
        assert res.get("success") is True, f"rag search with query= failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/rag/search" in str(c)]
        assert len(calls) >= 1
        assert calls[0][0][1].get("query") == "authentication flow"

        mc.reset_mock()
        mc.post.return_value = {"success": True, "doc_id": "D1"}
        res2 = local_ai_rag(action="ingest_document", root="C:\\fake_repo", content="full doc content")
        assert res2.get("success") is True, f"rag ingest with content= failed: {res2}"
        calls2 = [c for c in mc.post.call_args_list if "/api/rag/ingest_document" in str(c)]
        assert len(calls2) >= 1
        assert calls2[0][0][1].get("content") == "full doc content"


# ---------------------------------------------------------------------------
# 11. local_ai_task uses the canonical reason action
# ---------------------------------------------------------------------------

def test_task_reason_uses_canonical_action():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "text": "I can help with that"}
        res = local_ai_task(action="reason", problem="how to configure routing?")
        assert res.get("success") is True, f"local_ai_task with action='reason' failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/reason" in str(c)]
        assert len(calls) >= 1
        assert calls[0][0][1].get("problem") == "how to configure routing?"


# ---------------------------------------------------------------------------
# 12. local_ai_coord record_native_receipt accepts summary=
# ---------------------------------------------------------------------------

def test_coord_record_native_receipt_rejects_untrusted_summary():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "verified": True}
        res = local_ai_coord(
            action="record_native_receipt",
            root="/repo",
            task_id="T1",
            criterion="C1",
            command="pytest",
            summary="All 10 passed",
        )
        assert res.get("success") is False, res
        assert "command_id" in str(res)
        assert all(call.args[0] == "/api/telemetry/tool-accounting" for call in mc.post.call_args_list)


# ===========================================================================
# Phase 8: Agent Ergonomics & Resilience Tests
# ===========================================================================

# ---------------------------------------------------------------------------
# 1. local_ai_status exposes only its compact detail selector
# ---------------------------------------------------------------------------

def test_status_rejects_repository_scope_arguments():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        with pytest.raises(TypeError):
            local_ai_status(root="C:\\fake_repo")
        mc.get.assert_not_called()


# ---------------------------------------------------------------------------
# 2. local_ai_status rejects the retired action selector
# ---------------------------------------------------------------------------

def test_status_rejects_action_aliases():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        with pytest.raises(TypeError):
            local_ai_status(action="health")
        mc.get.assert_not_called()


# ---------------------------------------------------------------------------
# 3. local_ai_work uses canonical work_id and task inputs
# ---------------------------------------------------------------------------

def test_work_uses_canonical_work_id_and_task_on_cpu_without_qualification():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc, patch.object(FEATURES, "work_orchestrator", True), patch.object(FEATURES, "bounded_work_enabled", True), patch.object(FEATURES, "hardware_profile", "cpu"), patch.object(FEATURES, "bounded_work_tier", False, create=True), patch.object(FEATURES, "bounded_work_qualified", False, create=True):
        mc.post.return_value = {"success": True, "work_id": "W-123", "status": "running"}
        res_get = local_ai_work(action="get", work_id="W-123")
        assert res_get.get("success") is True, f"work get with work_id= failed: {res_get}"
        calls = [c for c in mc.post.call_args_list if "/api/work-orders" in str(c)]
        assert len(calls) >= 1
        assert calls[-1][0][1].get("work_id") == "W-123"

        # Submit with the canonical task field.
        mc.post.return_value = {"success": True, "work_id": "W-124"}
        res_sub = local_ai_work(action="submit", task="Build parser", acceptance_criteria=["All tests pass"])
        assert res_sub.get("success") is True
        work_calls = [c for c in mc.post.call_args_list if "/api/work-orders" in str(c)]
        payload = work_calls[-1][0][1]
        assert payload.get("task") == "Build parser"
        assert payload.get("acceptance_criteria") == ["All tests pass"]


# ---------------------------------------------------------------------------
# 4. local_ai_coord task_create canonical contract and flat-alias rejection
# ---------------------------------------------------------------------------

def test_coord_task_create_contract_rejects_flat_criterion_alias():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.coord.return_value = {"success": True, "task_id": "T-99"}
        # Acceptance criteria live inside the canonical contract object.
        res = local_ai_coord(action="task_create", root="/repo", contract={"goal": "Fix bug", "acceptance_criteria": ["pytest passes"]})
        assert res.get("success") is True, f"task_create with contract failed: {res}"
        contract = mc.coord.call_args[1].get("contract", {})
        assert contract.get("acceptance_criteria") == ["pytest passes"]

        # A flat singular criterion is rejected.
        mc.reset_mock()
        res2 = local_ai_coord(action="task_create", root="/repo", contract={"goal": "Fix bug 2"}, criterion="mypy passes")
        assert res2.get("success") is False
        assert res2["status_code"] == 400
        assert res2["error"] == "criterion is not valid for action='task_create'"
        assert mc.coord.call_count == 0


# ---------------------------------------------------------------------------
# 5. local_ai_coord task_checkpoint requires nested checkpoint
# ---------------------------------------------------------------------------

def test_coord_checkpoint_requires_nested_checkpoint():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.coord.return_value = {"success": True, "task": {"task_id": "T-1"}}
        with pytest.raises(TypeError, match="unexpected keyword argument 'notes'"):
            local_ai_coord(
                action="task_checkpoint", task_id="T-1", root="/repo",
                notes="Refactored internal state",
            )
        res_ok = local_ai_coord(
            action="task_checkpoint",
            task_id="T-1",
            root="/repo",
            checkpoint={
                "phase": "implementation",
                "next_action": "Refactored internal state",
                "affected_paths": ["src/main.py"],
                "evidence_ids": [],
                "blockers": [],
                "state_data": {"step": 2},
            },
        )
        assert res_ok.get("success") is True, f"checkpoint with canonical fields failed: {res_ok}"
        cp = mc.coord.call_args[1].get("checkpoint", {})
        assert cp.get("next_action") == "Refactored internal state"
        assert cp.get("state_data") == {"step": 2}


# ---------------------------------------------------------------------------
# 6. local_ai_coord semaphore_acquire uses name
# ---------------------------------------------------------------------------

def test_coord_semaphore_uses_name():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.coord.return_value = {"success": True, "acquired": True}
        res = local_ai_coord(action="semaphore_acquire", root="/repo", name="gpu_lock")
        assert res.get("success") is True, f"semaphore_acquire with name= failed: {res}"
        kwargs = mc.coord.call_args[1]
        assert kwargs.get("name") == "gpu_lock"


# ---------------------------------------------------------------------------
# 7. local_ai_coord task_list uses status
# ---------------------------------------------------------------------------

def test_coord_task_list_uses_status():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.coord.return_value = {"success": True, "tasks": []}
        res = local_ai_coord(action="task_list", root="/repo", status="active")
        assert res.get("success") is True, f"task_list with state= failed: {res}"
        kwargs = mc.coord.call_args[1]
        assert kwargs.get("status") == "active"


# ---------------------------------------------------------------------------
# 8. unknown local_ai_task actions stay unavailable
# ---------------------------------------------------------------------------

def test_task_unknown_action_is_rejected_without_dispatch():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        res = local_ai_task(action="not_a_real_action")
        assert res.get("success") is False
        assert "unknown" in res.get("error", "").lower()
        assert all(call.args[0] == "/api/telemetry/tool-accounting" for call in mc.post.call_args_list)


# ---------------------------------------------------------------------------
# 9. local_ai_task uses the canonical review action
# ---------------------------------------------------------------------------

def test_task_review_uses_canonical_action():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "text": '{"verdict":"pass","findings":[]}'}
        res = local_ai_task(action="review", code="def test(): pass")
        assert res.get("success") is True, f"review failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/review" in str(c)]
        assert len(calls) >= 1


# ---------------------------------------------------------------------------
# 10. local_ai_repo canonical symbol navigation actions
# ---------------------------------------------------------------------------

def test_repo_symbol_navigation_uses_canonical_actions():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc:
        mc.post.return_value = {"success": True, "path": "src/app.py", "line": 10}
        res_def = _local_ai_repo_impl(action="declaration", root="/repo", query="User")
        assert res_def.get("success") is True
        calls = [c for c in mc.post.call_args_list if "/api/code/declaration" in str(c)]
        assert len(calls) >= 1

        mc.post.return_value = {"success": True, "callers": []}
        res_ref = _local_ai_repo_impl(action="callers", root="/repo", query="User")
        assert res_ref.get("success") is True
        calls = [c for c in mc.post.call_args_list if "/api/repo/callers" in str(c)]
        assert len(calls) >= 1

        mc.post.return_value = {"success": True, "symbols": []}
        res_sym = _local_ai_repo_impl(action="code_index", root="/repo", query="User")
        assert res_sym.get("success") is True
        calls = [c for c in mc.post.call_args_list if "/api/repo/code-index" in str(c)]
        assert len(calls) >= 1


# ---------------------------------------------------------------------------
# 11. local_ai_rag ingest_diagram uses image_path
# ---------------------------------------------------------------------------

def test_rag_ingest_diagram_uses_image_path_contract(tmp_path):
    with patch("local_ai_hub.mcp_server.CLIENT") as mc,          patch.object(FEATURES, "rag", True):
        mc.post.return_value = {"success": True, "diagram_id": "D1"}
        res = local_ai_rag(action="ingest_diagram", root=str(tmp_path), image_path="architecture.png")
        assert res.get("success") is True, f"ingest_diagram with image_path= failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/rag/ingest_diagram" in str(c)]
        assert len(calls) >= 1
        assert calls[-1][0][1].get("image_path") == "architecture.png"
        assert Path(calls[-1][0][1]["root"]) == tmp_path.resolve()


# ---------------------------------------------------------------------------
# 12. local_ai_rag canonical ingestion and docset actions
# ---------------------------------------------------------------------------

def test_rag_canonical_ingestion_and_docset_actions():
    with patch("local_ai_hub.mcp_server.CLIENT") as mc,          patch.object(FEATURES, "rag", True):
        # Canonical document ingestion.
        mc.post.return_value = {"success": True, "document_id": "DOC1"}
        res = local_ai_rag(action="ingest_document", root="C:\\fake_repo", content="# My Doc")
        assert res.get("success") is True, f"rag action=ingest_document failed: {res}"
        calls = [c for c in mc.post.call_args_list if "/api/rag/ingest_document" in str(c)]
        assert len(calls) >= 1

        # Canonical named docset search.
        mc.post.return_value = {"success": True, "results": []}
        res2 = local_ai_rag(action="docset_search", workspace="engineering-guides", root="C:\\fake_repo", query="setup guide")
        assert res2.get("success") is True, f"rag action=docset_search failed: {res2}"
        calls = [c for c in mc.post.call_args_list if "/api/rag/docset/search" in str(c)]
        assert len(calls) >= 1
