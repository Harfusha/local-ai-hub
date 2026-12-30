import importlib
import importlib.util
import hashlib
import io
import json
import os
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from local_ai_hub.laya_decisions import (
    ContextSourceCoverage,
    ContextSourceEvidence,
    ContextSourceFreshness,
    DecisionCategory,
    DecisionInput,
    DecisionMode,
    DecisionRequest,
    DecisionStatus,
)
from local_ai_hub.laya_lifecycle import LayaSessionLifecycle
from local_ai_hub.laya_runtime import (
    DeviceCandidate,
    LayaRuntimeAdapter,
    LayaRuntimeUnavailable,
    select_laya_device,
)


@pytest.fixture(autouse=True)
def _synthetic_host_memory_for_unit_laya(monkeypatch):
    # Lifecycle tests use synthetic workers and must not depend on host pressure.
    from local_ai_hub import hardware

    monkeypatch.setattr(hardware, "_cached_memory_bytes", lambda: (16 * 1024**3, 8 * 1024**3))
    monkeypatch.setattr(hardware, "_windows_commit_available_bytes", lambda: 8 * 1024**3)
    monkeypatch.setattr(hardware, "linux_cgroup_headroom_bytes", lambda: (True, None))


@pytest.fixture(autouse=True)
def _disable_external_opencode_priority_for_unit_laya(monkeypatch):
    # These tests exercise Laya device lifecycle using synthetic candidates.
    # Host-wide OpenCode priority belongs to integration tests and must not
    # silently remove the synthetic dGPU route from this unit suite.
    runtime_module = importlib.import_module("local_ai_hub.laya_runtime")
    monkeypatch.setattr(runtime_module, "opencode_has_priority", lambda: False)


def test_context_source_evaluation_has_only_canonical_decision_entrypoint():
    assert hasattr(LayaRuntimeAdapter, "evaluate_decision")
    assert not hasattr(LayaRuntimeAdapter, "evaluate_context_source")


def test_torch_xpu_discovery_uses_actual_integrated_gpu_property():
    from types import SimpleNamespace
    from local_ai_hub.laya_runtime import discover_torch_devices
    properties = [SimpleNamespace(name="Intel Arc Graphics", is_integrated_gpu=True, type="gpu"),
                  SimpleNamespace(name="Intel Arc A770", is_integrated_gpu=False, type="gpu"),
                  SimpleNamespace(name="Unclassified", is_integrated_gpu=False, type="unknown"),
                  SimpleNamespace(name="Unknown GPU", type="gpu")]
    xpu = SimpleNamespace(is_available=lambda: True, device_count=lambda: len(properties),
                          get_device_properties=lambda i: properties[i], get_device_name=lambda i: properties[i].name)
    candidates = discover_torch_devices(torch_module=SimpleNamespace(xpu=xpu, __version__="2.14.0+xpu"))
    assert {(candidate.device, candidate.device_class) for candidate in candidates} == {("xpu:0", "igpu"), ("xpu:1", "dgpu"), ("cpu", "cpu")}


def _patch_laya_runtime_imports(monkeypatch, fake_laya):
    runtime_module = importlib.import_module("local_ai_hub.laya_runtime")
    monkeypatch.setattr(runtime_module.importlib, "import_module", lambda _name: fake_laya)
    monkeypatch.setattr(runtime_module.importlib.metadata, "version", lambda _name: "0.4.fixture")


REVISION = "1720e3e3357cfe1e281542e223f8273b0890ca34"
FIXTURE_DIGEST = hashlib.sha256(b"fixture").hexdigest()
HASHES = {
    "model.safetensors": FIXTURE_DIGEST,
    "rl_agent_config.json": FIXTURE_DIGEST,
    "tokenizer/tokenizer.json": FIXTURE_DIGEST,
}


class FakeParameter:
    def __init__(self, device):
        self.device = device


class FakeModel:
    def __init__(self, device, output=None, entered=None, release=None):
        self.parameter = FakeParameter(device)
        self.output = output or {
            "answers": {"context_source": {"choice": "artifact"}},
            "usage": {"input_tokens": 31, "output_tokens": 4},
        }
        self.entered = entered
        self.release = release
        self.seen = None

    def parameters(self):
        return iter([self.parameter])

    def cpu(self):
        self.parameter.device = "cpu"


class FakeAgent:
    def __init__(self, device, output=None, entered=None, release=None):
        self.model = FakeModel(device, output, entered, release)

    def predict(self, state, questions):
        self.model.seen = (state, questions)
        if self.model.entered:
            self.model.entered.set()
            self.model.release.wait(2)
        return self.model.output

    def close(self):
        self.model.cpu()
        return self.model.parameter.device == "cpu"


class FakeRouter:
    def __init__(self, *, models, device, default, max_loaded, preload, sha256_digests, vega):
        self.config = {
            "models": models,
            "device": device,
            "default": default,
            "max_loaded": max_loaded,
            "preload": preload,
            "sha256_digests": sha256_digests,
            "vega": vega,
        }
        self._agents = {}
        self.unload_calls = []

    @property
    def loaded(self):
        return list(self._agents)

    def load(self, name):
        agent = FakeAgent(self.config["device"])
        self._agents[name] = agent
        return agent

    def predict(self, state, questions, *, model):
        return self._agents[model].predict(state, questions)

    def unload(self, name=None):
        self.unload_calls.append(name)
        if name is None:
            self._agents.clear()
        else:
            self._agents.pop(name, None)


def request_and_evidence():
    evidence = ContextSourceEvidence(
        gap_code="unresolved_evidence_gap",
        source_codes=("indexed", "artifact"),
        freshness_codes=(ContextSourceFreshness.CURRENT, ContextSourceFreshness.CURRENT),
        coverage_codes=(ContextSourceCoverage.PARTIAL, ContextSourceCoverage.COMPLETE),
        evidence_ids=("ev-index", "ev-artifact"),
    )
    request = DecisionRequest(
        decision_id="decision-1",
        mode=DecisionMode.ADVISORY,
        category=DecisionCategory.CONTEXT_SOURCE,
        repository_id="repo-1",
        task_id="task-1",
        session_id="session-1",
        evidence_ids=evidence.evidence_ids,
        options=evidence.decision_options,
    )
    return request, evidence


def make_checkpoint(tmp_path: Path) -> Path:
    checkpoint = tmp_path / REVISION
    (checkpoint / "tokenizer").mkdir(parents=True)
    for filename in ("rl_agent_config.json", "model.safetensors", "tokenizer/tokenizer.json"):
        (checkpoint / filename).write_bytes(b"fixture")
    return checkpoint


def candidate(device, device_class="dgpu", *, quality_passed=True):
    return DeviceCandidate(
        provider="torch",
        device=device,
        device_class=device_class,
        device_name=f"fixture {device}",
        runtime_version="2.11.0",
        available=True,
        supports_laya=True,
        quality_passed=quality_passed,
    )


def adapter(
    tmp_path, loader, *, devices=None, enabled=True,
    capacity_manager=None, capacity_request_bytes=None,
):
    return LayaRuntimeAdapter(
        checkpoint_path=make_checkpoint(tmp_path),
        revision=REVISION,
        expected_sha256=HASHES,
        device_candidates=devices or [candidate("cuda:0")],
        enabled=enabled,
        loader=loader,
        capacity_manager=capacity_manager,
        capacity_request_bytes=capacity_request_bytes,
    )


def test_managed_adapter_uses_worker_from_install_root_for_probe_and_inference(tmp_path, monkeypatch):
    runtime_module = importlib.import_module("local_ai_hub.laya_runtime")
    install_dir = tmp_path / "install"
    tools_dir = install_dir / "tools"
    tools_dir.mkdir(parents=True)
    worker = tools_dir / "laya_runtime_worker.py"
    worker.write_text("# fixture worker\n", encoding="utf-8")
    python = install_dir / "tool-envs" / "laya" / "Scripts" / "python.exe"
    python.parent.mkdir(parents=True)
    python.write_bytes(b"fixture python path")
    checkpoint = make_checkpoint(tmp_path / "data")
    devices = [{
        "provider": "torch", "device": "cpu", "device_class": "cpu",
        "device_name": "fixture CPU", "runtime_version": "2.11.0",
        "available": True, "supports_laya": True, "quality_passed": None,
    }]
    probe_calls = []

    def run(command, **_kwargs):
        probe_calls.append(command)
        return type("Completed", (), {"stdout": json.dumps(devices)})()

    session_calls = []

    def session(**kwargs):
        session_calls.append(kwargs)
        return type("Session", (), {
            "device": kwargs["device"], "runtime_version": "2.11.0",
        })()

    monkeypatch.setattr(runtime_module.subprocess, "run", run)
    monkeypatch.setattr(runtime_module, "_LayaWorkerSession", session)

    managed = runtime_module.managed_laya_adapter(
        install_dir, checkpoint_path=str(checkpoint), revision=REVISION,
        expected_sha256=HASHES, allow_cpu=True,
    )
    assert Path(probe_calls[0][2]) == worker
    assert managed._runtime_worker == worker

    managed._load()
    assert session_calls[0]["worker"] == worker


def test_cpu_only_managed_worker_defers_probe_and_reports_real_cold_and_warm_stages(tmp_path, monkeypatch):
    runtime_module = importlib.import_module("local_ai_hub.laya_runtime")
    install = tmp_path / "install"
    worker = install / "tools" / "laya_runtime_worker.py"
    worker.parent.mkdir(parents=True)
    worker.write_text("# fixture worker\n", encoding="utf-8")
    python = install / "tool-envs" / "laya" / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"fixture python path")
    checkpoint = make_checkpoint(tmp_path / "data")
    opened = []

    def forbidden_probe(*args, **kwargs):
        pytest.fail("CPU-only managed loading must not start a separate device probe")

    class Session(FakeAgent):
        device = "cpu"
        runtime_version = "worker-confirmed-runtime"

        def __init__(self, **kwargs):
            opened.append(kwargs)
            super().__init__(self.device)

    monkeypatch.setattr(runtime_module.subprocess, "run", forbidden_probe)
    monkeypatch.setattr(runtime_module, "_LayaWorkerSession", Session)
    managed = runtime_module.managed_laya_adapter(
        install, checkpoint_path=str(checkpoint), revision=REVISION,
        expected_sha256=HASHES, allow_cpu=True, cpu_only=True,
    )
    assert managed.device_candidates == ()  # No unverified inventory claim.
    assert managed._selected_device is None
    shared = lifecycle()
    request, evidence = request_and_evidence()
    first = managed.evaluate_decision(request, evidence, session_lifecycle=shared)
    second = managed.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert first.decision.success and second.decision.success
    assert len(opened) == 1 and opened[0]["device"] == "cpu"
    assert first.runtime.provider == "torch"
    assert first.runtime.parameter_device == "cpu"
    assert first.runtime.runtime_version == "worker-confirmed-runtime"
    assert first.runtime.execution_verification == "NOT_VERIFIED"
    assert first.runtime.adapter_device_probe_ms == 0
    assert first.runtime.checkpoint_verification_ms >= 0
    assert first.runtime.provider_session_load_ms >= 0
    assert second.runtime.checkpoint_verification_ms is None
    assert second.runtime.provider_session_load_ms is None


@pytest.mark.parametrize("reported_device", ["xpu:0", "cuda:0"])
def test_cpu_only_managed_worker_rejects_mismatched_parameter_device(tmp_path, monkeypatch, reported_device):
    runtime_module = importlib.import_module("local_ai_hub.laya_runtime")
    install = tmp_path / "install"
    worker = install / "tools" / "laya_runtime_worker.py"
    worker.parent.mkdir(parents=True)
    worker.write_text("# fixture worker\n", encoding="utf-8")
    python = install / "tool-envs" / "laya" / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"fixture python path")
    checkpoint = make_checkpoint(tmp_path / "data")
    closed = []

    class WrongSession:
        device = reported_device
        runtime_version = "unverified-worker"

        def __init__(self, **kwargs):
            assert kwargs["device"] == "cpu"

        def close(self):
            closed.append(True)
            return True

    monkeypatch.setattr(runtime_module.subprocess, "run", lambda *a, **k: pytest.fail("unexpected probe"))
    monkeypatch.setattr(runtime_module, "_LayaWorkerSession", WrongSession)
    managed = runtime_module.managed_laya_adapter(
        install, checkpoint_path=str(checkpoint), revision=REVISION,
        expected_sha256=HASHES, allow_cpu=True, cpu_only=True,
    )
    request, evidence = request_and_evidence()
    outcome = managed.evaluate_decision(request, evidence, session_lifecycle=lifecycle())
    assert not outcome.decision.success and outcome.runtime is None
    assert managed._selected_device is None
    assert closed == [True]


def test_cpu_only_managed_adapter_does_not_invent_cpu_permission_or_missing_runtime(tmp_path, monkeypatch):
    runtime_module = importlib.import_module("local_ai_hub.laya_runtime")
    install = tmp_path / "install"
    worker = install / "tools" / "laya_runtime_worker.py"
    python = install / "tool-envs" / "laya" / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
    checkpoint = make_checkpoint(tmp_path / "data")
    monkeypatch.setattr(runtime_module.subprocess, "run", lambda *a, **k: pytest.fail("unexpected probe"))
    monkeypatch.setattr(runtime_module, "_LayaWorkerSession", lambda **k: pytest.fail("unexpected worker"))
    kwargs = dict(checkpoint_path=str(checkpoint), revision=REVISION, expected_sha256=HASHES, cpu_only=True)
    with pytest.raises(runtime_module.LayaRuntimeUnavailable, match="could not report its devices"):
        runtime_module.managed_laya_adapter(install, allow_cpu=True, **kwargs)
    worker.parent.mkdir(parents=True)
    worker.write_text("# fixture worker\n", encoding="utf-8")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"fixture python path")
    managed = runtime_module.managed_laya_adapter(install, allow_cpu=False, **kwargs)
    request, evidence = request_and_evidence()
    outcome = managed.evaluate_decision(request, evidence, session_lifecycle=lifecycle())
    assert not outcome.decision.success and outcome.runtime is None
    assert managed._selected_device is None


def test_cpu_only_managed_worker_honors_explicit_known_cpu_exclusion(tmp_path, monkeypatch):
    runtime_module = importlib.import_module("local_ai_hub.laya_runtime")
    install = tmp_path / "install"
    worker = install / "tools" / "laya_runtime_worker.py"
    worker.parent.mkdir(parents=True)
    worker.write_text("# fixture worker\n", encoding="utf-8")
    python = install / "tool-envs" / "laya" / (
        "Scripts" if os.name == "nt" else "bin"
    ) / ("python.exe" if os.name == "nt" else "python")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"fixture python path")
    checkpoint = make_checkpoint(tmp_path / "data")
    opened = []

    class Session(FakeAgent):
        device = "cpu"
        runtime_version = "fixture"

        def __init__(self, **kwargs):
            opened.append(kwargs["device"])
            super().__init__(self.device)

    monkeypatch.setattr(runtime_module.subprocess, "run",
                        lambda *a, **k: pytest.fail("unexpected separate device probe"))
    monkeypatch.setattr(runtime_module, "_LayaWorkerSession", Session)
    managed = runtime_module.managed_laya_adapter(
        install, checkpoint_path=str(checkpoint), revision=REVISION,
        expected_sha256=HASHES, allow_cpu=True, cpu_only=True,
        config={"laya": {"runtime": {"disabled_devices": ["cpu"]}}},
    )
    assert managed.device_candidates == ()
    request, evidence = request_and_evidence()
    outcome = managed.evaluate_decision(request, evidence, session_lifecycle=lifecycle())
    assert opened == [], "Explicitly excluded CPU must not be opened by deferred loading."
    assert not outcome.decision.success and outcome.runtime is None
    assert managed._selected_device is None


def test_managed_laya_reuses_exact_checkpoint_receipt_across_worker_reloads(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import laya_runtime, trained_models
    checkpoint = make_checkpoint(tmp_path / "data")
    original = trained_models.verify_hash_manifest
    full_verifications = []
    sessions = []
    def counted(path, hashes):
        full_verifications.append(path)
        return original(path, hashes)
    monkeypatch.setattr(trained_models, "verify_hash_manifest", counted)
    monkeypatch.setattr(laya_runtime, "_LayaWorkerSession", lambda **kwargs:
        sessions.append(kwargs) or SimpleNamespace(device="cpu", runtime_version="fixture"))
    adapter = LayaRuntimeAdapter(checkpoint_path=checkpoint, revision=REVISION, expected_sha256=HASHES,
        device_candidates=[candidate("cpu", "cpu")], runtime_python=tmp_path / "python.exe")
    adapter._load()
    adapter._load()
    assert len(full_verifications) == 1 and len(sessions) == 2
    receipt = sessions[0]["verified_checkpoint"]
    assert receipt == sessions[1]["verified_checkpoint"]
    assert receipt["hashes"] == HASHES and receipt["revision"] == REVISION
    assert receipt["path"] == str(checkpoint.resolve())
    assert receipt["files"] == [[name, path, list(identity)] for name, path, identity in
                                trained_models.observe_hash_manifest(checkpoint, HASHES)]
    artifact = checkpoint / "model.safetensors"
    before = artifact.stat()
    artifact.write_bytes(b"modelfx")
    os.utime(artifact, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        adapter._load()
    assert len(full_verifications) == 2 and len(sessions) == 2


@pytest.mark.parametrize(("managed", "devices", "verified"), [
    (True, ["NPU"], True), (False, ["NPU"], False), (True, ["CPU"], False),
])
def test_managed_npu_dispatch_receipt_binds_actual_input_and_output(tmp_path, monkeypatch, managed, devices, verified):
    from contextlib import contextmanager
    from dataclasses import asdict
    from local_ai_hub import laya_runtime as rt, laya_candidates as cs

    request, evidence = request_and_evidence()
    session = rt._LayaWorkerSession.__new__(rt._LayaWorkerSession)
    session._openvino_npu = managed
    result = {"answers": {request.category.value: {"choice": request.options[0]}}}
    session._request = lambda *_a, **_kw: {"success": True, "result": result, "execution_devices": devices}
    selected = DeviceCandidate(provider="openvino", device="NPU", device_class="npu", device_name="fixture",
                               runtime_version="fixture", available=True, supports_laya=True)
    adapter = LayaRuntimeAdapter(checkpoint_path=tmp_path / REVISION, revision=REVISION,
                                 expected_sha256=HASHES, device_candidates=[selected])
    adapter._selected_device = selected
    adapter._model_digest, adapter._tokenizer_digest = "a" * 64, "b" * 64

    class Lifecycle:
        status = {"provider_close_configured": True}

        @contextmanager
        def inference_session(self, _loader):
            yield session

    outcome = adapter.evaluate_decision(request, evidence, session_lifecycle=Lifecycle())
    if not verified:
        assert outcome.runtime is None or outcome.runtime.execution_verification == "NOT_VERIFIED"
        return
    assert outcome.runtime.execution_verification == "VERIFIED"
    runtime = asdict(outcome.runtime)
    state, questions = adapter._decision_input(request, evidence)
    digest = rt._dispatch_digest([state, questions])
    assert cs._valid_execution_receipt(runtime, request.decision_id, request.category.value, request.options[0], digest)
    assert not cs._valid_execution_receipt(runtime, request.decision_id, request.category.value, request.options[0], "c" * 64)
    assert not cs._valid_execution_receipt(runtime, request.decision_id, request.category.value, "wrong", digest)
    candidate = {"category": request.category.value,
                 "state": {key: value for key, value in evidence.model_input().items() if key != "evidence_ids"},
                 "evidence_ids": list(evidence.evidence_ids), "questions": questions}
    assert cs._candidate_dispatch_digest(candidate) == digest
    candidate["state"]["gap_code"] = "changed"
    assert cs._candidate_dispatch_digest(candidate) != digest


def test_laya_missing_native_identity_retains_standalone_worker_hashes(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import laya_runtime, trained_models
    from local_ai_hub.model_file_identity import ModelFileChangeTimeUnavailable
    checkpoint = make_checkpoint(tmp_path / "data")
    def unavailable(*_args):
        raise ModelFileChangeTimeUnavailable("synthetic filesystem")
    monkeypatch.setattr(trained_models, "observe_hash_manifest", unavailable)
    sessions = []
    monkeypatch.setattr(laya_runtime, "_LayaWorkerSession", lambda **kwargs:
        sessions.append(kwargs) or SimpleNamespace(device="cpu", runtime_version="fixture"))
    adapter = LayaRuntimeAdapter(checkpoint_path=checkpoint, revision=REVISION, expected_sha256=HASHES,
        device_candidates=[candidate("cpu", "cpu")], runtime_python=tmp_path / "python.exe")
    adapter._load()
    assert sessions[0]["verified_checkpoint"] is None and sessions[0]["expected_sha256"] == HASHES


def test_laya_worker_only_reuses_exact_managed_parent_receipt_and_rechecks_after_load(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import trained_models
    checkpoint = make_checkpoint(tmp_path / "data")
    hashes, observations = trained_models.verified_hash_manifest_receipt(checkpoint, HASHES, identity=("laya-test", REVISION))
    assert observations is not None
    receipt = {"path": str(checkpoint.resolve()), "revision": REVISION, "hashes": hashes,
               "files": [[name, path, list(identity)] for name, path, identity in observations]}
    payload = {"checkpoint_path": str(checkpoint), "revision": REVISION, "expected_sha256": HASHES, "device": "cpu"}
    worker_path = Path(__file__).resolve().parents[1] / "tools" / "laya_runtime_worker.py"
    spec = importlib.util.spec_from_file_location("laya_worker_receipt_fixture", worker_path)
    worker = importlib.util.module_from_spec(spec)
    original_stdout = sys.stdout
    try:
        spec.loader.exec_module(worker)
    finally:
        sys.stdout = original_stdout
    created = []
    original_init = FakeRouter.__init__
    original_load = FakeRouter.load
    def init(self, *, models, device, default, max_loaded, preload, sha256_digests, vega):
        original_init(self, models=models, device=device, default=default, max_loaded=max_loaded,
                      preload=preload, sha256_digests=sha256_digests, vega=vega)
        created.append(self)
    monkeypatch.setattr(FakeRouter, "__init__", init)
    monkeypatch.setattr(worker.importlib, "import_module", lambda _name: SimpleNamespace(Router=FakeRouter))
    standalone, _, _ = worker._open(payload)
    assert standalone.config["sha256_digests"] == {worker.MODEL_NAME: HASHES}
    standalone.unload(worker.MODEL_NAME)
    with pytest.raises(ValueError, match="owned worker mode"):
        worker._open({**payload, "verified_checkpoint": receipt})
    with pytest.raises(ValueError, match="receipt is invalid"):
        worker._open({**payload, "verified_checkpoint": {**receipt, "revision": "other"}}, managed_verified=True)
    with pytest.raises(ValueError, match="changed after parent"):
        worker._open({**payload, "verified_checkpoint": {**receipt, "files": receipt["files"][:-1]}}, managed_verified=True)
    managed, device, _ = worker._open({**payload, "verified_checkpoint":receipt}, managed_verified=True)
    assert device == "cpu" and managed.config["sha256_digests"] == {worker.MODEL_NAME: {}}
    managed.unload(worker.MODEL_NAME)
    artifact = checkpoint / "model.safetensors"
    def change_during_load(self, name):
        result = original_load(self, name)
        before = artifact.stat()
        artifact.write_bytes(b"modelfx")
        os.utime(artifact, ns=(before.st_atime_ns, before.st_mtime_ns))
        return result
    monkeypatch.setattr(FakeRouter, "load", change_during_load)
    with pytest.raises(ValueError, match="changed after parent"):
        worker._open({**payload, "verified_checkpoint":receipt}, managed_verified=True)
    assert created[-1].loaded == [] and created[-1].unload_calls == [worker.MODEL_NAME]
    count = len(created)
    with pytest.raises(ValueError, match="changed after parent"):
        worker._open({**payload, "verified_checkpoint":receipt}, managed_verified=True)
    assert len(created) == count  # reject stale proof before any native model construction


def test_laya_worker_parent_receipt_mode_is_only_added_by_owned_launcher(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import laya_runtime
    python, worker = tmp_path / "python.exe", tmp_path / "worker.py"
    python.write_bytes(b"fixture")
    worker.write_bytes(b"fixture")
    commands, load_payloads = [], []
    monkeypatch.setattr(laya_runtime, "popen_managed", lambda command, **kwargs:
        commands.append(command) or SimpleNamespace(stdout=None, stderr=None))
    monkeypatch.setattr(laya_runtime._LayaWorkerSession, "_request", lambda self, payload, **kwargs:
        load_payloads.append(payload) or {"success": True, "loaded": True, "device": "cpu"})
    receipt = {"path": "fixture", "revision": REVISION, "hashes": HASHES, "files": []}
    common = {"python": python, "worker": worker, "checkpoint_path": tmp_path / REVISION,
              "revision": REVISION, "expected_sha256": HASHES, "device": "cpu"}
    laya_runtime._LayaWorkerSession(**common)
    laya_runtime._LayaWorkerSession(**common, verified_checkpoint=receipt)
    assert commands == [[str(python), "-I", str(worker)],
                        [str(python), "-I", str(worker), "--managed-verified-checkpoint"]]
    assert "verified_checkpoint" not in load_payloads[0]
    assert load_payloads[1]["verified_checkpoint"] == receipt
    assert all(payload["expected_sha256"] == HASHES for payload in load_payloads)


def test_laya_prefers_qualified_npu_then_discrete_integrated_cpu():
    igpu = candidate("xpu:0", "igpu")
    dgpu = candidate("cuda:0", "dgpu")
    npu = candidate("npu:0", "npu")
    cpu = candidate("cpu", "cpu")
    assert select_laya_device([npu, dgpu, cpu, igpu]) == npu
    assert select_laya_device([dgpu, cpu, igpu]) == dgpu
    assert select_laya_device([cpu, igpu]) == igpu
    assert select_laya_device([cpu]) == cpu
    from dataclasses import replace
    assert select_laya_device([replace(npu, supports_laya=False), cpu]) == cpu
    with pytest.raises(RuntimeError, match="no available device"):
        select_laya_device([replace(npu, supports_laya=False)])


def test_openvino_npu_probe_only_reports_exact_available_device():
    from types import SimpleNamespace
    from local_ai_hub.laya_runtime import discover_openvino_npu_devices
    core = SimpleNamespace(available_devices=['CPU', 'GPU', 'NPU'],
                           get_property=lambda device, key: 'Intel NPU' if key == 'FULL_DEVICE_NAME' else '3720')
    provider = SimpleNamespace(Core=lambda: core, get_version=lambda: '2026.3.1')
    candidates = discover_openvino_npu_devices(provider)
    assert len(candidates) == 1 and candidates[0].device == 'NPU' and candidates[0].device_class == 'npu'
    core.available_devices = ['CPU', 'GPU']
    assert discover_openvino_npu_devices(provider) == ()


def test_unqualified_npu_shape_closes_only_owned_session_and_uses_next_device(tmp_path):
    from local_ai_hub.laya_runtime import _LayaUnqualifiedShape
    actions = []

    class NPU(FakeAgent):
        def predict(self, state, questions):
            actions.append('npu-shape-not-started')
            raise _LayaUnqualifiedShape('fixture shape not qualified')
        def close(self):
            actions.append('npu-closed')
            return super().close()

    def load(_path, *, device, expected_sha256):
        actions.append('load:' + device)
        return NPU(device) if device == 'NPU' else FakeAgent(device)

    model = adapter(tmp_path, load, devices=[candidate('NPU', 'npu'), candidate('cuda:0'), candidate('cpu', 'cpu')])
    request, evidence = request_and_evidence()
    shared = LayaSessionLifecycle(0)
    outcome = model.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert outcome.decision.success and outcome.runtime.device == 'cuda:0'
    assert actions == ['load:NPU', 'npu-shape-not-started', 'npu-closed', 'load:cuda:0']
    assert outcome.runtime.fallback_reason == 'EARLIER_DEVICE_UNAVAILABLE'
    assert shared.status['loaded_device_class'] == 'dgpu'
    assert not model._failed_devices


def test_uncertain_npu_inference_never_replays_same_request_on_other_device(tmp_path):
    loads = []
    class NPU(FakeAgent):
        def predict(self, *_):
            raise RuntimeError('NPU device lost after submission')
    def load(_path, *, device, expected_sha256):
        loads.append(device)
        return NPU(device) if device == 'NPU' else FakeAgent(device)
    model = adapter(tmp_path, load, devices=[candidate('NPU', 'npu'), candidate('cuda:0')])
    request, evidence = request_and_evidence()
    shared = LayaSessionLifecycle(0)
    first = model.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert not first.decision.success and loads == ['NPU']
    second = model.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert second.decision.success and loads == ['NPU', 'cuda:0']


def test_npu_worker_shape_fallback_requires_confirmed_predispatch_protocol(monkeypatch):
    from local_ai_hub.laya_runtime import _LayaWorkerSession, _LayaUnqualifiedShape, LayaRuntimeUnavailable
    session = _LayaWorkerSession.__new__(_LayaWorkerSession)
    session._openvino_npu = True
    response = {'success': False, 'error_code': 'laya_openvino_shape_unqualified', 'operation_not_started': True}
    monkeypatch.setattr(session, '_request', lambda *_args, **_kwargs: response)
    with pytest.raises(_LayaUnqualifiedShape):
        session.predict('synthetic', {})
    response['operation_not_started'] = False
    with pytest.raises(LayaRuntimeUnavailable) as failure:
        session.predict('synthetic', {})
    assert not isinstance(failure.value, _LayaUnqualifiedShape)
    response.clear(); response.update(success=True, result={}, execution_devices=['CPU'])
    with pytest.raises(LayaRuntimeUnavailable):
        session.predict('synthetic', {})


def test_npu_startup_prepares_once_only_when_idle_with_real_runtime_available(tmp_path, monkeypatch):
    import os
    from types import SimpleNamespace
    from local_ai_hub.app_laya_runtime import AppLayaRuntimeMixin
    env = tmp_path / 'tool-envs' / 'laya'
    provider = env / ('Lib/site-packages/openvino' if os.name == 'nt' else 'lib/python3.13/site-packages/openvino')
    provider.mkdir(parents=True)
    app = AppLayaRuntimeMixin.__new__(AppLayaRuntimeMixin)
    app.config = {'setup': {'install_dir': str(tmp_path)}, 'server': {'state_dir': str(tmp_path)},
                  'laya': {'runtime': {}}}
    app._shutdown = threading.Event()
    app._laya_runtime_adapter_lock = threading.Lock()
    published = []
    app._laya_runtime_adapter = SimpleNamespace(publish_npu_cache_candidate=published.append)
    app.laya_lifecycle = LayaSessionLifecycle(0)
    app.scheduler = SimpleNamespace(background_allowed=lambda **_: True)
    monkeypatch.setattr('local_ai_hub.gpu_monitor.get_system_power_status', lambda: {'on_battery': False})
    monkeypatch.setattr('local_ai_hub.background_gpu._host_memory_admission', lambda *_: None)
    monkeypatch.setattr('local_ai_hub.trained_models.resolve_laya_checkpoint', lambda _cfg, policy:
        (str(tmp_path / REVISION), REVISION, HASHES) if policy == {'allow_laya_downloads': False} else pytest.fail('must stay local'))
    preparations = []
    def prepare(*args):
        preparations.append(args)
        assert not args[-1].is_set()
        return {'provider': 'openvino', 'device': 'NPU', 'device_class': 'npu', 'device_name': 'fixture NPU',
                'runtime_version': '2026.3.1', 'available': True, 'supports_laya': True}
    monkeypatch.setattr('local_ai_hub.laya_openvino.prepare_npu_caches', prepare)
    settings = {'qualified_shapes': [[64, 2], [128, 4]]}
    app._start_laya_npu_cache_warmup(settings)
    app._laya_npu_warmup_thread.join(2)
    assert not app._laya_npu_warmup_thread.is_alive()
    assert len(preparations) == 1 and published[0].device == 'NPU'
    assert app.laya_lifecycle.status['npu_cache_state'] == 'cache_ready'
    assert app._laya_npu_cache_preference_pending is True

    app.laya_lifecycle = LayaSessionLifecycle(0)
    app.scheduler.background_allowed = lambda **_: False
    app._start_laya_npu_cache_warmup(settings)
    app._shutdown.set()
    app._laya_npu_warmup_thread.join(2)
    assert not app._laya_npu_warmup_thread.is_alive() and len(preparations) == 1


def test_laya_runs_on_available_device_without_quality_receipt(tmp_path):
    loads = []
    model = adapter(tmp_path, lambda path, *, device, expected_sha256: (
        loads.append((path, expected_sha256)) or FakeAgent(device)
    ), devices=[candidate("cuda:0", quality_passed=None)])
    model.config = {"_capability_evidence_path": "", "server": {"state_dir": str(tmp_path)}}
    request, evidence = request_and_evidence()
    result = model.evaluate_decision(request, evidence, session_lifecycle=lifecycle())
    assert result.decision.success is True
    assert len(loads) == 1
    assert result.runtime.quality_status == "NOT_EVALUATED"


@pytest.mark.parametrize(
    "hashes",
    [
        {},
        {"model.safetensors": FIXTURE_DIGEST},
        {"tokenizer/tokenizer.json": FIXTURE_DIGEST},
    ],
)
def test_adapter_requires_installed_model_and_tokenizer_identity_without_quality_preflight(tmp_path, hashes):
    checkpoint = make_checkpoint(tmp_path)
    with pytest.raises(ValueError, match="installed model and tokenizer hashes are required"):
        LayaRuntimeAdapter(
            checkpoint_path=checkpoint,
            revision=REVISION,
            expected_sha256=hashes,
            device_candidates=[candidate("cuda:0")],
        )


def test_adapter_verifies_artifacts_before_load_and_binds_identity(tmp_path):
    loads = []
    model = adapter(
        tmp_path,
        lambda path, *, device, expected_sha256: (
            loads.append((path, expected_sha256)) or FakeAgent(device)
        ),
    )
    checkpoint = model.checkpoint_path
    checkpoint.joinpath("model.safetensors").write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256 mismatch: model.safetensors"):
        model._load()
    assert loads == []

    checkpoint.joinpath("model.safetensors").write_bytes(b"fixture")
    loaded = model._load()
    assert loaded is not None
    with pytest.raises(ValueError, match="match its installed revision"):
        LayaRuntimeAdapter(
            checkpoint_path=checkpoint,
            revision="different-revision",
            expected_sha256=HASHES,
            device_candidates=[candidate("cuda:0")],
        )


def test_local_checkpoint_resolution_reaches_advisory_and_rejects_mutation(tmp_path):
    from local_ai_hub.trained_models import resolve_laya_checkpoint

    checkpoint = make_checkpoint(tmp_path)
    path, revision, hashes = resolve_laya_checkpoint({"checkpoint_path": str(checkpoint)}, {})
    model = LayaRuntimeAdapter(
        checkpoint_path=path, revision=revision, expected_sha256=hashes,
        device_candidates=[candidate("cuda:0")],
        loader=lambda _path, *, device, expected_sha256: FakeAgent(device),
    )
    request, evidence = request_and_evidence()
    assert model.evaluate_decision(request, evidence, session_lifecycle=lifecycle()).decision.success
    checkpoint.joinpath("model.safetensors").write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        model._load()


def lifecycle():
    return LayaSessionLifecycle(0, close_session=lambda _session: True)


def test_runtime_adapter_evaluates_standalone_typed_decision_with_redacted_training_input(tmp_path):
    assert not hasattr(LayaRuntimeAdapter, "evaluate_context_source")
    holder = {}

    def load(_path, *, device, expected_sha256):
        holder["agent"] = FakeAgent(
            device,
            output={"answers": {"next_step": {"choice": "run_test"}}, "usage": {}},
        )
        return holder["agent"]

    request = DecisionRequest(
        decision_id="decision-standalone",
        mode=DecisionMode.ADVISORY,
        category=DecisionCategory.NEXT_STEP,
        repository_id="repo-1",
        task_id="task-1",
        session_id="session-1",
        evidence_ids=(),
        options=("inspect_source", "run_test"),
    )
    decision_input = DecisionInput.from_mapping(
        {
            "state": {"gap_code": "missing_verification"},
            "training_content": {
                "task_input": "Check token=secret-value and run focused test.",
                "model_response": "Authorization: Bearer response-secret",
                "tool_output_excerpt": "token=tool-secret",
            },
        }
    )
    model = adapter(tmp_path, load)

    result = model.evaluate_decision(
        request,
        decision_input,
        session_lifecycle=lifecycle(),
    )

    assert result.decision.suggestion == "run_test"
    assert result.runtime is not None
    body = holder["agent"].model.seen[0]
    assert "raw_task_input" in body
    assert "raw_model_response" in body
    assert "raw_tool_output_excerpt" in body
    assert "[REDACTED]" in body
    assert "secret-value" not in body
    assert "response-secret" not in body
    assert "tool-secret" not in body


def test_idle_timeout_starts_after_laya_outcome_recorder_finishes(tmp_path):
    now = [0.0]
    shared_lifecycle = LayaSessionLifecycle(
        600, close_session=lambda session: session.close(), clock=lambda: now[0]
    )
    model = adapter(tmp_path, lambda _path, *, device, expected_sha256: FakeAgent(device))
    request, evidence = request_and_evidence()

    def record_outcome(_request, _evidence, _outcome):
        now[0] = 500.0
        assert shared_lifecycle.poll_idle_unload(now=700.0) == "busy"

    result = model.evaluate_decision(
        request,
        evidence,
        session_lifecycle=shared_lifecycle,
        outcome_recorder=record_outcome,
    )

    assert result.runtime is not None
    assert shared_lifecycle.poll_idle_unload(now=1099.0) == "not_idle"
    assert shared_lifecycle.poll_idle_unload(now=1100.0) == "unloaded"


def test_runtime_adapter_binds_provider_close_before_shared_session_use(tmp_path):
    holder = {}

    def load(_path, *, device, expected_sha256):
        holder["agent"] = FakeAgent(device)
        return holder["agent"]

    model = adapter(tmp_path, load)
    request, evidence = request_and_evidence()
    shared_lifecycle = LayaSessionLifecycle(1, clock=lambda: 1.0)

    result = model.evaluate_decision(
        request, evidence, session_lifecycle=shared_lifecycle
    )

    assert result.runtime is not None
    assert shared_lifecycle.status["provider_close_configured"] is True
    assert shared_lifecycle.poll_idle_unload(now=2.0) == "unloaded"
    assert holder["agent"].model.parameter.device == "cpu"


def test_parameter_cpu_move_alone_is_not_provider_close_confirmation():
    class CpuOnlyAgent:
        model = FakeModel("cuda:0")

    assert LayaRuntimeAdapter._close(CpuOnlyAgent()) is False


def test_default_adapter_uses_one_local_router_checkpoint_and_unloads_it(tmp_path, monkeypatch):
    routers = []

    def make_router(**kwargs):
        router = FakeRouter(**kwargs)
        routers.append(router)
        return router

    fake_laya = type("FakeLaya", (), {"Router": staticmethod(make_router), "__version__": "fixture"})
    _patch_laya_runtime_imports(monkeypatch, fake_laya)
    model = adapter(tmp_path, None)
    request, evidence = request_and_evidence()
    shared_lifecycle = LayaSessionLifecycle(1, clock=lambda: 1.0)

    result = model.evaluate_decision(request, evidence, session_lifecycle=shared_lifecycle)

    assert result.runtime is not None
    assert result.runtime.device == "cuda:0"
    assert len(routers) == 1
    router = routers[0]
    assert router.config["models"] == {"local-ai-hub-multilingual": str(model.checkpoint_path.resolve())}
    assert router.config["default"] == "local-ai-hub-multilingual"
    assert router.config["max_loaded"] == 1
    assert router.config["preload"] is False
    assert router.config["sha256_digests"] == {"local-ai-hub-multilingual": HASHES}
    assert router.config["vega"] is False
    assert router.loaded == ["local-ai-hub-multilingual"]
    assert shared_lifecycle.poll_idle_unload(now=2.0) == "unloaded"
    assert router.unload_calls == ["local-ai-hub-multilingual"]
    assert router.loaded == []


def test_router_unload_error_keeps_provider_session_and_reports_close_failure(tmp_path, monkeypatch):
    routers = []

    def make_router(**kwargs):
        router = FakeRouter(**kwargs)
        routers.append(router)
        return router

    fake_laya = type("FakeLaya", (), {"Router": staticmethod(make_router), "__version__": "fixture"})
    _patch_laya_runtime_imports(monkeypatch, fake_laya)
    model = adapter(tmp_path, None)
    request, evidence = request_and_evidence()
    shared_lifecycle = LayaSessionLifecycle(1, clock=lambda: 1.0)

    result = model.evaluate_decision(request, evidence, session_lifecycle=shared_lifecycle)
    router = routers[0]
    router.unload = lambda _name=None: (_ for _ in ()).throw(OSError("provider close failed"))

    assert result.runtime is not None
    assert shared_lifecycle.poll_idle_unload(now=2.0) == "close_failed"
    assert shared_lifecycle.status["available"] is True
    assert shared_lifecycle.status["last_close_error"] == "OSError"
    assert router.loaded == ["local-ai-hub-multilingual"]


def test_adapter_preserves_preconfigured_provider_close_callback(tmp_path):
    holder = {}
    close_calls = []

    def load(_path, *, device, expected_sha256):
        holder["agent"] = FakeAgent(device)
        return holder["agent"]

    model = adapter(tmp_path, load)
    request, evidence = request_and_evidence()
    shared_lifecycle = LayaSessionLifecycle(
        1, close_session=lambda session: (close_calls.append(session) or True),
        clock=lambda: 1.0,
    )

    result = model.evaluate_decision(
        request, evidence, session_lifecycle=shared_lifecycle
    )

    assert result.runtime is not None
    assert shared_lifecycle.poll_idle_unload(now=2.0) == "unloaded"
    assert close_calls == [holder["agent"]]
    assert holder["agent"].model.parameter.device == "cuda:0"


def test_device_selection_uses_compatibility_and_availability_only():
    unreviewed_gpu = candidate("cuda:0", quality_passed=None)
    rejected_gpu = candidate("cuda:1", quality_passed=False)
    assert select_laya_device([unreviewed_gpu, rejected_gpu]).device == "cuda:0"


def test_disabled_adapter_does_not_load_or_infer(tmp_path):
    calls = []
    model = adapter(tmp_path, lambda *args, **kwargs: calls.append((args, kwargs)), enabled=False)
    request, evidence = request_and_evidence()
    result = model.evaluate_decision(request, evidence, session_lifecycle=lifecycle())
    assert result.decision.status is DecisionStatus.SKIPPED
    assert result.decision.reason_codes == ("DISABLED",)
    assert calls == []


def test_production_adapter_runs_one_advisory_on_available_device(tmp_path):
    calls = []
    inference_calls = []

    class SpyAgent(FakeAgent):
        def predict(self, state, questions):
            inference_calls.append((state, questions))
            return super().predict(state, questions)

    model = adapter(
        tmp_path,
        lambda _path, *, device, expected_sha256: (
            calls.append((device, expected_sha256)) or SpyAgent(device)
        ),
        devices=[candidate("cuda:0", quality_passed=True)],
    )
    request, evidence = request_and_evidence()
    advisory_request = replace(request, mode=DecisionMode.ADVISORY)

    result = model.evaluate_decision(
        advisory_request, evidence, session_lifecycle=lifecycle(),
    )

    assert result.decision.suggestion == "artifact"
    assert calls == [("cuda:0", HASHES)]
    assert len(inference_calls) == 1


def test_context_source_uses_redacted_training_content_and_returns_unverified_runtime(tmp_path):
    holder = {}

    def load(_path, *, device, expected_sha256):
        holder["args"] = (device, expected_sha256)
        holder["agent"] = FakeAgent(device)
        return holder["agent"]

    model = adapter(tmp_path, load)
    request, evidence = request_and_evidence()
    evidence = replace(
        evidence,
        training_content={
            "task_input": "Find parser behavior for token=secret-value",
            "context_excerpt": "parser.py checks the requested route",
        },
    )
    result = model.evaluate_decision(request, evidence, session_lifecycle=lifecycle())
    assert result.decision.suggestion == "artifact"
    assert holder["args"] == ("cuda:0", HASHES)
    state, questions = holder["agent"].model.seen
    assert "ev-artifact" in state
    assert "Find parser behavior for token=[REDACTED]" in state
    assert "parser.py checks the requested route" in state
    assert "secret-value" not in state
    assert questions["context_source"]["type"] == "choice"
    assert set(questions["context_source"]["criteria"]) == {"indexed", "artifact"}
    assert result.runtime.execution_verification == "NOT_VERIFIED"
    assert result.runtime.quality_status == "NOT_EVALUATED"
    assert len(result.runtime.model_digest) == 64
    assert len(result.runtime.tokenizer_digest) == 64
    assert result.runtime.input_tokens == 31
    assert result.runtime.output_tokens == 4


def test_invalid_output_is_rejected_without_exposing_raw_result(tmp_path):
    def load(_path, *, device, expected_sha256):
        return FakeAgent(device, {"answers": {"context_source": {"choice": "execute_tool"}}, "private": "never return"})

    model = adapter(tmp_path, load)
    request, evidence = request_and_evidence()
    result = model.evaluate_decision(request, evidence, session_lifecycle=lifecycle())
    assert result.decision.status is DecisionStatus.ERROR
    assert result.decision.reason_codes == ("INVALID_OUTPUT",)
    assert "private" not in result.decision.metadata()


def test_missing_answer_abstains(tmp_path):
    model = adapter(tmp_path, lambda _path, *, device, expected_sha256: FakeAgent(device, {"answers": {}}))
    request, evidence = request_and_evidence()
    result = model.evaluate_decision(request, evidence, session_lifecycle=lifecycle())
    assert result.decision.status is DecisionStatus.ABSTAIN
    assert result.decision.reason_codes == ("LOW_SIGNAL",)


def test_predict_failure_is_recorded_with_runtime_metadata_but_no_error_text(tmp_path):
    class FailingAgent(FakeAgent):
        def predict(self, _state, _questions):
            raise RuntimeError("private prediction failure")

    model = adapter(tmp_path, lambda _path, *, device, expected_sha256: FailingAgent(device))
    request, evidence = request_and_evidence()
    recorded = []

    result = model.evaluate_decision(
        request,
        evidence,
        session_lifecycle=lifecycle(),
        outcome_recorder=lambda *args: recorded.append(args),
    )

    assert result.decision.status is DecisionStatus.ERROR
    assert result.decision.reason_codes == ("MODEL_UNAVAILABLE",)
    assert result.runtime is not None
    assert result.runtime.device == "cuda:0"
    assert result.runtime.execution_verification == "NOT_VERIFIED"
    assert result.runtime.quality_status == "NOT_EVALUATED"
    assert result.runtime.input_tokens is None
    assert result.runtime.output_tokens is None
    assert result.runtime.fallback_reason == "PREDICTION_FAILED"
    assert result.capture_status == "captured"
    assert len(recorded) == 1
    assert recorded[0][2].decision is result.decision
    assert "private prediction failure" not in repr(recorded[0][2])


def test_provider_load_failure_is_not_recorded_as_an_executed_example(tmp_path):
    def load(_path, *, device, expected_sha256):
        raise RuntimeError("private provider failure")

    model = adapter(tmp_path, load)
    request, evidence = request_and_evidence()
    calls = []
    result = model.evaluate_decision(
        request,
        evidence,
        session_lifecycle=lifecycle(),
        outcome_recorder=lambda *args: calls.append(args),
    )

    assert result.decision.status is DecisionStatus.ERROR
    assert result.runtime is None
    assert result.capture_status == "not_requested"
    assert calls == []


def test_prediction_capacity_failure_does_not_capture_raw_example(tmp_path):
    class CapacityFailingAgent(FakeAgent):
        def predict(self, _state, _questions):
            raise RuntimeError("CUDA out of memory")

    model = adapter(tmp_path, lambda _path, *, device, expected_sha256: CapacityFailingAgent(device))
    request, evidence = request_and_evidence()
    calls = []
    result = model.evaluate_decision(
        request,
        evidence,
        session_lifecycle=lifecycle(),
        outcome_recorder=lambda *args: calls.append(args),
    )

    assert result.decision.status is DecisionStatus.ERROR
    assert result.runtime is None
    assert result.capture_status == "not_requested"
    assert calls == []


@pytest.mark.parametrize("failure", ["UR_RESULT_ERROR_DEVICE_LOST / OUT_OF_RESOURCES", "No layout format available for gather"])
def test_fatal_xpu_failure_retires_device_before_next_decision(tmp_path, failure):
    attempts = []
    checkpoint_pins = []
    class FailingAgent(FakeAgent):
        def predict(self, state, questions):
            raise RuntimeError(failure)

    def load(_path, *, device, expected_sha256):
        attempts.append(device)
        checkpoint_pins.append((_path, dict(expected_sha256)))
        return FailingAgent(device) if device == "xpu:0" else FakeAgent(device)

    model = adapter(tmp_path, load, devices=[candidate("xpu:0", "igpu"), candidate("cpu", "cpu")])
    request, evidence = request_and_evidence()
    shared = LayaSessionLifecycle(0)
    first = model.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert first.decision.status is DecisionStatus.ERROR
    assert attempts == ["xpu:0"]  # no retry of an uncertain decision
    assert shared.status["loaded_device_class"] is None
    assert not model.gpu_session_selected()
    second = model.evaluate_decision(replace(request, decision_id="decision-2"), evidence, session_lifecycle=shared)
    assert second.decision.suggestion == "artifact"
    assert attempts == ["xpu:0", "cpu"]
    assert checkpoint_pins[0] == checkpoint_pins[1]
    assert second.runtime.device == "cpu"
    assert second.runtime.fallback_reason == "EARLIER_DEVICE_UNAVAILABLE"
    assert shared.status["loaded_device_class"] == "cpu"
    assert shared.status["device_fallback"] == "EARLIER_DEVICE_UNAVAILABLE"


def test_fatal_xpu_failure_never_falls_back_without_confirmed_cleanup(tmp_path):
    attempts = []
    class UnconfirmedAgent(FakeAgent):
        def predict(self, state, questions):
            raise RuntimeError("UR_RESULT_ERROR_DEVICE_LOST")
        def close(self):
            return False

    def load(_path, *, device, expected_sha256):
        attempts.append(device)
        return UnconfirmedAgent(device)

    model = adapter(tmp_path, load, devices=[candidate("xpu:0", "igpu"), candidate("cpu", "cpu")])
    request, evidence = request_and_evidence()
    shared = LayaSessionLifecycle(0)
    first = model.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert first.decision.status is DecisionStatus.ERROR
    second = model.evaluate_decision(replace(request, decision_id="decision-2"), evidence, session_lifecycle=shared)
    assert second.decision.reason_codes == ("OUTCOME_UNKNOWN",)
    assert attempts == ["xpu:0"]


def test_provider_failure_falls_back_once_to_next_eligible_device(tmp_path):
    attempts = []

    def load(_path, *, device, expected_sha256):
        attempts.append(device)
        if device == "cuda:0":
            raise RuntimeError("private provider failure")
        return FakeAgent(device)

    devices = [candidate("cuda:0"), candidate("cpu", "cpu")]
    model = adapter(tmp_path, load, devices=devices)
    request, evidence = request_and_evidence()
    result = model.evaluate_decision(request, evidence, session_lifecycle=lifecycle())
    assert result.decision.suggestion == "artifact"
    assert attempts == ["cuda:0", "cpu"]
    assert result.runtime.device == "cpu"
    assert result.runtime.fallback_reason == "EARLIER_DEVICE_UNAVAILABLE"


def test_concurrent_evaluation_waits_and_records_queue_latency(tmp_path):
    entered, release = threading.Event(), threading.Event()
    model = adapter(tmp_path, lambda _path, *, device, expected_sha256: FakeAgent(device, entered=entered, release=release))
    request, evidence = request_and_evidence()
    shared_lifecycle = lifecycle()
    second_request = replace(request, decision_id="decision-2")
    first_result = []
    first_thread = threading.Thread(
        target=lambda: first_result.append(
            model.evaluate_decision(request, evidence, session_lifecycle=shared_lifecycle)
        )
    )
    second_started, second_finished = threading.Event(), threading.Event()
    second_result = []

    def evaluate_second():
        second_started.set()
        try:
            second_result.append(
                model.evaluate_decision(second_request, evidence, session_lifecycle=shared_lifecycle)
            )
        finally:
            second_finished.set()

    second_thread = threading.Thread(target=evaluate_second)
    first_thread.start()
    assert entered.wait(2)
    second_thread.start()

    try:
        assert second_started.wait(1)
        assert not second_finished.wait(0.1)
    finally:
        release.set()
        first_thread.join(2)
        second_thread.join(2)

    assert not first_thread.is_alive()
    assert not second_thread.is_alive()
    assert len(first_result) == 1
    assert len(second_result) == 1
    assert first_result[0].decision.success is True
    assert second_result[0].decision.success is True
    assert second_result[0].runtime.latency_ms >= 50
    assert second_result[0].runtime.adapter_queue_wait_ms >= 50
    assert second_result[0].runtime.inference_latency_ms >= 0
    assert second_result[0].runtime.latency_ms >= (
        second_result[0].runtime.adapter_queue_wait_ms + second_result[0].runtime.inference_latency_ms
    )


def test_unconfirmed_provider_cleanup_stops_device_fallback(tmp_path):
    attempts = []

    class UncloseableAgent(FakeAgent):
        def close(self):
            return False

    def load(_path, *, device, expected_sha256):
        attempts.append(device)
        if device == "cuda:0":
            return UncloseableAgent("cpu")
        return FakeAgent(device)

    model = adapter(
        tmp_path,
        load,
        devices=[candidate("cuda:0"), candidate("cpu", "cpu")],
    )
    try:
        model._load()
    except LayaRuntimeUnavailable as exc:
        assert "cleanup" in str(exc).lower() or "close" in str(exc).lower()
    else:
        raise AssertionError("adapter must stop when failed-device cleanup is unconfirmed")
    assert attempts == ["cuda:0"]


def test_preloaded_router_cleanup_failure_stops_device_fallback(tmp_path, monkeypatch):
    routers = []

    class UncleanableRouter(FakeRouter):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self._agents["unexpected-model"] = FakeAgent(kwargs["device"])

        def unload(self, name=None):
            raise OSError("preloaded provider cleanup failed")

    def make_router(**kwargs):
        router = UncleanableRouter(**kwargs)
        routers.append(router)
        return router

    fake_laya = type("FakeLaya", (), {"Router": staticmethod(make_router), "__version__": "fixture"})
    _patch_laya_runtime_imports(monkeypatch, fake_laya)
    model = adapter(
        tmp_path,
        None,
        devices=[candidate("cuda:0"), candidate("cpu", "cpu")],
    )

    try:
        model._load()
    except LayaRuntimeUnavailable as exc:
        assert "cleanup" in str(exc).lower() or "close" in str(exc).lower()
    else:
        raise AssertionError("adapter must stop when preloaded Router cleanup is unconfirmed")
    assert len(routers) == 1


def test_isolated_worker_unconfirmed_termination_remains_a_failure(monkeypatch):
    runtime_module = importlib.import_module("local_ai_hub.laya_runtime")

    class RunningProcess:
        pid = 1234

        def poll(self):
            return None

    session = runtime_module._LayaWorkerSession.__new__(runtime_module._LayaWorkerSession)
    session._process = RunningProcess()
    session._closed = False
    monkeypatch.setattr(runtime_module, "terminate_tree", lambda *_args, **_kwargs: False)

    assert session._terminate() is False
    assert session._closed is True
    assert session.close() is False


class FakeCapacityManager:
    def __init__(self, *, admitted=True, release_result=True, events=None):
        self.admitted = admitted
        self.release_result = release_result
        self.events = events if events is not None else []
        self.releases = []

    def acquire_gpu_capacity_lease(self, owner, requested_bytes):
        self.events.append(("acquire", owner, requested_bytes))
        if not self.admitted:
            return {"state": "rejected", "reason": "insufficient_capacity"}
        return {"state": "admitted", "lease_id": "lease-1", "generation": "generation-1"}

    def release_gpu_capacity_lease(self, lease_id, owner, generation):
        self.releases.append((lease_id, owner, generation))
        self.events.append(("release", lease_id, owner, generation))
        return self.release_result


def test_gpu_capacity_lease_spans_model_residency_until_confirmed_idle_unload(tmp_path):
    now = [0.0]
    events = []
    capacity = FakeCapacityManager(events=events)

    def load(_path, *, device, expected_sha256):
        events.append(("load", device))
        return FakeAgent(device)

    model = adapter(
        tmp_path, load, capacity_manager=capacity, capacity_request_bytes=2 * 1024**3
    )
    shared = LayaSessionLifecycle(
        600, close_session=model._close_with_capacity, clock=lambda: now[0]
    )
    request, evidence = request_and_evidence()

    result = model.evaluate_decision(request, evidence, session_lifecycle=shared)

    assert result.decision.suggestion == "artifact"
    assert [item[0] for item in events] == ["acquire", "load"]
    assert capacity.releases == []
    assert shared.poll_idle_unload(now=now[0] + 599.999) == "not_idle"
    assert capacity.releases == []
    assert shared.poll_idle_unload(now=now[0] + 600) == "unloaded"
    assert len(capacity.releases) == 1
    lease_id, owner, generation = capacity.releases[0]
    assert (lease_id, generation) == ("lease-1", "generation-1")
    assert owner.startswith(f"laya-runtime:{os.getpid()}:")


def test_gpu_capacity_rejection_happens_before_provider_load(tmp_path):
    events = []
    capacity = FakeCapacityManager(admitted=False, events=events)

    def load(_path, *, device, expected_sha256):
        events.append(("load", device))
        return FakeAgent(device)

    model = adapter(
        tmp_path, load, capacity_manager=capacity, capacity_request_bytes=2 * 1024**3
    )
    request, evidence = request_and_evidence()

    result = model.evaluate_decision(request, evidence, session_lifecycle=lifecycle())

    assert result.decision.status is DecisionStatus.ERROR
    assert events and events[0][0] == "acquire"
    assert not any(item[0] == "load" for item in events)
    assert capacity.releases == []


def test_gpu_capacity_denial_uses_permitted_cpu_and_reports_transient_fallback(tmp_path):
    events = []
    capacity = FakeCapacityManager(admitted=False, events=events)
    model = adapter(
        tmp_path, lambda _path, *, device, expected_sha256: (events.append(("load", device)), FakeAgent(device))[1],
        devices=[candidate("cuda:0"), candidate("cpu", "cpu")],
        capacity_manager=capacity, capacity_request_bytes=1024,
    )
    now = [0.0]
    shared = LayaSessionLifecycle(600, close_session=model._close_with_capacity, clock=lambda: now[0])
    request, evidence = request_and_evidence()
    result = model.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert result.decision.success and result.runtime.device == "cpu"
    assert result.runtime.fallback_reason == "EARLIER_DEVICE_UNAVAILABLE"
    assert shared.status["device_fallback"] == "EARLIER_DEVICE_UNAVAILABLE"
    assert [row for row in events if row[0] == "load"] == [("load", "cpu")]
    assert not model._failed_devices and not capacity.releases
    now[0] = 601
    assert shared.poll_idle_unload(now=now[0]) == "unloaded"
    capacity.admitted = True
    second = model.evaluate_decision(replace(request, decision_id="decision-2"), evidence, session_lifecycle=shared)
    assert second.decision.success and second.runtime.device == "cuda:0"
    assert second.runtime.fallback_reason is None and shared.status["device_fallback"] is None
    assert [row for row in events if row[0] == "load"] == [("load", "cpu"), ("load", "cuda:0")]


def test_gpu_capacity_rejection_logs_only_known_diagnostics(tmp_path, monkeypatch, caplog):
    capacity = FakeCapacityManager(admitted=False)
    monkeypatch.setattr(capacity, "acquire_gpu_capacity_lease", lambda *_args: {
        "state": "rejected", "reason": "gpu_capacity_unknown",
        "detail": "capacity_ledger_unreadable",
    })
    model = adapter(
        tmp_path, lambda *_args, **_kwargs: pytest.fail("provider must not load"),
        capacity_manager=capacity, capacity_request_bytes=1024,
    )
    request, evidence = request_and_evidence()
    result = model.evaluate_decision(request, evidence, session_lifecycle=lifecycle())
    assert result.decision.status is DecisionStatus.ERROR
    assert "reason=gpu_capacity_unknown detail=capacity_ledger_unreadable" in caplog.text

    from local_ai_hub.laya_runtime import _LayaCapacityUnavailable

    error = _LayaCapacityUnavailable("private arbitrary value", "private arbitrary detail")
    assert str(error) == "gpu_capacity_rejected"


def test_actual_provider_capacity_failure_stays_unavailable(tmp_path):
    events = []
    capacity = FakeCapacityManager(events=events)

    def load(_path, *, device, expected_sha256):
        events.append(("load", device))
        raise OSError("device out of memory")

    model = adapter(
        tmp_path,
        load,
        capacity_manager=capacity,
        capacity_request_bytes=2 * 1024**3,
    )
    shared = lifecycle()
    request, evidence = request_and_evidence()

    unavailable = model.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert unavailable.decision.status is DecisionStatus.ERROR
    assert [item[0] for item in events].count("load") == 1
    assert [item[0] for item in events].count("acquire") == 1


def test_transient_gpu_capacity_rejection_retries_same_device_later(tmp_path):
    events = []
    capacity = FakeCapacityManager(admitted=False, events=events)
    model = adapter(
        tmp_path,
        lambda _path, *, device, expected_sha256: (events.append(("load", device)) or FakeAgent(device)),
        capacity_manager=capacity,
        capacity_request_bytes=2 * 1024**3,
    )
    shared = lifecycle()
    request, evidence = request_and_evidence()

    unavailable = model.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert unavailable.decision.status is DecisionStatus.ERROR
    assert not any(item[0] == "load" for item in events)

    capacity.admitted = True
    available = model.evaluate_decision(request, evidence, session_lifecycle=shared)

    assert available.decision.suggestion == "artifact"
    assert [item[0] for item in events].count("load") == 1
    assert [item[0] for item in events].count("acquire") == 2


def test_failed_gpu_capacity_release_records_pending_after_confirmed_provider_unload(tmp_path):
    now = [0.0]
    capacity = FakeCapacityManager(release_result=False)
    model = adapter(
        tmp_path,
        lambda _path, *, device, expected_sha256: FakeAgent(device),
        capacity_manager=capacity,
        capacity_request_bytes=2 * 1024**3,
    )
    shared = LayaSessionLifecycle(1, close_session=model._close_with_capacity, clock=lambda: now[0])
    request, evidence = request_and_evidence()
    result = model.evaluate_decision(request, evidence, session_lifecycle=shared)

    assert result.decision.suggestion == "artifact"
    assert shared.poll_idle_unload(now=2) == "unloaded"
    assert shared.status["available"] is False
    assert len(capacity.releases) == 1
    assert model._capacity_lease_release_pending is True


def test_laya_retries_pending_capacity_release_before_reacquiring(tmp_path):
    now = [0.0]
    capacity = FakeCapacityManager(release_result=False)
    model = adapter(
        tmp_path,
        lambda _path, *, device, expected_sha256: FakeAgent(device),
        capacity_manager=capacity,
        capacity_request_bytes=2 * 1024**3,
    )
    shared = LayaSessionLifecycle(1, close_session=model._close_with_capacity, clock=lambda: now[0])
    request, evidence = request_and_evidence()

    first = model.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert first.decision.suggestion == "artifact"
    assert shared.poll_idle_unload(now=2) == "unloaded"
    assert model._capacity_lease_release_pending is True

    capacity.release_result = True
    second = model.evaluate_decision(request, evidence, session_lifecycle=shared)

    assert second.decision.suggestion == "artifact"
    assert [event[0] for event in capacity.events] == ["acquire", "release", "release", "acquire"]
    assert model._capacity_lease_release_pending is False


def test_worker_bounds_complete_predict_response_frame(monkeypatch):
    worker_path = Path(__file__).resolve().parents[1] / "tools" / "laya_runtime_worker.py"
    spec = importlib.util.spec_from_file_location("laya_runtime_worker_fixture", worker_path)
    worker = importlib.util.module_from_spec(spec)
    original_stdout = sys.stdout
    try:
        spec.loader.exec_module(worker)
    finally:
        sys.stdout = original_stdout

    class FakeRouter:
        loaded = set()

        def predict(self, *_args, **_kwargs):
            return result

        def unload(self, *_args, **_kwargs):
            pass

    empty_response = {"success": True, "result": {"answer": ""}}
    envelope_bytes = len(json.dumps(empty_response, separators=(",", ":")).encode("utf-8"))
    result = {"answer": "x" * (worker.MAX_LINE_BYTES - envelope_bytes)}
    result_bytes = len(json.dumps(result, separators=(",", ":")).encode("utf-8"))
    assert result_bytes <= worker.MAX_LINE_BYTES
    oversized_frame = json.dumps({"success": True, "result": result}, separators=(",", ":")) + "\n"
    assert len(oversized_frame.encode("utf-8")) > worker.MAX_LINE_BYTES

    requests = b'{"action":"load"}\n{"action":"predict","state":"","questions":{}}\n'
    monkeypatch.setattr(worker, "_open", lambda _payload: (FakeRouter(), "cpu", "fixture"))
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(requests), encoding="utf-8"))
    output = io.BytesIO()
    monkeypatch.setattr(worker, "protocol_stdout", io.TextIOWrapper(output, encoding="utf-8", newline="\n"))

    exit_code = worker.main()
    frames = output.getvalue().splitlines(keepends=True)
    reply = json.loads(frames[-1])
    assert reply["success"] is False
    assert "size limit" in reply["error"]
    assert exit_code == 1
    assert all(len(frame) <= worker.MAX_LINE_BYTES for frame in frames)


def _managed_npu_fixture(tmp_path, monkeypatch):
    runtime_module = importlib.import_module("local_ai_hub.laya_runtime")
    install = tmp_path / "install"
    worker = install / "tools" / "laya_runtime_worker.py"
    worker.parent.mkdir(parents=True)
    worker.touch()
    python = install / "tool-envs" / "laya" / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
    python.parent.mkdir(parents=True)
    python.touch()
    checkpoint = make_checkpoint(tmp_path / "data")
    graph_settings = {"qualified_shapes": [[64, 2], [128, 4]]}
    graph_receipt = {"graph_sha256": "a" * 64, **graph_settings}
    monkeypatch.setattr("local_ai_hub.laya_openvino.configured_npu_graph", lambda _: graph_settings)
    monkeypatch.setattr("local_ai_hub.laya_openvino.verified_npu_graph", lambda *_: graph_receipt)
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda *_: None)
    return runtime_module, install, checkpoint, graph_receipt


def test_first_managed_npu_uses_verified_worker_handshake_and_actual_typed_input(tmp_path, monkeypatch):
    runtime, install, checkpoint, graph_receipt = _managed_npu_fixture(tmp_path, monkeypatch)
    opened = []
    predictions = []

    class Session(FakeAgent):
        device = "NPU"
        runtime_version = "worker-confirmed-openvino"
        device_name = "worker-confirmed NPU"

        def __init__(self, **kwargs):
            opened.append(kwargs)
            super().__init__(self.device)

        def predict(self, state, questions):
            predictions.append((state, questions))
            return super().predict(state, questions)

    monkeypatch.setattr(runtime.subprocess, "run", lambda *a, **k: pytest.fail("redundant separate device probe"))
    monkeypatch.setattr(runtime, "_LayaWorkerSession", Session)
    managed = runtime.managed_laya_adapter(install, checkpoint_path=str(checkpoint), revision=REVISION,
                                          expected_sha256=HASHES, allow_cpu=True)
    assert managed.device_candidates == () and managed._selected_device is None
    request, evidence = request_and_evidence()
    expected_state, expected_questions = managed._decision_input(request, evidence)
    shared = lifecycle()
    first = managed.evaluate_decision(request, evidence, session_lifecycle=shared)
    second = managed.evaluate_decision(request, evidence, session_lifecycle=shared)
    assert first.decision.success and second.decision.success
    assert len(opened) == 1 and opened[0]["device"] == "NPU"
    assert opened[0]["openvino_graph"] == graph_receipt
    assert opened[0]["initial_decision"] == {"state": expected_state, "questions": expected_questions}
    assert predictions == [(expected_state, expected_questions)] * 2
    assert first.runtime.provider == "openvino" and first.runtime.device_class == "npu"
    assert first.runtime.device_name == "worker-confirmed NPU" and first.runtime.runtime_version == "worker-confirmed-openvino"
    assert first.runtime.adapter_device_probe_ms == 0 and first.runtime.provider_session_load_ms is not None
    assert second.runtime.provider_session_load_ms is None


@pytest.mark.parametrize("allow_cpu", [True, False])
def test_first_npu_cache_miss_probes_only_requested_fallback_and_preserves_qualification(tmp_path, monkeypatch, allow_cpu):
    runtime, install, checkpoint, graph_receipt = _managed_npu_fixture(tmp_path, monkeypatch)
    opened = []
    probes = []

    def run(command, **kwargs):
        probes.append(command[-1])
        return type("Completed", (), {"stdout": json.dumps([{
            "provider": "torch", "device": "cpu", "device_class": "cpu", "device_name": "fixture CPU",
            "runtime_version": "fixture", "available": True, "supports_laya": True,
        }])})()

    class Session(FakeAgent):
        def __init__(self, **kwargs):
            opened.append(kwargs["device"])
            if kwargs["device"] == "NPU":
                raise runtime._LayaCapacityUnavailable("npu_input_shape_unqualified")
            assert "initial_decision" not in kwargs  # Local typed input belongs only to NPU preparation.
            self.device = "cpu"
            self.runtime_version = "fixture"
            super().__init__("cpu")

    monkeypatch.setattr(runtime.subprocess, "run", run)
    monkeypatch.setattr(runtime, "_LayaWorkerSession", Session)
    managed = runtime.managed_laya_adapter(install, checkpoint_path=str(checkpoint), revision=REVISION,
                                          expected_sha256=HASHES, allow_cpu=allow_cpu)
    assert probes == []
    request, evidence = request_and_evidence()
    outcome = managed.evaluate_decision(request, evidence, session_lifecycle=lifecycle())
    assert probes == ["--devices"] and ("openvino", "NPU") not in managed._failed_devices
    if allow_cpu:
        assert outcome.decision.success and outcome.runtime.device == "cpu"
        assert opened == ["NPU", "cpu"] and outcome.runtime.fallback_reason == "EARLIER_DEVICE_UNAVAILABLE"
    else:
        assert not outcome.decision.success and outcome.runtime is None and opened == ["NPU"]


@pytest.mark.parametrize("missing", ["device_name", "version"])
def test_managed_npu_load_requires_actual_native_handshake_metadata(tmp_path, monkeypatch, missing):
    from types import SimpleNamespace
    from local_ai_hub import laya_runtime
    python, worker = tmp_path / "python.exe", tmp_path / "worker.py"
    python.touch(); worker.touch()
    response = {"success": True, "loaded": True, "device": "NPU", "execution_devices": ["NPU"],
                "device_name": "fixture NPU", "version": "fixture native runtime"}
    response.pop(missing)
    stopped = []
    monkeypatch.setattr(laya_runtime, "popen_managed", lambda *a, **k: SimpleNamespace(stdout=None, stderr=None))
    monkeypatch.setattr(laya_runtime._LayaWorkerSession, "_request", lambda *a, **k: response)
    monkeypatch.setattr(laya_runtime._LayaWorkerSession, "_terminate", lambda self: stopped.append(True) or True)
    with pytest.raises(laya_runtime.LayaRuntimeUnavailable, match="device placement"):
        laya_runtime._LayaWorkerSession(python=python, worker=worker, checkpoint_path=tmp_path / REVISION,
            revision=REVISION, expected_sha256=HASHES, device="NPU", openvino_graph={"qualified_shapes": [[128, 4]]})
    assert stopped == [True]


def test_disabled_laya_npu_graph_does_not_inspect_retained_graph(tmp_path, monkeypatch):
    from local_ai_hub import laya_openvino

    graph = tmp_path / "fixture.onnx"
    graph.write_bytes(b"synthetic metadata fixture")
    runtime = {"openvino_npu": {"graph_path": str(graph), "graph_sha256": "a" * 64,
                               "qualified_shapes": [[64, 2]]}}
    assert laya_openvino.configured_npu_graph({"laya": {"runtime": runtime}}) is not None
    assert laya_openvino.configured_npu_graph({"laya": {"enabled": True, "runtime": runtime}}) is not None
    monkeypatch.setattr(laya_openvino, "Path", lambda *_: pytest.fail("disabled Laya must not inspect graph metadata"))
    assert laya_openvino.configured_npu_graph({"laya": {"enabled": False, "runtime": runtime}}) is None


@pytest.mark.parametrize("enabled,runtime,expected", [
    (False, {}, False),
    (True, {"cpu_only": True}, False),
    (True, {"disabled_devices": ["NPU"]}, False),
    (True, {}, True),
])
def test_disabled_laya_npu_cache_never_starts_idle_warmup(tmp_path, monkeypatch, enabled, runtime, expected):
    from types import SimpleNamespace
    from local_ai_hub import app_laya_runtime

    started, states = [], []

    class FakeThread:
        def __init__(self, *, target, name, daemon):
            self.name = name

        def start(self):
            started.append(self.name)  # Do not execute target or create a real thread.

    monkeypatch.setattr(app_laya_runtime.threading, "Thread", FakeThread)
    app = app_laya_runtime.AppLayaRuntimeMixin.__new__(app_laya_runtime.AppLayaRuntimeMixin)
    app.config = {"setup": {"install_dir": str(tmp_path)}, "_hardware": {"npus": [{"vendor": "intel"}]},
                  "laya": {"enabled": enabled, "runtime": {**runtime, "openvino_npu": {"graph_path": "fixture.onnx"}}}}
    app.laya_lifecycle = SimpleNamespace(record_npu_cache_state=states.append)
    app._start_laya_npu_cache_warmup({"qualified_shapes": [[64, 2]]})
    assert (app._laya_npu_warmup_thread is not None) is expected
    assert started == (["local-ai-laya-npu-cache"] if expected else [])
    assert states == (["waiting_for_runtime"] if expected else [])
    assert app._laya_npu_cache_preference_pending is False


def _npu_optional_runtime_response(monkeypatch, import_error):
    """Run the actual worker load protocol without a model, device or process."""
    import builtins
    from types import SimpleNamespace
    worker_path = Path(__file__).resolve().parents[1] / "tools" / "laya_runtime_worker.py"
    spec = importlib.util.spec_from_file_location("laya_worker_optional_runtime_fixture", worker_path)
    worker = importlib.util.module_from_spec(spec)
    original_stdout = sys.stdout
    try:
        spec.loader.exec_module(worker)
    finally:
        sys.stdout = original_stdout
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(worker, "_check_parent_checkpoint", lambda *_: None)
    monkeypatch.setitem(sys.modules, "laya_openvino_worker", SimpleNamespace(
        load_agent=lambda *_a, **_kw: pytest.fail("missing provider must not load a model"),
        prepare_first_static_shape=lambda *_a, **_kw: pytest.fail("must not prepare input"),
        UnqualifiedOpenVINOShape=RuntimeError,
    ))
    original_import = builtins.__import__
    def do_import(name, *args, **kwargs):
        if name == "openvino":
            raise import_error
        return original_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", do_import)
    request = {"action": "load", "checkpoint_path": str(Path(__file__).resolve().parent / REVISION),
               "revision": REVISION, "expected_sha256": HASHES, "device": "NPU",
               "verified_checkpoint": {}, "openvino_graph": {}}
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(
        (json.dumps(request) + "\n").encode("utf-8")), encoding="utf-8"))
    frames = []
    monkeypatch.setattr(worker, "_reply", frames.append)
    assert worker.main(managed_verified=True) == 1
    assert len(frames) == 1 and frames[0]["success"] is False
    return frames[0]


@pytest.mark.parametrize("import_error,expected", [
    (ModuleNotFoundError("missing optional provider", name="openvino"), True),
    (ModuleNotFoundError("missing dependency", name="openvino._pyopenvino"), False),
    (ModuleNotFoundError("missing dependency", name="numpy"), False),
    (ImportError("DLL initialization failed"), False),
    (RuntimeError("native provider failure"), False),
])
def test_npu_optional_runtime_worker_only_marks_absent_top_level_provider(monkeypatch, import_error, expected):
    response = _npu_optional_runtime_response(monkeypatch, import_error)
    assert (response.get("error_code") == "laya_npu_runtime_not_ready") is expected
    assert (response.get("operation_not_started") is True) is expected


@pytest.mark.parametrize("allow_cpu", [True, False])
@pytest.mark.parametrize("provider_missing", [True, False])
def test_npu_optional_runtime_can_recover_after_verified_startup_cache(
        tmp_path, monkeypatch, allow_cpu, provider_missing):
    from types import SimpleNamespace
    # Producer response is the real worker protocol, not an invented marker.
    error = (ModuleNotFoundError("missing optional provider", name="openvino") if provider_missing
             else ImportError("DLL initialization failed"))
    with monkeypatch.context() as worker_patch:
        first_response = _npu_optional_runtime_response(worker_patch, error)
    rt, install, checkpoint, _graph_receipt = _managed_npu_fixture(tmp_path, monkeypatch)
    events = []
    present = False

    def request(session, payload, **_kwargs):
        assert payload["action"] == "load"
        device = payload["device"]
        events.append(("load", device))
        if device == "NPU" and not present:
            return first_response
        if device == "NPU":
            return {"success": True, "loaded": True, "device": "NPU", "device_name": "fixture NPU",
                    "version": "fixture OpenVINO", "execution_devices": ["NPU"]}
        return {"success": True, "loaded": True, "device": device, "version": "fixture CPU"}

    def stop(session):
        events.append(("stop", None))
        return True

    def probe(*_args, **kwargs):
        assert kwargs["allow_cpu"] is allow_cpu
        events.append(("probe", None))
        return ((candidate("cpu", "cpu"),) if allow_cpu else ()), 0.0

    # Exercise actual parent owned-worker constructor and load/fallback
    # lifecycle. All workers, checkpoint bytes and inventory are synthetic.
    monkeypatch.setattr(rt, "popen_managed", lambda *_a, **_kw: SimpleNamespace(stdout=None, stderr=None))
    monkeypatch.setattr(rt._LayaWorkerSession, "_request", request)
    monkeypatch.setattr(rt._LayaWorkerSession, "_terminate", stop)
    monkeypatch.setattr(rt._LayaWorkerSession, "close", stop)
    monkeypatch.setattr(rt, "_probe_managed_torch_devices", probe)
    managed = rt.managed_laya_adapter(install, checkpoint_path=str(checkpoint), revision=REVISION,
                                     expected_sha256=HASHES, allow_cpu=allow_cpu)
    now = [0.0]
    shared = LayaSessionLifecycle(1, close_session=managed._close_with_capacity, clock=lambda: now[0])
    if allow_cpu:
        with shared.inference_session(managed._load) as session:
            assert session.device == "cpu"
            assert managed._loaded_device_fallback == "EARLIER_DEVICE_UNAVAILABLE"
        assert events[:4] == [("load", "NPU"), ("stop", None), ("probe", None), ("load", "cpu")]
        now[0] = 2.0
        assert shared.poll_idle_unload(now=now[0]) == "unloaded"
    else:
        with pytest.raises(rt.LayaRuntimeUnavailable):
            with shared.inference_session(managed._load):
                pytest.fail("forbidden CPU fallback")
        assert events == [("load", "NPU"), ("stop", None), ("probe", None)]

    assert (("openvino", "NPU") in managed._failed_devices) is not provider_missing
    present = True
    managed.publish_npu_cache_candidate(DeviceCandidate(
        provider="openvino", device="NPU", device_class="npu", device_name="fixture NPU",
        runtime_version="fixture OpenVINO", available=True, supports_laya=True))
    if provider_missing:
        with shared.inference_session(managed._load) as session:
            assert session.device == "NPU"
            assert managed._loaded_device_fallback is None
            assert managed._selected_device.quality_passed is None
        assert [row for row in events if row == ("load", "NPU")] == [("load", "NPU")] * 2
    elif allow_cpu:
        with shared.inference_session(managed._load) as session:
            assert session.device == "cpu"
    else:
        with pytest.raises(rt.LayaRuntimeUnavailable):
            with shared.inference_session(managed._load):
                pytest.fail("quarantined provider must not load")
    if not provider_missing:
        assert [row for row in events if row == ("load", "NPU")] == [("load", "NPU")]


@pytest.mark.parametrize("response,graph,cleanup,expected", [
    ({"success": False, "error_code": "laya_npu_runtime_not_ready", "operation_not_started": True},
     True, True, "transient"),
    ({"success": False, "error_code": "laya_npu_runtime_not_ready", "operation_not_started": False},
     True, True, "generic"),
    ({"success": False, "error_code": "laya_npu_runtime_not_ready"}, True, True, "generic"),
    ({"success": True, "error_code": "laya_npu_runtime_not_ready", "operation_not_started": True},
     True, True, "generic"),
    ({"success": False, "error_code": "laya_npu_runtime_not_ready", "operation_not_started": True},
     False, True, "generic"),
    ({"success": False, "error_code": "laya_npu_runtime_not_ready", "operation_not_started": True},
     True, False, "cleanup"),
])
def test_npu_optional_runtime_reply_needs_exact_predispatch_and_cleanup(tmp_path, monkeypatch, response, graph,
                                                                   cleanup, expected):
    from types import SimpleNamespace
    from local_ai_hub import laya_runtime as rt
    python, worker = tmp_path / "python.exe", tmp_path / "worker.py"
    python.touch(); worker.touch()
    stopped = []
    monkeypatch.setattr(rt, "popen_managed", lambda *_a, **_kw: SimpleNamespace(stdout=None, stderr=None))
    monkeypatch.setattr(rt._LayaWorkerSession, "_request", lambda *_a, **_kw: response)
    monkeypatch.setattr(rt._LayaWorkerSession, "_terminate", lambda self: stopped.append(True) or cleanup)
    with pytest.raises(rt.LayaRuntimeUnavailable) as failure:
        rt._LayaWorkerSession(python=python, worker=worker, checkpoint_path=tmp_path / REVISION,
            revision=REVISION, expected_sha256=HASHES, device="NPU" if graph else "cpu",
            openvino_graph={"qualified_shapes": [[128, 4]]} if graph else None)
    assert stopped == [True]
    error_type = type(failure.value).__name__
    assert error_type == {"transient": "_LayaNpuRuntimeNotReady", "generic": "LayaRuntimeUnavailable",
                          "cleanup": "_LayaCleanupUnconfirmed"}[expected]
