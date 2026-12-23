import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.error import URLError

import pytest

from local_ai_hub.client import HubClient


@pytest.mark.parametrize("auto_start,preflight,monitor,explicit,expected", [
    (True, False, False, None, 35.0),
    (True, True, False, None, 15.0),
    (True, False, True, None, 15.0),
    (False, False, False, None, 15.0),
    (True, False, False, 4.0, 4.0),
])
def test_default_read_budget_includes_cold_start_only_when_needed(
    tmp_path, monkeypatch, auto_start, preflight, monitor, explicit, expected,
):
    config = tmp_path / "config.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n"
        "[server]\nport = 39123\nstate_dir = " + repr((tmp_path / "state").as_posix()) + "\n"
        "[client]\nstartup_wait_seconds = 20.0\nmax_request_timeout_seconds = 40.0\n",
        encoding="utf-8",
    )
    client = HubClient(config_path=str(config), auto_start=auto_start)
    observed = []

    def open_request(method, path, body, headers, timeout, **kwargs):
        observed.append(timeout)
        return b'{"success":true}'

    monkeypatch.setattr(client, "_open", open_request)
    result = client.get("/health", timeout=explicit, startup_preflight_complete=preflight,
                        desktop_monitor=monitor)
    assert result["success"] is True
    assert observed == pytest.approx([expected], abs=0.1)


@pytest.mark.parametrize("auto_start,preflight,inprocess", [(False, False, False), (True, True, False), (True, False, True)])
def test_read_without_recovery_does_not_repeat(tmp_path, monkeypatch, auto_start, preflight, inprocess):
    config = tmp_path / "config.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n"
        "[server]\nport = 39123\nstate_dir = " + repr((tmp_path / "state").as_posix()) + "\n",
        encoding="utf-8",
    )
    client = HubClient(config_path=str(config), auto_start=auto_start)
    if inprocess:
        client._inprocess_transport = object()
    calls = []

    def fail_open(*args, **kwargs):
        calls.append(args)
        raise URLError("unavailable")

    def unexpected_start(**kwargs):
        pytest.fail("server startup was not requested")

    monkeypatch.setattr(client, "_open", fail_open)
    monkeypatch.setattr(client, "ensure_server", unexpected_start)
    result = client.get("/health", timeout=1, startup_preflight_complete=preflight)
    assert len(calls) == 1
    assert result["status_code"] == 503
    assert "retried" not in result

@pytest.mark.parametrize("method,options", [
    ("GET", {"desktop_monitor": True}),
    ("GET", {"operational_action": "status"}),
    ("GET", {"requires_heavy_work": False}),
    ("GET", {"startup_preflight_complete": True}),
    ("POST", {"operational_action": "status"}),
    ("POST", {"requires_heavy_work": False}),
    ("POST", {"cancel_on_disconnect": True}),
])
def test_reads_with_different_policies_do_not_coalesce(tmp_path, monkeypatch, method, options):
    config = tmp_path / "config.toml"
    config.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n"
        "[server]\nport = 39123\nstate_dir = " + repr((tmp_path / "state").as_posix()) + "\n",
        encoding="utf-8",
    )
    client = HubClient(config_path=str(config), auto_start=False)
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def open_request(*args, **kwargs):
        calls.append((args, kwargs))
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
        return b'{"success":true}'

    def read(**kwargs):
        if method == "GET":
            return client.get("/api/desktop/resources", timeout=5, **kwargs)
        return client.request("/health", timeout=5, replay_safe=True, **kwargs)

    monkeypatch.setattr(client, "_open", open_request)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(read)
        try:
            assert entered.wait(5)
            second = pool.submit(read, **options)
            assert second.result(timeout=3)["success"] is True
        finally:
            release.set()
        assert first.result(timeout=5)["success"] is True
    assert len(calls) == 2
