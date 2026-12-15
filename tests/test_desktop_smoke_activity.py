from __future__ import annotations

from tools.desktop_smoke_health import activity_fixture_events


def test_activity_fixture_has_110_numbered_live_events_and_similar_request_pair():
    events = activity_fixture_events()
    numbered = [
        event for event in events
        if event["action"].startswith("desktop-smoke-activity-")
    ]
    pair = [event for event in events if event.get("request_id")]
    assert len(events) == 110
    assert [event["action"] for event in numbered] == [
        f"desktop-smoke-activity-{number:03d}" for number in range(1, 109)
    ]
    assert len(pair) == 2
    assert pair[0]["action"] == pair[1]["action"] == "/api/reason"
    assert pair[0]["request_id"] != pair[1]["request_id"]
    assert (pair[0]["status_code"], pair[1]["status_code"]) == (200, 422)
    assert pair[1]["success"] is False
