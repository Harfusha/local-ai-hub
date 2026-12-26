from local_ai_hub.agent_events import SwarmPubSub
import pytest


@pytest.mark.parametrize("cursor", [True, -1, 1.5, "1", float("nan"), 2**63])
def test_poll_rejects_invalid_cursor(cursor):
    with pytest.raises(ValueError, match="after_seq"):
        SwarmPubSub().poll("topic", after_seq=cursor)


def test_poll_rejects_timestamp_outside_float_range():
    with pytest.raises(ValueError, match="since_timestamp"):
        SwarmPubSub().poll("topic", since_timestamp=10**1000)


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), -float("inf"), -1, True])
def test_wait_rejects_invalid_timeout_before_subscribing(timeout):
    bus = SwarmPubSub()
    with pytest.raises(ValueError, match="finite non-negative"):
        bus.wait_for_event("topic", timeout=timeout)
    assert bus.subscriber_count() == 0


def test_wait_for_event_null_filter_requires_present_key(monkeypatch):
    bus = SwarmPubSub()
    subscribe = bus.subscribe

    def subscribe_with_events(topic, maxsize=100):
        sub_id, events = subscribe(topic, maxsize)
        events.put({"payload": {}})
        events.put({"payload": {"token": None}})
        return sub_id, events

    monkeypatch.setattr(bus, "subscribe", subscribe_with_events)
    result = bus.wait_for_event("filter-presence", timeout=1, filter_payload={"token": None})

    assert result["success"] is True
    assert result["message"] == {"token": None}
    assert bus.subscriber_count("filter-presence") == 0
