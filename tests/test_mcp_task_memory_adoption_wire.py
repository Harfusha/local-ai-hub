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
from agent_fixture_support import bootstrap_project
from local_ai_hub.agent_task_models import TaskCheckpoint


def _task_contract_payload(goal: str) -> dict[str, object]:
    return {
        "goal": goal,
        "acceptance_criteria": ["memory context"],
        "slo_profile": {"verified_execution": {"version": 1, "units": {
            "memory context": {"evidence_type": "test"},
        }}},
    }

from local_ai_hub.operation_contracts import validate_operation_output
from local_ai_hub.task_memory_wire import (
    task_memory_original_tokens, task_memory_projection, task_minimal_response,
)
from local_ai_hub.token_accounting import json_tokens


ROOT = Path(__file__).resolve().parents[1]
TASK_ID = "task-00000000-0000-0000-0000-000000000001"
INSTRUCTION = (
    "Memory is advisory. Cite used memory IDs in the next checkpoint; otherwise record "
    "not_used_reason. Verify volatile facts against current source before relying on them."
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
                detailed_diagnostics=False, upstream_failure=False, unchanged=False,
                checkpoint_required_tokens=None):
    repo = tmp_path / "repository"
    repo.mkdir()
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True, capture_output=True)
    bootstrap_project(repo)
    from local_ai_hub.project_config import resolve_project_context
    repository_id = resolve_project_context(repo, tmp_path).coordination_id
    expected = _memory(repository_id, root=str(repo))
    calls = _CapturedCalls()
    calls.handler_errors = []
    current_audit = None
    tasks = None
    if real_store:
        from local_ai_hub import agent_task_memory
        from local_ai_hub.agent_context import ContextCompiler
        from local_ai_hub.agent_events import AgentStateStore
        from local_ai_hub.agent_identity import ScopeContext
        from local_ai_hub.agent_memory import MemoryStore
        from local_ai_hub.agent_tasks import CompletionGateError, GoalContract, TaskStore
        from local_ai_hub.repo_knowledge import RepoKnowledgeStore
        from local_ai_hub.repo_project_memory import build_project_memory_record
        from local_ai_hub import trace_context

        # Keep transport checks off the production 1s memory lookup deadline.
        monkeypatch.setattr(agent_task_memory, "_MEMORY_LOOKUP_TIMEOUT_SECONDS", 3.0)
        state_store = AgentStateStore(tmp_path / "real-state" / "agent_state.sqlite")
        tasks = TaskStore(state_store)
        memory_store = MemoryStore(state_store)
        from task_memory_support import repository_memory_id
        repository_id = repository_memory_id(repo, state_store)
        knowledge = RepoKnowledgeStore(repo)
        published = knowledge.save(build_project_memory_record(knowledge, {
            "record_id": "mem_store_wire", "kind": "fact", "scope": "project",
            "key": "renderer cache", "value": "Renderer cache uses the current theme revision",
            "source": "user", "status": "confirmed",
            "created_at": 1791763200.0, "updated_at": 1791849600.0,
        }, provenance={"origin_kind": "acceptance_fixture"}),
            owner="wire-owner", expected_revision="", idempotency_key="wire-memory-v1",
            authorize_write=lambda: True)
        assert published["success"] is True, published
        tasks.set_memory_adoption(memory_store=memory_store,
            context_compiler=ContextCompiler(state_store, task_store=tasks, memory_store=memory_store))

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            nonlocal current_audit
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            request_id = self.headers.get("X-LocalAI-Request-ID", "")
            calls.append({"path": self.path, "body": body, "request_id": request_id})
            if body.get("action") == "checkpoint" and checkpoint_required_tokens is not None:
                encoded = json.dumps({
                    "success": False, "status_code": 413, "terminal": True, "retryable": False,
                    "error": "checkpoint_response_budget_too_small",
                    "mutation_applied": False, "operation_not_started": True,
                    "response_budget": {
                        "requested_tokens": body["response_budget_tokens"],
                        "required_tokens": checkpoint_required_tokens,
                    },
                }).encode()
                self.send_response(413)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)
                return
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
                        task = tasks.create(GoalContract.from_dict(body["contract"]),
                            ScopeContext(repository_id=repository_id, task_id=TASK_ID), task_id=TASK_ID,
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
                        task = tasks.resume(TASK_ID, actor="wire-owner", idempotency_key="wire-resume")
                    else:
                        task = tasks.get(TASK_ID)
                    task_data = task.to_dict()
                    if action == "get":
                        from local_ai_hub.agent_task_mutation import _checkpoint_revision
                        task_data["checkpoint_revision"] = _checkpoint_revision(task.checkpoint)
                    encoded = json.dumps({"success": True, "task": task_data,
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
                "task": {"task_id": TASK_ID, "status": "active", "owner": "wire-owner",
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
            if body["action"] == "get":
                from local_ai_hub.agent_task_mutation import _checkpoint_revision
                payload["task"]["checkpoint_revision"] = _checkpoint_revision(
                    TaskCheckpoint.from_dict(payload["task"]["checkpoint"]))
            if upstream_failure:
                payload.update(success=False, error="Task is cancelled", status_code=409,
                               terminal=True, retryable=False)
            if unchanged:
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
    config.write_text(
        f"[local_ai_hub]\nconfig_schema_version=1\n\n[server]\nport={http.server_port}\nauto_start_ollama=false\nstate_dir="
        + json.dumps((tmp_path / "state").as_posix())
        + '\n[hardware]\nprofile="cpu"\nauto_tune=false\n'
          '[ollama]\nenabled=false\n[llama_cpp]\nmode="off"\n'
          '[features]\ncode_intelligence=false\n'
          '[setup]\ninstall_optional_tools=false\n'
        + f'[telemetry]\nmode="{"full" if detailed_diagnostics else "minimal"}"\n'
        + f'[agent_output]\ndetailed_diagnostics={str(detailed_diagnostics).lower()}\n'
        + '[mcp.response_budget.tool_tokens]\nlocal_ai_coord=3200\n', encoding="utf-8")
    bootstrap = (
        "import sys; sys.path.insert(0,sys.argv[1]); "
        "import local_ai_hub.mcp_server as server; "
        "server.CLIENT.auto_start=False; "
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
                        # Windows process startup under suite load is not an operation deadline.
                        with anyio.fail_after(60):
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
    for request, result in zip(requests, results):
        payload = result.structuredContent
        assert isinstance(payload, dict), result
        Draft202012Validator(tool.outputSchema).validate(payload)
        assert validate_operation_output("local_ai_coord", request["action"], payload) is None
        wire_tokens = json_tokens(result.model_dump(mode="json", by_alias=True, exclude_none=True))
        requested = request.get("max_response_tokens", 3200)
        assert wire_tokens <= requested
        budget = payload.get("response_budget")
        # Detailed quota accounting is opt-in. Every response still satisfies
        # the full envelope quota, whether or not its accounting is visible.
        if not detailed_diagnostics:
            assert budget is None
        if budget is not None:
            assert budget["returned_tokens"] == wire_tokens
        if not detailed_diagnostics:
            assert budget is None or "original_tokens" not in budget
            assert "token_efficiency" not in payload
    if return_store:
        return expected, calls, results, tasks
    return expected, calls, results


def test_real_store_create_checkpoint_get_and_resume_deliver_memories_over_stdio(tmp_path, monkeypatch):
    audit = {"used_ids": ["mem_store_wire"]}
    requests = [
        {"action": "task_create", "contract": _task_contract_payload("Verify renderer cache theme revision")},
        {"action": "task_checkpoint", "checkpoint": {
            "phase": "edit", "next_action": "verify renderer cache theme revision",
            "affected_paths": [], "evidence_ids": [], "blockers": [],
            "state_data": {"memory_audit": audit},
        }},
        {"action": "task_get"},
        {"action": "task_resume"},
    ]
    _, calls, results = _round_trip(tmp_path, requests, monkeypatch, real_store=True)
    for index, (request, result) in enumerate(zip(requests, results)):
        payload = result.structuredContent
        assert payload["success"] is True, json.dumps({
            "payload": payload,
            "diagnostics": _request_diagnostics(calls, index, request),
        })
        if request["action"] == "task_get":
            assert len(payload["task"]["checkpoint_revision"]) == 64
        context = payload["task"]["checkpoint"]["state_data"]["memory_context"]
        assert [item["id"] for item in context["items"]] == ["mem_store_wire"], json.dumps(context)
        assert "state_data.memory_audit" in context["instruction"]
        assert "used_ids" in context["instruction"]
        assert "not_used_reason" in context["instruction"]
        assert context["items"][0]["origin"] == "memory_store"
        assert context["items"][0]["scope"] == "repository"
        assert context["items"][0]["version"] == "1791849600.0"
        assert "expires_at" in context["items"][0]["validity"]
        assert json_tokens(context) == context["estimated_tokens"] <= 512
    assert results[1].structuredContent["task"]["checkpoint"]["state_data"]["memory_audit"] == audit
    assert results[2].structuredContent["task"]["checkpoint"]["state_data"]["memory_audit"] == audit
    # Resume withholds the historical audit and awaits the caller's next real
    # memory-use declaration rather than manufacturing a fresh one.
    resumed_state = results[3].structuredContent["task"]["checkpoint"]["state_data"]
    assert "memory_audit" not in resumed_state
    assert "memory_audit_history" not in resumed_state
    assert [call["body"]["action"] for call in calls] == ["create", "checkpoint", "get", "resume"]


def test_repeated_task_get_delta_marks_unchanged_over_stdio(tmp_path, monkeypatch):
    requests = [
        {"action": "task_create", "contract": _task_contract_payload("Verify renderer cache theme revision")},
        {"action": "task_get", "response_profile": "delta", "reuse_key": "task-delta-wire"},
        {"action": "task_get", "response_profile": "delta", "reuse_key": "task-delta-wire"},
    ]
    _, calls, results = _round_trip(tmp_path, requests, monkeypatch, real_store=True)
    first, repeated = (item.structuredContent for item in results[1:])
    assert first.get("unchanged") is not True
    assert repeated["unchanged"] is True
    assert repeated["task_id"] == TASK_ID
    assert repeated["task"]["checkpoint"]["state_data"]["memory_context"] == (
        first["task"]["checkpoint"]["state_data"]["memory_context"]
    )


def test_registered_mcp_checkpoint_budget_preflight_is_atomic_at_128_tokens(tmp_path, monkeypatch):
    audit = {"used_ids": ["mem_store_wire"]}
    _, calls, results, tasks = _round_trip(tmp_path, [
        {"action": "task_create", "contract": _task_contract_payload("Verify renderer cache theme revision")},
        {"action": "task_checkpoint", "checkpoint": {
            "phase": "edit", "next_action": "verify renderer cache theme revision",
            "affected_paths": [], "evidence_ids": [], "blockers": [],
            "state_data": {"memory_audit": audit},
        },
         "response_profile": "compact", "max_response_tokens": 128},
    ], monkeypatch, real_store=True, return_store=True)
    result = results[1]
    payload = result.structuredContent
    assert payload["success"] is False
    assert payload.get("mutation_applied") is False, _request_diagnostics(
        calls, 1, {"action": "task_checkpoint"})
    assert payload["operation_not_started"] is True
    assert json_tokens(result.model_dump(mode="json", by_alias=True, exclude_none=True)) <= 128
    task = tasks.get(TASK_ID)
    assert "memory_audit" not in task.checkpoint.state_data
    assert tasks.state_store.event_page(f"task:{TASK_ID}")["last_seq"] == 1
    assert [call["body"]["action"] for call in calls] == ["create"]


@pytest.mark.parametrize("detailed_diagnostics", [False, True], ids=["detail-off", "detail-on"])
def test_registered_mcp_checkpoint_preflight_allows_full_memory_wire(
        tmp_path, monkeypatch, detailed_diagnostics):
    audit = {"used_ids": ["mem_store_wire"]}
    _, calls, results, tasks = _round_trip(tmp_path, [
        {"action": "task_create", "contract": _task_contract_payload("Verify renderer cache theme revision")},
        {"action": "task_checkpoint", "checkpoint": {
            "phase": "edit", "next_action": "verify renderer cache theme revision",
            "affected_paths": [], "evidence_ids": [], "blockers": [],
            "state_data": {"memory_audit": audit},
        },
         "response_profile": "compact", "max_response_tokens": 3200},
    ], monkeypatch, real_store=True, return_store=True,
        detailed_diagnostics=detailed_diagnostics)
    payload = results[1].structuredContent
    assert payload["success"] is True, _request_diagnostics(
        calls, 1, {"action": "task_checkpoint"})
    if "request_id" in payload:
        assert payload["request_id"] == calls[-1]["request_id"]
    assert payload["task"]["checkpoint"]["state_data"]["memory_audit"] == audit
    assert json.loads(results[1].content[0].text) == payload
    if detailed_diagnostics:
        assert payload["response_budget"]["original_tokens"] == task_memory_original_tokens(payload)
    else:
        assert "response_budget" not in payload
    assert tasks.get(TASK_ID).checkpoint.state_data["memory_audit"] == audit
    assert tasks.state_store.event_page(f"task:{TASK_ID}")["last_seq"] == 3
    assert calls[-1]["body"]["response_budget_tokens"] == 3200


def test_registered_mcp_checkpoint_rejects_malformed_audit_before_preflight(tmp_path, monkeypatch):
    _, calls, results, tasks = _round_trip(tmp_path, [
        {"action": "task_create", "contract": _task_contract_payload("Verify renderer cache theme revision")},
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
    assert tasks.state_store.event_page(f"task:{TASK_ID}")["last_seq"] == 1
    assert "memory_audit" not in tasks.get(TASK_ID).checkpoint.state_data


def test_registered_mcp_checkpoint_never_enlarges_quota_after_backend_rejection(tmp_path, monkeypatch):
    _, calls, results = _round_trip(tmp_path, [{
        "action": "task_checkpoint", "max_response_tokens": 512,
        "checkpoint": {
            "phase": "testing", "next_action": "review current source",
            "affected_paths": [], "evidence_ids": [], "blockers": [], "state_data": {},
        },
    }], monkeypatch, checkpoint_required_tokens=4096)

    payload = results[0].structuredContent
    assert payload["success"] is False
    assert payload["status_code"] == 413
    assert payload["error"] == "checkpoint_response_budget_too_small"
    assert payload["operation_not_started"] is True
    assert payload["mutation_applied"] is False
    assert len(calls) == 1
    assert calls[0]["body"]["response_budget_tokens"] == 512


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
    text_payload = json.loads(results[0].content[0].text)
    assert text_payload["mutation_applied"] is False
    assert text_payload["operation_not_started"] is True
    assert results[0].isError is False


@pytest.mark.parametrize("action", ["task_create", "task_resume"])
@pytest.mark.parametrize("profile,budget", [("compact", 3200), ("minimal", 2000), ("compact", 2000)])
def test_stdio_task_memory_is_automatically_delivered(tmp_path, monkeypatch, action, profile, budget):
    expected, calls, results = _round_trip(tmp_path, [
        {"action": action, **({"contract": _task_contract_payload("wire task")} if action == "task_create" else {}),
         "response_profile": profile, "max_response_tokens": budget}], monkeypatch)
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
    arguments = {"action": "task_resume", "response_profile": "minimal",
                 "max_response_tokens": 2000, "reuse_key": "memory-wire-unchanged"}
    expected, calls, results = _round_trip(tmp_path, [arguments, arguments], monkeypatch, unchanged=True)
    assert len(calls) == 2
    assert calls[0]["request_id"] != calls[1]["request_id"]
    assert "reused" not in results[1].structuredContent
    for call, result in zip(calls, results, strict=True):
        assert result.structuredContent["task"]["checkpoint"]["state_data"]["memory_context"] == expected


def test_stdio_default_budget_delivers_memory_without_extra_fields(tmp_path, monkeypatch):
    expected, _, results = _round_trip(tmp_path, [
        {"action": "task_create", "contract": _task_contract_payload("wire task")}], monkeypatch)
    payload = results[0].structuredContent
    assert payload["success"] is True, payload
    assert "response_budget" not in payload
    assert json.loads(results[0].content[0].text) == payload
    assert payload["task"]["checkpoint"]["state_data"]["memory_context"] == expected


@pytest.mark.parametrize("profile", ["compact", "minimal", "delta", "debug"])
@pytest.mark.parametrize("detailed_diagnostics", [False, True], ids=["detail-off", "detail-on"])
def test_task_memory_original_metadata_is_canonical_across_wrappers(
        tmp_path, monkeypatch, profile, detailed_diagnostics):
    expected, _, results = _round_trip(tmp_path, [
        {"action": "task_create", "contract": _task_contract_payload("canonical task memory"),
         "response_profile": profile, "reuse_key": f"canonical-memory:{profile}",
         "max_response_tokens": 3200},
        {"action": "task_get", "response_profile": profile,
         "reuse_key": f"canonical-memory:{profile}", "max_response_tokens": 3200},
        {"action": "task_get", "response_profile": profile,
         "reuse_key": f"canonical-memory:{profile}", "max_response_tokens": 3200},
    ], monkeypatch, detailed_diagnostics=detailed_diagnostics)
    for result in results:
        payload = result.structuredContent
        assert payload["success"] is True, payload
        assert json.loads(result.content[0].text) == payload
        assert payload["task"]["checkpoint"]["state_data"]["memory_context"] == expected
        if detailed_diagnostics:
            assert payload["response_budget"]["original_tokens"] == task_memory_original_tokens(payload)
        else:
            assert "response_budget" not in payload
    if profile == "delta":
        # Reuse is scoped to the action and arguments. Only the repeated get
        # has a matching baseline; create and get must remain isolated.
        assert "delta" not in results[1].structuredContent
        assert "delta" in results[2].structuredContent


def test_stdio_subminimum_quota_rejected_before_task_side_effect(tmp_path, monkeypatch):
    _, calls, results = _round_trip(tmp_path, [
        {"action": "task_create", "contract": _task_contract_payload("wire task"),
         "max_response_tokens": 127}], monkeypatch)
    assert results[0].structuredContent["success"] is False
    assert results[0].structuredContent["error"] == "budget_too_small"
    assert calls == []


@pytest.mark.parametrize("action", ["task_create", "task_resume"])
def test_stdio_tiny_mutation_budget_rejects_before_task_request(tmp_path, monkeypatch, action):
    _, calls, results = _round_trip(tmp_path, [
        {"action": action, **({"contract": _task_contract_payload("wire task")} if action == "task_create" else {}),
         "response_profile": "minimal", "max_response_tokens": 128}], monkeypatch)
    payload = results[0].structuredContent
    assert payload["success"] is False
    assert payload["error"] == "Mutation requires max_response_tokens of at least 512"
    assert payload["terminal"] is True and payload["retryable"] is False
    assert payload["operation_not_started"] is True
    assert payload["mutation_applied"] is False
    assert calls == []


def test_stdio_memory_task_preserves_upstream_error_state(tmp_path, monkeypatch):
    expected, _, results = _round_trip(tmp_path, [
        {"action": "task_resume", "max_response_tokens": 3200}], monkeypatch, upstream_failure=True)
    payload = results[0].structuredContent
    assert payload["success"] is False and payload["status_code"] == 409
    assert payload["error"] == "Task is cancelled"
    assert payload["terminal"] is True and payload["retryable"] is False
    assert payload["task"]["checkpoint"]["state_data"]["memory_context"] == expected


def test_stdio_tiny_memory_budget_keeps_upstream_failure_identity(tmp_path, monkeypatch):
    _, _, results = _round_trip(tmp_path, [
        {"action": "task_get", "max_response_tokens": 128}], monkeypatch, upstream_failure=True)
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
    assert "response_budget" not in structured


def test_task_memory_wire_keeps_unchanged_and_replay_metadata_when_optional_fields_are_trimmed(tmp_path):
    from local_ai_hub import mcp_server
    from local_ai_hub.project_config import resolve_project_context

    repository_id = resolve_project_context(tmp_path, tmp_path).coordination_id
    checkpoint_revision = "c" * 64
    binding_revision = "d" * 64
    attempt_fence = {
        "resource": str(tmp_path), "work_id": TASK_ID, "attempt_id": "attempt-wire",
        "owner_id": "wire-owner", "fencing_token": 7, "expires_at": 4102444800.0,
        "scope_id": "scope-wire",
    }
    value = {"success": True, "task_id": TASK_ID, "unchanged": True, "reused": True,
             "attempt_fence": attempt_fence,
             "optional_blob": "x" * 20000,
             "task": {"task_id": TASK_ID, "status": "active", "checkpoint_revision": checkpoint_revision,
                      "binding_revision": binding_revision, "checkpoint": {
                 "state_data": {"memory_context": _memory(repository_id, root=str(tmp_path))}}}}
    contents, structured = mcp_server._mcp_budget_payload("local_ai_coord", {
        "action": "task_get", "max_response_tokens": 2000,
    }, value)
    assert structured["success"] is True
    assert structured["unchanged"] is True
    assert structured["reused"] is True
    assert structured["task"]["checkpoint_revision"] == checkpoint_revision
    assert structured["task"]["binding_revision"] == binding_revision
    assert structured["attempt_fence"] == attempt_fence
    assert structured["task"]["checkpoint"]["state_data"]["memory_context"] == (
        value["task"]["checkpoint"]["state_data"]["memory_context"]
    )
    wire = {"content": [{"type": "text", "text": contents[0].text}],
            "structuredContent": structured, "isError": False}
    assert json_tokens(wire) <= 2000


def test_task_get_keeps_checkpoint_revision_without_memory_context(tmp_path):
    from local_ai_hub import mcp_server

    checkpoint_revision = "a" * 64
    contents, structured = mcp_server._mcp_budget_payload("local_ai_coord", {
        "action": "task_get", "max_response_tokens": 2000,
    }, {
        "success": True,
        "task": {"task_id": TASK_ID, "status": "running", "checkpoint_revision": checkpoint_revision,
                 "checkpoint": {"state_data": {}}},
    })

    assert structured["success"] is True
    assert structured["task"]["checkpoint_revision"] == checkpoint_revision


def test_task_minimal_summary_retains_binding_and_checkpoint_revisions_with_fence():
    fence = {"attempt_id": "attempt-1", "fencing_token": 4}
    result = task_minimal_response({
        "success": True, "attempt_fence": fence,
        "task": {"task_id": TASK_ID, "status": "active", "checkpoint_revision": "a" * 64,
                 "binding_revision": "b" * 64, "checkpoint": {"state_data": {"private": "omitted"}}},
    })

    assert result["checkpoint_revision"] == "a" * 64
    assert result["binding_revision"] == "b" * 64
    assert result["attempt_fence"] == fence
    assert result["partial"] is True and result["complete"] is False
    assert "task" not in result
    assert result["omitted_fields"] == ["task.checkpoint"]


def test_stdio_task_get_delivers_checkpoint_revision_from_hub(tmp_path, monkeypatch):
    _, _, results = _round_trip(tmp_path, [
        {"action": "task_create", "contract": _task_contract_payload("Verify renderer cache theme revision")},
        {"action": "task_get"},
    ], monkeypatch, real_store=True)

    payload = results[1].structuredContent
    assert payload["success"] is True, payload
    assert len(payload["task"]["checkpoint_revision"]) == 64
