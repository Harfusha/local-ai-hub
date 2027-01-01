import hashlib
from types import SimpleNamespace
import threading

from local_ai_hub.background_gpu import IdleGPUWorker, _isolated_cpu_config, _isolated_igpu_config
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.inference_route import required_inference_device

MODEL = "fixture:cpu-test-native"


def test_qwen_4b_override_builds_local_cpu_and_integrated_routes(tmp_path, monkeypatch):
    import os
    model = "qwen3.5:4b-q4_K_M"
    data = b"synthetic qwen preprocessing artifact"
    model_dir = tmp_path / "models" / "llama.cpp"
    model_dir.mkdir(parents=True)
    (model_dir / "qwen35-4b.gguf").write_bytes(data)
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, model, (
        "test", "fixture", "qwen35-4b.gguf", len(data), hashlib.sha256(data).hexdigest(),
    ))
    config = {"server": {"state_dir": str(tmp_path)},
              "preprocessing": {"model": model, "cascade_enabled": False},
              "_hardware": {"gpus": [{"vendor": "intel", "integrated": True, "name": "Intel Iris Xe"}]}}

    assert _isolated_cpu_config(config, model, 4096, 4) is None
    if os.name == "nt":
        assert _isolated_igpu_config(config, model) is None


def test_qwen4b_configured_alias_has_registered_local_preprocessing_identity():
    from local_ai_hub.background_gpu import preprocessing_asset_specs

    model = "qwen3.5:4b-q4_K_M"
    specs = preprocessing_asset_specs({"preprocessing": {"cascade_enabled": False}}, model)

    assert specs is not None
    assert specs[model][0] == "Qwen3.5-4B-Q4_K_M.gguf"
    assert specs[model][1] > 0
    assert len(specs[model][2]) == 64

    from local_ai_hub.preprocessing_speculative_presets import short_speculation_parameters
    for profile in ("short-q4", "long-q4"):
        preset = short_speculation_parameters(model, profile=profile)
        assert preset["model_filename"] == specs[model][0]
        assert preset["model_sha256"] == specs[model][2]


def test_idle_worker_blocks_qwen4b_cpu_fallback_routes(tmp_path, monkeypatch):
    import os

    model = "qwen3.5:4b-q4_K_M"
    data = b"synthetic qwen preprocessing artifact"
    model_dir = tmp_path / "models" / "llama.cpp"
    model_dir.mkdir(parents=True)
    (model_dir / "qwen35-4b.gguf").write_bytes(data)
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, model, (
        "test", "fixture", "qwen35-4b.gguf", len(data), hashlib.sha256(data).hexdigest(),
    ))

    runtimes = []

    class Runtime:
        def __init__(self, config, *, managed_name):
            self.config = config
            self.managed_name = managed_name
            runtimes.append(self)

    class Policy:
        def __init__(self, config):
            self.config = config

    monkeypatch.setattr("local_ai_hub.background_gpu.OllamaRuntime", Runtime)
    monkeypatch.setattr("local_ai_hub.background_gpu.ModelExecutionPolicy", Policy)

    def make_config(profile):
        return {
            "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11435"},
            "background_gpu": {"enabled": True, "cpu_fallback_enabled": True},
            "preprocessing": {"model": model, "cascade_enabled": False},
            "ollama": {"enabled": False, "num_threads": 4},
            "_hardware": {
                "profile": profile,
                "gpus": [{"vendor": "intel", "integrated": True, "name": "Intel Iris Xe"}],
            },
        }

    cpu_worker = IdleGPUWorker(make_config("cpu"), SimpleNamespace())
    try:
        assert cpu_worker.model == model
        assert cpu_worker.enabled is False
        assert cpu_worker.cpu_fallback_enabled is True
        assert cpu_worker._cpu_route_unavailable is True
        assert cpu_worker._acquire_cpu_session() is False
    finally:
        cpu_worker._executor.shutdown(wait=True)

    if os.name == "nt":
        igpu_worker = IdleGPUWorker(make_config("integrated"), SimpleNamespace())
        try:
            assert igpu_worker._cpu_route_unavailable is True
            assert igpu_worker._acquire_cpu_session() is False
        finally:
            igpu_worker._executor.shutdown(wait=True)


def test_native_cpu_uses_separate_owned_router_and_known_local_artifact(tmp_path, monkeypatch):
    cfg = {"server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11435"}, "ollama": {"enabled": False},
           "_hardware": {"gpus": [{"vendor": "intel", "integrated": True, "name": "Intel Iris Xe"}]},
           "preprocessing": {"model": MODEL, "cascade_enabled": False},
           "llama_cpp": {"mode": "off", "models": {"foreground": {"url": "http://127.0.0.1:12438"}}}}
    models = tmp_path / "models"
    models.mkdir()
    data = b"synthetic path fixture"
    (models / "candidate.gguf").write_bytes(data)
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, MODEL, ("test", "revision", "candidate.gguf", len(data), hashlib.sha256(data).hexdigest()))
    route = _isolated_cpu_config(cfg, MODEL, 4096, 4)
    assert route is not None
    assert route["llama_cpp"]["fallback_to_ollama"] is False
    assert route["llama_cpp"]["models"][MODEL]["model_sha256"] == hashlib.sha256(data).hexdigest()
    assert cfg["llama_cpp"]["mode"] == "off"
    isolated = LlamaCppManagedRuntime({**cfg, **route})
    general = LlamaCppManagedRuntime(cfg)
    assert isolated.pid_path != general.pid_path and isolated.runtime_dir != general.runtime_dir
    assert isolated.model_dir == models and isolated._port_and_url()[0] == 12440
    assert isolated.device_attempts() == [("none", 180.0)]
    assert isolated.guaranteed_cpu_device() == "none"
    runtime = OllamaRuntime({**cfg, **route}, managed_name="ollama-background-cpu")
    assert runtime.cpu_route_device_for_model(MODEL) == "none"
    monkeypatch.setattr(runtime, "_read_managed_owner", lambda: {"pid": 123})
    monkeypatch.setattr("local_ai_hub.ollama.process_owner_state", lambda *_: "owned")
    monkeypatch.setattr(runtime.llama_cpp, "available_models", lambda: [])
    monkeypatch.setattr(runtime.llama_cpp_managed, "status", lambda: {"url": "http://127.0.0.1:12440"})
    assert runtime.managed_profile_status()["managed"] is False
    monkeypatch.setattr(runtime.llama_cpp_managed, "current_device", lambda: "none")
    monkeypatch.setattr(runtime.llama_cpp_managed, "process_identity", lambda: (321, 10))
    assert runtime.managed_profile_status()["pid"] == 321
    cfg["llama_cpp"]["models"]["conflict"] = {"url": "http://127.0.0.1:12440"}
    assert _isolated_cpu_config(cfg, MODEL, 4096, 4) is None


def test_native_cpu_model_load_follows_ram_lease_and_exact_device_identity(monkeypatch):
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._lock = threading.RLock()
    worker._setup_lock = threading.RLock()
    worker._closed = False
    worker.cpu_fallback_enabled = True
    worker.model = MODEL
    worker.config = {}
    worker._cpu_config = {"_preprocessing_cpu": {"model_dir": "unused"},
                          "model_execution": {"background": {"context_tokens": 4096}}}
    worker._cpu_retry_after = 0
    worker._cpu_retry_interval = 1
    worker._cpu_stop_unconfirmed = False
    worker._cpu_capacity_lease = None
    worker._cpu_capacity_required_memory = None
    worker._cpu_capacity_owner = "owner"
    worker._cpu_threads = 2
    worker._cpu_lease = False
    calls = []
    def prepare(model, *, execution_admission):
        calls.append("load")
        assert required_inference_device() == "none"
        assert model == MODEL
        assert execution_admission["lease_id"] == "lease"
    worker.cpu_runtime = SimpleNamespace(
        is_online=lambda: True, managed_profile_status=lambda: {"managed": True},
        cpu_memory_estimate_for_model=lambda *_: {"required_memory_bytes": 1000},
        prepare_model=prepare, stop_managed_server=lambda: True,
    )
    def acquire(owner, memory, **kwargs):
        calls.append("lease")
        assert memory == 1000 + 256 * 1024**2
        return {"state": "accepted", "lease_id": "lease"}
    worker.scheduler = SimpleNamespace(acquire_background_cpu=acquire, release_background_cpu=lambda *_: True)
    def verified(runtime, model, payload):
        calls.append("verify")
        assert required_inference_device() == "none"
        assert payload["options"]["num_gpu"] == 0
        return {"required_memory_bytes": 1000, "cpu_threads": 2}
    monkeypatch.setattr("local_ai_hub.backend_execution_identity.managed_cpu_execution_resource", verified)
    assert worker._acquire_cpu_session()
    assert calls == ["lease", "verify", "load"]
    assert worker._stop_and_release_cpu()



def test_integrated_direct_managed_candidate_does_not_require_unused_drafts(tmp_path, monkeypatch):
    from local_ai_hub.background_gpu import _isolated_igpu_config
    from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS
    import os
    import pytest
    if os.name != "nt":
        pytest.skip("isolated SYCL runtime is Windows only")
    model = "fixture:integrated-test"
    data = b"fixture"
    directory = tmp_path / "models" / "llama.cpp"
    directory.mkdir(parents=True)
    (directory / "candidate.gguf").write_bytes(data)
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, model, ("test", "fixture", "candidate.gguf", len(data), hashlib.sha256(data).hexdigest()))
    cfg = {"server": {"state_dir": str(tmp_path)}, "_hardware": {"gpus": [
        {"vendor": "intel", "integrated": True, "name": "Intel Iris Xe"}]},
        "preprocessing": {"model": model, "cascade_enabled": False, "draft_model": "not-installed",
                          "refiner_model": MODEL}}
    route = _isolated_igpu_config(cfg, model)
    assert route["llama_cpp"]["managed_model_logicals"] == [model]
    assert route["llama_cpp"]["models"][model]["model_filename"] == "candidate.gguf"
    assert route["llama_cpp"]["fallback_to_ollama"] is False
    assert route["_preprocessing_igpu"]["model_dir"] == str(directory)
    cfg["preprocessing"]["cascade_enabled"] = True
    assert _isolated_igpu_config(cfg, model) is None


def test_cuda_native_preprocessing_router_is_distinct_and_never_uses_cpu_or_vulkan(tmp_path, monkeypatch):
    from local_ai_hub.background_gpu import _isolated_cuda_config
    from tests.preprocessing_fixture_support import register_test_asset
    model = "qwen3.5:4b-q4_K_M"
    data = b"synthetic"
    directory = tmp_path / "models" / "llama.cpp"
    directory.mkdir(parents=True)
    (directory / "candidate.gguf").write_bytes(data)
    register_test_asset(monkeypatch, model, "candidate.gguf", data)
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    cfg = {"server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11435"},
           "_hardware": {"gpus": [{"vendor": "nvidia", "name": "RTX test"}]},
           "preprocessing": {"model": model, "cascade_enabled": False}, "ollama": {"enabled": False}}
    route = _isolated_cuda_config(cfg, model)
    assert route["llama_cpp"]["backend"] == "cuda"
    assert route["llama_cpp"]["fallback_to_ollama"] is False
    runtime = LlamaCppManagedRuntime({**cfg, **route})
    assert runtime.device_attempts() == [("CUDA0", 180.0)]
    assert runtime.pid_path != LlamaCppManagedRuntime(cfg).pid_path
    assert runtime._port_and_url()[0] == 12441
    assert runtime.guaranteed_cpu_device() is None
    wrapped = OllamaRuntime({**cfg, **route}, managed_name="ollama-background")
    monkeypatch.setattr(wrapped.llama_cpp_managed, "current_device", lambda: "none")
    assert wrapped.qualified_preprocessing_device() is None
    monkeypatch.setattr(wrapped.llama_cpp_managed, "current_device", lambda: "CUDA0")
    assert wrapped.qualified_preprocessing_device() == "CUDA0"
    cfg["_hardware"]["gpus"].append({"vendor": "nvidia", "name": "other"})
    assert _isolated_cuda_config(cfg, model) is None


def test_cuda_native_preprocessing_uses_live_free_vram_not_total(tmp_path, monkeypatch):
    worker = IdleGPUWorker.__new__(IdleGPUWorker)
    worker._bg_config = {"_preprocessing_cuda": {"model_dir": str(tmp_path), "name": "RTX test"},
                         "llama_cpp": {"models": {MODEL: {"model_filename": "candidate.gguf", "context_length": 8192}}}}
    monkeypatch.setattr("local_ai_hub.backend_execution_identity.inspect_gguf_cpu_memory",
                        lambda *_a, **_kw: {"required_memory_bytes": 4 * 1024**3})
    gpu = {"name": "RTX test", "vram_mb": 16 * 1024, "vram_free_mb": 4 * 1024}
    monkeypatch.setattr("local_ai_hub.hardware._nvidia", lambda: [gpu])
    assert not worker._cuda_preprocessing_fit(MODEL)
    gpu["vram_free_mb"] = 6 * 1024
    assert worker._cuda_preprocessing_fit(MODEL)
    gpu["vram_free_mb"] = None
    assert not worker._cuda_preprocessing_fit(MODEL)


def test_stock_gemma_preprocessing_catalog_is_text_only():
    from local_ai_hub.background_gpu import preprocessing_asset_specs
    model = "gemma4:e2b-it-qat-q4_0"
    repo, revision, filename, size, digest = MANAGED_MODEL_ASSETS[model]
    assert repo == "google/gemma-4-E2B-it-qat-q4_0-gguf"
    assert revision == "675cff42a74c774d6cb76f76d8eacb49b48c9b93"
    assert filename == "gemma-4-E2B_q4_0-it.gguf" and size == 3_349_516_256
    assert digest == "fa401b55b07ee70a54c6dae3903c783a6e65064312529ea57175cb5f8dec6634"
    assert preprocessing_asset_specs({"preprocessing": {"cascade_enabled": False}}, model) == {
        model: (filename, size, digest),
    }


def test_native_preprocessing_respects_selected_hardware_profile(monkeypatch):
    from local_ai_hub import background_gpu as module
    calls = []
    cuda, igpu = {"device": "CUDA0"}, {"device": "SYCL0"}
    monkeypatch.setattr(module, "_isolated_cuda_config", lambda *_: calls.append("cuda") or cuda)
    monkeypatch.setattr(module, "_isolated_igpu_config", lambda *_: calls.append("igpu") or igpu)
    assert module._native_gpu_preprocessing_config({"_hardware": {"profile": "cpu"}}, MODEL) is None
    assert calls == []
    assert module._native_gpu_preprocessing_config({"_hardware": {"profile": "integrated"}}, MODEL) == igpu
    assert calls == ["igpu"]
    calls.clear()
    assert module._native_gpu_preprocessing_config({"_hardware": {"profile": "high"}}, MODEL) == cuda
    assert calls == ["cuda"]
    calls.clear()
    monkeypatch.setattr(module, "_isolated_igpu_config", lambda *_: calls.append("igpu") or None)
    assert module._native_gpu_preprocessing_config({"_hardware": {"profile": "integrated"}}, MODEL) is None
    assert calls == ["igpu"]  # CPU fallback, never an unintended CUDA dispatch.


def test_native_preprocessing_alias_is_preset_safe_and_distinct():
    from local_ai_hub.background_gpu import _native_preprocessing_alias
    import re
    a = _native_preprocessing_alias("qwen3.5:4b-q4_K_M")
    b = _native_preprocessing_alias("qwen3.5:2b-q4_K_M")
    assert re.fullmatch(r"hub-prep-[0-9a-f]{16}", a)
    assert a != b


def test_isolated_preprocessing_workers_do_not_duplicate_foreground_basalt_registry(monkeypatch):
    from local_ai_hub import background_gpu as module
    foreground = {"enabled": True, "model":"basalt:qualified", "models":{"basalt:qualified":{"pack":"fixture.basalt"}}}
    cfg={"basalt":foreground,"models":{"general":"basalt:qualified","background_code":"local-prep"},
         "preprocessing":{"model":"local-prep"},"ollama":{"enabled":True},
         "background_gpu":{"enabled":True,"cpu_fallback_enabled":True}}
    captured=[]
    monkeypatch.setattr(module,"OllamaRuntime",lambda config,managed_name: captured.append((managed_name,config)) or object())
    monkeypatch.setattr(module,"_native_gpu_preprocessing_config",lambda *_:None)
    worker=module.IdleGPUWorker(cfg,object())
    try:
        assert worker.model == "local-prep"
        assert [name for name,_ in captured] == ["ollama-background","ollama-background-cpu"]
        assert all(not config.get("basalt",{}).get("enabled",False) for _,config in captured)
        assert all(config["preprocessing"]["model"] == "local-prep" for _,config in captured)
        assert cfg["basalt"] == foreground and cfg["basalt"]["enabled"] is True
    finally:
        worker._executor.shutdown(wait=True)


def test_igpu_cold_preprocessing_includes_the_native_prompt_cache_limit(monkeypatch):
    from local_ai_hub import background_gpu, backend_execution_identity, gpu_monitor

    gib, mib = 1024**3, 1024**2
    probes, capacity_checks = [], []
    available = [0]

    class FixturePath:
        def __init__(self, value):
            self.value = value

        def __truediv__(self, name):
            return FixturePath(self.value + "/" + name)

        def resolve(self):
            return self

    def memory_estimate(path, context, *, slots):
        probes.append((path.value, context, slots))
        return {"required_memory_bytes": required}

    def admission(minimum):
        capacity_checks.append(minimum)
        return None if available[0] >= minimum else "system_memory_pressure"

    monkeypatch.setattr(background_gpu, "Path", FixturePath)
    monkeypatch.setattr(backend_execution_identity, "inspect_gguf_cpu_memory", memory_estimate)
    monkeypatch.setattr(gpu_monitor, "get_system_power_status", lambda: {"on_battery": False})
    monkeypatch.setattr(background_gpu, "_host_memory_admission", admission)
    for model, required, floor in [
        ("gemma4:e2b-it-qat-q4_0", 3 * gib, 4 * gib),
        ("gemma4:e2b-it-qat-q4_0", 6 * gib, 6 * gib),
        ("fixture:registered-igpu", 3 * gib, 3 * gib),
    ]:
        for overrides, cap in [({}, 512), ({"prompt_cache_mib": 0}, 0),
                               ({"prompt_cache_mib": 1024}, 1024),
                               ({"prompt_cache_mib": 8192}, 8192)]:
            config = {
                "_preprocessing_igpu": {"model_dir": "synthetic-root"},
                "background_gpu": overrides,
                "llama_cpp": {"models": {model: {"model_filename": "fixture.gguf", "context_length": 16384}}},
            }
            worker = SimpleNamespace(_bg_config=config)
            expected = floor + gib + cap * mib
            available[0] = expected - 1
            assert not IdleGPUWorker._igpu_preprocessing_fit(worker, model, resident=False)
            available[0] = expected
            assert IdleGPUWorker._igpu_preprocessing_fit(worker, model, resident=False)
            assert capacity_checks[-2:] == [expected, expected]
            assert probes[-2:] == [("synthetic-root/fixture.gguf", 16384, 1)] * 2


def test_igpu_prompt_cache_admission_preserves_warm_and_unavailable_states(monkeypatch):
    from local_ai_hub import background_gpu, backend_execution_identity, gpu_monitor

    checks = []

    def unexpected(*_args, **_kwargs):
        raise AssertionError("This admission must not inspect a model")

    def admission(minimum):
        checks.append(minimum)
        return None

    model = "gemma4:e2b-it-qat-q4_0"
    worker = SimpleNamespace(_bg_config={
        "_preprocessing_igpu": {"model_dir": "synthetic-root"},
        "background_gpu": {"prompt_cache_mib": 8192},
        "llama_cpp": {"models": {model: {"model_filename": "fixture.gguf", "context_length": 16384}}},
    })
    monkeypatch.setattr(background_gpu, "Path", unexpected)
    monkeypatch.setattr(backend_execution_identity, "inspect_gguf_cpu_memory", unexpected)
    monkeypatch.setattr(gpu_monitor, "get_system_power_status", lambda: {"on_battery": False})
    monkeypatch.setattr(background_gpu, "_host_memory_admission", admission)
    assert IdleGPUWorker._igpu_preprocessing_fit(worker, model, resident=True)
    assert checks == [1024**3]

    for invalid in (None, True, False, -1, 8193, "512", 512.0, {}, []):
        worker._bg_config["background_gpu"]["prompt_cache_mib"] = invalid
        assert not IdleGPUWorker._igpu_preprocessing_fit(worker, model, resident=False)
    assert checks == [1024**3]

    worker._bg_config["background_gpu"]["prompt_cache_mib"] = 512
    for power in (True, None):
        monkeypatch.setattr(gpu_monitor, "get_system_power_status", lambda: {"on_battery": power})
        for resident in (False, True):
            assert not IdleGPUWorker._igpu_preprocessing_fit(worker, model, resident=resident)
    assert checks == [1024**3]

    worker._bg_config.pop("_preprocessing_igpu")
    assert IdleGPUWorker._igpu_preprocessing_fit(worker, model, resident=False)
    assert IdleGPUWorker._igpu_preprocessing_fit(worker, model, resident=True)
    assert checks == [1024**3]


def test_native_gpu_preprocessing_prompt_cache_is_bounded_and_inherited_by_recovery(tmp_path, monkeypatch):
    import pytest
    from local_ai_hub.background_gpu import _isolated_cuda_config, _isolated_igpu_config

    model = "fixture:cuda-host-cache"
    data = b"synthetic host cache fixture"
    directory = tmp_path / "models" / "llama.cpp"
    directory.mkdir(parents=True)
    (directory / "candidate.gguf").write_bytes(data)
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, model, ("test", "revision", "candidate.gguf", len(data), hashlib.sha256(data).hexdigest()))
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    cfg = {"server": {"state_dir": str(tmp_path)},
           "_hardware": {"gpus": [{"vendor": "nvidia", "name": "RTX test"}]},
           "preprocessing": {"model": model, "cascade_enabled": False},
           "model_execution": {"background": {"context_tokens": 65536}}}
    route = _isolated_cuda_config(cfg, model)
    assert route is not None
    caps = frozenset({"--cache-ram"})
    runtime = LlamaCppManagedRuntime({**cfg, **route})
    runtime._write_preset(device="CUDA0", supported_options=caps, require_capabilities=True)
    preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
    global_preset = preset.split("[*]", 1)[1].split("[", 1)[0]
    assert "cache-ram = 512" in global_preset
    assert "cache-type-k = q4_0" in global_preset and "cache-type-v = q4_0" in global_preset
    assert "ctx-size = 8192" in preset and "ctx-size = 4096" in preset
    assert preset.count("cache-ram =") == 1
    for value in (0, 1024):
        override = LlamaCppManagedRuntime({**cfg, **route, "background_gpu": {"prompt_cache_mib": value}})
        override._write_preset(device="CUDA0", supported_options=caps, require_capabilities=True)
        assert f"cache-ram = {value}" in (override.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
    for value in (True, -1, 8193, "512"):
        invalid = LlamaCppManagedRuntime({**cfg, **route, "background_gpu": {"prompt_cache_mib": value}})
        with pytest.raises(ValueError, match="prompt_cache_mib"):
            invalid._write_preset(device="CUDA0", supported_options=caps, require_capabilities=True)
    with pytest.raises(ValueError, match="does not advertise --cache-ram"):
        runtime._write_preset(device="CUDA0", supported_options=frozenset(), require_capabilities=True)

    # Same model and context on the general or isolated CPU router are unchanged.
    general = LlamaCppManagedRuntime({**cfg, "llama_cpp": route["llama_cpp"], "background_gpu": {"prompt_cache_mib": 0}})
    general._write_preset(device="CUDA0", supported_options=frozenset(), require_capabilities=True)
    assert "cache-ram =" not in (general.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
    cpu = _isolated_cpu_config(cfg, model, 65536, 4)
    assert cpu is not None
    cpu_runtime = LlamaCppManagedRuntime({**cfg, **cpu})
    cpu_runtime._write_preset(device="none")
    assert "cache-ram =" not in (cpu_runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")

    cfg["_hardware"]["gpus"] = [{"vendor": "intel", "integrated": True, "name": "Intel Arc test"}]
    from local_ai_hub import background_gpu
    if background_gpu.os.name != "nt":
        assert _isolated_igpu_config(cfg, model) is None
    # The CUDA platform fixture above does not simulate the separate Windows
    # OS gate used by the native Intel preprocessing route.
    monkeypatch.setattr(background_gpu, "os", SimpleNamespace(name="nt"))
    igpu = _isolated_igpu_config(cfg, model)
    assert igpu is not None
    igpu_runtime = LlamaCppManagedRuntime({**cfg, **igpu})
    igpu_runtime._write_preset(device="SYCL0", supported_options=caps, require_capabilities=True)
    assert "cache-ram = 512" in (igpu_runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
    cfg["_hardware"]["gpus"].append({"vendor": "intel", "integrated": True, "name": "Other Intel Arc test"})
    assert _isolated_igpu_config(cfg, model) is None

def test_intentional_cpu_preprocessing_status_does_not_claim_missing_igpu(tmp_path, monkeypatch):
    from local_ai_hub import background_gpu as module
    cfg = {"server": {"state_dir": str(tmp_path)},
           "preprocessing": {"model": "local-prep"},
           "background_gpu": {"enabled": False, "cpu_fallback_enabled": True}}
    monkeypatch.setattr(module, "OllamaRuntime", lambda *_a, **_kw: SimpleNamespace())
    worker = module.IdleGPUWorker(cfg, SimpleNamespace(foreground_idle_seconds=lambda: 0.0))
    try:
        monkeypatch.setattr(worker, "ready", lambda **_kw: True)
        status = worker.status()
        assert status["preprocessing_accelerator"] == {
            "preferred": "cpu", "qualified": False,
            "reason": "cpu_preprocessing_policy", "device": None,
            "endpoint": None, "fallback": "none",
        }
        assert status["cpu_fallback"]["enabled"] is True
        assert status["cpu_fallback"]["server_online"] is False
        worker.cpu_fallback_enabled = False
        worker.enabled = True
        worker.cfg["enabled"] = True
        worker._bg_config["_preprocessing_cuda"] = {"name": "test GPU"}
        status = worker.status()
        assert status["preprocessing_accelerator"]["preferred"] == "cuda"
        assert status["preprocessing_accelerator"]["fallback"] == "none"
        worker.cpu_fallback_enabled = True
        assert worker.status()["preprocessing_accelerator"]["fallback"] == "cpu"
    finally:
        worker._executor.shutdown(wait=True)


def test_cpu_preprocessing_fallback_requires_boolean_true(tmp_path, monkeypatch):
    from local_ai_hub import background_gpu as module

    monkeypatch.setattr(module, "OllamaRuntime", lambda *_a, **_kw: SimpleNamespace())
    cfg = {"server": {"state_dir": str(tmp_path)},
           "preprocessing": {"model": "local-prep"},
           "background_gpu": {"enabled": "false", "cpu_fallback_enabled": "false"}}
    worker = module.IdleGPUWorker(cfg, SimpleNamespace(foreground_idle_seconds=lambda: 0.0))
    try:
        assert worker.enabled is False
        assert worker.cpu_fallback_enabled is False
        assert worker.status()["cpu_fallback"]["enabled"] is False
        assert not worker._acquire_cpu_session()
    finally:
        worker._executor.shutdown(wait=True)


def test_missing_registered_preprocessing_graph_never_starts_cpu_provider(tmp_path, monkeypatch):
    from local_ai_hub import background_gpu as module
    from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS

    model = "registered-prep-test"
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, model, ("test", "revision", "absent.gguf", 1, "0" * 64))
    monkeypatch.setattr(module, "OllamaRuntime", lambda *_a, **_kw: SimpleNamespace())
    cfg = {"server": {"state_dir": str(tmp_path)}, "preprocessing": {"model": model},
           "ollama": {"enabled": True}, "background_gpu": {"enabled": False, "cpu_fallback_enabled": True}}
    worker = module.IdleGPUWorker(cfg, SimpleNamespace(foreground_idle_seconds=lambda: 0.0))
    try:
        assert worker._cpu_route_unavailable
        assert not worker._acquire_cpu_session()
        assert worker._cpu_admission_reason == "registered_preprocessing_cpu_route_unavailable"
        assert worker._cpu_admission_retryable is False
        assert worker.status()["cpu_fallback"]["route_available"] is False
        directory = tmp_path / "models" / "llama.cpp"
        directory.mkdir(parents=True)
        (directory / "absent.gguf").write_bytes(b"x")
        # Simulate the next bounded recheck after provisioning.
        worker._cpu_route_recheck_at = 0.0
        worker._refresh_registered_cpu_route()
        assert not worker._cpu_route_unavailable
        assert worker._cpu_config["_preprocessing_cpu"]["model_dir"] == str(directory)
        assert worker._cpu_config["ollama"]["enabled"] is False
    finally:
        worker._executor.shutdown(wait=True)


def test_registered_gpu_lane_recovers_after_local_artifact_provision(tmp_path, monkeypatch):
    from local_ai_hub import background_gpu as module
    from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS

    model = "registered-prep-gpu-test"
    monkeypatch.setitem(MANAGED_MODEL_ASSETS, model, ("test", "revision", "candidate.gguf", 1, "0" * 64))
    directory = tmp_path / "models" / "llama.cpp"
    monkeypatch.setattr(module, "OllamaRuntime", lambda *_a, **_kw: SimpleNamespace())
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: ("win32", "amd64")))
    cfg = {"server": {"state_dir": str(tmp_path)}, "preprocessing": {"model": model, "cascade_enabled": False},
           "_hardware": {"profile": "high", "gpus": [{"vendor": "nvidia", "name": "fixture"}]},
           "ollama": {"enabled": True}, "background_gpu": {"enabled": True, "cpu_fallback_enabled": True}}
    worker = module.IdleGPUWorker(cfg, SimpleNamespace())
    try:
        assert not worker.enabled and worker._cpu_route_unavailable
        assert worker._native_gpu_artifacts_missing
        directory.mkdir(parents=True)
        (directory / "candidate.gguf").write_bytes(b"x")
        worker._refresh_registered_cpu_route()
        assert worker.enabled and not worker._cpu_route_unavailable
        assert worker.parallel == 1
        assert worker._bg_config["_preprocessing_cuda"]["name"] == "fixture"
        assert worker._bg_config["ollama"]["enabled"] is False
        assert not worker._native_gpu_artifacts_missing
    finally:
        worker._executor.shutdown(wait=True)
