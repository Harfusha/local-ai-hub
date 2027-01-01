from datetime import datetime, timedelta, timezone
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub import recipe_staged_stock_smoke_http as route


def request():
    run = "a" * 32
    handler = SimpleNamespace(headers={"X-LocalAI-Client": "desktop", "X-LocalAI-Request-ID": run,
                                       "X-LocalAI-Cancel-On-Disconnect": "1"},
                              _authorization_actor="local", _loopback_client=lambda: True,
                              _journal_request_id=run, _journal_finished=False, connection=object())
    payload = {"action": "smoke_staged_stock_recipe", "confirm": True, "run_id": run,
               "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
               "role": "embedding", "expected_plan_sha256": "b" * 64,
               "stage_receipt_sha256": "c" * 64, "memory_limit_mib": 1024}
    return handler, payload


def test_rejects_nonlocal_unjournaled_and_unapproved_requests():
    handler, payload = request()
    handler.headers["Origin"] = "https://example.org"
    assert route.handle_staged_stock_smoke(handler, payload)["status_code"] == 403
    del handler.headers["Origin"]
    handler._journal_finished = True
    assert route.handle_staged_stock_smoke(handler, payload)["status_code"] == 400
    handler._journal_finished = False
    for override in ({"confirm": False}, {"role": "preprocessing"}, {"memory_limit_mib": True},
                     {"extra": 1}, {"stage_receipt_sha256": "bad"}):
        assert route.handle_staged_stock_smoke(handler, {**payload, **override})["status_code"] == 400


def test_cpu_route_uses_live_scheduler_and_exact_stage(tmp_path, monkeypatch):
    from local_ai_hub import http_server, operational_mode, state_paths, selected_pack_installer
    from local_ai_hub import recipe_staged_stock_smoke
    handler, payload = request()
    state = tmp_path / "state"
    models, runtime = tmp_path / "models", state / "runtime"
    models.mkdir()
    runtime.mkdir(parents=True)
    monkeypatch.setattr(route, "_MODEL_BASE", models)
    mode = SimpleNamespace(degraded=False, mode="active")
    monkeypatch.setattr(operational_mode, "load_operational_mode", lambda _: mode)
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: state)
    class Jobs:
        released = False
        def try_begin_exclusive_resource_release(self): return "d" * 32
        def register_resource_release_worker(self, *a): return True
        def inference_actions_active(self): return False
        def stats(self): return {"counts": {"queued": 0, "running": 0}, "counts_truncated": False}
        def end_resource_release(self, token): self.released = token == "d" * 32
    jobs = Jobs()
    scheduler = SimpleNamespace(status=lambda: {"inflight": 0, "queued": 0, "pending_jobs_total": 0,
        "switching": False, "background_gpu_lease": False, "gpu_admission_state": "available",
        "background_cpu": {"active_leases": 0}})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}, async_jobs=jobs, scheduler=scheduler))
    monkeypatch.setattr(http_server, "_ACTIVE_DELEGATES", SimpleNamespace(active_count=lambda: 0))
    monkeypatch.setattr(http_server, "_invoke_cancellable_request",
                        lambda _delegates, fn, _p, **kw: fn({}, cancel_event=threading.Event()))
    plan = {"plan_sha256": "b" * 64, "profile_id": "cpu", "manifest_sha256": "e" * 64,
            "actual_capability": {"backend": "cpu"}}
    monkeypatch.setattr(route, "plan_local_qualified_stock_installation", lambda *a, **k: {
        "plan": plan, "hardware_evidence": {"static_capabilities": {"installed_physical_ram_bytes": 4 * 1024**3}}})
    monkeypatch.setattr(route, "selected_stock_recipe_candidates",
                        lambda _: [{"source_profile_id": "cpu", "recipe": {"threads": 4}}])
    monkeypatch.setattr(route, "_read_evidence", lambda *a: b"stage")
    stage = SimpleNamespace(profile_id="cpu", manifest_sha256="e" * 64, members=[
        SimpleNamespace(kind="model", destination=str(models / "model.gguf")),
        SimpleNamespace(kind="runtime", destination=str(runtime / "server.exe"))])
    (models / "model.gguf").touch()
    (runtime / "server.exe").touch()
    monkeypatch.setattr(selected_pack_installer, "parse_stage_receipt", lambda *a, **k: stage)
    calls = []
    def smoke(*args, **kwargs):
        calls.append(kwargs)
        assert kwargs["authority_current"]() is True
        assert kwargs["cpu_admission"].scheduler is scheduler
        assert kwargs["cpu_admission"].cpu_threads == 4
        assert kwargs["model_root"] == models and kwargs["runtime_root"] == runtime
        return {"status": "native_smoke_passed", "activation_authorized": False}
    monkeypatch.setattr(recipe_staged_stock_smoke, "run_staged_stock_smoke", smoke)
    response = route.handle_staged_stock_smoke(handler, payload)
    assert response.get("status") == "native_smoke_passed", response
    assert jobs.released and len(calls) == 1
    plan["actual_capability"]["backend"] = "cuda"
    assert route.handle_staged_stock_smoke(handler, payload)["status_code"] == 409
    assert len(calls) == 1
    gpu_gate = object()
    monkeypatch.setattr(route, "_cuda_admission", lambda sched, local, current, budget:
        gpu_gate if sched is scheduler and current() and budget == 8192 else None)
    def gpu_smoke(*args, **kwargs):
        assert args[1] == "vision" and kwargs["gpu_admission"] is gpu_gate
        assert kwargs["cpu_admission"] is None
        return {"status": "native_smoke_passed"}
    monkeypatch.setattr(recipe_staged_stock_smoke, "run_staged_stock_smoke", gpu_smoke)
    gpu_request = {**payload, "role": "vision", "vram_budget_mib": 8192}
    assert route.handle_staged_stock_smoke(handler, gpu_request)["status"] == "native_smoke_passed"
    assert route.handle_staged_stock_smoke(handler, {**gpu_request, "vram_budget_mib": True})["status_code"] == 400


def test_cuda_admission_requires_unique_device_and_fresh_bound_sample():
    import time
    from local_ai_hub.recipe_gpu_smoke_admission import GpuStockSmokeAdmission

    sample = {"available": True, "vendor": "nvidia", "capacity_gpu_index": 0,
              "capacity_gpu_identity": "a" * 64, "sample_timestamp": time.time(),
              "sample_age_seconds": 0, "vram_total_mb": 16384, "vram_available_mb": 12000}
    scheduler = SimpleNamespace(_resource_status=lambda: sample)
    row = {"inventory_index": 0, "vendor": "nvidia", "backend": "cuda",
           "integrated": False, "shared_memory": False}
    local = {"plan": {"profile_id": "p", "manifest_sha256": "b" * 64},
             "hardware_evidence": {"static_inventory": {"accelerators": {"gpus": [row]}}},
             "accelerator_compatibility": {"p": {"status": "compatible", "inventory_index": 0}}}
    current = lambda: True
    gate = route._cuda_admission(scheduler, local, current, 8192)
    assert isinstance(gate, GpuStockSmokeAdmission)
    assert gate.gpu_identity == "a" * 64 and gate.requested_bytes == 8192 * 1024**2
    for key, bad in (("telemetry_stale", True), ("capacity_gpu_identity", None),
                     ("capacity_gpu_index", 1), ("vendor", "amd"), ("available", False)):
        prior = sample.get(key)
        sample[key] = bad
        with pytest.raises(ValueError):
            route._cuda_admission(scheduler, local, current, 8192)
        if prior is None:
            del sample[key]
        else:
            sample[key] = prior
    local["hardware_evidence"]["static_inventory"]["accelerators"]["gpus"].append(row)
    with pytest.raises(ValueError, match="inventory_unverified"):
        route._cuda_admission(scheduler, local, current, 8192)
