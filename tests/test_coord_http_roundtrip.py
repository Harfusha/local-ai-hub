import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from local_ai_hub.agent_identity import ScopeContext
from tests.agent_fixture_support import bootstrap_project, task_contract
from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_mcp_explicit_task_fencing import active_mcp as active_mcp, live_task_api as live_task_api


def _request(url, payload=None):
    request = Request(url, data=json.dumps(payload).encode() if payload is not None else None,
                      headers={"Content-Type": "application/json"} if payload is not None else {})
    try:
        response = urlopen(request, timeout=15)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, json.load(response)


def test_live_event_stream_replays_and_resumes(live_task_api):
    from local_ai_hub.agent_events import AgentEvent

    app, client, root = live_task_api
    task_id = "fixture-stream"
    project_id = bootstrap_project(root)
    app.agent_tasks.create(
        task_contract("Live stream fixture"),
        ScopeContext(repository_id=project_id, task_id=task_id, session_id="fixture-stream-session"),
        task_id=task_id, repo_root=str(root),
    )
    stream_id = "task:" + task_id

    def append(step):
        result = app.agent_state.append(AgentEvent.create(stream_id, "fixture.progress", {"step": step}))
        return result.event

    first = append(1)
    url = client.base_url + "/api/agent-state/events/stream?" + urlencode({
        "root": str(root), "stream_id": stream_id, "timeout": 1,
    })
    with urlopen(url, timeout=5) as response:
        assert response.headers.get_content_type() == "text/event-stream"
        second = append(2)
        content = response.read().decode()
    assert first.event_id in content
    assert second.event_id in content
    resume = Request(url, headers={"Last-Event-ID": str(first.seq)})
    with urlopen(resume, timeout=5) as response:
        resumed = response.read().decode()
    assert first.event_id not in resumed
    assert second.event_id in resumed


def test_incident_and_daemon_http_project_scope(running_http_hub, tmp_path):
    base_url, app = running_http_hub
    roots = [tmp_path / "first", tmp_path / "second"]
    for index, root in enumerate(roots):
        project_id = bootstrap_project(root)
        task_id = f"task-coord-{index}"
        app.agent_tasks.create(
            task_contract("Coordination fixture"),
            ScopeContext(repository_id=project_id, task_id=task_id, session_id=f"session-{index}"),
            task_id=task_id, repo_root=str(root),
        )

    incidents = f"{base_url}/api/agent-state/incidents"
    record = {"action": "record", "root": str(roots[0]), "operation_class": "test",
              "message": "Fixture timeout while reading", "state_revision": "fixture-revision",
              "root_cause": "Fixture reader exceeded its deadline", "exit_code": 1}
    status, saved = _request(incidents, record)
    assert status == 200 and saved["success"] and saved["incident"], saved
    incident_id = saved["incident"]["incident_id"]
    for root, expected in ((roots[0], True), (roots[1], False)):
        status, found = _request(incidents, {"action": "find", "root": str(root), "query": "Fixture timeout"})
        assert status == 200 and found["success"], found
        assert any(row["incident_id"] == incident_id for row in found["incidents"]) is expected
    status, invalid = _request(incidents, {**record, "verified_fix": "resolved"})
    assert status == 400 and invalid["success"] is False, invalid
    status, resolved = _request(incidents, {
        **record, "verified_fix": "Bound the fixture reader to its configured deadline and verified the retry.",
    })
    assert status == 200 and resolved["incident"]["resolved"] is True, resolved
    assert resolved["incident"]["incident_id"] == incident_id
    assert app.agent_tasks.get("task-coord-0", repo_root=str(roots[0])) is not None
    status, found = _request(incidents, {"action": "find", "root": str(roots[0]), "query": "Fixture timeout"})
    assert status == 200 and any(row["incident_id"] == incident_id and row["resolved"]
                                 for row in found["incidents"]), found

    for root, resolved, expected in ((roots[0], "true", True), (roots[0], "false", False), (roots[1], "true", False)):
        status, listing = _request(incidents + "?" + urlencode({"root": str(root), "resolved": resolved}))
        assert status == 200 and listing["success"], listing
        assert any(row["incident_id"] == incident_id for row in listing["incidents"]) is expected
    status, invalid_filter = _request(incidents + "?" + urlencode({"root": str(roots[0]), "resolved": "invalid"}))
    assert status == 400 and invalid_filter["success"] is False, invalid_filter

    daemons = f"{base_url}/api/agent-state/daemons?"
    status, listed = _request(daemons + urlencode({"root": str(roots[0]), "task_id": "task-coord-0"}))
    assert status == 200 and listed["success"] and listed["daemons"] == [], listed
    status, denied = _request(daemons + urlencode({"root": str(roots[1]), "task_id": "task-coord-0"}))
    assert status in (403, 404) and denied["success"] is False, denied
    status, gated = _request(daemons + urlencode({
        "root": str(roots[0]), "task_id": "task-coord-0", "daemon_id": "missing",
    }))
    assert status == 409 and gated["error_code"] == "detailed_diagnostics_disabled", gated

    board = f"{base_url}/api/agent-state/blackboard"
    scope = {"root": str(roots[0]), "task_id": "task-coord-0", "board_id": "task-coord-0"}
    update = {**scope, "action": "update", "section": "plan", "content": "Check fixture",
              "author": "fixture", "expected_version": 0}
    status, saved = _request(board, update)
    assert status == 200 and saved["success"] and saved["version"] == 1, saved
    status, conflict = _request(board, {**update, "content": "Stale edit"})
    assert status == 409 and conflict["version_conflict"], conflict
    status, read = _request(board + "?" + urlencode({**scope, "section": "plan"}))
    assert status == 200 and read["section"]["content"] == "Check fixture", read
    status, denied = _request(board, {**update, "root": str(roots[1])})
    assert status in (403, 404) and denied["success"] is False, denied

    tasks = f"{base_url}/api/agent-state/tasks"
    question = {"action": "ask", "root": str(roots[0]), "task_id": "task-coord-0",
                "question": "Which fixture option?"}
    status, pending = _request(tasks, question)
    assert status == 200 and pending["question"]["status"] == "pending", pending
    answer = {"action": "answer", "root": str(roots[0]), "task_id": "task-coord-0",
              "question_id": pending["question"]["question_id"], "answer": "Option A"}
    status, denied = _request(tasks, {**answer, "root": str(roots[1])})
    assert status in (403, 404, 409) and denied["success"] is False, denied
    status, answered = _request(tasks, answer)
    assert status == 200 and answered["question"]["answer"] == "Option A", answered
    status, repeated = _request(tasks, answer)
    assert status == 200 and repeated["question"] == answered["question"], repeated
    status, conflict = _request(tasks, {**answer, "answer": "Option B"})
    assert status == 400 and conflict["success"] is False, conflict


def test_operational_log_http_paging(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    from pathlib import Path

    log = Path(app.config["server"]["state_dir"]) / "supervisor.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("first\nsecond\nthird\n", encoding="utf-8")
    monkeypatch.setattr(app.debug_traces, "enabled", True)
    status, sources = _request(base_url + "/api/logs/sources")
    assert status == 200 and any(s["id"] == "supervisor" and s["available"]
                                 for s in sources["sources"]), sources
    status, page = _request(base_url + "/api/logs/tail?source=supervisor&lines=1")
    assert status == 200 and page["has_more"] and "third" in str(page["lines"]), page
    status, older = _request(base_url + "/api/logs/tail?" + urlencode({
        "source": "supervisor", "lines": 2, "before": page["next_cursor"],
    }))
    assert status == 200 and "first" in str(older["lines"]) and "second" in str(older["lines"]), older
    status, denied = _request(base_url + "/api/logs/tail?source=..%2Fsecret")
    assert status == 400 and denied["success"] is False, denied
