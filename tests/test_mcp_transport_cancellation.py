"""Synthetic caller cancellation across Hub MCP read and cold-start recovery."""
from __future__ import annotations

import threading
import types

import pytest

from local_ai_hub import client as client_module
from local_ai_hub import operational_mode, process_utils, state_paths
from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT, HubClient


def _client(tmp_path, *, auto_start=True):
    # No actual configuration load, process discovery, network or service start.
    client = HubClient.__new__(HubClient)
    client.config = {"server": {"state_dir": str(tmp_path), "port": 39123}, "_config_path": str(tmp_path / "fixture.toml")}
    client.agent = "fixture"
    client.auto_start = auto_start
    client.startup_wait = 2.0
    client.startup_poll = 0.01
    client.start_lock_stale = 2.0
    client.health_timeout = 0.1
    client.max_request_timeout = 5.0
    client._inprocess_transport = None
    client._readiness_local = threading.local()
    client._transport_local = threading.local()
    client._connections_lock = threading.Lock()
    client._connections = {}
    client._request_scope = lambda *_args, **_kwargs: None
    client._terminal_preflight = lambda *_args, **_kwargs: None
    client._drop_connection = lambda: None
    client._singleflight = lambda _key, _timeout, execute, **_kwargs: execute()
    return client


def _assert_cancelled(result, *, unsent=True):
    assert result["success"] is False
    assert result["cancelled"] is True
    assert result["terminal"] is False
    assert result["retryable"] is False
    assert result.get("request_not_sent", False) is unsent
    assert result["outcome_unknown"] is not unsent


def test_raw_status_trace_get_inherits_mcp_context_before_any_transport(tmp_path):
    client = _client(tmp_path)
    event = threading.Event()
    event.set()
    opened = []
    client._open = lambda *args, **kwargs: opened.append((args, kwargs)) or b'{"success":true}'
    token = CURRENT_REQUEST_CANCEL_EVENT.set(event)
    try:
        _assert_cancelled(client.status(detail="traces"))
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert opened == []


def test_explicit_get_cancellation_event_is_not_replaced_by_context(tmp_path):
    client = _client(tmp_path)
    inherited, explicit = threading.Event(), threading.Event()
    inherited.set()
    opened = []
    client._open = lambda *args, **kwargs: opened.append(kwargs.get("cancel_event")) or b'{"success":true}'
    token = CURRENT_REQUEST_CANCEL_EVENT.set(inherited)
    try:
        assert client.get("/health", timeout=1, cancel_event=explicit)["success"] is True
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert opened == [explicit]


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_transport_failure_observes_cancellation_before_autostart(tmp_path, method):
    client = _client(tmp_path)
    event = threading.Event()
    opens, startups = [], []

    def fail(*args, **kwargs):
        opens.append(args[0])
        event.set()
        raise client_module._TransportFailure(ConnectionRefusedError(), request_not_sent=True)

    client._open = fail
    client.ensure_server = lambda **kwargs: startups.append(kwargs) or False
    if method == "GET":
        value = client.get("/health", timeout=1, cancel_event=event)
    else:
        value = client.request("/fixture", {}, timeout=1, cancel_event=event)
    _assert_cancelled(value)
    assert opens == [method]
    assert startups == []


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_cancelled_startup_wait_returns_cancellation_not_terminal_fallback(tmp_path, method):
    client = _client(tmp_path)
    event = threading.Event()
    opens, startups = [], []

    def fail(*args, **kwargs):
        opens.append(args[0])
        raise client_module._TransportFailure(ConnectionRefusedError(), request_not_sent=True)

    def start(**kwargs):
        startups.append(kwargs)
        event.set()
        return False

    client._open = fail
    client.ensure_server = start
    if method == "GET":
        result = client.get("/health", timeout=1, cancel_event=event)
    else:
        result = client.request("/fixture", {}, timeout=1, cancel_event=event)
    _assert_cancelled(result)
    assert opens == [method]
    assert len(startups) == 1 and startups[0]["cancel_event"] is event


def test_cancelled_recovery_preserves_unknown_if_prior_post_may_have_been_sent(tmp_path):
    client = _client(tmp_path)
    event = threading.Event()
    client._open = lambda *_args, **_kwargs: (_ for _ in ()).throw(
        client_module._TransportFailure(ConnectionResetError(), request_not_sent=False)
    )

    def start(**kwargs):
        event.set()
        return False

    client.ensure_server = start
    result = client.request("/fixture", {}, timeout=1, replay_safe=True, cancel_event=event)
    _assert_cancelled(result, unsent=False)


def test_normal_get_recovery_retains_same_request_id_and_single_start(tmp_path):
    client = _client(tmp_path)
    opens, starts = [], []

    def open_request(method, path, body, headers, timeout, **kwargs):
        opens.append(headers["X-LocalAI-Request-ID"])
        if len(opens) == 1:
            raise client_module._TransportFailure(ConnectionRefusedError(), request_not_sent=True)
        return b'{"success":true}'

    def start(*, timeout):
        starts.append(timeout)
        return True

    client._open = open_request
    client.ensure_server = start
    assert client.get("/health", timeout=1)["success"] is True
    assert len(starts) == 1 and len(opens) == 2 and opens[0] == opens[1]


def _stub_startup(monkeypatch, client, event, *, cancel_during_lock=False, cancel_during_launch=False):
    probes, state_reads, locks, launches, markers, terminations = [], [], [], [], [], []

    class Lock:
        truncated = False
        closed = False

        def seek(self, offset):
            assert offset == 0

        def truncate(self):
            self.truncated = True

        def flush(self):
            pass

        def close(self):
            self.closed = True

    class Child:
        pid = 43210

        def poll(self):
            return None

        def wait(self, timeout=None):
            raise AssertionError("a canceled request must not wait on or terminate the shared child")

    lock, child = Lock(), Child()

    def acquire(*_args):
        locks.append(lock)
        if cancel_during_lock:
            event.set()
        return lock

    def launch(*args, **kwargs):
        launches.append((args, kwargs))
        if cancel_during_launch:
            event.set()
        return child

    def online(timeout=None):
        probes.append(timeout)
        return False

    client._online = online
    monkeypatch.setattr(operational_mode, "load_operational_mode", lambda *_args: state_reads.append("mode") or types.SimpleNamespace(mode="active", degraded=False))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_args: state_reads.append("dir"))
    monkeypatch.setattr(process_utils, "hidden_run_kwargs", lambda **_kwargs: {})
    monkeypatch.setattr(client_module, "find_listening_pid", lambda _port: None)
    monkeypatch.setattr(client_module, "pid_alive", lambda _pid: False)
    monkeypatch.setattr(client_module, "_acquire_start_lock", acquire)
    monkeypatch.setattr(client_module, "_write_start_lock_owner", lambda handle, owner_pid=None: markers.append((handle, owner_pid)))
    monkeypatch.setattr(client_module.subprocess, "Popen", launch)
    monkeypatch.setattr(client_module, "popen_managed", launch)
    monkeypatch.setattr(client_module, "retain_process_job_in_child", lambda process: process is child)
    monkeypatch.setattr(client_module, "_retain_detached_child", lambda _process: None)
    monkeypatch.setattr(client_module, "process_identity", lambda _pid: None)
    monkeypatch.setattr(client_module, "terminate_tree", lambda *args, **kwargs: terminations.append((args, kwargs)))
    return types.SimpleNamespace(probes=probes, state_reads=state_reads, locks=locks, launches=launches,
                                 markers=markers, terminations=terminations, lock=lock, child=child)


def test_pre_cancelled_context_autostart_does_not_probe_or_acquire(tmp_path, monkeypatch):
    client = _client(tmp_path)
    event = threading.Event()
    event.set()
    state = _stub_startup(monkeypatch, client, event, cancel_during_launch=True)
    token = CURRENT_REQUEST_CANCEL_EVENT.set(event)
    try:
        assert client.ensure_server(timeout=0.1) is False
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert state.probes == state.state_reads == state.locks == state.launches == []


def _ensure_in_context(client, event):
    token = CURRENT_REQUEST_CANCEL_EVENT.set(event)
    try:
        return client.ensure_server(timeout=0.1)
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)


def test_cancel_during_initial_probe_does_not_touch_startup_state(tmp_path, monkeypatch):
    client = _client(tmp_path)
    event = threading.Event()
    state = _stub_startup(monkeypatch, client, event, cancel_during_launch=True)

    def probe(timeout=None):
        state.probes.append(timeout)
        event.set()
        return False

    client._online = probe
    assert _ensure_in_context(client, event) is False
    assert len(state.probes) == 1
    assert state.state_reads == state.locks == state.launches == []


def test_cancel_after_lock_acquired_releases_unused_marker_without_launch(tmp_path, monkeypatch):
    client = _client(tmp_path)
    event = threading.Event()
    state = _stub_startup(monkeypatch, client, event, cancel_during_lock=True, cancel_during_launch=True)
    assert _ensure_in_context(client, event) is False
    assert state.locks == [state.lock]
    assert state.lock.closed and state.lock.truncated
    assert not state.launches and not state.terminations


def test_cancel_during_shared_child_launch_keeps_owner_marker_and_never_terminates(tmp_path, monkeypatch):
    client = _client(tmp_path)
    event = threading.Event()
    state = _stub_startup(monkeypatch, client, event, cancel_during_launch=True)
    assert _ensure_in_context(client, event) is False
    assert len(state.launches) == 1
    assert state.markers == [(state.lock, state.child.pid)]
    assert state.lock.closed and not state.lock.truncated
    assert not state.terminations
    assert len(state.probes) == 2, 'no readiness probes after known caller cancellation'


def test_cancel_while_waiting_existing_listener_never_acquires_start_lock(tmp_path, monkeypatch):
    client = _client(tmp_path)
    event = threading.Event()
    state = _stub_startup(monkeypatch, client, event, cancel_during_launch=True)
    monkeypatch.setattr(client_module, "find_listening_pid", lambda _port: 43210)

    def probe(timeout=None):
        state.probes.append(timeout)
        if len(state.probes) == 2:
            event.set()
        return False

    client._online = probe
    assert _ensure_in_context(client, event) is False
    assert len(state.probes) == 2
    assert not state.locks and not state.launches and not state.terminations


def test_explicit_cancelled_startup_event_is_honored_without_inherited_context(tmp_path, monkeypatch):
    client = _client(tmp_path)
    event = threading.Event()
    event.set()
    state = _stub_startup(monkeypatch, client, event, cancel_during_launch=True)
    assert client.ensure_server(timeout=0.1, cancel_event=event) is False
    assert not state.probes and not state.locks and not state.launches


def test_cancel_while_contending_for_lock_does_not_probe_or_acquire_again(tmp_path, monkeypatch):
    client = _client(tmp_path)
    event = threading.Event()
    state = _stub_startup(monkeypatch, client, event, cancel_during_launch=True)

    def contended(*_args):
        state.locks.append(None)
        event.set()
        return None

    monkeypatch.setattr(client_module, "_acquire_start_lock", contended)
    assert _ensure_in_context(client, event) is False
    assert len(state.probes) == 1
    assert state.locks == [None] and not state.launches


def test_normal_uncancelled_startup_timeout_still_reaps_only_its_created_child(tmp_path, monkeypatch):
    client = _client(tmp_path)
    client.startup_wait = 0.2
    client.startup_poll = 0.01
    event = threading.Event()
    state = _stub_startup(monkeypatch, client, event)
    child = state.child
    child.returncode = None
    child.poll = lambda: child.returncode

    def wait(timeout=None):
        child.returncode = -15
        return child.returncode

    child.wait = wait
    assert client.ensure_server(timeout=0.2) is False
    assert len(state.launches) == 1
    assert len(state.terminations) == 1
    assert state.terminations[0][0] == (child.pid,)
    assert state.terminations[0][1]["process_handle"] is child
    assert child.returncode == -15
    assert state.lock.closed
