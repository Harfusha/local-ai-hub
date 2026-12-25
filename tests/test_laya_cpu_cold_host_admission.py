"""Managed CPU cold host admission; synthetic worker only, no GPU/model/process."""
import importlib
import os
import pytest
from local_ai_hub.laya_decisions import DecisionStatus
from tests.test_laya_runtime import FakeAgent, HASHES, REVISION, lifecycle, make_checkpoint, request_and_evidence


@pytest.mark.parametrize('denial', ['system_memory_pressure', 'system_memory_telemetry_unavailable'])
def test_managed_cpu_cold_host_admission_recovers_without_gpu_or_warm_rechecks(tmp_path, monkeypatch, caplog, denial):
    runtime = importlib.import_module('local_ai_hub.laya_runtime')
    install = tmp_path / 'install'
    worker = install / 'tools' / 'laya_runtime_worker.py'
    worker.parent.mkdir(parents=True)
    worker.write_text('# synthetic worker\n', encoding='utf-8')
    python = install / 'tool-envs' / 'laya' / ('Scripts' if os.name == 'nt' else 'bin') / ('python.exe' if os.name == 'nt' else 'python')
    python.parent.mkdir(parents=True)
    python.write_bytes(b'not an executable')
    checkpoint = make_checkpoint(tmp_path / 'fixture')
    checks = []; opened = []

    def host_check(minimum):
        checks.append(minimum)
        return denial if len(checks) == 1 else None

    class Session(FakeAgent):
        device = 'cpu'
        runtime_version = 'synthetic-runtime'

        def __init__(self, **kwargs):
            opened.append(kwargs)
            super().__init__(self.device)

    class NoGPU:
        def acquire_gpu_capacity_lease(self, *args, **kwargs):
            pytest.fail('CPU-only Laya must not acquire GPU capacity')
        def release_gpu_capacity_lease(self, *args, **kwargs):
            pytest.fail('CPU-only Laya must not release GPU capacity')

    monkeypatch.setattr(runtime, 'opencode_has_priority', lambda: False)
    monkeypatch.setattr(runtime.subprocess, 'run', lambda *args, **kwargs: pytest.fail('no device probe or process'))
    monkeypatch.setattr(runtime, '_LayaWorkerSession', Session)
    monkeypatch.setattr('local_ai_hub.background_gpu._host_memory_admission', host_check)
    managed = runtime.managed_laya_adapter(install, checkpoint_path=str(checkpoint), revision=REVISION,
        expected_sha256=HASHES, allow_cpu=True, cpu_only=True, capacity_manager=NoGPU())
    shared = lifecycle()
    request, evidence = request_and_evidence()
    blocked = managed.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert blocked.decision.status is DecisionStatus.ERROR and blocked.runtime is None
    assert checks == [3 * 1024**3] and opened == []
    assert shared.status['available'] is False
    assert ('torch', 'cpu') not in managed._failed_devices
    assert 'category=host_capacity' in caplog.text and denial in caplog.text
    recovered = managed.evaluate_decision(request, evidence, session_lifecycle=shared)
    warm = managed.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert recovered.decision.success and warm.decision.success
    assert checks == [3 * 1024**3, 3 * 1024**3] and len(opened) == 1 and opened[0]['device'] == 'cpu'
    assert recovered.runtime.parameter_device == warm.runtime.parameter_device == 'cpu'
    assert recovered.runtime.fallback_reason is None and warm.runtime.provider_session_load_ms is None
