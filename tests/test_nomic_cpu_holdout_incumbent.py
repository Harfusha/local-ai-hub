"""Real CPU held-out runner through an idle BGE incumbent; all native work mocked."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub import embeddings, model_capability_matrix, service_repository
from local_ai_hub.nomic_retrieval_config import nomic_cpu_runtime_fingerprint
from local_ai_hub import nomic_candidate_execution as execution
from local_ai_hub import nomic_managed_owner as native, request_budget
from local_ai_hub.nomic_candidate_measurements import (
    NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA, nomic_cpu_capability_fingerprint,
)
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
from local_ai_hub.priority_gate import CooperativePriorityGate
from tests.test_nomic_cuda_retrieval_config import configured_nomic, _cpu_runtime_receipt


@pytest.fixture
def heldout(monkeypatch):
    now = datetime.now(timezone.utc)
    expiry = now + timedelta(minutes=10)
    raw = b"synthetic runtime manifest; native observation mocked"
    manifest_sha = hashlib.sha256(raw).hexdigest()
    runtime = _cpu_runtime_receipt()
    runtime.update(cleanup_receipt_id="e" * 64, runtime_manifest_sha256=manifest_sha)
    runtime["runtime_fingerprint"] = nomic_cpu_runtime_fingerprint(
        runtime["engine_sha256"], runtime["build"], runtime["runtime_closure_sha256"], manifest_sha)
    capabilities = {
        "arch": "amd64", "isa_features": ["avx2", "fma"], "logical_cores": 16,
        "physical_ram_bytes": 32 * 1024**3,
        "runtime_manifest_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
        "model_sha256": NOMIC_Q5_SHA256,
    }
    cap_sha = nomic_cpu_capability_fingerprint(capabilities, host_fingerprint=runtime["host_fingerprint"])
    runtime["cpu_capabilities_sha256"] = cap_sha
    observation = dict(runtime, cpu_capabilities=capabilities)
    config = configured_nomic()
    del config["nomic_retrieval"]
    bge = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
    config["models"].update(embedding=bge, embedding_backend="openvino", embedding_device="npu")
    config["models"].pop("embedding_url", None)
    model_dir, url = r"C:\AI\synthetic-models", "http://127.0.0.1:19005"
    config["nomic_shadow"] = {
        "enabled": True, "device": "cpu", "model_dir": model_dir, "url": url,
        "runtime_fingerprint": runtime["runtime_fingerprint"], "cpu_capabilities_sha256": cap_sha,
    }
    scheduler = object()
    embedder = SimpleNamespace(
        config=config, model_name=bge, backend="openvino", device="npu", enabled=True,
        _model=None, _snapshot_pin=None, _nomic_cpu_scheduler=scheduler,
        _nomic_candidate_active=False, _nomic_candidate_hold=False, _nomic_candidate_owner=None,
        _cpu_gate=CooperativePriorityGate(), _encoder_lock=threading.Lock(),
        flight_group=SimpleNamespace(stats=lambda: {"inflight": 0}),
    )
    lost = threading.Event()
    lease = SimpleNamespace(lost=lost, current=lambda: not lost.is_set(),
                            release=lambda **kw: lost.set(),
                            generation=runtime["process_generation"],
                            lease_id=runtime["capacity_lease_receipt_id"])
    calls, acquisitions, owners = [], [], []
    fault = {"value": None}

    def acquire(actual_scheduler, **kwargs):
        acquisitions.append((actual_scheduler, kwargs))
        return lease

    class Owner:
        def __init__(self, projected, actual_lease):
            assert actual_lease is lease
            self.config, self.lease = projected, actual_lease
            self._owned_job = 123
            self._capacity_lease = {"launch_id": runtime["launch_receipt_id"]}
            self._receipt = {
                "device": "cpu", "model_digest": NOMIC_Q5_SHA256, "build_info": "fixture",
                "embedding_execution_protocol": native.NOMIC_OWNED_EXECUTION_PROTOCOL,
            }
            self.cpu_runtime_receipt = None
            self._job_closed = self._marker_cleaned = False
            owners.append(self)

        @contextmanager
        def admitted_session(self, deadline, should_stop):
            assert not should_stop()
            try:
                yield self
            finally:
                self.cpu_runtime_receipt = dict(runtime)
                self._job_closed = self._marker_cleaned = True
                lost.set()
                if fault["value"] == "generation":
                    self.cpu_runtime_receipt["process_generation"] = "e" * 32
                if fault["value"] == "lease":
                    self.cpu_runtime_receipt["capacity_lease_receipt_id"] = "another-lease"
                if fault["value"] == "drift":
                    config["nomic_shadow"]["runtime_fingerprint"] = "d" * 64

        def process_identity(self):
            return (runtime["owner_pid"], 456)

        def embed(self, texts, *, query, deadline, should_stop):
            assert not should_stop()
            assert len(texts) == 1
            calls.append((texts[0], query))
            return dict(self._receipt, success=True, embedding_backend="llama_cpp",
                        embedding_device="cpu", embeddings=[[1.0] + [0.0] * 255])

        def cpu_heldout_memory_snapshot(self, deadline, should_stop):
            return {"process_identity": self.process_identity(), "preclose_peak_rss_bytes": 123456,
                    "retained_job_peak_bytes": 234567}

    monkeypatch.setattr(native.NomicCpuCapacityLease, "acquire", acquire)
    monkeypatch.setattr(native, "NomicManagedOwner", Owner)
    monkeypatch.setattr(native, "observe_nomic_cpu_runtime", lambda _: observation)
    monkeypatch.setattr(native, "nomic_cpu_runtime_files_current",
                        lambda _: not (lost.is_set() and fault["value"] == "files"))
    monkeypatch.setattr(execution, "os", SimpleNamespace(
        path=execution.os.path, getpid=execution.os.getpid, stat=lambda _: SimpleNamespace(st_size=123)))
    from tests.test_nomic_runtime_candidate import budget
    limits = budget(calls=80, tokens=80 * 512)
    requests = [
        {"request_id": f"{ordinal:064x}", "role": role, "language": language,
         "text": f"{role} {language} synthetic heldout {ordinal}"}
        for ordinal, (role, language) in enumerate(
            (role, language) for role in ("document", "query")
            for language in ("cs", "en") for _ in range(20))
    ]
    dataset = "d" * 64
    attestation = {
        "schema": "nomic_operator_heldout_attestation.v1", "operator_id": "operator-1",
        "dataset_sha256": dataset, "held_out_confirmed": True,
        "label_provenance": "synthetic fixture only", "attested_at": now.isoformat(),
        "valid_until": expiry.isoformat(),
    }

    def run(**overrides):
        kwargs = dict(approved_runtime_manifest_sha256=manifest_sha, runtime_manifest_raw=raw,
                      heldout_attestation=attestation, dataset_sha256=dataset,
                      requests=deepcopy(requests), run_id="cpu-heldout", valid_until=expiry.isoformat(),
                      priority=3, wait_timeout_seconds=30, cancel_event=None,
                      measurement_model_dir=model_dir, measurement_url=url)
        kwargs.update(overrides)
        with request_budget.execution_budget_scope(limits):
            return execution.run_nomic_cpu_heldout_candidate(embedder, **kwargs)

    return SimpleNamespace(run=run, config=config, embedder=embedder, fault=fault, calls=calls,
                           acquisitions=acquisitions, owners=owners, lease=lease, scheduler=scheduler,
                           limits=limits, attestation=attestation, runtime=runtime, raw=raw)


def test_service_scores_after_release_and_counts_each_auxiliary_call(heldout, monkeypatch):
    from local_ai_hub.http_admin import _valid_nomic_cpu_candidate_receipts
    from tests.test_nomic_holdout_adapter import _holdout_bytes

    raw = _holdout_bytes()
    attestation = dict(heldout.attestation, dataset_sha256=hashlib.sha256(raw).hexdigest())
    service = object.__new__(service_repository.ServiceRepositoryMixin)
    service.embeddings = heldout.embedder
    service.config = heldout.config
    monkeypatch.setattr(embeddings, "EmbeddingModel", type(heldout.embedder))
    monkeypatch.setattr(model_capability_matrix, "host_fingerprint", lambda _: heldout.runtime["host_fingerprint"])

    def route(owner, callback, *, wait_timeout, require_current_owner):
        assert require_current_owner and owner is heldout.embedder
        result = callback(threading.Event())
        assert heldout.lease.lost.is_set()
        return result

    service._run_embedding_route = route
    with request_budget.execution_budget_scope(heldout.limits) as budget:
        result = service.evaluate_nomic_embedding_candidate_holdout(
            raw, expected_device="cpu", run_id="a" * 32,
            approved_runtime_manifest_sha256=heldout.runtime["runtime_manifest_sha256"],
            runtime_manifest_raw=heldout.raw, heldout_attestation=attestation,
            valid_until=attestation["valid_until"])
    assert result["success"] is True, result
    usage = budget.snapshot()["usage"]
    assert result["request_count"] == 80 == usage["auxiliary_calls"] == usage["physical_calls"]
    assert usage["auxiliary_input_tokens"] == usage["physical_input_tokens"] == 80 * 512
    assert _valid_nomic_cpu_candidate_receipts(
        result, expected_dataset_sha256=attestation["dataset_sha256"],
        expected_manifest_sha256=heldout.runtime["runtime_manifest_sha256"],
        expected_run_id="a" * 32, expected_count=80)
    assert result["production_authorized"] is result["qualification_receipt_issued"] is False
    assert result["candidate_measurement"]["cpu_runtime_receipt"] == heldout.runtime
    assert "rankings_vectors" not in result


def test_cpu_heldout_runs_under_private_projection(heldout):
    before = deepcopy(heldout.config)
    result = heldout.run()
    assert result["success"] is True, result
    assert len(heldout.calls) == len(result["rankings_vectors"]) == 80
    assert len(heldout.owners) == len(heldout.acquisitions) == 1
    assert heldout.acquisitions[0][0] is heldout.scheduler
    assert heldout.acquisitions[0][1]["cpu_threads"] == 4
    assert heldout.owners[0].config["cpu_retrieval"]["embedding_batch_size"] == 8
    assert heldout.lease.lost.is_set()
    assert heldout.embedder._nomic_candidate_owner is None
    assert heldout.config == before
    assert result["production_authorized"] is False
    terminal = result["metadata"]["cpu_terminal_receipt"]
    assert terminal["request_count"] == 80 and terminal["cleanup_confirmed"] is True
    assert terminal["activation_allowed"] is False


@pytest.mark.parametrize("fault", ["generation", "drift", "lease", "files"])
def test_cpu_heldout_rejects_post_release_identity_change(heldout, fault):
    heldout.fault["value"] = fault
    result = heldout.run()
    assert result["success"] is False, result
    assert heldout.lease.lost.is_set()
    assert result["cleanup_confirmed"] is True
    assert "rankings_vectors" not in result and "metadata" not in result
    assert not result.get("operation_not_started") and not result.get("request_not_sent")
    assert not result.get("production_authorized", False)


@pytest.mark.parametrize("override", [
    {"measurement_model_dir": r"C:\AI\other"},
    {"measurement_url": "http://127.0.0.1:19006"},
])
def test_cpu_heldout_rejects_mismatched_target_before_admission(heldout, override):
    result = heldout.run(**override)
    assert result["success"] is False, result
    assert not heldout.acquisitions and not heldout.calls
