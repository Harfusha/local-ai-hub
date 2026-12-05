from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import threading
import sys
from unittest.mock import MagicMock

_TEST_SOURCE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TEST_SOURCE_ROOT / "src"))
sys.path.insert(0, str(_TEST_SOURCE_ROOT / "tests"))

from capability_evidence_support import config as evidence_config, evidence, sync_host_result_task_identity
from local_ai_hub.budget import estimate_tokens, fit_text
from local_ai_hub.model_capability_matrix import execution_settings_identity
import local_ai_hub.operational_mode as operational_mode
from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices
from local_ai_hub.trace_context import reset_observer, set_observer


def _balanced_test_hardware() -> dict:
    return {
        **evidence_config("balanced")["_hardware"],
        "ram": {"total_gb": 32},
        "gpus": [{"vendor": "nvidia", "name": "Synthetic CUDA GPU", "vram_mb": 12288,
                  "backend": "cuda", "integrated": False, "shared_memory": False}],
    }


class _Runtime:
    def __init__(self) -> None:
        self.payloads: list[dict] = []

    def is_online(self) -> bool:
        return True

    def request(self, endpoint, payload=None, **_kwargs):
        assert endpoint == "/api/generate"
        self.payloads.append(payload)
        return {"response": "unexpected", "done": True}


class _InlineScheduler:
    def status(self) -> dict:
        return {}

    def submit(self, _model, *, source, execute, **_kwargs):
        return execute()


class _NoopSemanticCache:
    def get(self, _scope, _query):
        return None, 0.0

    def set(self, _scope, _query, _value):
        return None


class _Observer:
    def __init__(self) -> None:
        self.requests: list[dict] = []

    def model_request(self, payload) -> None:
        self.requests.append(payload)

    def output_delta(self, _text: str) -> None:
        return None


def _qualify_generation_fixture(service, tmp_path: Path) -> None:
    model, prompt, system, max_tokens = "local-model", "task prompt", "system", 64
    input_tokens = estimate_tokens(prompt) + estimate_tokens(system)
    vram_free_mb = service._available_vram_mb()
    profile = service.model_policy.profile(
        model, role="general", input_tokens=input_tokens, output_tokens=max_tokens,
        background=False, vram_free_mb=vram_free_mb,
    )
    candidate_limit = min(56000, profile.prompt_budget_tokens) - estimate_tokens(system)
    prepared = fit_text(prompt, candidate_limit)
    payload, _ = service.model_policy.apply_payload(
        model,
        {"model": model, "prompt": prepared.text, "system": system, "stream": False,
         "keep_alive": service.config.get("ollama", {}).get("keep_alive", "-1"),
         "options": {"num_predict": max_tokens, "temperature": 0.0}},
        role="general", input_tokens=prepared.estimated_tokens + estimate_tokens(system),
        output_tokens=max_tokens, background=False, preserve_explicit_think=False,
        vram_free_mb=vram_free_mb,
    )
    record = evidence(hardware_config=service.config)
    prompt_contract = hashlib.sha256(system.encode("utf-8")).hexdigest()
    settings_hash = execution_settings_identity(payload)
    for group in ("installed", "qualifications", "host_results"):
        record[group][0].update(
            model=model, prompt_contract=prompt_contract,
            execution_settings_hash=settings_hash, device="cuda:0",
        )
    record["installed"][0].update(max_context_tokens=32768, provider_max_context_tokens=32768)
    record["qualifications"][0].update(
        task_kind="semantic_analysis", purpose="local_ai_task.delegate", domain="general",
        max_context_tokens=32768,
    )
    sync_host_result_task_identity(record)
    record["host_results"][0].update(
        device_kind="gpu", max_context_tokens=32768,
        vram_budget_bytes=12 * 1024**3, peak_vram_bytes=1024**3,
    )
    service.config["_capability_host_id"] = "test-host"
    service.config["_capability_evidence_path"] = str(tmp_path / "model-capability-evidence.json")
    Path(service.config["_capability_evidence_path"]).write_text(json.dumps(record), encoding="utf-8")


def _assert_gate_result(result: dict, expected: dict) -> None:
    assert set(result) == {*expected, "execution_budget"}
    assert {key: value for key, value in result.items() if key != "execution_budget"} == expected
    budget = result["execution_budget"]
    assert set(budget) == {
        "schema_version", "budget_id", "limits", "usage", "expires_at", "recorded_at",
        "remaining_seconds", "last_model", "cancelled",
    }
    assert budget["schema_version"] == 1
    assert isinstance(budget["budget_id"], str) and budget["budget_id"]
    assert budget["limits"]["timeout_seconds"] == 5
    assert set(budget["usage"]) == {
        "model_calls", "input_tokens", "output_tokens", "retries", "model_switches",
        "auxiliary_calls", "auxiliary_input_tokens", "physical_calls",
        "physical_input_tokens", "physical_output_tokens", "shared_logical_calls",
    }
    assert all(type(value) is int and value == 0 for value in budget["usage"].values())
    assert budget["cancelled"] is False and budget["remaining_seconds"] > 0


def test_generate_rechecks_admission_after_stale_active_mode_snapshot(
    tmp_path: Path,
    monkeypatch,
) -> None:
    config = {
        "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 5},
        "models": {"general": "local-model", "fast_code": "local-model", "heavy_code": "local-model"},
        "hardware": {"profile": "balanced"},
        "_hardware": _balanced_test_hardware(),
        "cache": {"generation": False, "embeddings": False},
        "resilience": {"model_fallback_enabled": False, "serve_stale_on_error": False},
        "token_saving": {"compact_responses": False},
    }
    runtime = _Runtime()
    service = LocalAIServices(
        config=config,
        runtime=runtime,
        scheduler=_InlineScheduler(),
        embeddings=MagicMock(),
        artifacts=MagicMock(),
        telemetry=MagicMock(),
        repo_tools=RepositoryTools(config),
    )
    service.semantic_cache = _NoopSemanticCache()
    _qualify_generation_fixture(service, tmp_path)
    manager = AsyncJobManager(
        config=config,
        scheduler=object(),
        artifacts=MagicMock(),
        executor=lambda *_args: {"success": True},
    )

    real_admission = manager.inference_admission
    operational_mode.set_operational_mode(tmp_path, "active")
    stale_snapshot_read = threading.Event()
    continue_service = threading.Event()
    worker_ident: list[int] = []
    actions: list[str] = []
    trace_observer = _Observer()

    @contextmanager
    def admission(action: str, *, job_id=None):
        actions.append(action)
        with real_admission(action, job_id=job_id) as rejection:
            yield rejection

    service.inference_admission = admission
    original_load = operational_mode.load_operational_mode
    worker_load_count: dict[int, int] = {}

    def interleaved_load(state_dir=None):
        snapshot = original_load(state_dir)
        worker_id = threading.get_ident()
        worker_load_count[worker_id] = worker_load_count.get(worker_id, 0) + 1
        if (
            worker_ident
            and worker_id == worker_ident[0]
            and worker_load_count[worker_id] == 2
            and not stale_snapshot_read.is_set()
        ):
            stale_snapshot_read.set()
            assert continue_service.wait(2), "test did not release the service worker"
        return snapshot

    monkeypatch.setattr(operational_mode, "load_operational_mode", interleaved_load)

    def generate():
        worker_ident.append(threading.get_ident())
        token = set_observer(trace_observer)
        try:
            with service.inference_admission("delegate") as rejection:
                assert rejection is None
                return service._generate(
                    "local-model", "task prompt", "system", 64, 0.0,
                    source="delegate:general", priority=5, internal=True, use_cache=False,
                )
        finally:
            reset_observer(token)

    results: list[dict] = []
    thread = threading.Thread(target=lambda: results.append(generate()))
    try:
        thread.start()
        assert stale_snapshot_read.wait(2), "service did not reach the stale mode snapshot"
        with manager.operational_mode_change_guard():
            snapshot = operational_mode.set_operational_mode(tmp_path, "gaming")
            manager.on_operational_mode_changed(snapshot)
        expected = operational_mode.operational_mode_gate_error(snapshot, "delegate")
        continue_service.set()
        thread.join(2)
        assert not thread.is_alive(), "service worker did not complete"

        assert actions == ["delegate", "delegate"]
        assert expected is not None
        assert results
        _assert_gate_result(results[0], expected)
        assert runtime.payloads == []
        assert trace_observer.requests == []
    finally:
        continue_service.set()
        thread.join(2)
        manager.close()


def test_generate_pause_before_start_uses_central_retryable_gate_contract(
    tmp_path: Path,
) -> None:
    config = {
        "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 5},
        "models": {"general": "local-model", "fast_code": "local-model", "heavy_code": "local-model"},
        "hardware": {"profile": "balanced"},
        "_hardware": _balanced_test_hardware(),
        "cache": {"generation": False, "embeddings": False},
        "resilience": {"model_fallback_enabled": False, "serve_stale_on_error": False},
        "token_saving": {"compact_responses": False},
    }
    runtime = _Runtime()
    service = LocalAIServices(
        config=config,
        runtime=runtime,
        scheduler=_InlineScheduler(),
        embeddings=MagicMock(),
        artifacts=MagicMock(),
        telemetry=MagicMock(),
        repo_tools=RepositoryTools(config),
    )
    service.semantic_cache = _NoopSemanticCache()
    manager = AsyncJobManager(config=config, scheduler=object(), artifacts=MagicMock(), executor=lambda *_args: {"success": True})
    service.inference_admission = manager.inference_admission
    observer = _Observer()
    token = set_observer(observer)
    try:
        snapshot = operational_mode.set_operational_mode(tmp_path, "gaming")
        expected = operational_mode.operational_mode_gate_error(snapshot, "delegate")
        assert expected is not None
        result = service._generate(
            "local-model", "task prompt", "system", 64, 0.0,
            source="delegate:general", priority=5, internal=True, use_cache=False,
        )
        _assert_gate_result(result, expected)
        assert runtime.payloads == []
        assert observer.requests == []
    finally:
        reset_observer(token)
        manager.close()


def test_generate_operational_mode_load_failure_fails_closed_with_central_contract(
    tmp_path: Path,
    monkeypatch,
) -> None:
    config = {
        "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 5},
        "models": {"general": "local-model", "fast_code": "local-model", "heavy_code": "local-model"},
        "hardware": {"profile": "balanced"},
        "_hardware": _balanced_test_hardware(),
        "cache": {"generation": False, "embeddings": False},
        "resilience": {"model_fallback_enabled": False, "serve_stale_on_error": False},
        "token_saving": {"compact_responses": False},
    }
    runtime = _Runtime()
    service = LocalAIServices(
        config=config,
        runtime=runtime,
        scheduler=_InlineScheduler(),
        embeddings=MagicMock(),
        artifacts=MagicMock(),
        telemetry=MagicMock(),
        repo_tools=RepositoryTools(config),
    )
    service.semantic_cache = _NoopSemanticCache()

    def unavailable(_state_dir=None):
        raise OSError("mode state unavailable")

    monkeypatch.setattr(operational_mode, "load_operational_mode", unavailable)
    expected = operational_mode.operational_mode_gate_error(None, "delegate")
    result = service._generate(
        "local-model", "task prompt", "system", 64, 0.0,
        source="delegate:general", priority=5, internal=True, use_cache=False,
    )

    assert expected is not None
    _assert_gate_result(result, expected)
    assert runtime.payloads == []
