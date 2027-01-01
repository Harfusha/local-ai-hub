"""Late local native GPU artifact discovery never loads a provider or enables a disabled route."""
import hashlib
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import background_gpu as module
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
from tests.preprocessing_fixture_support import register_test_asset


MODEL = "qwen3.5:4b-q4_K_M"
DATA = b"synthetic qualified route fixture"


def _worker(tmp_path, monkeypatch, *, enabled=True, profile="high", gpus=None,
            collision=False, unknown_graph=False, host=("win32", "amd64"),
            model=MODEL, registered=True, cpu_fallback=False):
    role_dir = tmp_path / "models" / "llama.cpp"
    role_dir.mkdir(parents=True)
    artifact = role_dir / "candidate.gguf"
    if registered:
        register_test_asset(monkeypatch, model, artifact.name, DATA)
    monkeypatch.setattr(LlamaCppManagedRuntime, "_host_platform", staticmethod(lambda: host))
    clock = [100.0]
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    probes = []
    actual = module._local_preprocessing_artifacts

    def observe(*args):
        probes.append(args[1])
        return actual(*args)

    monkeypatch.setattr(module, "_local_preprocessing_artifacts", observe)
    created = []
    failures = [False]

    def construct(settings, managed_name):
        created.append((managed_name, settings))
        if failures[0] and "_preprocessing_cuda" in settings:
            raise OSError("synthetic setup failure")
        return SimpleNamespace(settings=settings)

    monkeypatch.setattr(module, "OllamaRuntime", construct)
    monkeypatch.setattr(module, "ModelExecutionPolicy", lambda settings: SimpleNamespace(settings=settings))
    prep = {"model": model, "cascade_enabled": unknown_graph}
    if unknown_graph:
        prep["draft_model"] = "fixture-unregistered-draft"
    config = {
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11435"},
        "_hardware": {"profile": profile, "gpus": gpus if gpus is not None else
                      [{"vendor": "nvidia", "name": "RTX fixture"}]},
        "preprocessing": prep,
        "features": {"pull_models_during_setup": True, "vision": True},
        "ollama": {"enabled": True},
        "background_gpu": {"enabled": enabled, "cpu_fallback_enabled": cpu_fallback, "parallel": 4},
        "llama_cpp": {"models": {"foreground": {"url": "http://127.0.0.1:12441"}} if collision else {}},
    }
    worker = module.IdleGPUWorker(config, SimpleNamespace())
    return worker, artifact, clock, probes, created, failures


@pytest.mark.parametrize("field,value", [("model_filename", "different.gguf"), ("model_sha256", "0" * 64)])
@pytest.mark.parametrize("profile", ["high", "medium"])
def test_changed_preset_identity_cannot_adopt_another_local_target(tmp_path, monkeypatch, field, value, profile):
    from local_ai_hub.preprocessing_speculative_presets import _EXPERIMENTS

    worker, artifact, clock, _, created, _ = _worker(tmp_path, monkeypatch, profile=profile)
    try:
        artifact.write_bytes(DATA)
        monkeypatch.setitem(_EXPERIMENTS[MODEL], field, value)
        clock[0] = 1000.0
        worker._refresh_registered_cpu_route()
        assert not worker.enabled and len(created) == 2
        assert worker._cpu_route_unavailable
        assert worker._bg_config["ollama"]["enabled"] is False
        assert module._isolated_cuda_config(worker.config, MODEL) is None
    finally:
        worker._executor.shutdown(wait=True)


def test_polling_does_not_consume_late_artifact_recovery(tmp_path, monkeypatch):
    worker, artifact, clock, probes, created, _ = _worker(tmp_path, monkeypatch)
    try:
        worker.scheduler.foreground_idle_seconds = lambda: 10
        artifact.write_bytes(DATA)
        clock[0] = 1000.0
        before = worker._cpu_route_recheck_at
        for _ in range(3):
            assert worker.recorded_preprocessing_route_error() is None
            snapshot = worker.live_status()
            assert not snapshot["enabled"] and not snapshot["ready"]
        assert probes == [MODEL] and len(created) == 2
        assert worker._cpu_route_recheck_at == before
        # The worker may still recover when asked to prepare for work.
        worker._refresh_registered_cpu_route()
        assert worker.enabled and probes == [MODEL, MODEL]
        assert len(created) == 3
    finally:
        worker._executor.shutdown(wait=True)


def test_gpu_only_missing_artifact_recovers_once_with_exact_qualified_config(tmp_path, monkeypatch):
    worker, artifact, clock, probes, created, _ = _worker(tmp_path, monkeypatch)
    try:
        assert not worker.enabled and worker._native_gpu_artifacts_missing
        assert worker._cpu_route_unavailable
        assert probes == [MODEL]
        assert len(created) == 2  # initial disabled GPU + CPU wrappers, never a provider start
        previous_cpu = worker.cpu_runtime
        worker._refresh_registered_cpu_route()
        assert probes == [MODEL, MODEL]
        assert not worker.enabled
        original_open = Path.open

        def no_payload_read(path, mode="r", *args, **kwargs):
            if path == artifact and "r" in mode:
                raise AssertionError("late route inventory must not read model bytes")
            return original_open(path, mode, *args, **kwargs)

        monkeypatch.setattr(Path, "open", no_payload_read)
        artifact.write_bytes(DATA)
        clock[0] = 104.999
        for _ in range(10):
            worker._refresh_registered_cpu_route()
        assert probes == [MODEL, MODEL] and len(created) == 2
        clock[0] = 105.0
        worker._refresh_registered_cpu_route()
        assert probes == [MODEL, MODEL, MODEL] and len(created) == 3
        assert worker.enabled and not worker._native_gpu_artifacts_missing
        assert worker.cpu_runtime is previous_cpu and worker._cpu_route_unavailable
        assert worker.parallel == 1
        config = worker._bg_config
        assert config["_preprocessing_cuda"]["model_dir"] == str(artifact.parent)
        assert config["ollama"]["enabled"] is False
        assert config["features"]["pull_models_during_setup"] is False
        assert config["features"]["vision"] is False
        assert config["scheduler"]["max_parallel"] == 1
        assert config["llama_cpp"]["fallback_to_ollama"] is False
        row = config["llama_cpp"]["models"][MODEL]
        assert row["model_filename"] == artifact.name
        assert row["model_sha256"] == hashlib.sha256(DATA).hexdigest()
        assert row["context_length"] == 65536
        assert row["gpu_layers"] == 99 and row["cache_type_k"] == row["cache_type_v"] == "q4_0"
        assert row["url"] == "http://127.0.0.1:12441"
        clock[0] = 1000.0
        for _ in range(10):
            worker._refresh_registered_cpu_route()
            assert worker.preprocessing_route_error() is None
        assert probes == [MODEL, MODEL, MODEL] and len(created) == 3
    finally:
        worker._executor.shutdown(wait=True)


@pytest.mark.parametrize("options,expected_initial_probes", [
    ({"enabled": False}, 0),
    ({"profile": "cpu"}, 0),
    ({"profile": "integrated"}, 0),
    ({"gpus": [{"vendor": "nvidia", "name": "a"}, {"vendor": "nvidia", "name": "b"}]}, 0),
    ({"collision": True}, 0),
    ({"host": ("linux", "x86_64")}, 0),
    ({"unknown_graph": True}, 1),
])
def test_unqualified_or_disabled_route_never_gains_late_artifact_authority(tmp_path, monkeypatch, options, expected_initial_probes):
    worker, artifact, clock, probes, created, _ = _worker(tmp_path, monkeypatch, **options)
    try:
        assert not worker.enabled and not worker._native_gpu_artifacts_missing
        assert len(probes) == expected_initial_probes
        artifact.write_bytes(DATA)
        clock[0] = 1000.0
        worker._refresh_registered_cpu_route()
        assert not worker.enabled and len(created) == 2
        assert len(probes) == expected_initial_probes
    finally:
        worker._executor.shutdown(wait=True)


def test_current_port_collision_revokes_initial_missing_artifact_authority(tmp_path, monkeypatch):
    worker, artifact, clock, probes, created, _ = _worker(tmp_path, monkeypatch)
    try:
        assert worker._native_gpu_artifacts_missing
        artifact.write_bytes(DATA)
        worker.config["llama_cpp"]["models"]["foreground"] = {"url": "http://127.0.0.1:12441"}
        worker._refresh_registered_cpu_route()
        assert not worker.enabled and not worker._native_gpu_artifacts_missing
        assert probes == [MODEL] and len(created) == 2
        # A subsequently removed collision is not the original missing-file state.
        worker.config["llama_cpp"]["models"].clear()
        clock[0] = 1000.0
        worker._refresh_registered_cpu_route()
        assert not worker.enabled and probes == [MODEL] and len(created) == 2
    finally:
        worker._executor.shutdown(wait=True)


def test_disabled_or_closed_worker_does_not_probe_late_artifact(tmp_path, monkeypatch):
    worker, artifact, clock, probes, created, _ = _worker(tmp_path, monkeypatch)
    try:
        artifact.write_bytes(DATA)
        worker.cfg["enabled"] = False
        worker._refresh_registered_cpu_route()
        assert not worker.enabled and probes == [MODEL] and len(created) == 2
        worker.cfg["enabled"] = True
        worker.config["background_gpu"] = {"enabled": False}
        worker._refresh_registered_cpu_route()
        assert not worker.enabled and probes == [MODEL] and len(created) == 2
        worker.config["background_gpu"] = worker.cfg
        worker.config["preprocessing"]["model"] = "fixture-other-role"
        worker._refresh_registered_cpu_route()
        assert not worker.enabled and probes == [MODEL] and len(created) == 2
        worker.config["preprocessing"]["model"] = MODEL
        worker._closed = True
        clock[0] = 1000.0
        worker._refresh_registered_cpu_route()
        assert not worker.enabled and probes == [MODEL] and len(created) == 2
    finally:
        worker._executor.shutdown(wait=True)


def test_existing_setup_lock_prevents_duplicate_late_route_construction(tmp_path, monkeypatch):
    worker, artifact, _, probes, created, _ = _worker(tmp_path, monkeypatch)
    acquired = threading.Event()
    release = threading.Event()

    def hold():
        with worker._setup_lock:
            acquired.set()
            release.wait(5.0)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert acquired.wait(2.0)
        artifact.write_bytes(DATA)
        worker._refresh_registered_cpu_route()
        assert not worker.enabled and probes == [MODEL] and len(created) == 2
        release.set()
        thread.join(2.0)
        assert not thread.is_alive()
        worker._refresh_registered_cpu_route()
        assert worker.enabled and probes == [MODEL, MODEL] and len(created) == 3
    finally:
        release.set()
        thread.join(2.0)
        worker._executor.shutdown(wait=True)


def test_local_constructor_failure_stays_pending_and_bounded_until_adoption(tmp_path, monkeypatch):
    worker, artifact, clock, probes, created, failures = _worker(tmp_path, monkeypatch)
    try:
        artifact.write_bytes(DATA)
        failures[0] = True
        worker._refresh_registered_cpu_route()
        assert not worker.enabled and worker._native_gpu_artifacts_missing
        assert worker._last_error == "registered_preprocessing_gpu_route_setup_failed"
        assert len(probes) == 2 and len(created) == 3
        failures[0] = False
        clock[0] = 104.0
        worker._refresh_registered_cpu_route()
        assert not worker.enabled and len(probes) == 2 and len(created) == 3
        clock[0] = 105.0
        worker._refresh_registered_cpu_route()
        assert worker.enabled and not worker._native_gpu_artifacts_missing
        assert worker._last_error is None
        assert len(probes) == 3 and len(created) == 4
    finally:
        worker._executor.shutdown(wait=True)


def test_existing_cpu_only_registered_recovery_and_ordinary_ollama_are_unchanged(tmp_path, monkeypatch):
    cpu_model = "fixture-native-cpu-late"
    worker, artifact, clock, probes, created, _ = _worker(
        tmp_path, monkeypatch, model=cpu_model, enabled=False, cpu_fallback=True,
    )
    try:
        assert not worker.enabled and not worker._native_gpu_artifacts_missing
        assert worker._cpu_route_unavailable and probes == [cpu_model]
        old_gpu = worker.runtime
        artifact.write_bytes(DATA)
        worker._refresh_registered_cpu_route()
        assert not worker.enabled and worker.runtime is old_gpu
        assert not worker._cpu_route_unavailable and probes == [cpu_model, cpu_model]
        assert len(created) == 3 and created[-1][0] == "ollama-background-cpu"
        assert worker._cpu_config["_preprocessing_cpu"]["model_dir"] == str(artifact.parent)
        clock[0] = 1000.0
        worker._refresh_registered_cpu_route()
        assert probes == [cpu_model, cpu_model] and len(created) == 3
    finally:
        worker._executor.shutdown(wait=True)


def test_ordinary_ollama_model_never_enters_registered_artifact_recovery(tmp_path, monkeypatch):
    worker, _, clock, probes, created, _ = _worker(
        tmp_path, monkeypatch, model="fixture-ordinary-ollama", registered=False, cpu_fallback=True,
    )
    try:
        assert worker.enabled and not worker._native_gpu_artifacts_missing
        assert not worker._cpu_route_unavailable
        assert probes == []
        clock[0] = 1000.0
        worker._refresh_registered_cpu_route()
        assert worker.enabled and len(created) == 2 and probes == []
    finally:
        worker._executor.shutdown(wait=True)
