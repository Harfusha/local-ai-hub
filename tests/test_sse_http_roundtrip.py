import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from local_ai_hub.agent_events import AgentEvent
from local_ai_hub.agent_identity import ScopeContext
from tests.agent_fixture_support import bootstrap_project, task_contract
from tests.test_http_route_operation_acceptance import running_http_hub


def _next_event(response):
    fields = {}
    while True:
        raw = response.readline()
        if not raw:
            raise AssertionError("event stream closed")
        line = raw.decode("utf-8").rstrip("\r\n")
        if not line:
            if fields:
                return fields
            continue
        key, _, value = line.partition(":")
        fields[key] = value.lstrip()


def test_task_event_stream_replays_live_events_and_resumes(running_http_hub, tmp_path):
    base_url, app = running_http_hub
    root = tmp_path / "stream-project"
    project_id = bootstrap_project(root)
    task_id = "task-stream-fixture"
    app.agent_tasks.create(
        task_contract("Stream fixture"),
        ScopeContext(repository_id=project_id, task_id=task_id, session_id="session-stream"),
        task_id=task_id, repo_root=str(root),
    )
    stream_id = f"task:{task_id}"
    first = app.agent_state.append(AgentEvent.create(stream_id, "task.created", {"step": 1}))
    url = f"{base_url}/api/agent-state/events/stream?" + urlencode({
        "root": str(root), "stream_id": stream_id, "after_seq": first.seq - 1, "timeout": 2,
    })
    with urlopen(url, timeout=8) as response:
        assert response.headers.get_content_type() == "text/event-stream"
        event = _next_event(response)
        assert event["event"] == "task.created" and int(event["id"]) == first.seq
        assert json.loads(event["data"])["stream_id"] == stream_id
        first_id = event["id"]
        second = app.agent_state.append(AgentEvent.create(stream_id, "task.updated", {"step": 2}))
        while event["event"] != "task.updated":
            event = _next_event(response)
        assert int(event["id"]) == second.seq and json.loads(event["data"])["stream_id"] == stream_id
        assert first.seq < second.seq

    with urlopen(Request(url, headers={"Last-Event-ID": first_id}), timeout=8) as response:
        event = _next_event(response)
        assert event["event"] == "task.updated", event
        assert int(event["id"]) == second.seq and json.loads(event["data"])["stream_id"] == stream_id
