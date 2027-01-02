import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import time
import pytest
from local_ai_hub.basalt_provider import BasaltProvider, BasaltRoute
from local_ai_hub.basalt_runtime import BasaltConfig


class Fake:
    ready = None
    base_url = "http://127.0.0.1:18"
    calls = 0
    def start(self, **kwargs):
        self.calls += 1
        self.ready = SimpleNamespace(alias="native", context=32768, plan={})
    def request_json(self, path, **kwargs):
        return {"loaded": True, "model": "native", "service": "basalt", "api_key": True,
                "max_context": self.ready.context}
    def close(self):
        self.ready = None
    @contextmanager
    def open_stream(self, path, body, **kwargs):
        assert body["model"] == "native"
        kwargs["on_dispatch"](time.time())
        yield ["data: " + json.dumps({"model": "native", "choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}),
               "data: " + json.dumps({"model": "native", "choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 1}}), "data: [DONE]"]


def provide_fixture_proof(provider, *, bind=False):
    proof = {"pack": {"sha256": "a" * 64}}
    provider._read_identity_proof = lambda: proof
    if bind:
        provider._loaded_proof_binding = (provider.runtime.ready, provider._proof_identity(proof))


def test_unpinned_ordinary_route_runs_without_identity_proof():
    fake = Fake()
    provider = BasaltProvider(BasaltRoute("logical", BasaltConfig(
        Path("exe"), Path("py"), Path("pack"), "native")), runtime=fake)
    provider.prepare("logical", deadline=time.monotonic()+1, should_stop=None,
                     admit=lambda: {"state": "admitted"})
    assert provider.inventory()["models"][0]["identity_verified"] is False
    result = provider.request_stream("/api/generate", {"model": "logical", "prompt": "test"},
                                     deadline=time.monotonic()+1)
    assert result["response"] == "ok"


def test_prepare_calls_admission_before_start_and_does_not_preload():
    fake = Fake()
    provider = BasaltProvider(BasaltRoute("logical", BasaltConfig(Path("exe"), Path("py"), Path("pack.basalt"), "native")), runtime=fake)
    provide_fixture_proof(provider)
    assert fake.calls == 0
    with pytest.raises(RuntimeError):
        provider.prepare("logical", deadline=time.monotonic()+1, should_stop=None, admit=lambda: {"state": "rejected"})
    assert fake.calls == 0
    assert provider.request_stream("/api/generate", {"model": "logical", "prompt": "test"}, deadline=time.monotonic()+1)["request_not_sent"]
    provider.prepare("logical", deadline=time.monotonic()+1, should_stop=None, admit=lambda: {"state": "admitted"})
    assert fake.calls == 1
    assert provider.inventory()["models"][0]["placement_observed"] is False
    r = provider.request_stream("/api/generate", {"model": "logical", "prompt": "test"}, deadline=time.monotonic()+1)
    assert r["response"] == "ok" and r["model"] == "logical"
    assert not provider.unload("logical", "http://127.0.0.1:19")
    assert fake.ready is not None
    assert provider.unload("logical", fake.base_url)
    assert provider.inventory() == {"complete": True, "models": []}


def test_config_disabled_does_not_probe_hardware(monkeypatch):
    monkeypatch.setattr("local_ai_hub.basalt_provider.detect_hardware", lambda *a, **k: pytest.fail("must not probe"))
    assert BasaltRoute.from_config({}) is None


def test_incompatible_hardware_never_creates_route(monkeypatch):
    monkeypatch.setattr("local_ai_hub.basalt_provider.detect_hardware", lambda *a, **k: {"basalt": {"compatible": False}})
    assert BasaltRoute.from_config({"basalt": {"enabled": True}}) is None


def test_missing_pack_does_not_disable_other_configured_routes(tmp_path, monkeypatch):
    from local_ai_hub.basalt_provider import BasaltProviderRouter

    monkeypatch.setattr("local_ai_hub.basalt_provider.detect_hardware",
                        lambda *a, **k: {"basalt": {"compatible": True, "candidate": True}})
    executable, python, present = (tmp_path / name for name in ("engine.exe", "python.exe", "present.basalt"))
    for path in (executable, python, present):
        path.touch()
    config = {"basalt": {"enabled": True, "executable": str(executable), "python": str(python),
                         "models": {"missing": {"pack": str(tmp_path / "missing.basalt"), "alias": "missing"},
                                    "present": {"pack": str(present), "alias": "present"}}}}
    router = BasaltProviderRouter.from_config(config)
    assert router is not None
    assert router.preparation_blocker("missing") == "basalt_model_pack_missing"
    metadata = router.model_capability_metadata("missing")
    assert metadata["capabilities"] == [] and metadata["capabilities_complete"] is False
    assert metadata["unavailable_reason"] == "basalt_model_pack_missing"
    assert router.preparation_blocker("present") is None
    assert router.model_capability_metadata("present")["capabilities"] == ["completion"]
    assert [row["name"] for row in router.listing()] == ["present"]


def test_router_two_explicit_packs_exclusive_and_exact_dispatch(tmp_path):
    from local_ai_hub.basalt_provider import BasaltProviderRouter
    paths = [tmp_path / f"model-{index}.basalt" for index in range(2)]
    for path in paths: path.write_bytes(b"fixture")
    first, second = Fake(), Fake()
    second.base_url = "http://127.0.0.1:19"
    router = BasaltProviderRouter([
        BasaltProvider(BasaltRoute("fast", BasaltConfig(Path("exe"), Path("py"), paths[0], "native")), runtime=first),
        BasaltProvider(BasaltRoute("max", BasaltConfig(Path("exe"), Path("py"), paths[1], "native")), runtime=second),
    ])
    provide_fixture_proof(router.provider_for_model("fast"))
    admit = lambda: {"state": "admitted"}
    kwargs = {"deadline": time.monotonic()+2, "should_stop": None, "admit": admit}
    assert router.supports("fast") and router.supports("max") and not router.supports("unregistered")
    assert {row["name"] for row in router.listing()} == {"fast", "max"}
    assert all(row["digest"] is None and row["qualification"] == "unverified" for row in router.listing())
    assert first.calls == second.calls == 0
    router.prepare("fast", **kwargs)
    assert router.ready_for_model("fast") and not router.ready_for_model("max")
    with pytest.raises(RuntimeError, match="Another Basalt pack"):
        router.prepare("max", **kwargs)
    assert second.calls == 0
    assert router.request_stream("/api/generate", {"model": "max", "prompt": "a"}, deadline=time.monotonic()+1)["request_not_sent"]
    assert router.request_stream("/api/generate", {"model": "fast", "prompt": "a"}, deadline=time.monotonic()+1)["response"] == "ok"
    assert not router.unload("max", first.base_url)
    assert not router.unload("fast", second.base_url)
    assert router.unload("fast", first.base_url)
    router.prepare("max", **kwargs)
    assert router.ready_for_model("max") and second.calls == 1
    router.close()
    assert router.inventory() == {"complete": True, "models": []}


def test_router_unknown_owned_process_blocks_other_pack():
    from local_ai_hub.basalt_provider import BasaltProviderRouter
    first, second = Fake(), Fake()
    first._process = SimpleNamespace(poll=lambda: None)
    router = BasaltProviderRouter([
        BasaltProvider(BasaltRoute("fast", BasaltConfig(Path("exe"), Path("py"), Path("p1"), "native")), runtime=first),
        BasaltProvider(BasaltRoute("max", BasaltConfig(Path("exe"), Path("py"), Path("p2"), "native")), runtime=second),
    ])
    assert router.inventory()["complete"] is False
    with pytest.raises(RuntimeError, match="unverified"):
        router.prepare("max", deadline=time.monotonic()+1, should_stop=None, admit=lambda: pytest.fail("must not admit"))
    assert second.calls == 0


def test_router_config_legacy_and_multiple_pack_inheritance(tmp_path, monkeypatch):
    from local_ai_hub.basalt_provider import BasaltProviderRouter
    monkeypatch.setattr("local_ai_hub.basalt_provider.detect_hardware", lambda *a, **k: {"basalt": {"compatible": True, "candidate": {"pack": "test"}}})
    exe, py, p1, p2 = [tmp_path/name for name in ("exe", "py", "one.basalt", "two.basalt")]
    for p in (exe, py, p1, p2): p.write_bytes(b"fixture")
    common = {"enabled": True, "executable": str(exe), "python": str(py), "context_tokens": 32768, "ram_cap_bytes": 10240}
    config = {"basalt": {**common, "models": {"fast": {"pack": str(p1), "alias": "a"},
                       "max": {"pack": str(p2), "alias": "b", "context_tokens": 65536, "kv": "fp8"}}}}
    router = BasaltProviderRouter.from_config(config)
    assert router.route_for_model("fast").native.context == 32768
    assert router.route_for_model("max").native.context == 65536
    assert router.route_for_model("fast").native.kv == "int8"
    assert router.route_for_model("max").native.kv == "fp8"
    assert router.route_for_model("max").native.ram_cap_bytes == 10240
    assert router.inventory() == {"complete": True, "models": []}
    legacy = {"basalt": {**common, "model": "old", "pack": str(p1), "alias": "a"}}
    with pytest.raises(ValueError, match="requires basalt.models"):
        BasaltProviderRouter.from_config(legacy)
    assert BasaltProviderRouter.from_config({"basalt": {"enabled": False}}) is None


def test_model_capability_metadata_never_promotes_configured_image_permission(tmp_path):
    from local_ai_hub.basalt_provider import BasaltProviderRouter
    fake = Fake()
    exe, py, pack = (tmp_path / name for name in ("exe", "py", "pack"))
    for path in (exe, py, pack):
        path.touch()
    route = BasaltRoute("vision", BasaltConfig(exe, py, pack,"native",vision=True),allow_images=True)
    provider = BasaltProvider(route,runtime=fake)
    router = BasaltProviderRouter([provider])
    assert router.model_capability_metadata("missing") is None
    assert router.model_capability_metadata("vision")["capabilities"] == []
    assert fake.calls == 0
    fake.ready=SimpleNamespace(alias="native", context=32768, plan={},health={"images":False},model={"architecture":{"input_modalities":["text","image"]}})
    assert router.model_capability_metadata("vision")["capabilities"] == []
    assert provider.request_stream("/api/generate",{"model":"vision","prompt":"describe","images":["YQ=="]},deadline=time.monotonic()+1)["request_not_sent"]
    fake.ready.health["images"]=True
    assert router.model_capability_metadata("vision")["capabilities"] == ["completion","vision"]
    fake.request_json=lambda *a,**kw:{"loaded":True,"model":"native","images":True,"service":"basalt","api_key":True,"max_context":fake.ready.context}
    assert provider.inventory()["complete"] is True
    fake.request_json=lambda *a,**kw:{"loaded":True,"model":"native","images":False,"service":"basalt","api_key":True,"max_context":fake.ready.context}
    assert provider.inventory()["complete"] is False
    text=BasaltProvider(BasaltRoute("text",BasaltConfig(Path("exe"),Path("py"),Path("pack"),"native")),runtime=Fake())
    assert text.model_capability_metadata("text")["capabilities"] == ["completion"]


@pytest.mark.parametrize("status", [400, 500, 503])
def test_native_http_failure_exposes_only_numeric_status_no_body_or_retry(status):
    from io import BytesIO
    from urllib.error import HTTPError
    class Failed(Fake):
        @contextmanager
        def open_stream(self, path, body, **kwargs):
            kwargs["on_dispatch"](time.time())
            raise HTTPError("http://127.0.0.1:18", status, "private reason", {}, BytesIO(b"private prompt data"))
            yield
    fake = Failed()
    fake.start()
    provider = BasaltProvider(BasaltRoute("logical", BasaltConfig(Path("exe"),Path("py"),Path("pack"),"native")),runtime=fake)
    provide_fixture_proof(provider, bind=True)
    result=provider.request_stream("/api/generate", {"model":"logical","prompt":"test"}, deadline=time.monotonic()+1)
    assert result["backend_status_code"] == status and result["error_code"] == f"basalt_http_{status}"
    assert result["outcome_unknown"] and not result["request_not_sent"] and not result["retryable"]
    assert "private" not in str(result) and "127.0.0.1" not in str(result)


def test_warm_relevance_inventory_contended_or_expired_never_queries_provider():
    import threading
    from local_ai_hub.basalt_provider import BasaltProviderRouter
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope
    fake = Fake()
    provider = BasaltProvider(BasaltRoute("logical", BasaltConfig(Path("exe"), Path("py"), Path("pack.basalt"), "native")), runtime=fake)
    fake.ready = SimpleNamespace(alias="native", context=32768, plan={})
    fake.request_json = lambda *_a, **_kw: pytest.fail("must not probe contended or expired registry")
    router = BasaltProviderRouter([provider])
    held, release = threading.Event(), threading.Event()
    def own():
        with router._lock:
            held.set()
            release.wait(2)
    thread = threading.Thread(target=own)
    thread.start()
    try:
        assert held.wait(1)
        with resident_relevance_deadline_scope(MonotonicDeadline(3)):
            start = time.monotonic()
            assert router.inventory()["complete"] is False
            assert time.monotonic() - start < 0.1
    finally:
        release.set()
        thread.join(1)
    with resident_relevance_deadline_scope(MonotonicDeadline(0)):
        assert router.inventory()["complete"] is False



def test_warm_inventory_joins_brief_registry_read_within_same_deadline():
    import threading
    from local_ai_hub.basalt_provider import BasaltProviderRouter
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope
    fake = Fake()
    provider = BasaltProvider(BasaltRoute("logical", BasaltConfig(Path("exe"), Path("py"), Path("pack.basalt"), "native", context=262144)), runtime=fake)
    fake.ready = SimpleNamespace(alias="native", context=262144, plan={})
    probes = []
    fake.request_json = lambda path, **kwargs: probes.append(path) or {"loaded": True, "model": "native", "service": "basalt", "api_key": True, "max_context": fake.ready.context}
    router = BasaltProviderRouter([provider])
    held = threading.Event()
    def own():
        with router._lock:
            held.set()
            time.sleep(.020)
    thread = threading.Thread(target=own)
    thread.start()
    try:
        assert held.wait(1)
        with resident_relevance_deadline_scope(MonotonicDeadline(1.5)):
            snapshot = router.inventory()
        assert snapshot["complete"] is True
        assert snapshot["models"][0]["context_length"] == 262144
        assert probes == ["/health"]
    finally:
        thread.join(1)

def test_warm_relevance_inventory_health_uses_remaining_deadline():
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, resident_relevance_deadline_scope
    fake = Fake()
    provider = BasaltProvider(BasaltRoute("logical", BasaltConfig(Path("exe"), Path("py"), Path("pack.basalt"), "native")), runtime=fake)
    fake.ready = SimpleNamespace(alias="native", context=32768, plan={})
    def health(path, **kwargs):
        assert path == "/health" and 0 < kwargs["timeout"] <= 0.5
        assert not kwargs["should_stop"]()
        return {"loaded": True, "model": "native", "service": "basalt", "api_key": True, "max_context": fake.ready.context}
    fake.request_json = health
    with resident_relevance_deadline_scope(MonotonicDeadline(0.5)):
        assert provider.inventory()["complete"] is True

def test_prefill_chunk_is_explicit_model_local_and_type_checked(tmp_path, monkeypatch):
    from local_ai_hub.basalt_provider import BasaltProviderRouter
    from local_ai_hub.basalt_routes import configured_basalt_routes
    monkeypatch.setattr('local_ai_hub.basalt_provider.detect_hardware', lambda *a, **k: {'basalt': {'compatible': True, 'candidate': {'pack':'fixture'}}})
    exe, py, p1, p2 = [tmp_path/name for name in ('exe','py','one.basalt','two.basalt')]
    for p in (exe,py,p1,p2): p.write_bytes(b'fixture')
    common = {'enabled':True,'executable':str(exe),'python':str(py),'context_tokens':32768}
    models = {'long':{'pack':str(p1),'alias':'long','context_tokens':131072,'prefill_chunk_tokens':4096},
              'other':{'pack':str(p2),'alias':'other'}}
    cfg = {'basalt':{**common,'models':models}}
    router = BasaltProviderRouter.from_config(cfg)
    assert router.route_for_model('long').native.prefill_chunk_tokens == 4096
    assert router.route_for_model('other').native.prefill_chunk_tokens is None
    assert configured_basalt_routes(cfg)['long']['prefill_chunk_tokens'] == 4096
    assert 'prefill_chunk_tokens' not in configured_basalt_routes(cfg)['other']
    for invalid in (False, 0, -1, 4096.0, '4096', 131073):
        models['long']['prefill_chunk_tokens'] = invalid
        assert 'long' not in configured_basalt_routes(cfg)
        with pytest.raises(ValueError, match='prefill chunk'):
            BasaltProviderRouter.from_config(cfg)
    models['long']['prefill_chunk_tokens'] = 4096
    cfg['basalt']['prefill_chunk_tokens'] = 4096
    assert configured_basalt_routes(cfg) == {}
    with pytest.raises(ValueError, match='explicit per model'):
        BasaltProviderRouter.from_config(cfg)
    legacy = {'basalt':{**common, 'model':'long',**models['long']}}
    with pytest.raises(ValueError, match="requires basalt.models"):
        BasaltProviderRouter.from_config(legacy)


def test_prefill_chunk_config_validation_and_toml_roundtrip(tmp_path):
    from local_ai_hub.config import ConfigError, validate_config, save_runtime_overrides
    import tomllib
    cfg = {"local_ai_hub":{"config_schema_version":1}, "basalt":{"models":{
        "basalt:qwen35":{"context_tokens":262144,"prefill_chunk_tokens":4096}}}}
    validate_config(cfg)
    target = save_runtime_overrides(tmp_path/"config.toml", cfg)
    persisted = tomllib.loads(target.read_text(encoding="utf-8"))
    assert persisted["basalt"]["models"]["basalt:qwen35"]["prefill_chunk_tokens"] == 4096
    validate_config(persisted)
    for invalid in (False, 0, 262145, "4096"):
        cfg["basalt"]["models"]["basalt:qwen35"]["prefill_chunk_tokens"] = invalid
        with pytest.raises(ConfigError, match="prefill_chunk_tokens"):
            validate_config(cfg)
    cfg["basalt"]["models"]["basalt:qwen35"]["prefill_chunk_tokens"] = 4096
    cfg["basalt"]["prefill_chunk_tokens"] = 4096
    with pytest.raises(ConfigError, match="explicit per model"):
        validate_config(cfg)

@pytest.mark.parametrize('context',[131072,262144])
def test_exact_prefill_long_context_limit_requires_reference_pack_runtime_and_settings(context):
    from dataclasses import replace
    from local_ai_hub.basalt_distribution import STQ3_REFERENCE, WINDOWS_X64_V011
    cfg = BasaltConfig(Path('exe'),Path('py'),Path('pack'),'alias',context=context,kv='nvfp4',spec=8,
                       resident_budget_gib=3,prefill_chunk_tokens=4096,physical_ram_reserve_mib=6144,
                       ram_reserve_mib=6144,
                       vram_reserve_mib=2560,vram_cap_bytes=16_000_000_000)
    proof = {'runtime_version':WINDOWS_X64_V011['version'],
             'pack':{'sha256':STQ3_REFERENCE['sha256']},
             'engine':{'sha256':WINDOWS_X64_V011['engine_sha256']}}
    provider = BasaltProvider(BasaltRoute('custom-alias',cfg))
    provider._identity_proof = lambda: proof
    assert provider.explicit_long_context_limit('custom-alias') == context
    assert provider.explicit_long_context_limit('other-alias') is None
    for changed in ({'prefill_chunk_tokens':None},{'kv':'int8'},{'spec':1},{'resident_budget_gib':4},
                    {'ram_cap_bytes':12_000_000_000},{'vram_cap_bytes':17_000_000_000},
                    {'physical_ram_reserve_mib':4096},{'vram_reserve_mib':2048},{'vision':True},
                    {'context':65536}):
        provider.route = BasaltRoute('custom-alias',replace(cfg,**changed))
        assert provider.explicit_long_context_limit('custom-alias') is None
    provider.route = BasaltRoute('custom-alias',cfg)
    proof['pack']['sha256'] = '0'*64
    assert provider.explicit_long_context_limit('custom-alias') is None
    provider._identity_proof = lambda: None
    assert provider.explicit_long_context_limit('custom-alias') is None
def test_stq3_admission_requires_exact_pinned_native_identity():
    from types import SimpleNamespace
    from local_ai_hub.basalt_distribution import STQ3_REFERENCE, WINDOWS_X64_V011
    from local_ai_hub.basalt_provider import BasaltProvider

    provider = BasaltProvider.__new__(BasaltProvider)
    provider.route = SimpleNamespace(logical_model=STQ3_REFERENCE['logical_model'],
                                     native=SimpleNamespace(native_profile='stable'))
    proof = {'runtime_version': WINDOWS_X64_V011['version'],
             'pack': {'sha256': STQ3_REFERENCE['sha256']},
             'engine': {'sha256': WINDOWS_X64_V011['engine_sha256']}}
    provider._identity_proof = lambda: proof
    assert provider.native_admission_valid()
    proof['pack']['sha256'] = 'b' * 64
    assert not provider.native_admission_valid()
    provider._identity_proof = lambda: None
    assert not provider.native_admission_valid()
