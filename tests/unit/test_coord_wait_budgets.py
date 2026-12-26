from unittest.mock import Mock
from contextlib import closing
import json
import sqlite3

import pytest

from local_ai_hub.agent_events import SwarmPubSub
from local_ai_hub.agent_semaphores import SemaphoreStore
from local_ai_hub.client import HubClient


@pytest.mark.parametrize("action", ["wait_for_event", "semaphore_acquire"])
@pytest.mark.parametrize("wait,transport", [(0, 30), (60, 65), (600, 605)])
def test_coord_wait_transport_covers_wait_without_fixed_long_timeout(action, wait, transport):
    client = HubClient.__new__(HubClient)
    client.post = Mock(return_value={"success": True})
    assert client.coord(action, timeout=wait)["success"]
    assert client.post.call_args.kwargs["timeout"] == transport


@pytest.mark.parametrize("wait", [-1, 601, True, None, float("nan"), float("inf"), 10**1000])
def test_invalid_waits_do_not_dispatch_or_create_state(tmp_path, wait):
    client = HubClient.__new__(HubClient)
    client.post = Mock()
    for action in ("wait_for_event", "semaphore_acquire"):
        assert client.coord(action, timeout=wait)["success"] is False
    client.post.assert_not_called()
    store = SemaphoreStore(tmp_path / "semaphore.sqlite3")
    with pytest.raises(ValueError):
        store.acquire("slot", timeout=wait)
    with pytest.raises(ValueError):
        SwarmPubSub().wait_for_event("topic", timeout=wait)
    assert not store.db_path.exists()


def test_release_does_not_remove_an_unrelated_waiter(tmp_path):
    store = SemaphoreStore(tmp_path / "semaphore.sqlite3")
    holder = store.acquire("slot", owner="holder")
    queued = [{"owner": "waiting", "wait_id": "wait_fixture"}]
    with closing(sqlite3.connect(store.db_path)) as con, con:
        con.execute("UPDATE agent_semaphores SET queue_json=? WHERE name='slot'", (json.dumps(queued),))
    assert not store.release("slot", "wrong-lease", owner="waiting")["released"]
    assert store.release("slot", holder["lease_id"], owner="holder")["released"]
    with closing(sqlite3.connect(store.db_path)) as con:
        assert json.loads(con.execute("SELECT queue_json FROM agent_semaphores WHERE name='slot'").fetchone()[0]) == queued
    assert store.acquire("slot", owner="waiting")["acquired"]


def test_release_before_subscription_is_observed(tmp_path, monkeypatch):
    bus = SwarmPubSub()
    store = SemaphoreStore(tmp_path / "semaphore.sqlite3", pubsub=bus)
    holder = store.acquire("slot", owner="holder")
    subscribe = bus.subscribe

    def release_then_subscribe(topic, maxsize=100):
        assert store.release("slot", holder["lease_id"], owner="holder")["released"]
        return subscribe(topic, maxsize=maxsize)

    monkeypatch.setattr(bus, "subscribe", release_then_subscribe)
    result = store.acquire("slot", owner="waiting", timeout=1)
    assert result["acquired"]
    assert bus.subscriber_count() == 0


def test_failed_subscription_removes_queued_waiter(tmp_path, monkeypatch):
    bus = SwarmPubSub()
    store = SemaphoreStore(tmp_path / "semaphore.sqlite3", pubsub=bus)
    store.acquire("slot", owner="holder")
    monkeypatch.setattr(bus, "subscribe", Mock(side_effect=ValueError("capacity")))
    with pytest.raises(ValueError, match="capacity"):
        store.acquire("slot", owner="waiting", timeout=1)
    assert store.status("slot")["semaphore"]["queue_length"] == 0
