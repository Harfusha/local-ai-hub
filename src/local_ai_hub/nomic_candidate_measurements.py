"""Non-activating Nomic CUDA owner measurement capture and review export.

A future owner hook must measure the exact retained Job and each real request,
then provide independently authenticated observation and terminal digests.
This module cannot observe the Job, authenticate a reviewer, issue capability
evidence, or turn a candidate runtime result into production authority.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from typing import Any

from .nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from .nomic_managed_preset import NOMIC_Q5_SHA256
from .nomic_managed_owner import NOMIC_CUDA_ENGINE_SHA256, NOMIC_CUDA_BUILD, NOMIC_OWNED_EXECUTION_PROTOCOL
from .nomic_retrieval_config import nomic_cuda_runtime_fingerprint
from .model_capability_matrix import EMBEDDING_RETRIEVAL_PURPOSES

# Existing exact stock CUDA reference roster, not a loaded-module observation.
RUNTIME_ROSTER_SHA = "edd94067afd63cc66a514c60c33b8d815b4f41f70e7eb96f7482d892bc966d96"
PEAK_BASIS = "retained_windows_job_peak_memory_used_bytes"
_OWNER_KEYS = ("model", "model_digest", "engine_sha256", "build_info", "device", "alias",
               "gpu_identity", "native_process_identity", "reservation_generation")
_OWNER_RECEIPT_KEYS = {*_OWNER_KEYS, "embedding_execution_protocol", "embedding_input_protocol",
                       "embedding_dimension", "embedding_normalized"}
_TERMINAL_FLAGS = ("owner_verified", "placement_confirmed", "runtime_closure_verified",
                   "source_final_verified", "job_root_terminal", "marker_cleaned",
                   "capacity_cas_released", "parent_released", "cleanup_verified")
_PLAN_KEYS = {"request_id", "role", "language", "input_sha256", "item_count"}
_REQUEST_KEYS = _PLAN_KEYS | {"query", "load_state", "started_ns", "completed_ns",
                              "owner_result_identity_sha256", "result_verified"}
_OBS_KEYS = {"schema", "run_id", "dataset_sha256", "host_fingerprint", "runtime_fingerprint",
             "owner_identity_sha256", "terminal_sha256", "resource_receipt_sha256",
             "cold_started_ns", "ready_ns", "terminal_ns", "peak_memory_bytes",
             "peak_memory_basis", "peak_observed_on_retained_job", "measured_at", "requests"}
_TERMINAL_KEYS = {"schema", "owner_identity_sha256", "runtime_manifest_sha256", "owner_trace_sha256",
                  "resource_receipt_sha256", "runtime_closure_receipt_sha256", "guard", *_TERMINAL_FLAGS}


class MeasurementHold(ValueError):
    """Missing or inconsistent actual candidate measurement; never an admission result."""


def _need(condition: bool, code: str) -> None:
    if not condition:
        raise MeasurementHold(code)


def canonical_digest(value: Any) -> str:
    try:
        raw = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"),
                         allow_nan=False).encode("ascii")
    except (TypeError, ValueError, OverflowError, UnicodeError) as exc:
        raise MeasurementHold("invalid_canonical_receipt") from exc
    return hashlib.sha256(raw).hexdigest()


def _hex(value: Any, width: int = 64) -> bool:
    return type(value) is str and len(value) == width and all(c in "0123456789abcdef" for c in value)


def _positive_int(value: Any) -> bool:
    return type(value) is int and value > 0


def _id(value: Any) -> bool:
    return type(value) is str and bool(re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", value))


def _ns(value: Any) -> bool:
    return type(value) is int and 0 <= value < 2**63


def _positive_number(value: Any) -> bool:
    try:
        return type(value) in (float, int) and math.isfinite(value) and value > 0
    except (OverflowError, TypeError):
        return False


def _time(value: Any) -> datetime:
    try:
        if type(value) is not str:
            raise ValueError
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError) as exc:
        raise MeasurementHold("measurement_timestamp_invalid") from exc


def _language(value: Any) -> bool:
    return (type(value) is str and bool(re.fullmatch(r"[a-z][a-z0-9-]{0,62}", value))
            and value not in {"auto", "default", "unknown", "unspecified", "none"})


def _plan(row: Any) -> bool:
    return (type(row) is dict and set(row) == _PLAN_KEYS and _hex(row["request_id"])
            and type(row["role"]) is str and row["role"] in EMBEDDING_RETRIEVAL_PURPOSES and _language(row["language"])
            and _hex(row["input_sha256"]) and type(row["item_count"]) is int
            and 1 <= row["item_count"] <= 64)


def owner_identity(owner_receipt: Any) -> dict[str, Any]:
    """Take the exact existing NomicManagedOwner._verify_loaded receipt."""
    _need(type(owner_receipt) is dict and set(owner_receipt) == _OWNER_RECEIPT_KEYS,
          "owner_receipt_missing")
    identity = {k: owner_receipt[k] for k in _OWNER_KEYS}
    process = identity["native_process_identity"]
    _need(identity["model"] == NOMIC_V2_MOE_MODEL and identity["model_digest"] == NOMIC_Q5_SHA256
          and identity["engine_sha256"] == NOMIC_CUDA_ENGINE_SHA256 and identity["device"] == "CUDA0"
          and type(identity["build_info"]) is str and 0 < len(identity["build_info"]) <= 512
          and NOMIC_CUDA_BUILD in identity["build_info"]
          and type(identity["alias"]) is str and 0 < len(identity["alias"]) <= 128
          and _hex(identity["gpu_identity"]) and _hex(identity["reservation_generation"], 32)
          and type(process) in (tuple, list) and len(process) == 2 and all(_positive_int(x) for x in process)
          and owner_receipt.get("embedding_execution_protocol") == NOMIC_OWNED_EXECUTION_PROTOCOL
          and owner_receipt.get("embedding_input_protocol") == nomic_input_protocol_id(256)
          and type(owner_receipt.get("embedding_dimension")) is int and owner_receipt["embedding_dimension"] == 256
          and owner_receipt.get("embedding_normalized") is True,
          "owner_receipt_identity")
    return identity


def observed_request_identity(plan: dict[str, Any], result: Any, owner_receipt: dict[str, Any],
                              *, query: bool, language: str) -> str:
    """Bind the actual in-session owner.embed result without exporting vectors."""
    _need(_plan(plan) and type(query) is bool and query is (plan["role"] == "query")
          and language == plan["language"], "request_plan_or_actual_role_invalid")
    identity = owner_identity(owner_receipt)
    _need(type(result) is dict and result.get("success") is True
          and all(result.get(k) == v for k, v in owner_receipt.items())
          and result.get("embedding_backend") == "llama_cpp" and result.get("embedding_device") == "cuda:0"
          and all(result.get(k, False) is False for k in ("outcome_unknown", "cleanup_unconfirmed",
                    "in_progress", "partial", "cancelled", "timed_out")), "owned_request_result_invalid")
    vectors = result.get("embeddings")
    def valid_vector(row):
        try:
            return (type(row) is list and len(row) == 256
                    and all(type(v) in (int, float) and math.isfinite(v) for v in row)
                    and abs(math.fsum(v * v for v in row) - 1.0) <= 1e-5)
        except (OverflowError, ValueError):
            return False
    _need(type(vectors) is list and len(vectors) == plan["item_count"] and all(map(valid_vector, vectors)),
          "owned_request_vectors_invalid")
    return canonical_digest({"owner_identity_sha256": canonical_digest(identity), "plan": plan,
                             "dimension": 256, "normalized": True, "query": query})


def collect_candidate_session(*, owner_receipt: dict[str, Any], planned_requests: list[dict[str, Any]],
                              observation: dict[str, Any] | None, terminal: dict[str, Any] | None,
                              expected_observation_sha256: str, expected_terminal_sha256: str,
                              expected_host_fingerprint: str, dataset_sha256: str, run_id: str,
                              started_at: str, valid_until: str, now: str) -> dict[str, Any]:
    """Accept ONLY already observed native timing/peak and independent terminal bytes.

    The actual caller must derive expected_host_fingerprint using the existing
    host_fingerprint(config['_hardware']) resolver. This is not a native hook.
    """
    _need(type(observation) is dict and set(observation) == _OBS_KEYS,
          "actual_owner_measurement_missing")
    _need(type(terminal) is dict and set(terminal) == _TERMINAL_KEYS,
          "actual_owner_terminal_missing")
    owner_hash = canonical_digest(owner_identity(owner_receipt))
    obs_sha = canonical_digest(observation)
    terminal_sha = canonical_digest(terminal)
    _need(_hex(expected_observation_sha256) and obs_sha == expected_observation_sha256
          and _hex(expected_terminal_sha256) and terminal_sha == expected_terminal_sha256,
          "independent_observation_digest_mismatch")
    _need(terminal["schema"] == "nomic_wide_stock_cuda_terminal_v1"
          and terminal["owner_identity_sha256"] == owner_hash
          and terminal["runtime_manifest_sha256"] == RUNTIME_ROSTER_SHA
          and all(_hex(terminal[k]) for k in ("owner_trace_sha256", "resource_receipt_sha256",
                                             "runtime_closure_receipt_sha256"))
          and all(terminal[k] is True for k in _TERMINAL_FLAGS)
          and type(terminal["guard"]) is list and not terminal["guard"], "owner_terminal_unconfirmed")
    runtime = nomic_cuda_runtime_fingerprint()
    _need(_hex(expected_host_fingerprint) and _hex(dataset_sha256) and _id(run_id)
          and observation["schema"] == "nomic_owned_candidate_measurement.v1"
          and observation["run_id"] == run_id and observation["dataset_sha256"] == dataset_sha256
          and observation["host_fingerprint"] == expected_host_fingerprint
          and observation["runtime_fingerprint"] == runtime
          and observation["owner_identity_sha256"] == owner_hash
          and observation["terminal_sha256"] == terminal_sha
          and observation["resource_receipt_sha256"] == terminal["resource_receipt_sha256"],
          "measurement_identity_mismatch")
    _need(_time(started_at) <= _time(observation["measured_at"]) <= _time(now) < _time(valid_until),
          "measurement_stale_or_future")
    cold, ready, end = (observation[k] for k in ("cold_started_ns", "ready_ns", "terminal_ns"))
    _need(all(_ns(v) for v in (cold, ready, end)) and cold < ready < end
          and _positive_int(observation["peak_memory_bytes"])
          and observation["peak_memory_basis"] == PEAK_BASIS
          and observation["peak_observed_on_retained_job"] is True, "actual_timing_or_peak_missing")
    _need(type(planned_requests) is list and 0 < len(planned_requests) <= 2048
          and all(_plan(p) for p in planned_requests)
          and len({p["request_id"] for p in planned_requests}) == len(planned_requests),
          "request_plan_invalid")
    rows = observation["requests"]
    _need(type(rows) is list and len(rows) == len(planned_requests), "request_measurement_count_mismatch")
    exported = []
    previous_end = None
    for i, (row, plan) in enumerate(zip(rows, planned_requests)):
        _need(type(row) is dict and set(row) == _REQUEST_KEYS
              and all(row[k] == plan[k] for k in _PLAN_KEYS), "request_measurement_binding")
        expected_result = canonical_digest({"owner_identity_sha256": owner_hash, "plan": plan,
                                           "dimension": 256, "normalized": True, "query": plan["role"] == "query"})
        begin, finish = row["started_ns"], row["completed_ns"]
        state = row["load_state"]
        _need(type(row["query"]) is bool and row["query"] is (plan["role"] == "query")
              and row["result_verified"] is True and row["owner_result_identity_sha256"] == expected_result
              and _ns(begin) and _ns(finish) and begin < finish <= end
              and (previous_end is None or begin >= previous_end)
              and ((state == "cold" and i == 0 and begin <= cold < ready <= finish)
                   or (state == "warm" and ready <= begin)), "request_timing_or_result_unconfirmed")
        previous_end = finish
        exported.append({**plan, "load_state": state, "total_ms": (finish - begin) / 1e6})
    return {"schema": "nomic_candidate_session_measurements.v1", "candidate_only": True,
            "qualification_receipt_issued": False, "activation_allowed": False,
            "run_id": run_id, "dataset_sha256": dataset_sha256, "host_fingerprint": expected_host_fingerprint,
            "runtime_fingerprint": runtime, "owner_identity_sha256": owner_hash,
            "observation_sha256": obs_sha, "terminal_sha256": terminal_sha,
            "measured_at": observation["measured_at"], "started_at": started_at, "valid_until": valid_until,
            "cold_load_ms": (ready - cold) / 1e6, "peak_memory_bytes": observation["peak_memory_bytes"],
            "peak_memory_basis": PEAK_BASIS, "requests": exported}


def _p95(values: list[float]) -> float:
    return sorted(values)[math.ceil(len(values) * 0.95) - 1]


def aggregate_candidate_measurements(packets: list[dict[str, Any]], *, languages: list[str],
                                     budgets: dict[str, Any], now: str) -> dict[str, Any]:
    """Revalidate the original bound observations, not caller-made summary rows."""
    _need(type(packets) is list and 0 < len(packets) <= 2048 and type(languages) is list
          and languages and all(_language(x) for x in languages)
          and len(set(languages)) == len(languages), "measurement_group_input")
    _need(type(budgets) is dict and set(budgets) == set(EMBEDDING_RETRIEVAL_PURPOSES)
          and all(type(budgets[role]) is dict and set(budgets[role]) == set(languages)
                  for role in EMBEDDING_RETRIEVAL_PURPOSES), "explicit_budgets_missing")
    packet_keys = {"owner_receipt", "planned_requests", "observation", "terminal",
                   "expected_observation_sha256", "expected_terminal_sha256",
                   "expected_host_fingerprint", "dataset_sha256", "run_id", "started_at", "valid_until"}
    _need(all(type(p) is dict and set(p) == packet_keys for p in packets), "session_packet_shape")
    sessions = [collect_candidate_session(**packet, now=now) for packet in packets]
    keys = ("run_id", "dataset_sha256", "host_fingerprint", "runtime_fingerprint", "started_at", "valid_until")
    common = {k: sessions[0][k] for k in keys}
    groups = {(r, lang): [] for r in EMBEDDING_RETRIEVAL_PURPOSES for lang in languages}
    owners, requests = set(), set()
    for s in sessions:
        owner = s["owner_identity_sha256"]
        _need(all(s[k] == v for k, v in common.items()) and owner not in owners, "session_invalid_or_replayed")
        owners.add(owner)
        for row in s["requests"]:
            _need(row["request_id"] not in requests and (row["role"], row["language"]) in groups,
                  "request_invalid_or_replayed")
            requests.add(row["request_id"])
            groups[(row["role"], row["language"])].append((s, row))
    reports = []
    for (role, language), rows in groups.items():
        budget = budgets[role][language]
        _need(type(budget) is dict and set(budget) == {"latency_budget_ms", "memory_budget_bytes"}
              and _positive_number(budget["latency_budget_ms"]) and _positive_int(budget["memory_budget_bytes"]),
              "explicit_budgets_missing")
        _need(len(rows) >= 20, "less_than_20_independent_requests")
        _need(len({row["input_sha256"] for _, row in rows}) == len(rows),
              "less_than_20_distinct_inputs")
        warm = [r["total_ms"] for _, r in rows if r["load_state"] == "warm"]
        cold = [r["total_ms"] for _, r in rows if r["load_state"] == "cold"]
        startup = _p95(list({s["owner_identity_sha256"]: s["cold_load_ms"] for s, _ in rows}.values()))
        p95 = _p95([r["total_ms"] for _, r in rows])
        peak = max(s["peak_memory_bytes"] for s, _ in rows)
        warm_p95 = _p95(warm) if warm else None
        cold_p95 = _p95(cold) if cold else None
        effective = max(p95, cold_p95 if cold_p95 is not None else p95,
                        (warm_p95 + startup) if warm_p95 is not None else p95)
        # The schema2 consumer has one load_state per row: warm gets separately
        # observed cold startup; do not relabel mixed rows as either state.
        draft = None
        subset, state = (warm, "warm") if len(warm) >= 20 else (cold, "cold")
        if (len(subset) >= 20 and effective <= budget["latency_budget_ms"]
                and peak <= budget["memory_budget_bytes"]):
            draft = {"model": NOMIC_V2_MOE_MODEL, "model_digest": NOMIC_Q5_SHA256,
                     "backend": "llama_cpp", "device": "cuda:0", "runtime_fingerprint": common["runtime_fingerprint"],
                     "host_fingerprint": common["host_fingerprint"], "dataset_hash": common["dataset_sha256"],
                     "purpose": EMBEDDING_RETRIEVAL_PURPOSES[role], "language": language,
                     "measured": True, "measurement_kind": "live", "valid_until": common["valid_until"],
                     "sample_count": len(subset), "load_state": state, "p95_total_ms": _p95(subset),
                     "peak_memory_bytes": peak, **budget}
            if state == "warm":
                draft["cold_load_p95_ms"] = startup
            # Deliberately omit qualification_receipt_id: cannot be selected by
            # existing schema2 resolver until independently reviewed evidence.
        reports.append({"role": role, "language": language, "independent_requests": len(rows),
                        "warm_requests": len(warm), "cold_requests": len(cold),
                        "all_request_p95_ms": p95, "warm_request_p95_ms": warm_p95,
                        "cold_request_p95_ms": cold_p95, "cold_load_p95_ms": startup,
                        "conservative_p95_ms": effective, "peak_memory_bytes": peak,
                        "peak_memory_basis": PEAK_BASIS,
                        "within_declared_budgets": effective <= budget["latency_budget_ms"]
                                                   and peak <= budget["memory_budget_bytes"],
                        "host_measurement_draft": draft})
    return {"schema": "nomic_candidate_measurement_review.v1", "candidate_only": True,
            "qualification_receipt_issued": False, "activation_allowed": False, **common,
            "groups": reports, "independent_review_required": True}
