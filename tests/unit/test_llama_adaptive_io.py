from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
from types import SimpleNamespace


def test_shared_cuda_router_selects_io_per_model(tmp_path, monkeypatch):
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {"backend": "cuda", "models": {
            "large": {"model_filename": "large.gguf", "moe_cache_fit": True, "load_mode": "auto"},
            "small": {"model_filename": "small.gguf", "moe_cache_fit": True},
            "fixed": {"model_filename": "fixed.gguf", "moe_cache_fit": True, "load_mode": "mmap"},
        }},
    })
    runtime.model_dir.mkdir(parents=True, exist_ok=True)
    for name in ("large", "small", "fixed"):
        (runtime.model_dir / f"{name}.gguf").write_bytes(b"fixture")
    checked = []
    def prefers_direct(path):
        checked.append(path.name)
        return path.name != "small.gguf"
    monkeypatch.setattr(runtime, "_model_prefers_direct_io", prefers_direct)
    runtime._write_preset(device="CUDA0", supported_options=frozenset({"--load-mode", "--moe-cache-fit"}),
                          require_capabilities=True)
    preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
    sections = {name: preset.split(f"[{name}]", 1)[1].split("\n[", 1)[0] for name in ("large", "small", "fixed")}
    assert "load-mode = dio" in sections["large"]
    assert "load-mode = dio" not in sections["small"]
    assert "load-mode = mmap" in sections["fixed"]
    assert set(checked) == {"large.gguf", "small.gguf"}
    monkeypatch.setenv("LLAMA_MOE_CACHE_DIRECT_IO", "0")
    child_env = runtime._child_environment("CUDA0", frozenset({"--load-mode", "--moe-cache-fit"}))
    assert "LLAMA_MOE_CACHE_DIRECT_IO" not in child_env


def test_direct_io_uses_exact_file_and_current_commit(tmp_path, monkeypatch):
    import local_ai_hub.hardware as hardware
    import local_ai_hub.llama_cpp_runtime as module

    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}, "llama_cpp": {}})
    runtime.model_dir.mkdir(parents=True, exist_ok=True)
    small, large = (runtime.model_dir / name for name in ("small.gguf", "large.gguf"))
    small.write_bytes(b"x" * 5)
    large.write_bytes(b"x" * 20)
    monkeypatch.setattr(module, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: 4 * 1024**3 + 10)
    monkeypatch.setattr(hardware, "available_memory_mb", lambda: 8192)
    assert not runtime._model_prefers_direct_io(small)
    assert runtime._model_prefers_direct_io(large)


def test_unknown_windows_commit_uses_direct_io_for_auto_fit_moe(tmp_path, monkeypatch):
    import local_ai_hub.hardware as hardware
    import local_ai_hub.llama_cpp_runtime as module

    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {"backend": "cuda", "managed_model_logical": "large", "models": {
            "large": {"model_filename": "large.gguf", "moe_cache_fit": True, "load_mode": "auto"},
        }},
    })
    runtime.model_dir.mkdir(parents=True, exist_ok=True)
    model = runtime.model_dir / "large.gguf"
    model.write_bytes(b"fixture")
    monkeypatch.setattr(module, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(hardware, "available_memory_mb", lambda: 64 * 1024)

    for unknown in (None, -1, True, "unknown"):
        monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda value=unknown: value)
        assert runtime._model_prefers_direct_io(model) is True


def test_refit_cap_reaches_owned_child_environment(tmp_path, monkeypatch):
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {"managed_model_logical": "model", "models": {
            "model": {"moe_ram_cache_mib": 1024},
        }},
    })
    monkeypatch.setattr(runtime, "_plan_moe_ram_cache", lambda requested: {
        "requested_mib": requested, "effective_mib": requested, "reserve_mib": 4096,
    })
    runtime._moe_ram_cache_cap_mib = 0
    env = runtime._child_environment("CUDA0", frozenset({"env:LLAMA_MOE_RAM_CACHE_MIB"}))
    assert env["LLAMA_MOE_RAM_CACHE_MIB"] == "0"
    assert runtime._moe_ram_cache_plan["effective_mib"] == 0
    assert runtime._moe_ram_cache_plan["reason"] == "request_boundary_host_pressure"
    assert runtime._moe_ram_cache_plan["capability_status"] == "supported"


def test_requested_ram_cache_reports_runner_capability_boundary(tmp_path, monkeypatch):
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {"managed_model_logical": "model", "models": {
            "model": {"moe_ram_cache_mib": 1024},
        }},
    })

    unsupported_env = runtime._child_environment("CUDA0", frozenset({"--moe-cache-fit"}))
    assert unsupported_env["LLAMA_MOE_RAM_CACHE_MIB"] == "0"
    assert runtime._moe_ram_cache_plan == {
        "requested_mib": 1024, "effective_mib": 0,
        "capability_status": "unsupported", "reason": "runner_capability_unavailable",
    }

    unknown_env = runtime._child_environment("CUDA0", None)
    assert unknown_env["LLAMA_MOE_RAM_CACHE_MIB"] == "0"
    assert runtime._moe_ram_cache_plan["capability_status"] == "unknown"
    assert runtime._moe_ram_cache_plan["reason"] == "runner_capabilities_unavailable"

    runtime._child_environment("CPU", frozenset())
    assert runtime._moe_ram_cache_plan["capability_status"] == "unsupported"
    assert runtime._moe_ram_cache_plan["reason"] == "device_not_cuda"


def test_ram_cache_configuration_ignores_unserved_models(tmp_path):
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {"managed_model_logicals": ["a", "b"], "models": {
            "a": {"moe_ram_cache_mib": 1024}, "b": {"moe_ram_cache_mib": 1024},
            "unserved": {"moe_ram_cache_mib": 2048},
        }},
    })
    assert runtime._configured_moe_ram_cache_mib() == 1024
