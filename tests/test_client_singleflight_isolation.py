from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from local_ai_hub import client as client_module
from local_ai_hub.client import HubClient


@pytest.fixture
def client(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n\n"
        "[server]\nport = 39123\nstate_dir = '" + (tmp_path / "state").as_posix() + "'\n",
        encoding="utf-8",
    )
    instance = HubClient(config_path=str(config), auto_start=False)
    yield instance
    instance.close()


@pytest.mark.parametrize("method", ["get", "request"])
def test_coalesced_receipt_is_isolated_before_owner_caller_can_mutate_it(client, monkeypatch, method):
    request_started = threading.Event()
    release_request = threading.Event()
    waiter_started = threading.Event()
    release_waiter = threading.Event()
    calls = []

    class PausedWaiterEvent:
        def __init__(self):
            self.ready = threading.Event()

        def set(self):
            self.ready.set()

        def wait(self, timeout=None):
            waiter_started.set()
            signalled = self.ready.wait(timeout)
            if signalled:
                assert release_waiter.wait(3), "owner caller did not release its coalesced waiter"
            return signalled

    def pooled_open(_method, _path, _body, headers, _timeout):
        calls.append(headers["X-LocalAI-Request-ID"])
        request_started.set()
        assert release_request.wait(3), "coalesced waiter did not start"
        return b'{"success":true,"items":[{"value":"original"}]}'

    def read():
        if method == "get":
            return client.get("/health")
        return client.request("/api/search", {}, replay_safe=True)

    monkeypatch.setattr(client, "_pooled_open", pooled_open)
    with ThreadPoolExecutor(max_workers=2) as pool:
        owner = pool.submit(read)
        try:
            assert request_started.wait(3)
            with client._flight_lock:
                flight = next(iter(client._flights.values()))
                flight["event"] = PausedWaiterEvent()
            waiter = pool.submit(read)
            assert waiter_started.wait(3)
            release_request.set()
            owner_result = owner.result(timeout=3)
            owner_result["items"][0]["value"] = "caller annotation"
            release_waiter.set()
            waiter_result = waiter.result(timeout=3)
        finally:
            release_request.set()
            release_waiter.set()

    assert len(calls) == 1
    assert "coalesced" not in owner_result
    assert waiter_result == {
        "success": True,
        "items": [{"value": "original"}],
        "coalesced": True,
        "request_id": calls[0],
    }
    waiter_result["items"][0]["value"] = "waiter annotation"
    assert owner_result["items"][0]["value"] == "caller annotation"
    assert client._flights == {}


def test_uncontended_singleflight_does_not_copy_the_receipt(client, monkeypatch):
    receipt = {"success": True, "items": [{"value": "original"}]}
    executions = []

    def execute():
        executions.append(True)
        return receipt

    def unexpected_copy(_value):
        pytest.fail("an uncontended flight should return its receipt without a full copy")

    monkeypatch.setattr(client_module.copy, "deepcopy", unexpected_copy)

    result = client._singleflight("read", 1, execute)

    assert result is receipt
    assert executions == [True]
    assert client._flights == {}
