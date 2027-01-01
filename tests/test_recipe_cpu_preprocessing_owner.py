from types import SimpleNamespace

import pytest

from local_ai_hub import managed_stock_smoke as smoke
from local_ai_hub import recipe_cpu_preprocessing_owner as m


def owner(**kwargs):
    return m.CpuPreprocessingOwner(
        scheduler=object(), stages={}, authorized_ids=frozenset(),
        hardware_sha256="a" * 64, memory_limit_mib=8192, authority_current=lambda: True, **kwargs,
    )


def test_cpu_command_requires_reasoning_option(monkeypatch, tmp_path):
    profile = smoke.stock._profile("gemma-cpu-short-4k")
    monkeypatch.setattr(smoke, "_sha256_file", lambda _: (0, profile["runtime"]["executable_sha256"]))
    flags = frozenset({"--model", "--n-gpu-layers", "--ctx-size", "--parallel", "--threads",
                       "--threads-batch", "--batch-size", "--ubatch-size", "--cache-type-k",
                       "--cache-type-v", "--flash-attn", "--fit", "--offline", "--no-cache-prompt",
                       "--no-context-shift", "--no-warmup", "--no-mmproj", "--host", "--port", "--alias"})
    paths = {"model:" + profile["route_settings"]["model_filename"]: str(tmp_path / "model.gguf")}
    factory = smoke.SelectedStockLlamaServerCommandFactory(lambda _: flags)
    with pytest.raises(smoke.ManagedStockSmokeError, match="option_unavailable"):
        factory(profile, paths, tmp_path / "llama-server.exe", 1234, "alias")
    factory = smoke.SelectedStockLlamaServerCommandFactory(lambda _: flags | {"--reasoning"})
    invocation = factory(profile, paths, tmp_path / "llama-server.exe", 1234, "alias")
    assert invocation.argv[invocation.argv.index("--reasoning") + 1] == "off"
    assert invocation.argv[invocation.argv.index("--n-gpu-layers") + 1] == "0"


def test_unapproved_or_non_windows_never_launches(monkeypatch):
    instance = owner()
    monkeypatch.setattr(m, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(m, "popen_managed", lambda *a, **k: pytest.fail("unexpected launch"))
    assert instance.admit({}, {}, "not-authorized") is False
    assert instance.close() is True


def test_unconfirmed_cleanup_retains_lease(monkeypatch):
    instance = owner()
    lease = SimpleNamespace(release=lambda **kw: pytest.fail("lease released"))
    instance._lease, instance._process = lease, object()
    monkeypatch.setattr(m, "_stop_job", lambda _: False)
    assert instance.close() is False
    assert instance._lease is lease and instance._cleanup_unknown
    assert instance.close() is False


def test_execution_requires_live_owner():
    with pytest.raises(RuntimeError, match="owner_lost"):
        owner().execute({"phase": "warm"}, "baseline", "unknown")


def test_owned_lifecycle_uses_lease_and_cleans_up(monkeypatch, tmp_path):
    from local_ai_hub.recipe_candidate_store import canonical_experiment_identity
    from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates

    candidate = selected_stock_recipe_candidates("preprocessing")[-1]
    spec = {"role": "preprocessing", "workload": {"suite_id": "test", "data_sha256": "b" * 64},
            "seed": 7, "methodology": {"id": "test"}, "config": {"batch_size": 128}}
    experiment = canonical_experiment_identity(candidate, spec)
    instance = owner(power_sampler=lambda: 10.0)
    instance.stages[experiment] = SimpleNamespace(profile_id="gemma-cpu-short-4k", manifest_sha256="c" * 64)
    instance.authorized_ids = frozenset([experiment])
    events = []
    lease = SimpleNamespace(current=lambda: True, release=lambda **kw: events.append("release") or True)
    process = SimpleNamespace(pid=123, poll=lambda: None, _local_ai_job_handle=object())
    monkeypatch.setattr(m, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(m, "compose_portable_stock_pack", lambda _: SimpleNamespace(
        profile_id="gemma-cpu-short-4k", manifest_sha256="c" * 64))
    monkeypatch.setattr(m, "_verify_stage", lambda _: (
        {"runtime": {"accelerator": "cpu"}, "route_settings": {"gpu_layers": 0}},
        {"runtime:llama-server.exe": str(tmp_path / "llama-server.exe")}, "d" * 64, "alias"))
    monkeypatch.setattr(m, "RecipeStockCommandFactory", lambda *a, **k: lambda *a: SimpleNamespace(argv=("server",)))
    monkeypatch.setattr(m.NomicCpuCapacityLease, "acquire", lambda *a, **k: events.append("acquire") or lease)
    monkeypatch.setattr(m, "_free_local_port", lambda: 1234)
    monkeypatch.setattr(m, "popen_managed", lambda *a, **k: events.append("launch") or process)
    monkeypatch.setattr(m, "process_identity", lambda _: {"pid": 123})
    monkeypatch.setattr(m, "windows_job_contains_process", lambda *a: True)
    monkeypatch.setattr(instance, "_listener_owned", lambda: True)
    monkeypatch.setattr(m, "_http_ok", lambda *a: True)
    monkeypatch.setattr(m, "_http_model_ids", lambda *a: {"alias"})
    monkeypatch.setattr(m, "_stop_job", lambda _: events.append("stop") or True)
    assert instance.admit(candidate, spec, experiment)
    assert instance.current(experiment)
    assert instance._started_ms > 0
    assert instance._startup_energy_j == pytest.approx(instance._started_ms / 100)
    assert instance.close()
    assert events == ["acquire", "launch", "stop", "release"]
