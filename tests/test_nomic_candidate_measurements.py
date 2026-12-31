from __future__ import annotations

import pytest

from local_ai_hub.nomic_candidate_measurements import (
    NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA, cpu_heldout_owner_identity,
    cpu_heldout_terminal_receipt, nomic_cpu_capability_fingerprint,
)


def _case():
    caps = {"arch": "amd64", "isa_features": ["avx2", "fma", "bmi2"],
            "logical_cores": 16, "physical_ram_bytes": 32 * (1024 ** 3),
            "runtime_manifest_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
            "model_sha256": "a6546bdf4e46288c93d79e6292bbdd8efa7ca87c242a8e60afa9cbacdc641471"}
    runtime = {"schema": "hub-nomic-cpu-runtime-receipt/1", "receipt_id": "runtime-1",
               "model_digest": caps["model_sha256"], "engine_sha256": "1" * 64,
               "build": "b1384000", "loaded_modules": [], "runtime_closure_sha256": "2" * 64,
               "runtime_manifest_sha256": "7" * 64,
               "runtime_roster_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
               "runtime_fingerprint": "3" * 64, "host_fingerprint": "4" * 64,
               "owner_pid": 42, "process_generation": "5" * 32,
               "launch_receipt_id": "launch-1", "capacity_lease_receipt_id": "lease-1",
               "cleanup_receipt_id": "cleanup-1", "backend": "llama_cpp", "device": "cpu",
               "cleanup_confirmed": True}
    process = (42, 123.0)
    owner_sha = cpu_heldout_owner_identity(runtime, process)
    requests = []
    for role in ("query", "document"):
        for language in ("cs", "en"):
            for _ in range(20):
                start = (len(requests) + 1) * 2_000_000
                duration = 0 if not requests else 1_000_000
                requests.append({"request_id": f"{len(requests) + 1:064x}", "role": role,
                                 "language": language, "input_sha256": f"{len(requests) + 101:064x}",
                                 "started_ns": start, "completed_ns": start + duration,
                                 "latency_ms": duration / 1e6,
                                 "owner_identity_sha256": owner_sha, "result_verified": True})
    args = {"run_id": "run-1", "dataset_sha256": "6" * 64, "runtime_receipt": runtime,
            "process_identity": process, "cpu_capabilities": caps,
            "cpu_capabilities_sha256": nomic_cpu_capability_fingerprint(caps),
            "measured_at": "2026-12-31T12:00:00+00:00",
            "valid_until": "2026-12-31T12:10:00+00:00", "now": "2026-12-31T12:01:00+00:00",
            "request_rows": requests, "preclose_peak_rss_bytes": 900_000_000,
            "retained_job_peak_bytes": 950_000_000,
            "cold_started_ns": 0, "ready_ns": 1, "terminal_ns": 200_000_000}
    return args


def test_cpu_receipt_accepts_zero_ms_and_rejects_requests_outside_owner_lifetime():
    args = _case()
    receipt = cpu_heldout_terminal_receipt(**args)
    assert receipt["requests"][0]["latency_ms"] == 0.0
    assert receipt["activation_allowed"] is False

    cases = (
        {"cold_started_ns": 2_500_000, "ready_ns": 2_600_000},  # first request predates cold start
        {"cold_started_ns": 0, "ready_ns": 3_500_000},  # first request predates ready
        {"terminal_ns": 2_500_000},  # later requests end after terminal
    )
    for changes in cases:
        with pytest.raises(ValueError):
            cpu_heldout_terminal_receipt(**(args | changes))


@pytest.mark.parametrize("field,value", [
    ("cold_started_ns", None), ("cold_started_ns", "0"),
    ("ready_ns", None), ("ready_ns", "1"),
    ("terminal_ns", None), ("terminal_ns", "200000000"),
])
def test_cpu_receipt_malformed_lifecycle_clock_is_value_error(field, value):
    with pytest.raises(ValueError):
        cpu_heldout_terminal_receipt(**(_case() | {field: value}))


def test_cpu_receipt_keeps_cuda_owner_out_of_cpu_contract():
    args = _case()
    args["runtime_receipt"] = {**args["runtime_receipt"], "device": "CUDA0"}
    with pytest.raises(ValueError, match="cpu_heldout_runtime_receipt_invalid"):
        cpu_heldout_terminal_receipt(**args)


@pytest.mark.parametrize("created", [10**400, float("inf"), float("nan"), True])
def test_cpu_owner_rejects_invalid_process_creation_time(created):
    args = _case()
    with pytest.raises(ValueError, match="cpu_heldout_process_identity_invalid"):
        cpu_heldout_owner_identity(args["runtime_receipt"], (42, created))
