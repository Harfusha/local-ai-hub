from __future__ import annotations

import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import threading
import traceback

# Run the focused regression batch without importing an operator configuration
# during collection. This changes only this test runner's inherited environment.
if __name__ == "__main__":
    import os
    import tempfile

    with tempfile.TemporaryDirectory(prefix="mcp-memory-wire-regressions-") as directory:
        config = Path(directory) / "config.toml"
        config.write_text(
            '[local_ai_hub]\nconfig_schema_version = 1\n\n'
            '[server]\nport=9\nauto_start_ollama=true\nstate_dir='
            + json.dumps((Path(directory) / "state").as_posix())
            + '\n[hardware]\nprofile="cpu"\nauto_tune=false\n'
              '[ollama]\nenabled=false\n[llama_cpp]\nmode="off"\n', encoding="utf-8")
        os.environ["LOCAL_AI_CONFIG"] = str(config)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        from local_ai_hub import mcp_server as isolated_mcp

        isolated_mcp.CLIENT.auto_start = False
        isolated_mcp._ACCOUNTING_REPORTER.record = lambda event: None
        import pytest

        raise SystemExit(pytest.main(sys.argv[1:]))

import anyio
from jsonschema import Draft202012Validator
from mcp import ClientSession
import mcp.client.stdio as stdio
import pytest


def _task_contract_payload(goal: str) -> dict[str, object]:
    return {
        "goal": goal,
        "acceptance_criteria": ["memory context"],
        "slo_profile": {"verified_execution": {"version": 1, "units": {
            "memory context": {"evidence_type": "test"},
        }}},
    }

from local_ai_hub.operation_contracts import validate_operation_output
from local_ai_hub.task_memory_wire import task_memory_original_tokens, task_memory_projection
from local_ai_hub.token_accounting import json_tokens


ROOT = Path(__file__).resolve().parents[1]
TASK_ID = "task-wire-000000000001"
INSTRUCTION = (
    "Memory is advisory. In the next checkpoint set state_data.memory_audit to "
    "{used_ids:[IDs actually used]} or {used_ids:[],not_used_reason:'reason'}. "
    "For volatile IDs add current-source checks under source_checks. "
    "Verify volatile facts against current source before relying on them."
)


def _request_diagnostics(calls, index: int, request: dict) -> str:
    return json.dumps({
        "result_index": index,
        "action": request.get("action"),
        "calls": list(calls),
        "handler_errors": list(getattr(calls, "handler_errors", ())),
    }, default=str)


class _CapturedCalls(list):
    handler_errors: list[str]


def _memory(repository_id: str, *, root: str):
    # This is a wire snapshot: record provenance is sanitized before delivery.
    return {
        "schema_version": 2,
        "context": {
            "root": root, "coordination_id": repository_id, "task_id": TASK_ID,
            "session_id": "session-wire", "clone_id": "clone-wire",
            "worktree_id": "worktree-wire", "branch": "test",
        },
        "instruction": INSTRUCTION,
        "items": [
            {"id": "M00000000000000000000000000000001", "origin": "memory_store",
             "content": "Use the lease owner and preserve dirty source changes.",
             "source": "human_instruction", "scope": "repository", "scope_id": repository_id,
             "status": "confirmed", "version": "17",
             "validity": {"created_at": 1791763200.0, "updated_at": 1791849600.0,
                          "expires_at": 4102444800.0},
             "confidence": 1.0, "volatile": False,
             "provenance": {"repository_revision": "abc123", "evidence_ids": ["E" + "a" * 20]},
             "estimated_tokens": 15},
            {"id": "M00000000000000000000000000000002", "origin": "memory_store",
             "content": "Check the current package bytes before adopting older release evidence.",
             "source": "source_receipt", "scope": "task", "scope_id": TASK_ID,
             "status": "confirmed", "version": "3",
             "validity": {"created_at": 1791763200.0, "updated_at": 1791849600.0,
                          "expires_at": None},
             "confidence": 0.9, "volatile": True, "provenance": {}, "estimated_tokens": 18},
        ], "warnings": [], "estimated_tokens": 75,
    }


def _round_trip(tmp_path, requests, monkeypatch, *, real_store=False, return_store=False,
                detailed_diagnostics=False):
    repo = tmp_path / "repository"
    repo.mkdir()
    if real_store:
        control = repo / ".local-ai-hub"
        control.mkdir()
        (control / ".gitignore").write_text("local/\n", encoding="utf-8")
        (control / "project.json").write_text(json.dumps({
            "schema_version": 1,
            "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
            "mode": "shared",
        }), encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "init", "--quiet"], check=True, timeout=15)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@example.invalid", "add", ".local-ai-hub"],
                       check=True, timeout=15)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "bootstrap"],
                       check=True, timeout=15)
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    from local_ai_hub.project_identity import project_scope_id
    repository_id = project_scope_id(repo)
=======
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-master-publish
    from local_ai_hub.project_config import resolve_project_context
    repository_id = resolve_project_context(repo, tmp_path).coordination_id
>>>>>>> codex/pr9-v4-clean-publish
    expected = _memory(repository_id, root=str(repo))
    calls = _CapturedCalls()
    calls.handler_errors = []
    current_audit = None
    tasks = None
    if real_store:
        from dataclasses import replace
        from local_ai_hub.agent_context import ContextCompiler
        from local_ai_hub.agent_events import AgentStateStore
        from local_ai_hub.agent_identity import AgentScope, ScopeContext
        from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStatus, MemoryStore
        from local_ai_hub.agent_tasks import CompletionGateError, GoalContract, TaskCheckpoint, TaskStore
        from local_ai_hub import trace_context

        state_store = AgentStateStore(tmp_path / "real-agent-state.sqlite3")
        tasks = TaskStore(state_store)
        memory_store = MemoryStore(state_store)
<<<<<<< HEAD
<<<<<<< HEAD
=======
        task_contract = GoalContract(
            goal="Verify renderer cache theme revision",
            acceptance_criteria=("Verify current theme revision is used",),
        )
        tasks.create(
            task_contract,
            ScopeContext(repository_id=repository_id, task_id=TASK_ID,
                         session_id="session-wire", clone_id="clone-wire",
                         worktree_id="worktree-wire", branch="test"),
            task_id=TASK_ID, repo_root=str(repo), actor="wire-owner",
        )
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
        record = replace(MemoryRecord.create(
            kind=MemoryKind.FACT, scope=AgentScope.TASK, scope_id=TASK_ID,
            key="renderer cache", value="Renderer cache uses the current theme revision",
            source="human_instruction", status=MemoryStatus.CONFIRMED,
            provenance={"root": str(repo), "repository_id": repository_id,
                        "task_id": TASK_ID, "version": "v1"},
        ), record_id="mem_store_wire")
<<<<<<< HEAD
<<<<<<< HEAD
        memory_store.record(record, actor="user")
=======
        persisted_record = memory_store.record(record, actor="user")
        calls.memory_id = persisted_record.record_id
        for request in requests:
            audit = ((request.get("checkpoint") or {}).get("state_data") or {}).get("memory_audit")
            if isinstance(audit, dict) and audit.get("used_ids") == ["mem_store_wire"]:
                audit["used_ids"] = [calls.memory_id]
>>>>>>> codex/pr9-v4-snapshot
=======
        memory_store.record(record, actor="user")
>>>>>>> codex/pr9-v4-clean-publish
        tasks.set_memory_adoption(memory_store=memory_store,
            context_compiler=ContextCompiler(state_store, task_store=tasks, memory_store=memory_store))

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            nonlocal current_audit
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            request_id = self.headers.get("X-LocalAI-Request-ID", "")
            calls.append({"path": self.path, "body": body, "request_id": request_id})
            if (body.get("checkpoint") or {}).get("next_action") == "large error test":
                encoded = json.dumps({
                    "success": False, "status_code": 413, "terminal": True, "retryable": False,
                    "error": "checkpoint response budget rejected " * 1200,
                    "mutation_applied": False, "operation_not_started": True,
                    "request_id": request_id,
                }).encode()
                self.send_response(413)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
                return
            if tasks is not None:
                token = trace_context.set_context(
                    request_id=request_id, trace_id=request_id)
                try:
                    action = body["action"]
                    if action == "create":
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-master-publish
                        task = tasks.create(GoalContract(goal="Verify renderer cache theme revision"),
=======
                        task = tasks.create(GoalContract.from_dict(body["contract"]),
>>>>>>> codex/pr9-v4-completion
                            ScopeContext(repository_id=repository_id, task_id=TASK_ID,
                                         session_id="session-wire", clone_id="clone-wire",
                                         worktree_id="worktree-wire", branch="test"), task_id=TASK_ID,
=======
                        task = tasks.create(GoalContract(**_task_contract_payload("Verify renderer cache theme revision")),
                            ScopeContext(repository_id=repository_id, task_id=TASK_ID), task_id=TASK_ID,
<<<<<<< HEAD
>>>>>>> origin/feat/verified-execution-engine
=======
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
=======
>>>>>>> codex/pr9-v4-master-publish
                        task = tasks.create(GoalContract.from_dict(body["contract"]),
                            ScopeContext(repository_id=repository_id, task_id=TASK_ID,
                                         session_id="session-wire", clone_id="clone-wire",
                                         worktree_id="worktree-wire", branch="test"), task_id=TASK_ID,
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> 4ff358ec (feat(agent-os): enforce git-first business contracts)
>>>>>>> codex/pr9-v4-master-publish
                            repo_root=str(repo), actor="wire-owner")
                    elif action == "checkpoint":
                        try:
                            task = tasks.checkpoint(
                                TASK_ID, TaskCheckpoint.from_dict(body["checkpoint"]),
                                response_budget_tokens=body.get("response_budget_tokens"),
                                actor="wire-owner")
                        except (ValueError, CompletionGateError) as exc:
                            from local_ai_hub.agent_tasks import CheckpointResponseBudgetError
                            if isinstance(exc, CheckpointResponseBudgetError):
                                status = 413
                                payload = {
                                    "success": False, "error": str(exc), "status_code": status,
                                    "terminal": True, "retryable": False,
                                    "mutation_applied": False, "operation_not_started": True,
                                    "request_id": request_id,
                                    "response_budget": {"requested_tokens": exc.requested_tokens,
                                                        "required_tokens": exc.required_tokens,
                                                        "unit": "estimated_tokens"},
                                }
                            else:
                                status = 400
                                payload = {"success": False, "error": str(exc), "status_code": status,
                                           "request_id": request_id,
                                           "terminal": True, "retryable": False}
                            encoded = json.dumps(payload).encode()
                            self.send_response(status)
                            self.send_header("Content-Type", "application/json")
                            self.send_header("Content-Length", str(len(encoded)))
                            self.end_headers()
                            self.wfile.write(encoded)
                            return
                    elif action == "resume":
                        task = tasks.resume(
                            TASK_ID, actor="wire-owner", idempotency_key=f"wire-resume:{request_id}"
                        )
                    else:
                        task = tasks.get(TASK_ID)
                    encoded = json.dumps({"success": True, "task": task.to_dict(),
                                          "request_id": request_id}).encode()
                finally:
                    trace_context.reset_context(token)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
                return
            if body["action"] == "checkpoint":
                current_audit = copy.deepcopy(body["checkpoint"]["state_data"]["memory_audit"])
            elif body["action"] == "resume":
                current_audit = None
            payload = {
                "success": True, "context_id": "memory-context-17", "request_id": request_id,
                "task": {"task_id": TASK_ID, "status": "running", "owner": "wire-owner",
                         "context": {"task_id": TASK_ID, "clone_id": "clone-wire",
                                     "session_id": "session-wire", "repository_id": repository_id,
                                     "worktree_id": "worktree-wire", "branch": "test",
                                     "user_blob": "private context blob " * 4000},
                         "created_at": 1791763200.0, "updated_at": 1791849600.0 + len(calls),
                         "contract": {"goal": "private goal " * 4000},
                         "checkpoint": {"phase": "implement", "state_data": {
                             "memory_context": copy.deepcopy(expected),
                             "memory_audit": copy.deepcopy(current_audit),
                             "memory_audit_history": ["private history " * 4000],
                             "raw_debug": "private checkpoint debug " * 4000}}},
                "raw_model_output": "private model trace " * 4000,
            }
            if body.get("reason") == "failure":
                payload.update(success=False, error="Task is cancelled", status_code=409,
                               terminal=True, retryable=False)
            if body.get("reason") == "unchanged":
                payload["task"]["updated_at"] = 1791849600.0
            encoded = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *args):
            pass

    class _DiagnosticHTTPServer(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            calls.handler_errors.append(traceback.format_exc())

    http = _DiagnosticHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    config = tmp_path / "config.toml"
    from tools.state_migrations import run_state_migrations

    state_dir = tmp_path / "state"
    run_state_migrations(state_dir)
    config.write_text(
        f"[local_ai_hub]\nconfig_schema_version=1\n\n[server]\nport={http.server_port}\nauto_start_ollama=false\nstate_dir="
        + json.dumps(state_dir.as_posix())
        + '\n[hardware]\nprofile="cpu"\nauto_tune=false\n'
          '[ollama]\nenabled=false\n[llama_cpp]\nmode="off"\n'
        + f'[telemetry]\nmode="{"full" if detailed_diagnostics else "minimal"}"\n'
        + f'[agent_output]\ndetailed_diagnostics={str(detailed_diagnostics).lower()}\n'
        + '[mcp.response_budget.tool_tokens]\nlocal_ai_coord=3200\n', encoding="utf-8")
    bootstrap = (
        "import sys; sys.path.insert(0,sys.argv[1]); "
        "import local_ai_hub.mcp_server as server; server.CLIENT.auto_start=False; "
        "server._ACCOUNTING_REPORTER.record=lambda event:None; server.main()"
    )
    params = stdio.StdioServerParameters(command=sys.executable,
        args=["-B", "-c", bootstrap, str(ROOT / "src")], cwd=tmp_path,
        env={"LOCAL_AI_CONFIG": str(config)})
    children = []
    spawn = stdio._create_platform_compatible_process

    async def capture(*args, **kwargs):
        with anyio.CancelScope(shield=True):
            child = await spawn(*args, **kwargs)
            children.append(child)
        return child

    monkeypatch.setattr(stdio, "_create_platform_compatible_process", capture)

    async def run():
        results = []
        try:
            with (tmp_path / "stderr.log").open("w", encoding="utf-8") as errlog:
                async with stdio.stdio_client(params, errlog=errlog) as (read, write):
                    async with ClientSession(read, write) as session:
                        with anyio.fail_after(20):
                            await session.initialize()
                            listed = await session.list_tools()
                            for arguments in requests:
                                results.append(await session.call_tool("local_ai_coord", {
                                    "root": str(repo), "task_id": TASK_ID, **arguments}))
            return listed, results
        finally:
            with anyio.CancelScope(shield=True):
                for child in children:
                    if child.returncode is None:
                        await stdio._terminate_process_tree(child, timeout_seconds=2)

    try:
        listed, results = anyio.run(run)
    finally:
        http.shutdown()
        thread.join(timeout=2)
        http.server_close()
    assert not thread.is_alive()
    assert len(children) == 1 and children[0].returncode == 0
    tool = next(tool for tool in listed.tools if tool.name == "local_ai_coord")
    Draft202012Validator.check_schema(tool.inputSchema)
    Draft202012Validator.check_schema(tool.outputSchema)
    for index, (request, result) in enumerate(zip(requests, results, strict=True)):
        payload = result.structuredContent
        assert isinstance(payload, dict), result
        Draft202012Validator(tool.outputSchema).validate(payload)
        assert validate_operation_output("local_ai_coord", request["action"], payload) is None
        wire_tokens = json_tokens(result.model_dump(mode="json", by_alias=True, exclude_none=True))
        requested = request.get("max_response_tokens", 3200)
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        if requested >= 128:
            assert wire_tokens <= requested
<<<<<<< HEAD
<<<<<<< HEAD
=======
        if "request_id" in payload:
            assert isinstance(payload["request_id"], str) and payload["request_id"]
        assert payload["response_budget"]["requested_tokens"] == requested
        if requested >= 128:
            assert payload["response_budget"]["returned_tokens"] <= requested
        else:
            assert payload["response_budget"]["minimum_tokens"] == 128
>>>>>>> origin/feat/git-change-intelligence
        if detailed_diagnostics:
            assert payload["response_budget"]["returned_tokens"] == wire_tokens
        else:
<<<<<<< HEAD
            assert "token_efficiency" not in payload
<<<<<<< HEAD
            assert "reused" not in payload
=======
        if payload.get("success") is True:
            assert payload["request_id"] == calls[index]["request_id"]
            assert payload["response_budget"]["returned_tokens"] <= requested
        if detailed_diagnostics:
            assert payload["response_budget"]["returned_tokens"] == wire_tokens
        else:
            assert not {"token_efficiency", "reused"}.intersection(payload)
>>>>>>> codex/pr9-v4-snapshot
=======
        if requested >= 128:
            assert wire_tokens <= requested
        if payload.get("success") is True:
            assert payload["request_id"] == calls[index]["request_id"]
            assert payload["response_budget"]["returned_tokens"] <= requested
        if detailed_diagnostics:
            assert payload["response_budget"]["returned_tokens"] == wire_tokens
        else:
            assert not {"token_efficiency", "reused"}.intersection(payload)
>>>>>>> codex/pr9-v4-completion
            if payload.get("success") is True:
                assert isinstance(payload.get("request_id"), str)
            if requested >= 128 and "requested_tokens" in payload["response_budget"]:
                assert payload["response_budget"]["requested_tokens"] == requested
            if requested >= 128:
                assert payload["response_budget"]["returned_tokens"] <= requested
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> origin/feat/git-change-intelligence
=======
            assert payload["response_budget"]["returned_tokens"] == wire_tokens
            assert "original_tokens" not in payload["response_budget"]
            assert "token_efficiency" not in payload
>>>>>>> origin/feat/verified-execution-engine
=======
>>>>>>> codex/pr9-v4-snapshot
=======
        assert wire_tokens <= requested
        if payload.get("success") is True:
            assert payload["request_id"] == calls[index]["request_id"]
            assert payload["response_budget"]["returned_tokens"] <= requested
        if detailed_diagnostics:
            assert payload["response_budget"]["returned_tokens"] == wire_tokens
        else:
            assert not {"token_efficiency", "reused"}.intersection(payload)
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
        assert wire_tokens <= requested
        if payload.get("success") is True:
            assert payload["request_id"] == calls[index]["request_id"]
            assert payload["response_budget"]["returned_tokens"] <= requested
        if detailed_diagnostics:
            assert payload["response_budget"]["returned_tokens"] == wire_tokens
        else:
            assert not {"token_efficiency", "reused"}.intersection(payload)
>>>>>>> codex/pr9-v4-master-publish
    if return_store:
        return expected, calls, results, tasks
    return expected, calls, results


def test_real_store_create_checkpoint_get_and_resume_deliver_memories_over_stdio(tmp_path, monkeypatch):
    audit = {"used_ids": ["mem_store_wire"]}
    requests = [
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        {"action": "task_create", "contract": _task_contract_payload("Verify renderer cache theme revision")},
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
        {"action": "task_resume"},
>>>>>>> codex/pr9-v4-snapshot
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-clean-publish
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-completion
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-master-publish
        {"action": "task_checkpoint", "checkpoint": {
            "phase": "edit", "next_action": "verify renderer cache theme revision",
            "affected_paths": [], "evidence_ids": [], "blockers": [],
            "state_data": {"memory_audit": audit},
        }},
        {"action": "task_get"},
        {"action": "task_resume"},
    ]
    _, calls, results = _round_trip(tmp_path, requests, monkeypatch, real_store=True)
    delivered = []
    for index, (request, result) in enumerate(zip(requests, results)):
        payload = result.structuredContent
        assert payload["success"] is True, json.dumps({
            "payload": payload,
            "diagnostics": _request_diagnostics(calls, index, request),
        })
<<<<<<< HEAD
        context = payload["task"]["checkpoint"]["state_data"]["memory_context"]
        if not context["items"]:
            assert context["warnings"] == [{"code": "memory_lookup_deadline_exceeded"}], request["action"]
            continue
        delivered.append(request["action"])
        assert [item["id"] for item in context["items"]] == ["mem_store_wire"]
<<<<<<< HEAD
=======
        state_data = payload["task"]["checkpoint"]["state_data"]
        context = state_data.get("memory_context")
        if context is None:
            assert request["action"] == "task_create"
            continue
        if not context["items"]:
            assert context["warnings"] == [{"code": "memory_lookup_deadline_exceeded"}], request["action"]
            continue
        delivered.append(request["action"])
        assert [item["id"] for item in context["items"]] == [calls.memory_id]
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-completion
        assert "state_data.memory_audit" in context["instruction"]
        assert "used_ids" in context["instruction"]
        assert context["items"][0]["origin"] == "memory_store"
        assert context["items"][0]["scope"] == "task"
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-clean-publish
        assert context["items"][0]["version"] == "v1"
=======
        assert context["items"][0]["version"]
>>>>>>> codex/pr9-v4-snapshot
        assert "expires_at" in context["items"][0]["validity"]
        assert json_tokens(context) == context["estimated_tokens"] <= 512
    assert delivered, "task memory was neither delivered nor explicitly budget-limited"
<<<<<<< HEAD
=======
    assert results[1].structuredContent["task"]["checkpoint"]["state_data"]["memory_audit"] == audit
>>>>>>> codex/pr9-v4-completion
    assert results[2].structuredContent["task"]["checkpoint"]["state_data"]["memory_audit"] == audit
    assert results[3].structuredContent["task"]["checkpoint"]["state_data"]["memory_audit"] == audit
    assert results[4].structuredContent["task"]["checkpoint"]["state_data"]["memory_audit"] == audit
    assert [call["body"]["action"] for call in calls] == [
        "create", "resume", "checkpoint", "get", "resume",
    ]


def test_repeated_task_get_delta_marks_unchanged_over_stdio(tmp_path, monkeypatch):
    requests = [
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        {"action": "task_create", "contract": _task_contract_payload("Verify renderer cache theme revision")},
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
        {"action": "task_resume"},
>>>>>>> codex/pr9-v4-snapshot
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-clean-publish
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-completion
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-master-publish
        {"action": "task_get", "response_profile": "delta", "reuse_key": "task-delta-wire"},
        {"action": "task_get", "response_profile": "delta", "reuse_key": "task-delta-wire"},
    ]
    _, calls, results = _round_trip(tmp_path, requests, monkeypatch, real_store=True)
    first, repeated = (item.structuredContent for item in results[2:])
    assert first.get("unchanged") is not True
    assert repeated["unchanged"] is True
    assert repeated["task_id"] == TASK_ID
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    assert repeated["request_id"] == calls[-1]["request_id"]
    assert repeated["response_budget"]["returned_tokens"] <= 3200
=======
    assert isinstance(repeated.get("request_id"), str) and repeated["request_id"]
>>>>>>> origin/feat/git-change-intelligence
=======
>>>>>>> origin/feat/verified-execution-engine
=======
    assert repeated["request_id"] == calls[-1]["request_id"]
    assert repeated["response_budget"]["returned_tokens"] <= 3200
>>>>>>> codex/pr9-v4-snapshot
=======
    assert repeated["request_id"] == calls[-1]["request_id"]
>>>>>>> codex/pr9-v4-clean-publish
=======
    assert repeated["request_id"] == calls[-1]["request_id"]
    assert repeated["response_budget"]["returned_tokens"] <= 3200
>>>>>>> codex/pr9-v4-completion
=======
    assert repeated["request_id"] == calls[-1]["request_id"]
>>>>>>> codex/pr9-v4-master-publish
    assert repeated["task"]["checkpoint"]["state_data"]["memory_context"] == (
        first["task"]["checkpoint"]["state_data"]["memory_context"]
    )


def test_registered_mcp_checkpoint_budget_preflight_is_atomic_at_128_tokens(tmp_path, monkeypatch):
    audit = {"used_ids": ["mem_store_wire"]}
    _, calls, results, tasks = _round_trip(tmp_path, [
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        {"action": "task_create", "contract": _task_contract_payload("Verify renderer cache theme revision")},
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
        {"action": "task_resume"},
>>>>>>> codex/pr9-v4-snapshot
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-clean-publish
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-completion
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-master-publish
        {"action": "task_checkpoint", "checkpoint": {
            "phase": "edit", "next_action": "verify renderer cache theme revision",
            "affected_paths": [], "evidence_ids": [], "blockers": [],
            "state_data": {"memory_audit": audit},
        },
         "response_profile": "compact", "max_response_tokens": 128},
    ], monkeypatch, real_store=True, return_store=True)
    result = results[2]
    payload = result.structuredContent
    assert payload["success"] is False
    assert payload.get("mutation_applied") is False, _request_diagnostics(
<<<<<<< HEAD
        calls, 2, {"action": "task_checkpoint", "persisted_checkpoint": tasks.get(TASK_ID).checkpoint.to_dict()})
    assert payload["operation_not_started"] is True
    assert "request_not_sent" not in payload
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    if "request_id" in payload:
        assert payload["request_id"] == calls[-1]["request_id"]
=======
    assert isinstance(payload.get("request_id"), str) and payload["request_id"]
>>>>>>> origin/feat/git-change-intelligence
    assert payload["response_budget"]["returned_tokens"] <= 128
=======
    assert "response_budget" in payload
>>>>>>> origin/feat/verified-execution-engine
=======
    assert payload["request_id"] == calls[-1]["request_id"]
    assert isinstance(payload.get("response_budget"), dict)
    assert payload["response_budget"]["returned_tokens"] <= 128
>>>>>>> codex/pr9-v4-snapshot
=======
    assert payload["request_id"] == calls[-1]["request_id"]
    assert isinstance(payload.get("response_budget"), dict)
>>>>>>> codex/pr9-v4-clean-publish
=======
        calls, 1, {"action": "task_checkpoint", "persisted_checkpoint": tasks.get(TASK_ID).checkpoint.to_dict()})
    assert payload["operation_not_started"] is True
    assert "request_not_sent" not in payload
    assert payload["request_id"] == calls[-1]["request_id"]
    assert isinstance(payload.get("response_budget"), dict)
    assert payload["response_budget"]["returned_tokens"] <= 128
>>>>>>> codex/pr9-v4-completion
=======
    assert payload["request_id"] == calls[-1]["request_id"]
    assert isinstance(payload.get("response_budget"), dict)
>>>>>>> codex/pr9-v4-master-publish
    assert json_tokens(result.model_dump(mode="json", by_alias=True, exclude_none=True)) <= 128
    task = tasks.get(TASK_ID)
    assert task.checkpoint.state_data["memory_audit"]["used_ids"] == []
    assert tasks.state_store.event_page(f"task:{TASK_ID}")["last_seq"] == 2
    assert [call["body"]["response_budget_tokens"] for call in calls
            if call["body"].get("action") == "checkpoint"] == [128]


@pytest.mark.parametrize("detailed_diagnostics", [False, True], ids=["detail-off", "detail-on"])
def test_registered_mcp_checkpoint_preflight_allows_full_memory_wire(
        tmp_path, monkeypatch, detailed_diagnostics):
    audit = {"used_ids": ["mem_store_wire"]}
    _, calls, results, tasks = _round_trip(tmp_path, [
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        {"action": "task_create", "contract": _task_contract_payload("Verify renderer cache theme revision")},
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
        {"action": "task_resume"},
>>>>>>> codex/pr9-v4-snapshot
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-clean-publish
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-completion
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-master-publish
        {"action": "task_checkpoint", "checkpoint": {
            "phase": "edit", "next_action": "verify renderer cache theme revision",
            "affected_paths": [], "evidence_ids": [], "blockers": [],
            "state_data": {"memory_audit": audit},
        },
         "response_profile": "compact", "max_response_tokens": 3200},
    ], monkeypatch, real_store=True, return_store=True,
        detailed_diagnostics=detailed_diagnostics)
    payload = results[2].structuredContent
    assert payload["success"] is True, _request_diagnostics(
        calls, 1, {"action": "task_checkpoint"})
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    if detailed_diagnostics:
        assert payload["request_id"] == calls[-1]["request_id"]
    else:
        assert payload["request_id"] == calls[-1]["request_id"]
=======
    assert payload["request_id"] == calls[-1]["request_id"]
>>>>>>> origin/feat/git-change-intelligence
=======
    if "request_id" in payload:
        assert payload["request_id"] == calls[-1]["request_id"]
>>>>>>> origin/feat/verified-execution-engine
    assert payload["task"]["checkpoint"]["state_data"]["memory_audit"] == audit
    assert payload["response_budget"]["returned_tokens"] > 0
    if detailed_diagnostics:
        assert payload["response_budget"]["original_tokens"] == task_memory_original_tokens(payload)
    else:
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        assert payload["response_budget"]["original_tokens"] == task_memory_original_tokens(payload)
=======
        assert "original_tokens" not in payload["response_budget"]
>>>>>>> origin/feat/native-desktop-hub
=======
        assert payload["response_budget"]["returned_tokens"] <= 3200
>>>>>>> origin/feat/git-change-intelligence
=======
        assert "original_tokens" not in payload["response_budget"]
>>>>>>> origin/feat/verified-execution-engine
=======
    assert payload["request_id"] == calls[-1]["request_id"]
    assert payload["task"]["checkpoint"]["state_data"]["memory_audit"] == audit
    assert payload["response_budget"]["returned_tokens"] <= 3200
    assert payload["response_budget"]["original_tokens"] == task_memory_original_tokens(payload)
>>>>>>> codex/pr9-v4-snapshot
=======
    assert payload["request_id"] == calls[-1]["request_id"]
    assert payload["task"]["checkpoint"]["state_data"]["memory_audit"] == audit
    assert payload["response_budget"]["returned_tokens"] <= 3200
    if detailed_diagnostics:
        assert payload["response_budget"]["original_tokens"] == task_memory_original_tokens(payload)
>>>>>>> codex/pr9-v4-clean-publish
=======
    assert payload["request_id"] == calls[-1]["request_id"]
    assert payload["task"]["checkpoint"]["state_data"]["memory_audit"] == audit
    assert payload["response_budget"]["returned_tokens"] <= 3200
    assert payload["response_budget"]["original_tokens"] == task_memory_original_tokens(payload)
>>>>>>> codex/pr9-v4-completion
=======
    assert payload["request_id"] == calls[-1]["request_id"]
    assert payload["task"]["checkpoint"]["state_data"]["memory_audit"] == audit
    assert payload["response_budget"]["returned_tokens"] <= 3200
    if detailed_diagnostics:
        assert payload["response_budget"]["original_tokens"] == task_memory_original_tokens(payload)
>>>>>>> codex/pr9-v4-master-publish
    assert tasks.get(TASK_ID).checkpoint.state_data["memory_audit"] == audit
    assert tasks.state_store.event_page(f"task:{TASK_ID}")["last_seq"] == 3
    assert calls[-1]["body"]["response_budget_tokens"] == 3200


def test_registered_mcp_checkpoint_rejects_malformed_audit_before_preflight(tmp_path, monkeypatch):
    _, calls, results, tasks = _round_trip(tmp_path, [
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        {"action": "task_create", "contract": _task_contract_payload("Verify renderer cache theme revision")},
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-snapshot
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-clean-publish
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-completion
=======
        {"action": "task_create", "contract": {"goal": "Verify renderer cache theme revision", "acceptance_criteria": ["Verify current theme revision is used"]}},
>>>>>>> codex/pr9-v4-master-publish
        {"action": "task_checkpoint", "checkpoint": {
            "phase": "edit", "next_action": "verify renderer cache theme revision",
            "affected_paths": [], "evidence_ids": [], "blockers": [],
            "state_data": {"memory_audit": {}},
        },
         "response_profile": "compact", "max_response_tokens": 3200},
    ], monkeypatch, real_store=True, return_store=True)
    payload = results[1].structuredContent
    assert payload["success"] is False
    assert "memory_audit" in payload["error"], _request_diagnostics(
        calls, 1, {"action": "task_checkpoint"})
    if "request_id" in payload:
        assert payload["request_id"] == calls[-1]["request_id"]
    assert payload["response_budget"]["returned_tokens"] <= 3200
    assert tasks.state_store.event_page(f"task:{TASK_ID}")["last_seq"] == 1
    assert "memory_audit" not in tasks.get(TASK_ID).checkpoint.state_data


@pytest.mark.parametrize("profile", ["compact", "minimal", "delta"])
def test_registered_mcp_large_checkpoint_error_keeps_mutation_flags(tmp_path, monkeypatch, profile):
    _, calls, results = _round_trip(tmp_path, [{
        "action": "task_checkpoint", "checkpoint": {
            "phase": "edit", "next_action": "large error test",
            "affected_paths": [], "evidence_ids": [], "blockers": [],
            "state_data": {},
        },
        "response_profile": profile, "reuse_key": f"checkpoint-large-error:{profile}",
        "max_response_tokens": 512,
    }], monkeypatch)
    payload = results[0].structuredContent
    assert payload["success"] is False
    assert payload["mutation_applied"] is False
    assert payload["operation_not_started"] is True
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    assert payload["request_id"] == calls[-1]["request_id"]
    assert payload["response_budget"]["returned_tokens"] <= 512
=======
    assert payload["request_id"] == calls[0]["request_id"]
>>>>>>> origin/feat/git-change-intelligence
=======
>>>>>>> origin/feat/verified-execution-engine
=======
    assert payload["request_id"] == calls[-1]["request_id"]
    assert payload["response_budget"]["returned_tokens"] <= 512
>>>>>>> codex/pr9-v4-snapshot
=======
    assert payload["request_id"] == calls[-1]["request_id"]
>>>>>>> codex/pr9-v4-clean-publish
=======
    assert payload["request_id"] == calls[-1]["request_id"]
    assert payload["response_budget"]["returned_tokens"] <= 512
>>>>>>> codex/pr9-v4-completion
=======
    assert payload["request_id"] == calls[-1]["request_id"]
>>>>>>> codex/pr9-v4-master-publish
    text_payload = json.loads(results[0].content[0].text)
    assert text_payload["mutation_applied"] is False
    assert text_payload["operation_not_started"] is True
    assert results[0].isError is False


@pytest.mark.parametrize("action", ["task_create", "task_resume"])
@pytest.mark.parametrize("profile,budget", [("compact", 3200), ("minimal", 2000), ("compact", 2000)])
def test_stdio_task_memory_is_automatically_delivered(tmp_path, monkeypatch, action, profile, budget):
    request = {"action": action, "response_profile": profile, "max_response_tokens": budget}
    if action == "task_create":
        request["contract"] = {"goal": "wire task", "acceptance_criteria": ["Complete the task"]}
    expected, calls, results = _round_trip(tmp_path, [request], monkeypatch)
    payload = results[0].structuredContent
    assert payload["success"] is True, payload
    assert payload["task"]["checkpoint"]["state_data"]["memory_context"] == expected
    assert "private" not in json.dumps(payload)
    assert [(c["path"], c["body"]["action"]) for c in calls] == [
        ("/api/agent-state/tasks", action.removeprefix("task_"))]


def test_stdio_delta_keeps_unchanged_memory_and_usage_instructions(tmp_path, monkeypatch):
    arguments = {"action": "task_resume", "response_profile": "delta",
                 "max_response_tokens": 2000, "reuse_key": "memory-wire-resume"}
    expected, calls, results = _round_trip(tmp_path, [arguments, arguments], monkeypatch)
    for result in results:
        payload = result.structuredContent
        assert payload["success"] is True
        assert payload["task"]["checkpoint"]["state_data"]["memory_context"] == expected
    assert len(calls) == 2
    assert "delta" in results[1].structuredContent


def test_stdio_reused_memory_pointer_still_delivers_complete_advice(tmp_path, monkeypatch):
    arguments = {"action": "task_resume", "reason": "unchanged", "response_profile": "minimal",
                 "max_response_tokens": 2000, "reuse_key": "memory-wire-unchanged"}
    expected, calls, results = _round_trip(tmp_path, [arguments, arguments], monkeypatch)
    assert len(calls) == 2
    assert calls[0]["request_id"] != calls[1]["request_id"]
    assert "reused" not in results[1].structuredContent
    for call, result in zip(calls, results, strict=True):
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
        assert result.structuredContent["request_id"] == call["request_id"]
<<<<<<< HEAD
        assert result.structuredContent["response_budget"]["returned_tokens"] <= 2000
=======
>>>>>>> origin/feat/git-change-intelligence
=======
>>>>>>> origin/feat/verified-execution-engine
=======
        assert result.structuredContent["request_id"] == call["request_id"]
        assert result.structuredContent["response_budget"]["returned_tokens"] <= 2000
>>>>>>> codex/pr9-v4-snapshot
=======
        assert result.structuredContent["request_id"] == call["request_id"]
>>>>>>> codex/pr9-v4-clean-publish
=======
        assert result.structuredContent["request_id"] == call["request_id"]
        assert result.structuredContent["response_budget"]["returned_tokens"] <= 2000
>>>>>>> codex/pr9-v4-completion
=======
        assert result.structuredContent["request_id"] == call["request_id"]
>>>>>>> codex/pr9-v4-master-publish
        assert result.structuredContent["task"]["checkpoint"]["state_data"]["memory_context"] == expected


def test_stdio_default_budget_delivers_memory_without_extra_fields(tmp_path, monkeypatch):
    expected, _, results = _round_trip(tmp_path, [
        {"action": "task_create", "contract": {"goal": "wire task", "acceptance_criteria": ["Complete the task"]}}], monkeypatch)
    payload = results[0].structuredContent
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
    assert payload["response_budget"]["requested_tokens"] == 3200
>>>>>>> origin/feat/native-desktop-hub
    assert payload["response_budget"]["returned_tokens"] <= 3200
=======
    assert payload["response_budget"]["returned_tokens"] <= 3200
    assert "token_efficiency" not in payload
>>>>>>> origin/feat/git-change-intelligence
=======
    assert "response_budget" in payload
>>>>>>> origin/feat/verified-execution-engine
=======
    assert payload["response_budget"]["returned_tokens"] <= 3200
>>>>>>> codex/pr9-v4-snapshot
=======
    assert payload["response_budget"]["returned_tokens"] <= 3200
>>>>>>> codex/pr9-v4-clean-publish
=======
    assert payload["response_budget"]["returned_tokens"] <= 3200
>>>>>>> codex/pr9-v4-completion
=======
    assert payload["response_budget"]["returned_tokens"] <= 3200
>>>>>>> codex/pr9-v4-master-publish
    assert payload["task"]["checkpoint"]["state_data"]["memory_context"] == expected


@pytest.mark.parametrize("profile", ["compact", "minimal", "delta", "debug"])
@pytest.mark.parametrize("detailed_diagnostics", [False, True], ids=["detail-off", "detail-on"])
def test_task_memory_original_metadata_is_canonical_across_wrappers(
        tmp_path, monkeypatch, profile, detailed_diagnostics):
    expected, _, results = _round_trip(tmp_path, [
        {"action": "task_create", "contract": {"goal": "canonical task memory", "acceptance_criteria": ["Complete the task"]},
         "response_profile": profile, "reuse_key": f"canonical-memory:{profile}",
         "max_response_tokens": 3200},
        {"action": "task_get", "response_profile": profile,
         "reuse_key": f"canonical-memory:{profile}", "max_response_tokens": 3200},
    ], monkeypatch, detailed_diagnostics=detailed_diagnostics)
    for result in results:
        payload = result.structuredContent
        assert payload["success"] is True, payload
        assert payload["task"]["checkpoint"]["state_data"]["memory_context"] == expected
        if detailed_diagnostics:
            assert payload["response_budget"]["original_tokens"] == task_memory_original_tokens(payload)
        else:
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
            assert payload["response_budget"]["original_tokens"] == task_memory_original_tokens(payload)
=======
            assert "original_tokens" not in payload["response_budget"]
>>>>>>> origin/feat/native-desktop-hub
=======
            assert payload["response_budget"]["returned_tokens"] <= 3200
>>>>>>> origin/feat/git-change-intelligence
=======
            assert "original_tokens" not in payload["response_budget"]
>>>>>>> origin/feat/verified-execution-engine
=======
            assert payload["response_budget"]["returned_tokens"] <= 3200
            assert payload["response_budget"]["original_tokens"] == task_memory_original_tokens(payload)
>>>>>>> codex/pr9-v4-snapshot
=======
            assert payload["response_budget"]["returned_tokens"] <= 3200
>>>>>>> codex/pr9-v4-clean-publish
=======
            assert payload["response_budget"]["returned_tokens"] <= 3200
            assert payload["response_budget"]["original_tokens"] == task_memory_original_tokens(payload)
>>>>>>> codex/pr9-v4-completion
=======
            assert payload["response_budget"]["returned_tokens"] <= 3200
>>>>>>> codex/pr9-v4-master-publish
    if profile == "delta":
        assert "delta" in results[1].structuredContent


def test_stdio_subminimum_quota_rejected_before_task_side_effect(tmp_path, monkeypatch):
    _, calls, results = _round_trip(tmp_path, [
        {"action": "task_create", "contract": {"goal": "wire task", "acceptance_criteria": ["Complete the task"]},
         "max_response_tokens": 127}], monkeypatch)
    assert results[0].structuredContent["success"] is False
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    assert results[0].structuredContent["error"] == "max_response_tokens must be at least 128 when provided"
=======
    assert results[0].structuredContent["error"] == "max_response_tokens must be at least 128"
>>>>>>> origin/feat/git-change-intelligence
=======
    assert results[0].structuredContent["error"] == "max_response_tokens must be at least 128 when provided"
>>>>>>> codex/pr9-v4-snapshot
=======
    assert results[0].structuredContent["error"] == "max_response_tokens must be at least 128 when provided"
>>>>>>> codex/pr9-v4-completion
    assert calls == []


@pytest.mark.parametrize("action", ["task_create", "task_resume"])
def test_stdio_tiny_budget_explicitly_rejects_memory_delivery(tmp_path, monkeypatch, action):
    request = {"action": action, "response_profile": "minimal", "max_response_tokens": 128}
    if action == "task_create":
        request["contract"] = {"goal": "wire task", "acceptance_criteria": ["Complete the task"]}
    _, calls, results = _round_trip(tmp_path, [request], monkeypatch)
    payload = results[0].structuredContent
    assert payload["success"] is False
    assert payload["error"] == "budget_too_small"
    assert payload["terminal"] is True and payload["retryable"] is False
    assert payload["response_budget"]["requested_tokens"] == 128
    assert len(calls) == 1


def test_stdio_memory_task_preserves_upstream_error_state(tmp_path, monkeypatch):
    expected, _, results = _round_trip(tmp_path, [
        {"action": "task_resume", "reason": "failure", "max_response_tokens": 3200}], monkeypatch)
    payload = results[0].structuredContent
    assert payload["success"] is False and payload["status_code"] == 409
    assert payload["error"] == "Task is cancelled"
    assert payload["terminal"] is True and payload["retryable"] is False
    assert payload["task"]["checkpoint"]["state_data"]["memory_context"] == expected


def test_stdio_tiny_memory_budget_keeps_upstream_failure_identity(tmp_path, monkeypatch):
    _, _, results = _round_trip(tmp_path, [
        {"action": "task_resume", "reason": "failure", "max_response_tokens": 128}], monkeypatch)
    payload = results[0].structuredContent
    assert payload["success"] is False and payload["error"] == "budget_too_small"
    assert payload["status_code"] == 409 and payload["source_error"] == "Task is cancelled"
    assert payload["task_id"] == TASK_ID
    assert payload["terminal"] is True and payload["retryable"] is False


def test_stdio_checkpoint_get_show_current_audit_and_resume_resets_it(tmp_path, monkeypatch):
    memory_id = "M00000000000000000000000000000002"
    evidence_id = "E" + "b" * 20
    audit = {"used_ids": [memory_id], "not_used_reason": "", "source_checked": True,
             "source_checks": {memory_id: {"checked": True, "evidence_ids": [evidence_id],
                                           "raw_source": "private source body " * 4000}},
             "raw_debug": "private audit debug " * 4000}
    _, calls, results = _round_trip(tmp_path, [
        {"action": "task_checkpoint", "max_response_tokens": 2000, "checkpoint": {
            "phase": "implement", "next_action": "implement test",
            "affected_paths": [], "evidence_ids": [], "blockers": [],
            "state_data": {"memory_audit": audit}}},
        {"action": "task_get", "max_response_tokens": 2000},
        {"action": "task_resume", "max_response_tokens": 2000},
    ], monkeypatch)
    projected_audit = {"used_ids": [memory_id], "not_used_reason": "", "source_checked": True,
                       "source_checks": {memory_id: {"checked": True, "evidence_ids": [evidence_id]}}}
    for result in results[:2]:
        payload = result.structuredContent
        assert payload["task"]["checkpoint"]["state_data"]["memory_audit"] == projected_audit
        assert "private" not in json.dumps(payload)
        assert set(payload["task"]["context"]) == {
            "task_id", "clone_id", "session_id", "repository_id", "worktree_id", "branch"}
    resumed = results[2].structuredContent
    # Resume clears the prior audit instead of presenting it as current proof.
    assert resumed["task"]["checkpoint"]["state_data"]["memory_audit"] is None
    assert [call["body"]["action"] for call in calls] == ["checkpoint", "get", "resume"]


@pytest.mark.parametrize("container,field", [
    ("snapshot", "tenant_key"), ("snapshot", "tenant"),
    ("context", "tenant_key"), ("context", "tenant"),
])
def test_task_memory_wire_rejects_retired_tenant_fields(container, field):
    snapshot = _memory("coordination-test", root=str(Path.cwd()))
    target = snapshot if container == "snapshot" else snapshot["context"]
    target[field] = None
    payload = {"task": {"checkpoint": {"state_data": {"memory_context": snapshot}}}}
    with pytest.raises(ValueError, match="retired memory snapshot contract"):
        task_memory_projection(payload)


def test_task_memory_wire_cannot_succeed_with_overlong_identity_at_tiny_budget(tmp_path):
    from local_ai_hub import mcp_server
    from local_ai_hub.project_config import resolve_project_context

    repository_id = resolve_project_context(tmp_path, tmp_path).coordination_id
    contents, structured = mcp_server._mcp_budget_payload("local_ai_coord", {
        "action": "task_resume", "max_response_tokens": 128,
    }, {"success": True, "task_id": "t" * 2000, "task": {
        "task_id": "t" * 2000, "status": "running", "checkpoint": {
            "state_data": {"memory_context": _memory(repository_id, root=str(tmp_path))}}}})
    assert structured["success"] is False
    assert structured["error"] == "budget_too_small"
    assert structured["terminal"] is True and structured["retryable"] is False
    assert structured["result_id"]
    wire = {"content": [{"type": "text", "text": contents[0].text}],
            "structuredContent": structured, "isError": False}
    assert json_tokens(wire) <= 128
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    assert structured["response_budget"]["rejected"] is True
<<<<<<< HEAD
=======
    assert structured["response_budget"]["requested_tokens"] == 128
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> origin/feat/git-change-intelligence
    assert structured["response_budget"]["returned_tokens"] <= 128
=======
    assert structured["response_budget"]["rejected"] is True
>>>>>>> origin/feat/verified-execution-engine
=======
    assert structured["response_budget"]["rejected"] is True
    assert structured["response_budget"]["returned_tokens"] <= 128
>>>>>>> codex/pr9-v4-snapshot
=======
    assert structured["response_budget"]["rejected"] is True
>>>>>>> codex/pr9-v4-clean-publish
=======
    assert structured["response_budget"]["rejected"] is True
    assert structured["response_budget"]["returned_tokens"] <= 128
>>>>>>> codex/pr9-v4-completion
=======
    assert structured["response_budget"]["rejected"] is True
>>>>>>> codex/pr9-v4-master-publish


def test_task_memory_wire_keeps_unchanged_when_optional_metadata_is_trimmed(tmp_path):
    from local_ai_hub import mcp_server
    from local_ai_hub.project_config import resolve_project_context

    repository_id = resolve_project_context(tmp_path, tmp_path).coordination_id
    value = {"success": True, "task_id": TASK_ID, "unchanged": True, "reused": True,
             "optional_blob": "x" * 20000,
             "task": {"task_id": TASK_ID, "status": "running", "checkpoint": {
                 "state_data": {"memory_context": _memory(repository_id, root=str(tmp_path))}}}}
    contents, structured = mcp_server._mcp_budget_payload("local_ai_coord", {
        "action": "task_get", "max_response_tokens": 2000,
    }, value)
    assert structured["success"] is True
    assert structured["unchanged"] is True
    assert structured["reused"] is True
    assert structured["task"]["checkpoint"]["state_data"]["memory_context"] == (
        value["task"]["checkpoint"]["state_data"]["memory_context"]
    )
    wire = {"content": [{"type": "text", "text": contents[0].text}],
            "structuredContent": structured, "isError": False}
    assert json_tokens(wire) <= 2000
