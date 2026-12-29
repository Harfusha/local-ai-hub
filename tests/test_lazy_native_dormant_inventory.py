"""Synthetic owner-, port- and request-scoped inventory witnesses; no real sockets/weights."""
from __future__ import annotations

import errno
import sys
import threading
import time
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import llama_cpp_runtime as native
from local_ai_hub.config import validate_config
from local_ai_hub.ollama import OllamaRuntime


MODEL = "fixture-native"
ALIAS = "fixture-native-alias"
URL = "http://127.0.0.1:12438"
OLLAMA = "http://127.0.0.1:11434"


def _runtime(tmp_path):
    cfg = tomllib.loads(Path("defaults.toml").read_text(encoding="utf-8"))
    cfg["server"].update(state_dir=str(tmp_path), ollama_url=OLLAMA)
    cfg["ollama"]["enabled"] = True
    cfg["llama_cpp"].pop("managed_model_logical", None)
    cfg["llama_cpp"].pop("managed_model_sha256", None)
    cfg["llama_cpp"].update(mode="on", backend="cuda", lazy_load_models=True,
        managed_with_ollama=False, fallback_to_ollama=False, allow_cpu_fallback=False,
        managed_model_logicals=[MODEL], explicit_model_loads=False,
        models={MODEL: {"url": URL, "served_model": ALIAS, "context_length": 8192,
                         "model_filename": "fixture.gguf", "model_sha256": "a" * 64}})
    validate_config(cfg)
    runtime = OllamaRuntime(cfg)
    runtime.basalt = None
    runtime.magnitude = None
    return runtime


def _unexpected(*_, **__):
    pytest.fail("unapproved native/network/model call")


def _probe_cycle(windows=sys.platform == "win32"):
    return ["open", *(["exclusive"] if windows else []), "bind", "close"]


def _fake_port(monkeypatch, *, busy=False, on_bind=None, on_close=None, windows=None):
    calls = []

    class Probe:
        def __enter__(self):
            calls.append("open")
            return self

        def __exit__(self, *_):
            calls.append("close")
            if on_close:
                on_close()

        def setsockopt(self, level, option, value):
            assert (level, option, value) == (3, 4, 1)
            calls.append("exclusive")

        def bind(self, address):
            assert address == ("127.0.0.1", 12438)
            calls.append("bind")
            if on_bind:
                on_bind()
            if busy:
                raise OSError(errno.EADDRINUSE, "occupied")

        listen = connect = _unexpected

    def create(family, kind):
        assert (family, kind) == (1, 2)
        return Probe()

    monkeypatch.setattr(native, "socket", SimpleNamespace(socket=create, AF_INET=1, SOCK_STREAM=2,
                                                                 SOL_SOCKET=3, SO_EXCLUSIVEADDRUSE=4,
                                                                 create_connection=_unexpected))
    if windows is not None:
        monkeypatch.setattr(native, "sys", SimpleNamespace(platform="win32" if windows else "linux"))
    monkeypatch.setattr(native, "find_listening_pid", _unexpected)
    monkeypatch.setattr(native, "urlopen", _unexpected)
    return calls


def _never_query(runtime, monkeypatch):
    monkeypatch.setattr(runtime.llama_cpp, "_model_info", _unexpected)
    monkeypatch.setattr(runtime.llama_cpp_managed, "status", _unexpected)
    monkeypatch.setattr(runtime.llama_cpp_managed, "ensure_running", _unexpected)


@pytest.mark.parametrize("windows", [False, True])
def test_exact_lazy_dormant_receipt_does_not_query_start_or_cache(tmp_path, monkeypatch, windows):
    runtime = _runtime(tmp_path)
    managed = runtime.llama_cpp_managed
    scans = _fake_port(monkeypatch, windows=windows)
    _never_query(runtime, monkeypatch)
    managed.mode_path.write_text("CUDA0")  # Informational old marker is not a process owner.
    before = time.monotonic()
    inventory = runtime.llama_cpp.loaded_model_inventory()
    assert inventory["complete"] is True and inventory["models"] == []
    assert inventory["endpoints"] == {URL: "complete"}
    assert before <= inventory["dormant_endpoints"][URL] <= time.monotonic()
    cycle = _probe_cycle(windows)
    assert scans == cycle
    assert runtime.llama_cpp.loaded_model_details() == []
    assert "__loaded_details__" not in runtime.llama_cpp._models
    assert runtime.llama_cpp.loaded_model_details() == []
    assert scans == cycle * 3


@pytest.mark.parametrize("marker", ["llama.cpp.managed.pid", "llama.cpp.inventory-owner.json",
                                     "llama.cpp.residency.json", "llama.cpp.vision-owner.json",
                                     "broken_symlink", "inaccessible"])
def test_any_unverified_owner_marker_is_not_a_dormant_receipt(tmp_path, monkeypatch, marker):
    runtime = _runtime(tmp_path)
    managed = runtime.llama_cpp_managed
    scans = _fake_port(monkeypatch)
    _never_query(runtime, monkeypatch)
    monkeypatch.setattr(runtime.llama_cpp, "_owned_exclusive_inventory_route", lambda _url: None)
    if marker == "broken_symlink":
        try:
            managed.pid_path.symlink_to(tmp_path / "missing")
        except OSError as exc:
            if sys.platform == "win32" and getattr(exc, "winerror", None) == 1314:
                pytest.skip("Windows requires symlink creation privilege for a dangling file link")
            raise
    elif marker == "inaccessible":
        original = Path.lstat
        def lstat(path, *args, **kwargs):
            if path == managed.pid_path:
                raise PermissionError("not observable")
            return original(path, *args, **kwargs)
        monkeypatch.setattr(Path, "lstat", lstat)
    else:
        (tmp_path / marker).write_text("malformed")
    result = runtime.llama_cpp.loaded_model_inventory()
    assert result["complete"] is False and not result["models"]
    assert "dormant_endpoints" not in result and scans == []


@pytest.mark.parametrize("attribute,value", [("_managed_process", object()), ("_managed_process_identity", {"pid": 7}),
                                               ("_managed_device", "CUDA0"), ("_recovery_process", object()),
                                               ("_owned_startup_generation", (URL, 7, 9)), ("_startup_attempted", True)])
def test_unknown_child_or_lifecycle_generation_without_marker_is_incomplete(tmp_path, monkeypatch, attribute, value):
    runtime = _runtime(tmp_path)
    scans = _fake_port(monkeypatch)
    _never_query(runtime, monkeypatch)
    monkeypatch.setattr(runtime.llama_cpp, "_owned_exclusive_inventory_route", lambda _url: None)
    setattr(runtime.llama_cpp_managed, attribute, value)
    result = runtime.llama_cpp.loaded_model_inventory()
    assert not result["complete"] and "dormant_endpoints" not in result and scans == []


def test_foreign_listener_is_not_empty_even_if_foreign_models_would_claim_empty(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    scans = _fake_port(monkeypatch, busy=True)
    _never_query(runtime, monkeypatch)
    monkeypatch.setattr(runtime.llama_cpp, "_owned_exclusive_inventory_route", lambda _url: None)
    result = runtime.llama_cpp.loaded_model_inventory()
    assert result["complete"] is False and result["endpoints"] == {URL: "unknown"}
    assert result["models"] == [] and "dormant_endpoints" not in result
    assert scans == _probe_cycle()


@pytest.mark.parametrize("when", ["bind", "close"])
def test_marker_drift_while_socket_held_rejects_empty(tmp_path, monkeypatch, when):
    runtime = _runtime(tmp_path)
    managed = runtime.llama_cpp_managed
    drift = lambda: managed.pid_path.write_text("8")
    scans = _fake_port(monkeypatch, **{f"on_{when}": drift})
    _never_query(runtime, monkeypatch)
    monkeypatch.setattr(runtime.llama_cpp, "_owned_exclusive_inventory_route", lambda _url: None)
    assert runtime.llama_cpp.loaded_model_inventory()["complete"] is False
    assert scans == _probe_cycle()


@pytest.mark.parametrize("url", ["http://localhost:12438", "https://127.0.0.1:12438",
                                  "http://192.0.2.7:12438"])
def test_noncanonical_lazy_route_never_treated_as_local_dormant(tmp_path, monkeypatch, url):
    runtime = _runtime(tmp_path)
    runtime.config["llama_cpp"]["models"][MODEL]["url"] = url
    scans = _fake_port(monkeypatch)
    _never_query(runtime, monkeypatch)
    assert runtime.llama_cpp.loaded_model_inventory()["complete"] is False
    assert scans == []


@pytest.mark.parametrize("busy", ["generation", "lifecycle"])
def test_concurrent_lifecycle_or_router_generation_is_not_empty(tmp_path, monkeypatch, busy):
    runtime = _runtime(tmp_path)
    scans = _fake_port(monkeypatch)
    _never_query(runtime, monkeypatch)
    monkeypatch.setattr(runtime.llama_cpp, "_owned_exclusive_inventory_route", lambda _url: None)
    lock = runtime.llama_cpp._generation_lock if busy == "generation" else runtime.llama_cpp_managed._lock
    entered = threading.Event()
    release = threading.Event()
    def owner():
        with lock:
            entered.set()
            assert release.wait(5)
    thread = threading.Thread(target=owner)
    thread.start()
    try:
        assert entered.wait(1)
        assert not runtime.llama_cpp.loaded_model_inventory()["complete"]
        assert scans == []
    finally:
        release.set()
        thread.join(2)
        assert not thread.is_alive()


@pytest.mark.parametrize("cancel", [True, False])
def test_cancelled_or_expired_observation_never_attests_empty(tmp_path, monkeypatch, cancel):
    runtime = _runtime(tmp_path)
    scans = _fake_port(monkeypatch)
    _never_query(runtime, monkeypatch)
    result = runtime.llama_cpp.loaded_model_inventory(
        should_stop=lambda: cancel, deadline=time.monotonic() + (10 if cancel else -1))
    assert not result["complete"] and not scans


def _owned_live(runtime, monkeypatch, *, drift=False, alias=ALIAS):
    managed = runtime.llama_cpp_managed
    owner = ((7, 11), ((ALIAS, MODEL),))
    observations = []
    scans = _fake_port(monkeypatch)
    managed._managed_process = object()
    managed.pid_path.write_text("7")
    monkeypatch.setattr(managed, "status", lambda: {"mode": "CUDA0"})
    monkeypatch.setattr(managed, "ensure_running", _unexpected)
    def owned(_url):
        observations.append("owner")
        if drift and len(observations) > 1:
            return ((8, 12), owner[1])
        return owner
    monkeypatch.setattr(runtime.llama_cpp, "_owned_exclusive_inventory_route", owned)
    monkeypatch.setattr(runtime.llama_cpp, "_managed_runner_resize_capabilities", lambda: None)
    def query(url, **kwargs):
        assert url == URL and kwargs["strict"] is True and kwargs["force_refresh"] is True
        observations.append("inventory")
        return {alias: {"status": {"value": "loaded"}}}
    monkeypatch.setattr(runtime.llama_cpp, "_model_info", query)
    return scans, observations


@pytest.mark.parametrize("drift,alias,expected", [(False, ALIAS, True), (True, ALIAS, False),
                                                  (False, "foreign-alias", False)])
def test_owned_native_live_inventory_uses_strict_route_and_rejects_owner_alias_drift(tmp_path, monkeypatch,
                                                                                     drift, alias, expected):
    runtime = _runtime(tmp_path)
    scans, observations = _owned_live(runtime, monkeypatch, drift=drift, alias=alias)
    result = runtime.llama_cpp.loaded_model_inventory()
    assert result["complete"] is expected and "dormant_endpoints" not in result
    assert scans == [] and observations.count("inventory") == 1
    if expected:
        assert len(result["models"]) == 1
        assert result["models"][0]["name"] == MODEL and result["models"][0]["served_model"] == ALIAS
        assert result["models"][0]["backend"] == "llama.cpp-cuda"
        assert observations == ["owner", "inventory", "owner"]
    else:
        assert result["models"] == []


def test_aggregate_basalt_and_ordinary_inventory_accept_exact_dormant_once(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    calls = []
    scans = _fake_port(monkeypatch, on_bind=lambda: calls.append("native"))
    _never_query(runtime, monkeypatch)
    runtime.basalt = object()
    def request(endpoint, **kwargs):
        assert endpoint == "/api/ps"
        calls.append("ollama")
        return {"models": [{"name": "ordinary:model", "digest": "a" * 64}]}
    def basalt(**kwargs):
        calls.append("basalt")
        return [{"name": "basalt:fixture", "backend": "basalt-cuda", "endpoint_id": "basalt:fixture"}]
    monkeypatch.setattr(runtime, "request", request)
    monkeypatch.setattr(runtime, "_basalt_inventory_rows", basalt)
    snapshot = runtime.loaded_model_inventory(force_refresh=True, single_attempt=True)
    assert snapshot["complete"] is True and snapshot["errors"] == {}
    assert calls == ["ollama", "basalt", "native"] and scans == _probe_cycle()
    assert {row["name"] for row in snapshot["models"]} == {"ordinary:model", "basalt:fixture"}
    assert snapshot["backends"]["llama_cpp"]["models"] == []
    assert URL in snapshot["backends"]["llama_cpp"]["dormant_endpoints"]


def test_next_aggregate_inventory_checks_new_foreign_listener_not_prior_dormancy(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    scans = _fake_port(monkeypatch)
    _never_query(runtime, monkeypatch)
    monkeypatch.setattr(runtime, "request", lambda *_, **__: {"models": []})
    assert runtime.loaded_model_inventory(force_refresh=True)["complete"] is True
    assert scans == _probe_cycle()
    scans2 = _fake_port(monkeypatch, busy=True)
    monkeypatch.setattr(runtime.llama_cpp, "_owned_exclusive_inventory_route", lambda _url: None)
    result = runtime.loaded_model_inventory(force_refresh=True)
    assert result["complete"] is False and "dormant_endpoints" not in result["backends"]["llama_cpp"]
    assert scans2 == _probe_cycle()


def test_actual_prior_unavailable_endpoint_gate_is_resolved_without_http(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    scans = _fake_port(monkeypatch)
    seen = []
    managed = runtime.llama_cpp_managed
    monkeypatch.setattr(managed, "status", lambda: seen.append("status") or {"online": False, "mode": ""})
    def unavailable(*_, **__):
        seen.append("inventory")
        raise RuntimeError("local lazy native endpoint not started")
    monkeypatch.setattr(runtime.llama_cpp, "_model_info", unavailable)
    monkeypatch.setattr(runtime, "request", lambda *_, **__: {"models": []})
    result = runtime.loaded_model_inventory(force_refresh=True)
    assert result["complete"] is True, (result, seen)
    assert seen == [] and scans == _probe_cycle()


def test_actual_foreign_empty_http_response_cannot_attest_owned_route(tmp_path, monkeypatch):
    runtime = _runtime(tmp_path)
    scans = _fake_port(monkeypatch, busy=True)
    seen = []
    managed = runtime.llama_cpp_managed
    monkeypatch.setattr(managed, "status", lambda: seen.append("status") or {"online": True, "mode": "CUDA0"})
    monkeypatch.setattr(runtime.llama_cpp, "_owned_exclusive_inventory_route", lambda _url: None)
    monkeypatch.setattr(runtime.llama_cpp, "_model_info", lambda *_a, **_kw: seen.append("inventory") or {})
    result = runtime.llama_cpp.loaded_model_inventory(force_refresh=True)
    assert result["complete"] is False, (result, seen)
    assert seen == [] and scans == _probe_cycle()


@pytest.mark.parametrize("receipt,row", [({URL: float("nan")}, None), ({"other": 1.0}, None),
                                         ({URL: 1.0}, {"name": MODEL, "endpoint_url": URL})])
def test_aggregate_refuses_invalid_or_contradictory_dormant_receipts(tmp_path, monkeypatch, receipt, row):
    runtime = _runtime(tmp_path)
    monkeypatch.setattr(runtime, "request", lambda *_, **__: {"models": []})
    monkeypatch.setattr(runtime.llama_cpp, "loaded_model_inventory", lambda **_: {
        "complete": True, "models": [row] if row else [], "endpoints": {URL: "complete"},
        "dormant_endpoints": receipt})
    result = runtime.loaded_model_inventory(force_refresh=True)
    assert not result["complete"] and "dormant_endpoints" not in result["backends"]["llama_cpp"]
