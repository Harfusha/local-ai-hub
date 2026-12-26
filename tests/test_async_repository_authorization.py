from contextlib import closing
import json
import hashlib
import logging
import sqlite3
import threading
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.parse import urlencode

from local_ai_hub import http_server
from local_ai_hub.app_runtime import LocalAIApp
from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.evidence import EvidenceStore
from local_ai_hub.repository_scope import RepositoryScopeError, authorize_async_repository_payload
import pytest


def test_async_submit_and_dispatch_recheck_repository_scope(tmp_path, monkeypatch):
    root = tmp_path / "allowed"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "security": {"allowed_roots": [str(root)]}}
    submitted = []
    jobs = SimpleNamespace(ACTIONS={"review_diff", "reason", "route", "batch"},
                           submit=lambda action, payload: submitted.append((action, payload)) or {"success": True})
    telemetry = SimpleNamespace(record_live=lambda **kw: None, record_http=lambda **kw: None,
                                record_error=lambda **kw: None)
    services = SimpleNamespace(review_diff=lambda payload: {"success": True, "path": payload.get("path")})
    app = SimpleNamespace(config=config, async_jobs=jobs, services=services, recovery=None, telemetry=telemetry,
                          logger=logging.getLogger(__name__))
    app.evidence = EvidenceStore(tmp_path / "evidence-state")
    source = root / "sample.py"
    source.write_text("value = 1\n", encoding="utf-8")
    evidence_id = app.evidence.put(str(root.resolve()), {
        "path": "sample.py", "file_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "start_line": 1, "end_line": 1, "text": "value = 1",
    })
    assert evidence_id
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_hardware_capability_error", lambda *_args: None)
    monkeypatch.setattr(http_server.Handler, "_claim_recovery", lambda *_: True)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def submit(payload, endpoint="/api/async-jobs"):
        req = Request(base + endpoint, data=json.dumps(payload).encode(), method="POST",
                      headers={"Content-Type": "application/json", "Origin": base})
        try:
            with urlopen(req, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            with exc:
                return exc.code, json.load(exc)

    try:
        with pytest.raises(HTTPError) as denied_leases:
            urlopen(base + "/api/leases?" + urlencode({"root": str(outside)}), timeout=5)
        with denied_leases.value as response:
            assert response.code == 403 and json.load(response)["error_code"] == "root_not_allowed"
        for endpoint in ("/api/delegate", "/api/reason", "/api/review", "/api/second-opinion", "/api/compress"):
            for field in ("root", "cwd"):
                status, response = submit({field: str(outside)}, endpoint)
                assert status == 403 and response["error_code"] == "root_not_allowed"
        status, response = submit({"root": str(outside)}, "/api/solve/repo")
        assert status == 403 and response["error_code"] == "root_not_allowed"
        status, response = submit({"root": str(outside), "task": "Draft"}, "/api/task/speculative_draft")
        assert status == 403 and response["error_code"] == "root_not_allowed"
        for endpoint in ("/api/audit_dependencies", "/api/refactor_impact", "/api/resolve_imports",
                         "/api/search", "/api/evidence/verify"):
            status, response = submit({"root": str(outside)}, endpoint)
            assert status == 403 and response["error_code"] == "root_not_allowed", endpoint
        assert submit({"tasks": [{"root": str(outside)}]}, "/api/delegate/batch")[0] == 403
        supplied = {"diff": "diff --git a/a.py b/a.py\n+change\n", "path": "a.py"}
        assert submit(supplied, "/api/review/diff")[0] == 200
        assert submit({**supplied, "root": str(outside)}, "/api/review/diff")[0] == 403
        assert submit({"path": "a.py"}, "/api/review/diff")[0] == 400
        assert authorize_async_repository_payload(config, "review_diff", supplied) == supplied
        assert submit({"action": "submit", "job_action": "review_diff", **supplied})[0] == 200
        submitted.clear()
        assert submit({"action": "submit", "job_action": "review_diff", "root": str(outside)})[0] == 403
        assert submit({"action": " SUBMIT ", "job_action": "reason", "root": str(outside)})[0] == 403
        assert submit({"action": "submit", "job_action": "route", "path": "note.txt"})[0] == 400
        batch_status, batch_body = submit({"action": "submit", "job_action": "batch", "tasks": [{"root": str(outside)}]})
        assert batch_status == 403, batch_body
        assert submit({"action": "submit", "job_action": "reason", "cwd": str(outside)})[0] == 403
        assert not submitted
        assert submit({"action": "submit", "job_action": "review_diff", "root": str(root)})[0] == 200
        assert submitted[0][1]["root"] == str(root.resolve())
        assert submit({"evidence_id": evidence_id}, "/api/evidence/get")[1]["source_verified"] is True
        scoped = authorize_async_repository_payload(config, "route", {"root": str(root), "path": "note.txt"})
        assert AsyncJobManager._safe_payload(scoped)["path"] == "note.txt"
        database = tmp_path / "jobs.db"
        with closing(sqlite3.connect(database)) as con, con:
            con.execute("CREATE TABLE async_jobs(job_id TEXT, action TEXT, payload_json TEXT)")
            con.execute("INSERT INTO async_jobs VALUES(?,?,?)",
                        ("job", "review_diff", json.dumps({"root": str(root)})))
        manager = AsyncJobManager.__new__(AsyncJobManager)
        manager.config = config
        manager._connect = lambda: sqlite3.connect(database)
        jobs.authorize_job_repository_access = manager.authorize_job_repository_access
        jobs.result = lambda job_id: {"success": True, "result": "synthetic"}
        assert submit({"action": "result", "job_id": "job"})[0] == 200
        config["security"]["allowed_roots"] = []
        evidence_status, evidence_denied = submit({"evidence_id": evidence_id}, "/api/evidence/get")
        assert evidence_status == 404 and evidence_denied["error"] == "evidence not found"
        assert evidence_denied["success"] is False
        assert submit({"action": "result", "job_id": "job"})[0] == 403
        assert submit({"action": "inventory", "root": str(root)})[0] == 403
        denied = LocalAIApp._execute_async_task_admitted(app, "review_diff", {"root": str(root)})
        assert denied["error_code"] == "root_not_allowed" and denied["operation_not_started"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_stored_job_access_rechecks_scope_without_reading_result(tmp_path):
    root = tmp_path / "allowed"
    root.mkdir()
    database = tmp_path / "jobs.db"
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("CREATE TABLE async_jobs(job_id TEXT, action TEXT, payload_json TEXT)")
        con.execute("INSERT INTO async_jobs VALUES(?,?,?)",
                    ("job", "review_diff", json.dumps({"root": str(root)})))
    manager = AsyncJobManager.__new__(AsyncJobManager)
    manager.config = {"security": {"allowed_roots": [str(root)]}}
    manager._connect = lambda: sqlite3.connect(database)
    manager.authorize_job_repository_access("job")
    manager.config["security"]["allowed_roots"] = []
    with pytest.raises(RepositoryScopeError, match="no repository roots"):
        manager.authorize_job_repository_access("job")


def test_global_task_context_does_not_require_a_repository():
    payload = {"task_id": "global-task", "task": "Explain supplied text"}
    assert authorize_async_repository_payload({"security": {"allowed_roots": []}}, "reason", payload) == payload


def test_async_review_diff_uses_task_as_instructions():
    calls = []
    app = SimpleNamespace(config={}, services=SimpleNamespace(
        review_diff=lambda payload: calls.append(payload) or {"success": True}
    ))
    diff = "diff --git a/a b/a\n+change\n"
    LocalAIApp._execute_async_task_admitted(app, "review_diff", {"diff": diff, "task": "Check races"})
    assert calls[-1]["instructions"] == "Check races"
    LocalAIApp._execute_async_task_admitted(
        app, "review_diff", {"diff": diff, "task": "Check races", "instructions": "Check bounds"}
    )
    assert calls[-1]["instructions"] == "Check bounds"
