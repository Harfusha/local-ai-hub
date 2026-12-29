"""Exercise plan CAS and idempotent replay through the isolated HTTP API."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.test_http_route_operation_acceptance import running_http_hub


def _plan_request(base, action, payload):
    request = Request(
        f"{base}/api/coord/{action}", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        response = urlopen(request, timeout=20)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, json.load(response)


def test_concurrent_plan_edits_reject_stale_revision_and_replay(running_http_hub, tmp_path):
    base, _app = running_http_hub
    scope = {"root": str(tmp_path), "plan_id": "plan_cas"}
    status, created = _plan_request(base, "plan_create", {
        **scope, "title": "CAS plan", "tasks": {
            "task_one": {"title": "One", "work_status": "planned"},
            "task_two": {"title": "Two", "work_status": "planned"},
        },
    })
    assert status == 200 and created["success"], created
    revision = created["file_revision"]

    for use_key in (False, True):
        barrier = Barrier(2)
        requests = [
            {**scope, "task_id": task_id, "expected_revision": revision,
             "task_data": {"title": f"{task_id}-{use_key}"},
             "idempotency_key": f"edit-{task_id}-{use_key}" if use_key else ""}
            for task_id in ("task_one", "task_two")
        ]

        def edit(payload):
            barrier.wait(timeout=10)
            return _plan_request(base, "plan_task_edit", payload)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(edit, requests))
        winners = [index for index, (code, body) in enumerate(results) if code == 200 and body.get("success")]
        assert len(winners) == 1, results
        winner = winners[0]
        loser = 1 - winner
        assert results[loser][0] == 409, results
        revision = results[winner][1]["file_revision"]
        assert revision != requests[winner]["expected_revision"]
        if use_key:
            status, replay = _plan_request(base, "plan_task_edit", requests[winner])
            assert status == 200 and replay["file_revision"] == revision, replay
            changed = {**requests[winner], "task_data": {"title": "different request"}}
            status, conflict = _plan_request(base, "plan_task_edit", changed)
            assert status == 409, conflict

    original_request = requests[winner]
    original_revision = revision
    status, later = _plan_request(base, "plan_task_edit", {
        **scope, "task_id": "task_one", "expected_revision": revision,
        "task_data": {"title": "Later edit"},
    })
    assert status == 200 and later["file_revision"] != revision, later
    revision = later["file_revision"]
    status, replay = _plan_request(base, "plan_task_edit", original_request)
    assert status == 200 and replay["file_revision"] == original_revision, replay
    status, persisted = _plan_request(base, "plan_get", scope)
    assert status == 200 and persisted["file_revision"] == revision, persisted
