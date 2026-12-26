"""Real local HTTP + actual desktop IPC subprocess; no external models or production state."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sqlite3
import sys
import threading
import traceback

import pytest

from local_ai_hub import http_server
from local_ai_hub.app import LocalAIApp
from local_ai_hub.endpoint_stats import EndpointStatsStore
from tests.source_desktop_command import source_desktop_command

ROOT = Path(__file__).resolve().parents[1]


def _offline_runtime_config(root: Path) -> str:
    """Disable optional startup services and isolate any installation paths."""
    return (
        "\n[code_intelligence]\nenabled = false\nserena_enabled = false\npreprocess_serena = false"
        + "\n[setup]\ninstall_optional_tools = false\ninstall_dir = " + json.dumps(str(root / "installation"))
        + "\n[prewarm]\nenabled = false\n[models]\nallow_hf_downloads = false\n"
    )


def test_handoff_http_and_cli_roundtrips_preserve_original_lineage(tmp_path, monkeypatch):
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_tasks import GoalContract
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    root = tmp_path / "project"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)
    (metadata / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    (metadata / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True, timeout=10)
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub/project.json", ".local-ai-hub/.gitignore"],
                   check=True, capture_output=True, timeout=10)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Desktop Test",
                    "-c", "user.email=desktop@example.invalid", "-c", "commit.gpgsign=false",
                    "commit", "-qm", "Fixture baseline"], check=True, capture_output=True, timeout=10)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    app = None
    thread = None
    config = tmp_path / "handoff.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n[server]\nbind = \"127.0.0.1\"\n"
        + "port = " + str(server.server_address[1]) + "\n"
        + "state_dir = " + json.dumps(str(tmp_path / "state"))
        + "\nauto_start_ollama = false\n[ollama]\nenabled = false\n[smart_ollama]\nenabled = false"
        + "\n[observability]\nenabled = false\n[background_gpu]\nenabled = false"
        + "\n[preprocessing]\nenabled = false\n[agent_state]\nenabled = true"
        + "\n[telemetry]\nmode = \"minimal\"\nagent_diagnostics = false"
        + "\n[agent_output]\ndetailed_diagnostics = false\n[security]\nallowed_roots = "
        + json.dumps([str(root)]) + "\n" + _offline_runtime_config(tmp_path),
        encoding="utf-8",
    )

    def cli(action, *arguments):
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools/hubctl.py"), "knowledge", action,
             "--root", str(root), "--config", str(config), "--no-auto-start", *arguments],
            capture_output=True, text=True, encoding="utf-8", timeout=30, cwd=ROOT,
            env={**os.environ, "LOCAL_AI_CONFIG": str(config)},
        )
        assert result.returncode == 0, (result.stdout, result.stderr)
        return json.loads(result.stdout)

    try:
        app = LocalAIApp(str(config))
        monkeypatch.setattr(http_server, "APP", app)
        assert app.debug_traces.enabled is False
        task = app.agent_tasks.create(
            GoalContract(goal="Continue the portable task", description="Current task intent",
                         acceptance_criteria=("Run current tests",),
                         constraints=("Preserve the public API",),
                         slo_profile={"verified_execution": {"version": 1, "units": {
                             "Run current tests": {"evidence_type": "test"},
                         }}}),
            ScopeContext(), task_id="original-task", repo_root=str(root), actor="local-operator",
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        initial = cli("handoff-export", "--task-id", task.task_id)
        handoff_id = initial["record"]["id"]
        cli("handoff-export", "--task-id", task.task_id, "--apply", "--expected-revision=",
            "--preview-digest", initial["preview_digest"], "--operation-id", "initial-export")
        store = RepoKnowledgeStore(root)

        for cycle in range(2):
            preview = cli("handoff-resume", "--handoff-id", handoff_id)
            attempt_id = f"resumed-task-{cycle}"
            resumed = cli("handoff-resume", "--handoff-id", handoff_id, "--task-id", attempt_id,
                          "--expected-revision", preview["revision"],
                          "--preview-digest", preview["preview_digest"], "--apply")
            assert resumed["success"] is True
            assert resumed["task"]["status"] == "planned"
            assert resumed["task"]["verification_receipts"] == {}
            assert len(resumed["task"]["contract"]["constraints"]) == 2
            stored = app.agent_tasks.get(attempt_id)
            lineage = stored.checkpoint.state_data["_portable_attempt"]
            assert lineage["handoff_id"] == handoff_id
            assert lineage["handoff_revision"] == preview["revision"]

            # This is the native export path: a real CLI process fetches the
            # task through HTTP projection before deriving the shared record.
            exported = cli("handoff-export", "--task-id", attempt_id)
            assert exported["record"]["id"] == handoff_id
            assert exported["expected_revision"] == preview["revision"]
            assert resumed["task"]["checkpoint"]["state_data"]["_portable_attempt"] == lineage
            payload = exported["record"]["payload"]
            assert payload["origin_task_id"] == task.task_id
            assert payload["previous_attempt"] == {
                "attempt_id": attempt_id, "parent_revision": preview["revision"],
            }
            assert payload["contract"]["constraints"] == list(task.contract.constraints)
            assert payload["contract"]["description"] == task.contract.description
            saved = cli("handoff-export", "--task-id", attempt_id, "--apply",
                        "--expected-revision", exported["expected_revision"],
                        "--preview-digest", exported["preview_digest"],
                        "--operation-id", f"reexport-{cycle}")
            assert saved["success"] is True and saved["handoff_id"] == handoff_id
            assert store.get("handoff", handoff_id, verify_sources=False)["record"] == exported["record"]

        assert [path.stem for path in (metadata / "agent-os/handoffs").glob("*.json")] == [handoff_id]
    finally:
        if thread is not None:
            server.shutdown()
            thread.join(timeout=3)
        server.server_close()
        if app is not None:
            app.close()


def test_work_order_inventory_live_http_and_ipc_is_root_scoped_and_metadata_only(tmp_path, monkeypatch):
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    app = None
    thread = None
    roots = [tmp_path / "a" / "repo", tmp_path / "b" / "repo"]
    for root in roots:
        root.mkdir(parents=True)
    config = tmp_path / "desktop-work-order.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n[server]\n"
        + "port = " + str(server.server_address[1]) + "\n"
        + "state_dir = " + json.dumps(str(tmp_path / "state"))
        + "\nauto_start_ollama = false\n[ollama]\nenabled = false\n[smart_ollama]\nenabled = false"
        + "\n[observability]\nenabled = false\n[background_gpu]\nenabled = false"
        + "\n[preprocessing]\nenabled = false\n[agent_state]\nenabled = true\n"
        + _offline_runtime_config(tmp_path),
        encoding="utf-8",
    )

    def call(root):
        env = os.environ.copy()
        env["LOCAL_AI_CONFIG"] = str(config)
        result = subprocess.run(
            source_desktop_command(ROOT, "--bridge", "--config", str(config)),
            input=json.dumps({"op": "work_order", "args": {
                "action": "inventory", "root": str(root), "status": "", "limit": 25,
                "offset": 0, "sort": "created_at", "descending": True,
            }}),
            capture_output=True, text=True, encoding="utf-8", timeout=40,
            env=env, cwd=ROOT, check=True,
        )
        return json.loads(result.stdout)

    def call_recovery_journal():
        env = os.environ.copy()
        env["LOCAL_AI_CONFIG"] = str(config)
        result = subprocess.run(
            source_desktop_command(ROOT, "--bridge", "--config", str(config)),
            input=json.dumps({"op": "recovery_journal_inventory", "args": {
                "state": "", "journal_action": "", "since_seconds": 0,
                "limit": 50, "offset": 0, "sort": "updated_at", "descending": True,
            }}),
            capture_output=True, text=True, encoding="utf-8", timeout=40,
            env=env, cwd=ROOT, check=True,
        )
        return json.loads(result.stdout)

    try:
        app = LocalAIApp(str(config))
        monkeypatch.setattr(http_server, "APP", app)
        work_db = app.work_orchestrator._connect()
        try:
            work_db.execute(
                "INSERT INTO work_orders(work_id,root,task,state,payload_json,result_json,cancel_requested,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,0,1,2)",
                ("desktop-work-0", str(roots[0]), "private task", "queued",
                 json.dumps({"task_id": "task-desktop-0", "private": "payload-secret"}),
                 json.dumps({"private": "result-secret"})),
            )
            work_db.commit()
        finally:
            work_db.close()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        own = call(roots[0])
        foreign = call(roots[1])
        assert own["ok"] and own["result"]["total"] == 1, own
        assert own["result"]["work_orders"] == [{
            "work_id": "desktop-work-0", "state": "queued", "created_at": 1.0,
            "updated_at": 2.0, "cancel_requested": False, "task_id": "task-desktop-0",
        }], own
        assert foreign["ok"] and foreign["result"]["work_orders"] == [], foreign
        assert "payload-secret" not in json.dumps(own) and "result-secret" not in json.dumps(own)
        journal = call_recovery_journal()
        assert journal["ok"] and journal["result"]["success"] is True, journal
        assert journal["result"]["has_more"] is False and journal["result"]["next_offset"] is None
        assert all(item["action"] != "/api/recovery-journal" for item in journal["result"]["requests"]), journal
        required_fields = {"request_id", "action", "state", "created_at", "updated_at", "status_code", "detail"}
        missing_fields = [sorted(required_fields - set(item)) for item in journal["result"]["requests"]]
        assert not any(missing_fields), (journal["result"]["requests"], missing_fields)
        assert "payload-secret" not in json.dumps(journal) and "result-secret" not in json.dumps(journal)
    finally:
        if thread is not None:
            server.shutdown()
            thread.join(timeout=3)
        server.server_close()
        if app is not None:
            app.close()


def test_desktop_bridge_roundtrip_and_scoped_reset(tmp_path, monkeypatch):
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    app = None
    thread = None
    config = tmp_path / "isolated.toml"
    roots = [tmp_path / "a" / "shared", tmp_path / "b" / "shared"]
    for root in roots:
        root.mkdir(parents=True)
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n[server]\n"
        + "port = " + str(server.server_address[1]) + "\n"
        + "state_dir = " + json.dumps(str(tmp_path / "state"))
        + "\nauto_start_ollama = false\n[ollama]\nenabled = false\n[smart_ollama]\nenabled = false"
        + "\n[observability]\nenabled = false\n[background_gpu]\nenabled = false"
        + "\n[preprocessing]\nenabled = false\n[agent_state]\nenabled = true\n"
        + _offline_runtime_config(tmp_path),
        encoding="utf-8",
    )

    def call(op, **args):
        env = os.environ.copy()
        env["LOCAL_AI_CONFIG"] = str(config)
        result = subprocess.run(
            source_desktop_command(ROOT, "--bridge", "--config", str(config)),
            input=json.dumps({"op": op, "args": args}), capture_output=True,
            text=True, encoding="utf-8", timeout=40, env=env, cwd=ROOT, check=True,
        )
        response = json.loads(result.stdout)
        if response.get("ok") is False:
            frames = sys._current_frames()
            response["acceptance_runtime"] = {
                "active_http_handlers": getattr(server, "_active_handlers", None),
                "rejected_http_handlers": getattr(server, "_rejected_handlers", None),
                "handler_stacks": [
                    {
                        "name": thread.name,
                        "stack": traceback.format_list(traceback.extract_stack(frames[thread.ident])[-8:]),
                    }
                    for thread in threading.enumerate()
                    if thread.ident in frames and "process_request_thread" in thread.name
                ],
            }
        return response

    try:
        app = LocalAIApp(str(config))
        app.endpoint_stats = EndpointStatsStore(tmp_path / "endpoint-state")
        monkeypatch.setattr(http_server, "APP", app)
        for root in roots:
            app.endpoint_stats.record_call(item_type="mcp", item_name="test:isolated", duration_ms=2, root=str(root))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        probe = call("probe")
        assert probe["ok"] and probe["result"]["online"] is True, probe
        missing_root = tmp_path / "deleted-project" / "repo"
        missing_root.mkdir(parents=True)
        missing_root = missing_root.resolve()
        workspace = app.rag.workspace_id(str(missing_root))
        with app.preprocessor._db_lock:
            con = app.preprocessor._connect()
            try:
                con.execute(
                    "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
                    "VALUES(?,?, 'waiting','inventory',0,0)",
                    (str(missing_root), workspace),
                )
                con.commit()
            finally:
                con.close()
        missing_root.rmdir()
        overview = call("read", view="Overview")
        assert overview["ok"], overview
        aggregate = overview["result"]
        missing_project = next(
            project for project in aggregate["preprocessing"]["projects"]
            if project["root"] == str(missing_root)
        )
        assert missing_project["root_available"] is False
        assert aggregate["scheduler"]["inflight"] == 0
        assert aggregate["scheduler"]["pending_jobs_total"] == 0
        rejected_cleanup = call("global_preprocess", action="cleanup_deleted")
        assert rejected_cleanup["ok"] is False, rejected_cleanup
        cleanup = call("global_preprocess", action="cleanup_deleted", confirmed=True)
        assert cleanup["ok"] and cleanup["result"]["success"] is True, cleanup
        assert cleanup["result"]["pruned_projects"] == [str(missing_root.resolve())], cleanup
        first = call("read", view="Endpoint analytics", root=str(roots[0]))
        second = call("read", view="Endpoint analytics", root=str(roots[1]))
        assert first["ok"] and second["ok"], (first, second)
        assert first["result"]["root"] != second["result"]["root"]
        def recorded(response):
            return sum(item["calls"] for item in response["result"]["items"]
                       if item["name"] == "test:isolated" and item["type"] == "mcp")
        assert recorded(first) == 1
        assert recorded(second) == 1
        rejected = call("endpoint_reset", root=str(roots[0]))
        assert rejected["ok"] is False
        reset = call("endpoint_reset", root=str(roots[0]), confirmed=True)
        assert reset["ok"] and reset["result"]["reset"] is True, reset
        first = call("read", view="Endpoint analytics", root=str(roots[0]))
        second = call("read", view="Endpoint analytics", root=str(roots[1]))
        assert first["ok"] and second["ok"], (first, second)
        assert recorded(first) == 0
        assert recorded(second) == 1

        # Exercise actual plan storage, revision fences and scope using the
        # same bridge process and live HTTP transport, not mocked handlers.
        for index, root in enumerate(roots):
            subprocess.run(["git", "init", "-q", str(root)], check=True, timeout=10,
                           capture_output=True)
            subprocess.run(["git", "-C", str(root), "-c", "user.name=Desktop Test",
                            "-c", "user.email=desktop@example.invalid", "-c", "commit.gpgsign=false",
                            "commit", "--allow-empty", "-m", "Fixture baseline"],
                           check=True, timeout=10, capture_output=True)
            created = call("plan_create", root=str(root), id="plan_desktop",
                           title=f"Plan {index}", description=f"scope-{index}", confirmed=True)
            assert created["ok"], created
        # Agent OS memory remains session-scoped; repository knowledge uses the
        # separate versioned Knowledge workflow.
        session_ids = ["desktop-session-0", "desktop-session-1"]
        saved = []
        for index, root in enumerate(roots):
            record = call("memory_record", root=str(root), scope="session",
                          session_id=session_ids[index],
                          key="desktop-scope-marker", value=json.dumps(f"memory-{index}"),
                          kind="fact", confirmed=True)
            assert record["ok"] and record["result"]["success"] is True, record
            saved.append(record["result"]["record"]["record_id"])
        assert saved[0] != saved[1]
        for index, root in enumerate(roots):
            found = call("memory_find", root=str(root), scope="session",
                         session_id=session_ids[index], query="")
            assert found["ok"], found
            ids = {item["record_id"] for item in found["result"]["records"]}
            assert ids == {saved[index]}, found
        first_scope = {"root": str(roots[0]), "scope": "session",
                       "session_id": session_ids[0], "record_id": saved[0]}
        wrong_scope = {**first_scope, "session_id": session_ids[1]}
        detail = call("memory_get", **first_scope)
        assert detail["ok"] and detail["result"]["record"]["value"] == "memory-0", detail
        assert call("memory_get", **wrong_scope)["ok"] is False
        assert call("memory_quarantine", **first_scope, reason="fixture review")["ok"] is False
        assert call("memory_quarantine", **wrong_scope, reason="wrong root", confirmed=True)["ok"] is False
        quarantined = call("memory_quarantine", **first_scope, reason="fixture review", confirmed=True)
        assert quarantined["ok"] and quarantined["result"]["record"]["status"] == "quarantined", quarantined
        found = call("memory_find", root=str(roots[0]), scope="session",
                     session_id=session_ids[0],
                     key="desktop-scope-marker", status="quarantined", limit=25)
        assert found["ok"] and [row["record_id"] for row in found["result"]["records"]] == [saved[0]], found
        other = call("memory_find", root=str(roots[1]), scope="session",
                     session_id=session_ids[1],
                     key="desktop-scope-marker", status="quarantined", limit=25)
        assert other["ok"] and other["result"]["records"] == [], other
        wrong = call("memory_delete", root=str(roots[1]), scope="session",
                     session_id=session_ids[1],
                     record_id=saved[0], confirmed=True)
        assert wrong["ok"] is False, wrong
        missing_confirmation = call("memory_delete", root=str(roots[0]), scope="session",
                                    session_id=session_ids[0], record_id=saved[0])
        assert missing_confirmation["ok"] is False
        deleted = call("memory_delete", root=str(roots[0]), scope="session",
                       session_id=session_ids[0],
                       record_id=saved[0], confirmed=True)
        assert deleted["ok"] and deleted["result"]["deleted"] is True, deleted
        for index, root in enumerate(roots):
            found = call("memory_find", root=str(root), scope="session",
                         session_id=session_ids[index], query="")
            assert found["ok"], found
            ids = {item["record_id"] for item in found["result"]["records"]}
            assert (saved[index] in ids) == (index == 1), found

        # Real task contract creation, scoped paging and completion gating.
        from local_ai_hub.agent_tasks import GoalContract, ScopeContext

        task_ids = []
        for index, root in enumerate(roots):
            created = call("task_create", root=str(root), goal=f"Desktop task fixture {index}",
                           criteria="test: verified test result", description="fixture contract",
                           constraints="no external calls", non_goals="unrelated repositories",
                           scope="repository", risk="critical", slo='{"latency_ms": 100}', confirmed=True)
            assert created["ok"], created
            task = created["result"]["task"]
            assert task["contract"]["description"] == "fixture contract"
            assert task["contract"]["non_goals"] == ["unrelated repositories"]
            assert task["contract"]["constraints"] == ["no external calls"]
            assert task["contract"]["risk_profile"] == "critical"
            task_ids.append(task["task_id"])
            if index == 0:
                # Seed additional real store records to force cursor continuation
                # without spawning another 25 Python adapter processes.
                context = ScopeContext.from_dict(task["context"])
                for number in range(25):
                    app.agent_tasks.create(
                        GoalContract(
                            goal=f"Desktop task fixture page {number}",
                            acceptance_criteria=("fixture task persists",),
                            slo_profile={"verified_execution": {"version": 1, "units": {
                                "fixture task persists": {"evidence_type": "source_review"},
                            }}},
                        ),
                        context, repo_root=str(root), actor="desktop-fixture",
                    )
        first_page = call("task_page", root=str(roots[0]), query="Desktop task fixture", status="planned", limit=25)
        assert first_page["ok"], first_page
        page = first_page["result"]
        assert page["has_more"] is True and len(page["tasks"]) == 25
        next_page = call("task_page", root=str(roots[0]), query="Desktop task fixture", status="planned",
                         limit=25, offset=page["next_offset"])
        assert next_page["ok"], next_page
        assert next_page["result"]["has_more"] is False and len(next_page["result"]["tasks"]) == 1
        first_ids = {row["task_id"] for row in page["tasks"]}
        next_ids = {row["task_id"] for row in next_page["result"]["tasks"]}
        assert not first_ids.intersection(next_ids)
        assert task_ids[0] in first_ids | next_ids and task_ids[1] not in first_ids | next_ids
        other_page = call("task_page", root=str(roots[1]), query="Desktop task fixture", status="planned", limit=25)
        assert other_page["ok"] and [row["task_id"] for row in other_page["result"]["tasks"]] == [task_ids[1]]
        # Native inspection is read-only: no fabricated mutation confirmation.
        inspected = call("task", root=str(roots[0]), id=task_ids[0], action="get")
        assert inspected["ok"], inspected
        assert inspected["result"]["task"]["task_id"] == task_ids[0]
        assert inspected["result"]["task"]["contract"]["goal"] == "Desktop task fixture 0"
        for root, task_id in ((roots[1], task_ids[0]), (roots[0], "task_missing_for_desktop")):
            unavailable = call("task", root=str(root), id=task_id, action="get")
            assert unavailable["ok"] is False, unavailable
            assert "confirmation" not in unavailable["error"].lower(), unavailable

        unchanged = app.agent_tasks.get(task_ids[0], repo_root=str(roots[0])).to_dict()
        for action in ("revise", "complete", "fail", "transition"):
            rejected = call("task", root=str(roots[0]), id=task_ids[0], action=action,
                            status="active", reason="must require operator confirmation")
            assert rejected["ok"] is False, rejected
            assert "Explicit confirmation required" in rejected["error"], rejected
        assert app.agent_tasks.get(task_ids[0], repo_root=str(roots[0])).to_dict() == unchanged

        active = call("task", root=str(roots[0]), id=task_ids[0], action="transition",
                      status="active", reason="fixture started", confirmed=True)
        assert active["ok"], active
        verifying = call("task", root=str(roots[0]), id=task_ids[0], action="transition",
                         status="verifying", reason="fixture verification", confirmed=True)
        assert verifying["ok"], verifying
        completed = call("task", root=str(roots[0]), id=task_ids[0], action="complete",
                         reason="must not complete without receipt", confirmed=True)
        assert completed["ok"] is False, completed
        current = call("task", root=str(roots[0]), id=task_ids[0], action="get")
        assert current["ok"] and current["result"]["task"]["status"] == "verifying", current
        gate = call("task_gate", root=str(roots[0]), id=task_ids[0])
        assert gate["ok"], gate
        assert gate["result"]["completion"]["task_id"] == task_ids[0]
        assert gate["result"]["completion"]["complete"] is False
        assert "verified test result" in gate["result"]["completion"]["unsatisfied_criteria"]
        assert call("task_gate", root=str(roots[1]), id=task_ids[0])["ok"] is False

        stream = f"task:{task_ids[0]}"
        history = call("event_page", root=str(roots[0]), stream=stream, after=0)
        assert history["ok"] and history["result"]["events"], history
        assert {event["stream_id"] for event in history["result"]["events"]} == {stream}
        assert call("event_page", root=str(roots[1]), stream=stream, after=0)["ok"] is False

        # Incident inventory and search use the current canonical repository lookup.
        for root in roots:
            inventory = call("incident_list", root=str(root), status="", limit=25)
            assert inventory["ok"], inventory
            found = call("incident_find", root=str(root), query="parser mismatch", limit=25)
            assert found["ok"], found

        original = call("plan_detail", root=str(roots[0]), id="plan_desktop")
        assert original["ok"], original
        revision = original["result"]["file_revision"]
        added = call("plan_task_create", root=str(roots[0]), id="plan_desktop",
                     task_id="task_desktop", revision=revision, title="Task",
                     description="preserve this description", criteria="source_review: first\ntest: second",
                     confirmed=True)
        assert added["ok"], added
        current = call("plan_detail", root=str(roots[0]), id="plan_desktop")
        assert current["ok"], current
        current_revision = current["result"]["file_revision"]
        duplicate = call("plan_task_create", root=str(roots[0]), id="plan_desktop",
                         task_id="task_desktop", revision=current_revision,
                         title="must not replace", confirmed=True)
        assert duplicate["ok"] is False
        stale = call("plan_task_edit", root=str(roots[0]), id="plan_desktop",
                     task_id="task_desktop", revision=revision, title="stale", confirmed=True)
        assert stale["ok"] is False
        edited = call("plan_task_edit", root=str(roots[0]), id="plan_desktop",
                      task_id="task_desktop", revision=current_revision,
                      next_action="verify", confirmed=True)
        assert edited["ok"], edited
        own = call("plan_detail", root=str(roots[0]), id="plan_desktop")
        foreign = call("plan_detail", root=str(roots[1]), id="plan_desktop")
        assert own["ok"] and foreign["ok"], (own, foreign)
        task = own["result"]["plan"]["tasks"]["task_desktop"]
        assert task["title"] == "Task" and task["description"] == "preserve this description"
        assert task["acceptance_criteria"] == ["first", "second"]
        assert task["verified_execution"]["units"]["first"]["evidence_type"] == "source_review"
        assert task["verified_execution"]["units"]["second"]["evidence_type"] == "test"
        assert task["next_action"] == "verify"
        assert foreign["result"]["plan"]["description"] == "scope-1"
        assert foreign["result"]["plan"]["tasks"] == {}
        # The all-plan board must be usable before a card is selected.
        board = call("plan_board", root=str(roots[0]))
        assert board["ok"], board
        assert any(card["task_id"] == "task_desktop"
                   for cards in board["result"]["columns"].values() for card in cards)
        briefing = call("session_briefing", root=str(roots[0]), include=["board", "plans"])
        assert briefing["ok"] and briefing["result"]["success"] is True, briefing
        other_board = call("plan_board", root=str(roots[1]))
        assert other_board["ok"] and other_board["result"]["total_items"] == 0, other_board
        listed = call("plans", root=str(roots[0]), query="scope-0", lifecycle="active", limit=25)
        assert listed["ok"] and listed["result"]["count"] == 1, listed
        assert listed["result"]["desktop_list_limit"] == 25
        valid = call("plan_validate", root=str(roots[0]), id="plan_desktop")
        assert valid["ok"] and valid["result"]["valid"] is True, valid
        # A real Agent OS task is bound only to an exact reviewed plan card
        # with matching criteria and a persisted session. Other roots cannot
        # bind the task even if they have a same-named plan.
        execution = call("task_create", root=str(roots[0]), goal="Execute reviewed plan card",
                         criteria="source_review: first\ntest: second", session_id="desktop-binding-session", confirmed=True)
        assert execution["ok"], execution
        assert execution["result"]["task"]["contract"]["slo_profile"]["verified_execution"] == task["verified_execution"]
        execution_id = execution["result"]["task"]["task_id"]
        assert execution["result"]["task"]["context"]["session_id"] == "desktop-binding-session"
        bind_args = dict(root=str(roots[0]), id="plan_desktop", task_id="task_desktop",
                         execution_id=execution_id, revision=own["result"]["file_revision"])
        assert call("plan_bind_task", **bind_args)["ok"] is False
        assert call("plan_bind_task", **{**bind_args, "root": str(roots[1])}, confirmed=True)["ok"] is False
        assert call("plan_bind_task", **{**bind_args, "revision": revision}, confirmed=True)["ok"] is False
        bound = call("plan_bind_task", **bind_args, confirmed=True)
        assert bound["ok"], bound
        assert bound["result"]["task_id"] == execution_id
        assert bound["result"]["plan_task_id"] == "task_desktop"
        assert bound["result"]["session_id"] == "desktop-binding-session"
        own = call("plan_detail", root=str(roots[0]), id="plan_desktop")
        assert own["ok"] and own["result"]["file_revision"] == bound["result"]["file_revision"]
        # Metadata and dependencies use the canonical revision CAS, with
        # server-side dependency/cycle validation and isolation.
        initial_revision = own["result"]["file_revision"]
        changed = call("plan_update", root=str(roots[0]), id="plan_desktop",
                       revision=initial_revision, lifecycle="paused", accountable_role="reviewer",
                       default_target_ref="refs/heads/master", confirmed=True)
        assert changed["ok"], changed
        paused = call("plan_detail", root=str(roots[0]), id="plan_desktop")
        assert paused["result"]["plan"]["lifecycle"] == "paused"
        assert paused["result"]["plan"]["accountable_role"] == "reviewer"
        refused = call("plan_update", root=str(roots[0]), id="plan_desktop",
                       revision=paused["result"]["file_revision"], lifecycle="completed", confirmed=True)
        assert refused["ok"] is False
        dependency = [{"plan_id": "plan_desktop", "task_id": "task_desktop"}]
        child = call("plan_task_create", root=str(roots[0]), id="plan_desktop",
                     revision=paused["result"]["file_revision"], task_id="task_child",
                     title="Dependent analysis", kind="analysis", work_phase="discovery",
                     order="7", depends_on_json=json.dumps(dependency), confirmed=True)
        assert child["ok"], child
        own = call("plan_detail", root=str(roots[0]), id="plan_desktop")
        task = own["result"]["plan"]["tasks"]["task_child"]
        assert task["depends_on"] == dependency and task["kind"] == "analysis"
        assert task["work_phase"] == "discovery" and task["order"] == 7
        cyclic = call("plan_task_edit", root=str(roots[0]), id="plan_desktop",
                      revision=own["result"]["file_revision"], task_id="task_desktop",
                      depends_on_json=json.dumps([{"plan_id": "plan_desktop", "task_id": "task_child"}]),
                      confirmed=True)
        assert cyclic["ok"] is False
        unchanged = call("plan_detail", root=str(roots[0]), id="plan_desktop")
        assert unchanged["result"]["file_revision"] == own["result"]["file_revision"]
        archive = dict(root=str(roots[0]), id="plan_desktop",
                       revision=own["result"]["file_revision"])
        assert call("plan_archive", **archive)["ok"] is False
        assert call("plan_archive", **{**archive, "revision": revision}, confirmed=True)["ok"] is False
        archived = call("plan_archive", **archive, confirmed=True)
        assert archived["ok"], archived
        own = call("plan_detail", root=str(roots[0]), id="plan_desktop")
        foreign = call("plan_detail", root=str(roots[1]), id="plan_desktop")
        assert own["result"]["plan"]["lifecycle"] == "archived"
        assert foreign["result"]["plan"]["lifecycle"] == "active"
        board = call("plan_board", root=str(roots[0]))
        assert board["ok"] and board["result"]["total_items"] == 0, board
    finally:
        if thread is not None:
            server.shutdown()
            thread.join(timeout=3)
        server.server_close()
        if app is not None:
            app.close()
    # The adapter is no longer connected; a read must not launch a new service.
    # The existing client is auto_start=False, verified by the unit contract too.
    result = call("probe")
    assert result["ok"] and result["result"]["online"] is False
    result = call("read", view="Endpoint analytics", root=str(roots[0]))
    assert result["ok"] is False


def test_timeline_storage_failure_is_not_an_empty_success():
    from local_ai_hub.telemetry_queries import TelemetryQueryMixin

    class UnavailableStore:
        enabled = True

        def _connect(self):
            raise sqlite3.OperationalError("database unavailable")

    with pytest.raises(sqlite3.OperationalError, match="unavailable"):
        TelemetryQueryMixin.get_timeline_page(UnavailableStore(), 50, _flush=False)


@pytest.mark.skipif(
    sys.platform != "linux" or os.environ.get("LOCAL_AI_RUN_DESKTOP_LIFECYCLE_SMOKE") != "1",
    reason="isolated Linux detached-supervisor acceptance is an explicit CI job",
)
def test_desktop_supervisor_lifecycle(tmp_path):
    import socket
    import time
    from local_ai_hub.process_utils import process_owner_state, terminate_owned_process

    # No installed user unit, production config, default ports or model servers.
    # A real detached supervisor and its real Hub child are required.
    home = tmp_path / "home"
    home.mkdir()
    state = tmp_path / "state"
    config = tmp_path / "lifecycle.toml"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n[server]\n"
        + f"port = {port}\nstate_dir = " + json.dumps(str(state))
        + "\nauto_start_ollama = false\n[ollama]\nenabled = false\n[smart_ollama]\nenabled = false"
        + "\n[llama_cpp]\nmode = 'off'\n[observability]\nenabled = false"
        + "\n[background_gpu]\nenabled = false\n[preprocessing]\nenabled = false"
        + "\n[mcp_http]\nenabled = false\n[headless]\nmanage_ollama = false"
        + "\nstop_managed_ollama_on_stop = false\nstartup_grace_seconds = 20"
        + "\nunhealthy_grace_seconds = 10\nhealth_check_interval_seconds = 0.5\n"
        + _offline_runtime_config(tmp_path),
        encoding="utf-8",
    )
    env = {**os.environ, "HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"),
           "XDG_CACHE_HOME": str(home / ".cache"), "XDG_DATA_HOME": str(home / ".local/share"),
           "LOCAL_AI_CONFIG": str(config)}
    env.pop("DBUS_SESSION_BUS_ADDRESS", None)

    def call(op, **args):
        result = subprocess.run(
            [sys.executable, str(ROOT / "tools/desktop.py"), "--bridge", "--config", str(config)],
            input=json.dumps({"op": op, "args": args}), capture_output=True,
            text=True, encoding="utf-8", timeout=150, env=env, cwd=ROOT, check=True,
        )
        return json.loads(result.stdout)

    def owner(role):
        value = json.loads((state / f"{role}.owner.json").read_text(encoding="utf-8"))
        assert process_owner_state(value, state, role) == "owned"
        return value

    def assert_stopped(owners):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if all(process_owner_state(value, state, role) == "stale" for role, value in owners.items()):
                break
            time.sleep(0.1)
        else:
            pytest.fail("Previous owned supervisor or Hub identity remains live or unverified")
        assert call("probe")["result"]["online"] is False
        with socket.socket() as sock:
            sock.settimeout(1)
            assert sock.connect_ex(("127.0.0.1", port)) != 0

    try:
        assert call("probe")["result"]["online"] is False
        started = call("lifecycle", action="start", confirmed=True)
        assert started["ok"], started
        assert call("probe")["result"]["online"] is True
        first = {role: owner(role) for role in ("supervisor", "hub")}
        repeated = call("lifecycle", action="start", confirmed=True)
        assert repeated["ok"], repeated
        assert all(owner(role) == value for role, value in first.items())
        rejected = call("lifecycle", action="stop")
        assert rejected["ok"] is False
        assert call("probe")["result"]["online"] is True
        restarted = call("lifecycle", action="restart", confirmed=True)
        assert restarted["ok"], restarted
        second = {role: owner(role) for role in ("supervisor", "hub")}
        assert all(second[role] != value for role, value in first.items())
        assert all(process_owner_state(value, state, role) == "stale" for role, value in first.items())
        assert call("probe")["result"]["online"] is True
        stopped = call("lifecycle", action="stop", confirmed=True)
        assert stopped["ok"], stopped
        assert_stopped(second)
        assert (state / "service.disabled").is_file()
        again = call("lifecycle", action="stop", confirmed=True)
        assert again["ok"], again

        # Uninstall must retire the real Hub child as well as its supervisor
        # before the installation's interpreter and loaded files can be removed.
        started = call("lifecycle", action="start", confirmed=True)
        assert started["ok"], started
        third = {role: owner(role) for role in ("supervisor", "hub")}
        uninstalled = subprocess.run(
            [sys.executable, str(ROOT / "tools/service.py"), "uninstall"],
            capture_output=True, text=True, encoding="utf-8", timeout=45,
            env=env, cwd=ROOT, check=False,
        )
        assert uninstalled.returncode == 0, (uninstalled.stdout, uninstalled.stderr)
        assert uninstalled.stdout.strip() == "uninstalled"
        assert_stopped(third)
        assert not (state / "service.managed").exists()
    finally:
        # On failure, only terminate identities proven to belong to this
        # temporary state directory; never use a listening PID alone.
        state.mkdir(exist_ok=True)
        (state / "service.disabled").touch()
        for role in ("supervisor", "hub"):
            try:
                value = json.loads((state / f"{role}.owner.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if process_owner_state(value, state, role) == "owned":
                assert terminate_owned_process(value, state, role, grace_seconds=5.0)


def test_desktop_ollama_management_through_real_http_and_ipc(tmp_path, monkeypatch):
    """The backend is a local protocol fixture; no model download or inference."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    installed = {"fixture:7b", "fixture:7b-large"}
    resident = {"fixture:7b"}
    mutations = []
    state = {"ps_available": True}

    class OllamaFixture(BaseHTTPRequestHandler):
        def reply(self, status, payload):
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/api/tags":
                self.reply(200, {"models": [{"name": name, "size": 1000} for name in sorted(installed)]})
            elif self.path == "/api/ps":
                if state["ps_available"]:
                    self.reply(200, {"models": [{"model": name, "size_vram": 1024} for name in sorted(resident)]})
                else:
                    self.reply(503, {"error": "fixture unavailable"})
            else:
                self.reply(404, {"error": "not found"})

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/pull":
                name = payload["name"]
                mutations.append(("pull", name))
                installed.add(name)
                self.reply(200, {"status": "success"})
            else:
                self.reply(404, {"error": "not found"})

        def do_DELETE(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/delete" and payload["name"] in installed:
                name = payload["name"]
                mutations.append(("delete", name))
                installed.remove(name)
                self.reply(200, {})
            else:
                self.reply(404, {"error": "not found"})

        def log_message(self, *_args):
            pass

    backend = ThreadingHTTPServer(("127.0.0.1", 0), OllamaFixture)
    backend_thread = threading.Thread(target=backend.serve_forever, daemon=True)
    backend_thread.start()
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    config = tmp_path / "isolated-models.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n[server]\n"
        + "port = " + str(server.server_address[1])
        + "\nstate_dir = " + json.dumps(str(tmp_path / "state"))
        + "\nauto_start_ollama = false\nollama_url = "
        + json.dumps(f"http://127.0.0.1:{backend.server_address[1]}")
        + "\n[ollama]\nenabled = false\n[smart_ollama]\nenabled = false\n[observability]\nenabled = false"
        + "\n[background_gpu]\nenabled = false\n[preprocessing]\nenabled = false\n"
        + _offline_runtime_config(tmp_path),
        encoding="utf-8",
    )
    app = None
    thread = None

    def call(op, **args):
        result = subprocess.run(
            source_desktop_command(ROOT, "--bridge", "--config", str(config)),
            input=json.dumps({"op": op, "args": args}), capture_output=True, text=True,
            encoding="utf-8", timeout=40, cwd=ROOT, check=True,
        )
        return json.loads(result.stdout)

    try:
        app = LocalAIApp(str(config))
        monkeypatch.setattr(http_server, "APP", app)
        # Enable only the admin fixture's configuration read after constructing
        # the isolated disabled runtime. No background model process is started.
        app.config["ollama"]["enabled"] = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        inventory = call("read", view="Ollama management")
        assert inventory["ok"], inventory
        assert inventory["result"]["running_status_available"] is True
        models = {row["name"]: row for row in inventory["result"]["models"]}
        assert models["fixture:7b"]["running"] is True
        assert models["fixture:7b-large"]["running"] is False
        assert not call("model_manage", action="delete", model="fixture:7b", confirmed=True)["ok"]
        assert not call("model_manage", action="delete", model="fixture:7b-large")["ok"]
        state["ps_available"] = False
        unknown = call("read", view="Ollama management")
        assert unknown["ok"] and unknown["result"]["running_status_available"] is False
        assert all(row["running"] is None and row["vram_mb"] is None for row in unknown["result"]["models"])
        assert not call("model_manage", action="delete", model="fixture:7b-large", confirmed=True)["ok"]
        assert mutations == []
        state["ps_available"] = True
        removed = call("model_manage", action="delete", model="fixture:7b-large", confirmed=True)
        assert removed["ok"] and removed["result"]["deleted"] == "fixture:7b-large", removed
        pulled = call("model_manage", action="pull", model="fixture:new", confirmed=True)
        assert pulled["ok"] and pulled["result"]["pulled"] == "fixture:new", pulled
        assert mutations == [("delete", "fixture:7b-large"), ("pull", "fixture:new")]
        assert installed == {"fixture:7b", "fixture:new"}

        observed = {
            "complete": False,
            "backend_available": True,
            "models": [
                {"name": "fixture:7b", "backend": "ollama", "endpoint_id": "private-fixture-endpoint"},
                {"name": "warming:3b", "backend": "llama.cpp-cpu", "status": "loading"},
            ],
        }
        monkeypatch.setattr(app.runtime, "loaded_model_inventory", lambda **_: observed)
        partial = call("read", view="Resident inventory")
        assert partial["ok"] and partial["result"]["success"] is True
        assert partial["result"]["loaded_models_available"] is False
        assert partial["result"]["loaded_model_inventory_partial"] is True
        assert partial["result"]["loaded_model_details"] == [{
            "name": "fixture:7b",
            "placement_observed": False,
            "placement_source": "unknown",
            "size_bytes": None,
            "vram_bytes": None,
            "cpu_bytes": None,
            "gpu_fraction": None,
            "cpu_offload_fraction": None,
            "context_length": None,
            "parameter_size": None,
            "quantization": None,
            "runner_memory_status": "unavailable",
            "runner_memory_effective_state": "unknown",
            "runner_memory_effective": None,
            "runner_resize_capabilities": None,
            "backend": "ollama",
        }]
        observed["backend_available"] = False
        unavailable = call("read", view="Resident inventory")
        assert unavailable["ok"] and unavailable["result"]["success"] is True
        assert unavailable["result"]["loaded_models_available"] is False
        assert unavailable["result"]["loaded_model_inventory_partial"] is False
        assert unavailable["result"]["loaded_model_details"] == []
    finally:
        if thread is not None:
            server.shutdown()
            thread.join(timeout=5)
        server.server_close()
        if app is not None:
            app.config["ollama"]["enabled"] = False
            app.close()
        backend.shutdown()
        backend_thread.join(timeout=5)
        backend.server_close()
