from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from local_ai_hub.llama_cpp import LlamaCppRouter
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.scheduler import AffinityScheduler


URL = "http://127.0.0.1:12438"
LOGICAL = "qwen2.5-coder:3b"
ALIAS = "hub-qwen-3"
OWNER = (321, 987654)


def _config(tmp_path, *, mode="on", ambiguous=False, url=URL):
    routes = {
        LOGICAL: {"url": url, "served_model": ALIAS},
        "qwen2.5-coder:1.5b": {"url": url, "served_model": ALIAS if ambiguous else "hub-qwen-15"},
    }
    # Match the legacy exclusive NTB layout: explicit mode on, no mixed flag or
    # managed_model_logical(s) selection; all configured aliases are unique.
    return {"server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
            "ollama": {"enabled": False}, "models": {"fast_code": LOGICAL},
            "llama_cpp": {"mode": mode, "models": routes}}


def _loaded(alias):
    return {alias: {"status": {"value": "loaded"}}}


def _runtime(tmp_path, monkeypatch, **kwargs):
    cfg = _config(tmp_path, **kwargs)
    rt = OllamaRuntime(cfg)
    managed = rt.llama_cpp_managed
    monkeypatch.setattr(managed, "process_identity", lambda: OWNER)
    monkeypatch.setattr(managed, "status", lambda: {"mode": "SYCL0"})
    monkeypatch.setattr(rt.llama_cpp, "_model_info", lambda *_args, **_kw: _loaded(ALIAS))
    return rt, cfg


def test_legacy_sycl_alias_maps_exact_owned_route(tmp_path, monkeypatch):
    rt, _ = _runtime(tmp_path, monkeypatch)
    observed = rt.loaded_model_inventory(force_refresh=True)
    assert observed["complete"] is True
    assert observed["models"][0]["name"] == LOGICAL
    assert observed["models"][0]["served_model"] == ALIAS
    assert observed["models"][0]["backend"] == "llama.cpp-sycl"
    assert observed["models"][0]["placement_observed"] is False


def test_owned_legacy_alias_unloads_exact_served_id_before_background_lease(tmp_path, monkeypatch):
    rt, cfg = _runtime(tmp_path, monkeypatch)
    current = _loaded(ALIAS)
    unloaded = []
    monkeypatch.setattr(rt.llama_cpp, "_model_info", lambda *_args, **_kw: dict(current))
    def unload(alias, *, endpoint_url, **_kwargs):
        unloaded.append((alias, endpoint_url))
        current.clear()
        return True
    monkeypatch.setattr(rt.llama_cpp, "unload_model", unload)
    scheduler = AffinityScheduler(rt, cfg)
    try:
        assert scheduler.acquire_background_gpu(0) is True
        assert unloaded == [(ALIAS, URL)]
        assert scheduler.release_background_gpu() is True
    finally:
        scheduler.close()


@pytest.mark.parametrize("case", ["unknown", "unknown_same_logical", "ambiguous", "missing_owner", "changed_owner", "wrong_endpoint", "unlisted_pair"])
def test_unknown_or_unverified_alias_never_grants_background_lease(tmp_path, monkeypatch, case):
    rt, cfg = _runtime(tmp_path, monkeypatch, ambiguous=case == "ambiguous",
                       url="https://127.0.0.1:12438" if case == "wrong_endpoint" else URL)
    if case == "unknown":
        monkeypatch.setattr(rt.llama_cpp, "_model_info", lambda *_args, **_kw: _loaded("foreign-raw"))
    if case == "unknown_same_logical":
        monkeypatch.setattr(rt.llama_cpp, "_model_info", lambda *_args, **_kw: _loaded(LOGICAL))
    if case == "missing_owner":
        monkeypatch.setattr(rt.llama_cpp_managed, "process_identity", lambda: None)
    if case == "changed_owner":
        identities = iter([OWNER, (322, 987655)])
        monkeypatch.setattr(rt.llama_cpp_managed, "process_identity", lambda: next(identities, None))
    if case == "unlisted_pair":
        monkeypatch.setattr(rt.llama_cpp_managed, "_configured_routes", lambda: (12438, [("hub-qwen-15", "qwen2.5-coder:1.5b")]))
    monkeypatch.setattr(rt.llama_cpp, "unload_model", lambda *_args, **_kwargs: pytest.fail("must not unload unknown alias"))
    scheduler = AffinityScheduler(rt, cfg)
    try:
        assert scheduler.acquire_background_gpu(0) is False
        assert scheduler._background_gpu_lease is False
        assert scheduler._internal_gpu_digest is None
    finally:
        scheduler.close()


def test_external_auto_alias_is_not_promoted_and_fresh_owned_inventory_is_not_cached(tmp_path, monkeypatch):
    cfg = _config(tmp_path, mode="auto")
    runtime = SimpleNamespace(status=lambda: {"mode": "SYCL0"},
                              _configured_routes=lambda: (12438, [(ALIAS, LOGICAL)]),
                              process_identity=lambda: OWNER)
    router = LlamaCppRouter(cfg, managed_runtime=runtime)
    calls = []
    monkeypatch.setattr(router, "_model_info", lambda *_args, **kw: calls.append(kw["force_refresh"]) or _loaded(ALIAS))
    assert router.loaded_model_inventory()["models"][0]["name"] == ALIAS
    assert calls == [False]
    cfg["llama_cpp"]["mode"] = "on"
    assert router.loaded_model_inventory()["models"][0]["name"] == LOGICAL
    assert calls == [False, True]


def test_ownership_check_cannot_admit_snapshot_after_deadline(tmp_path, monkeypatch):
    rt, _ = _runtime(tmp_path, monkeypatch)
    clocks = iter([OWNER, OWNER])
    deadline = time.monotonic() + 0.02
    def owner():
        identity = next(clocks, OWNER)
        if identity == OWNER and getattr(owner, "observed", False):
            time.sleep(0.03)
        owner.observed = True
        return identity
    monkeypatch.setattr(rt.llama_cpp_managed, "process_identity", owner)
    snapshot = rt.llama_cpp.loaded_model_inventory(deadline=deadline, force_refresh=True)
    assert snapshot["complete"] is False
    assert snapshot["errors"]
