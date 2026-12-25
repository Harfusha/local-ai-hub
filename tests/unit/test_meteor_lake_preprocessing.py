import time
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.hardware import profile_overrides
from local_ai_hub.scheduler import AffinityScheduler
from local_ai_hub import background_gpu

MODEL = "gemma4:e2b-it-qat-q4_0"


def _inventory():
    return {
        "profile": "integrated", "platform": "win32", "arch": "AMD64",
        "cpu": {"name": "Intel64 Family 6 Model 170 Stepping 4, GenuineIntel"},
        "ram": {"total_gb": 31.5},
        "gpus": [{"vendor": "intel", "name": "Intel(R) Arc(TM) Graphics", "integrated": True}],
    }


@pytest.mark.parametrize("profile", ["cpu", "integrated", "low", "balanced", "medium", "high", "max"])
def test_qualified_auxiliary_only_igpu_is_not_disabled_by_forced_foreground_tier(
    profile, tmp_path, monkeypatch,
):
    observed = _inventory()
    observed["profile"] = profile
    observed["npus"] = [{"vendor": "intel"}]
    cfg = profile_overrides(profile, observed)
    assert cfg["preprocessing"]["model"] == MODEL
    assert cfg["background_gpu"]["cpu_fallback_enabled"] is True
    assert cfg["models"]["general"] == cfg["models"]["opencode"] == ""
    assert cfg["models"]["embedding_device"] == cfg["models"]["reranker_device"] == "auto"
    assert cfg["openvino"]["enabled"] is True
    assert cfg["ollama"]["enable_vulkan"] is False
    if profile == "cpu":
        assert cfg["background_gpu"]["enabled"] is False
        return
    assert cfg["background_gpu"]["enabled"] is True
    assert cfg["background_gpu"]["parallel"] == 2
    assert cfg["background_gpu"]["file_batch_size"] == cfg["background_gpu"]["module_batch_size"] == 1
    assert cfg["background_gpu"]["idle_release_seconds"] == 600
    assert cfg["model_execution"]["background"]["context_tokens"] == 16384
    monkeypatch.setattr(background_gpu.os, "name", "nt")
    monkeypatch.setattr(background_gpu, "_local_preprocessing_artifacts",
                        lambda *_: (tmp_path, {MODEL: ("model.gguf", 3349516256, "a" * 64)}))
    route = background_gpu._native_gpu_preprocessing_config({**cfg, "_hardware": observed}, MODEL)
    assert "_preprocessing_cuda" not in route
    assert route["_preprocessing_igpu"]["name"] == observed["gpus"][0]["name"]
    native = route["llama_cpp"]["models"][MODEL]
    assert native["context_length"] == 16384
    assert native["cache_type_k"] == native["cache_type_v"] == "f16"
    assert native["flash_attention"] == "off"


@pytest.mark.parametrize("explicit_disabled", [False, True])
def test_qualified_auxiliary_only_igpu_respects_explicit_runtime_override(
    explicit_disabled, tmp_path, monkeypatch,
):
    from local_ai_hub.config import load_config
    from local_ai_hub import hardware

    observed = _inventory()
    observed["profile"] = "high"
    monkeypatch.setattr(hardware, "detect_hardware", lambda *_a, **_kw: observed)
    path = tmp_path / "config.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n'
        '[hardware]\nprofile="high"\nauto_tune=true\n'
        + ('[background_gpu]\nenabled=false\n' if explicit_disabled else ''),
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg["background_gpu"]["enabled"] is not explicit_disabled
    assert cfg["preprocessing"]["model"] == MODEL
    assert cfg["models"]["general"] == cfg["models"]["opencode"] == ""


@pytest.mark.parametrize("profile", ["low", "balanced", "medium", "high", "max"])
@pytest.mark.parametrize("topology", ["unmeasured", "undersized_hybrid", "qualified_hybrid"])
def test_measured_igpu_policy_does_not_change_other_or_hybrid_default_routes(profile, topology):
    observed = _inventory()
    observed["profile"] = profile
    if topology == "unmeasured":
        observed["cpu"]["name"] = "Intel64 Family 6 Model 189 Stepping 1, GenuineIntel"
    else:
        observed["gpus"].append({"vendor": "nvidia", "name": "RTX fixture",
                                 "integrated": False,
                                 "vram_mb": 16384 if topology == "qualified_hybrid" else 4096})
    cfg = profile_overrides(profile, observed)
    expected_cuda = topology == "qualified_hybrid"
    assert cfg["background_gpu"].get("enabled", True) is expected_cuda
    assert cfg["preprocessing"]["model"] == ("qwen3.5:4b-q4_K_M" if expected_cuda else MODEL)


def test_measured_meteor_lake_preprocessing_profile_prefers_native_igpu():
    cfg = profile_overrides("integrated", _inventory())
    assert cfg["background_gpu"]["enabled"] is True
    assert cfg["background_gpu"]["cpu_fallback_enabled"] is True
    assert cfg["background_gpu"]["idle_release_seconds"] == 600
    assert cfg["preprocessing"]["model"] == "gemma4:e2b-it-qat-q4_0"
    assert cfg["models"]["general"] == cfg["models"]["opencode"] == ""
    assert cfg["model_execution"]["background"]["context_tokens"] == 16384
    assert cfg["ollama"]["enable_vulkan"] is False


@pytest.mark.parametrize("change", ["different_cpu", "different_gpu", "linux", "low_ram", "multiple_intel"])
def test_unmeasured_integrated_hosts_keep_portable_cpu_default(change):
    observed = _inventory()
    if change == "different_cpu":
        observed["cpu"]["name"] = "Intel64 Family 6 Model 189 Stepping 1, GenuineIntel"
    elif change == "different_gpu":
        observed["gpus"][0]["name"] = "Intel Arc A370M"
    elif change == "linux":
        observed["platform"] = "linux"
    elif change == "low_ram":
        observed["ram"]["total_gb"] = 8
    elif change == "multiple_intel":
        observed["gpus"].append(dict(observed["gpus"][0]))
    assert profile_overrides("integrated", observed)["background_gpu"]["enabled"] is False


@pytest.mark.parametrize("override,inventory_override,expected", [
    ({}, {}, True),
    ({"ollama": {"enabled": True}}, {}, False),
    ({"llama_cpp": {"mode": "auto"}}, {}, False),
    ({"basalt": {"enabled": True}}, {}, False),
    ({"smart_ollama": {"enabled": True}}, {}, False),
    ({}, {"complete": False}, False),
    ({}, {"errors": {"fixture": "unavailable"}}, False),
    ({}, {"backends": {"fixture": {"complete": True}}}, False),
    ({}, {"models": [{"name": "foreign"}]}, False),
])
def test_auxiliary_only_foreground_inventory_is_not_an_outage(tmp_path, override, inventory_override, expected):
    cfg = {"server": {"state_dir": str(tmp_path)}, "ollama": {"enabled": False},
           "llama_cpp": {"mode": "off"}, "basalt": {"enabled": False},
           "smart_ollama": {"enabled": False}, **override}
    inventory = {"complete": True, "backend_available": False, "backends": {},
                 "errors": {}, "models": [], **inventory_override}
    scheduler = AffinityScheduler(
        SimpleNamespace(loaded_model_inventory=lambda **_kwargs: inventory), cfg,
    )
    try:
        with scheduler._cond:
            scheduler._last_foreground_activity = time.monotonic() - 100
        assert scheduler.acquire_background_gpu(0) is expected
        if expected:
            assert scheduler.release_background_gpu() is True
    finally:
        scheduler.close()


def test_measured_igpu_route_matches_verified_f16_no_flash_attention(tmp_path, monkeypatch):
    monkeypatch.setattr(background_gpu.os, "name", "nt")
    monkeypatch.setattr(background_gpu, "_local_preprocessing_artifacts",
                        lambda *_: (tmp_path, {MODEL: ("model.gguf", 3349516256, "a" * 64)}))
    cfg = {"_hardware": _inventory(), "model_execution": {"background": {"context_tokens": 4096}}}
    route = background_gpu._isolated_igpu_config(cfg, MODEL)["llama_cpp"]
    entry = route["models"][MODEL]
    assert entry["cache_type_k"] == entry["cache_type_v"] == "f16"
    assert entry["flash_attention"] == "off"
    assert entry["context_length"] == 4096
    assert route["threads"] == route["threads_batch"] == 8
    assert route["fallback_to_ollama"] is False


def test_igpu_admission_uses_live_ac_and_absolute_ram_headroom(tmp_path, monkeypatch):
    from local_ai_hub import gpu_monitor, backend_execution_identity
    power = {"on_battery": False}
    available = 6 * 1024**3
    estimate_calls = []
    monkeypatch.setattr(gpu_monitor, "get_system_power_status", lambda: power)
    monkeypatch.setattr(background_gpu, "_host_memory_admission",
                        lambda required: None if available >= required else "system_memory_pressure")
    monkeypatch.setattr(backend_execution_identity, "inspect_gguf_cpu_memory",
                        lambda *a, **k: estimate_calls.append(1) or {"required_memory_bytes": 4 * 1024**3})
    worker = SimpleNamespace(_bg_config={"_preprocessing_igpu": {"model_dir": str(tmp_path)},
        "llama_cpp": {"models": {MODEL: {"model_filename": "model.gguf", "context_length": 4096}}}})
    fit = lambda resident: background_gpu.IdleGPUWorker._igpu_preprocessing_fit(worker, MODEL, resident=resident)
    assert fit(False) is True
    available = 2 * 1024**3
    assert fit(True) is True and estimate_calls == [1]
    assert fit(False) is False
    power["on_battery"] = True
    assert fit(True) is False
    power.clear()
    assert fit(True) is False


def test_large_card_is_routed_to_cpu_before_igpu_generation(monkeypatch):
    seen = []
    def profile(*_args, **kwargs):
        seen.append(kwargs)
        return SimpleNamespace(prompt_budget_tokens=4096)
    worker = SimpleNamespace(
        _bg_config={"_preprocessing_igpu": {"model_dir": "fixture"},
                    "llama_cpp": {"models": {MODEL: {"context_length": 16384}}}},
        policy=SimpleNamespace(profile=profile),
    )
    monkeypatch.setattr(background_gpu, "estimate_tokens", len)
    task = {"source": "preprocess:file-card", "system": "system", "prompt": "x" * 100,
            "schema": {"type": "object"}, "max_tokens": 3072}
    fit = lambda: background_gpu.IdleGPUWorker._igpu_task_fits(worker, task, MODEL)
    assert fit() is True
    assert seen[-1]["output_tokens"] == 3072 and seen[-1]["fixed_resident_context_tokens"] == 16384
    task["prompt"] = "x" * 4096
    assert fit() is False


def test_warm_igpu_idle_timer_releases_when_ac_or_ram_no_longer_eligible(monkeypatch):
    timers = []
    released = []
    now = 100.0
    eligible = True
    class Timer:
        def __init__(self, interval, callback):
            self.interval, self.callback = interval, callback
            timers.append(self)
        def start(self):
            pass
        def cancel(self):
            pass
    monkeypatch.setattr(background_gpu.threading, "Timer", Timer)
    monkeypatch.setattr(background_gpu.time, "monotonic", lambda: now)
    worker = background_gpu.IdleGPUWorker.__new__(background_gpu.IdleGPUWorker)
    worker._setup_lock = threading.RLock()
    worker._lock = threading.RLock()
    worker._closed = False
    worker._lease = True
    worker._active = 0
    worker._idle_release_timer = None
    worker._idle_release_seconds = 600
    worker._bg_config = {"_preprocessing_igpu": {}}
    # A truthy marker represents the owned isolated native route.
    worker._bg_config["_preprocessing_igpu"]["model_dir"] = "fixture"
    worker._resident_model = worker.model = MODEL
    worker._igpu_preprocessing_fit = lambda *_a, **_k: eligible
    worker._stop_and_release_gpu = lambda: released.append(True)
    worker._schedule_idle_release()
    assert timers[0].interval == 30
    now += 30
    timers[0].callback()
    assert len(timers) == 2 and not released
    eligible = False
    now += 30
    timers[1].callback()
    assert released == [True] and worker._idle_release_timer is None
