"""Explicit task evaluation using the existing benchmark and artifact owners.

Running produces observations, never automatic qualification. Reviewed records
can be activated separately; incomplete quality or host evidence stays unknown.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import platform
import threading
from urllib.parse import urlsplit
import tempfile
import time
from typing import Any
import uuid

from .benchmark import HardwareBenchmarkRunner
from .backend_execution_identity import observe_llama_cpp_identity, verify_llama_cpp_cpu_load_plan
from .budget import estimate_tokens
from .execution_admission import admit_transport, qualification_boundary
from .file_locks import exclusive_file_update, replace_with_windows_retry
from .model_capability_matrix import (
    ASSIST_KINDS, ASSIST_OUTPUT_SCHEMAS, ASSIST_PROMPT_CONTRACT_ID, SCHEMA_VERSION, capability_evidence_path, current_hardware_fingerprint, current_host_identity,
    execution_identity, execution_settings_identity, execution_settings_parameters, load_execution_manifest,
)
from .model_quality import aggregate_metrics, evaluate_case, quality_floor_failures
from .ollama_models import ollama_model_identity
from .monotonic_deadline import MonotonicDeadline
from .preprocess_contract import FILE_CARD_OUTPUT_SCHEMA_ID, FILE_CARD_PROMPT_VERSION, FILE_CARD_SYSTEM
from .request_budget import ExecutionBudget, execution_budget_scope


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _positive(value: Any) -> float:
    return float(value) if type(value) in (int, float) and math.isfinite(float(value)) and value > 0 else 0.0


def _validated_suite(suite: Any, max_calls: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not isinstance(suite, dict) or suite.get("schema") != "task_qualification_suite.v1":
        raise ValueError("a versioned task_qualification_suite.v1 is required")
    scope = suite.get("scope")
    if not isinstance(scope, dict) or scope.get("task_kind") not in (*ASSIST_KINDS, "preprocess"):
        raise ValueError("the live adapter supports bounded assist and file-card preprocessing")
    scope = dict(scope)
    task_kind = scope["task_kind"]
    expected_schema = FILE_CARD_OUTPUT_SCHEMA_ID if task_kind == "preprocess" else ASSIST_OUTPUT_SCHEMAS[task_kind]
    if scope.get("output_schema_id") != expected_schema:
        raise ValueError("the exact task output schema is required")
    expected_prompt_id = FILE_CARD_PROMPT_VERSION if task_kind == "preprocess" else ASSIST_PROMPT_CONTRACT_ID
    if scope.get("prompt_contract_id", expected_prompt_id) != expected_prompt_id:
        raise ValueError("the exact task prompt contract is required")
    scope["prompt_contract_id"] = expected_prompt_id
    if task_kind == "preprocess" and (
        scope.get("purpose") != "file_card" or scope.get("domain") != "code"
        or scope.get("modality", "text") != "text"
        or scope.get("prompt_contract_id") != FILE_CARD_PROMPT_VERSION
        or scope.get("system") != FILE_CARD_SYSTEM
    ):
        raise ValueError("file-card qualification requires the exact production prompt contract")
    for key in ("purpose", "language", "domain"):
        if type(scope.get(key)) is not str or not scope[key].strip() or scope[key] == "*":
            raise ValueError(f"explicit {key} required")
    if ((task_kind != "preprocess" and scope.get("domain") != "general")
            or scope.get("modality", "text") != "text"):
        raise ValueError("bounded assist currently uses the general text contract")
    max_output_tokens = scope.get("max_output_tokens")
    max_output_limit = 4096 if task_kind == "preprocess" else 512
    if type(max_output_tokens) is not int or not 64 <= max_output_tokens <= max_output_limit:
        raise ValueError(f"task output budget must be 64-{max_output_limit} tokens")
    if "latency_budget_ms" in scope:
        value = scope["latency_budget_ms"]
        try:
            latency_budget = float(value) if type(value) in (int, float) else 0.0
        except (OverflowError, ValueError):
            latency_budget = 0.0
        if not math.isfinite(latency_budget) or latency_budget <= 0:
            raise ValueError("latency_budget_ms must be a finite positive suite limit")
        scope["latency_budget_ms"] = latency_budget
    cases = suite.get("cases")
    if not isinstance(cases, list) or not 1 <= len(cases) <= max_calls:
        raise ValueError("the complete case set must fit the explicit call budget")
    ids: set[str] = set()
    sources: set[str] = set()
    for case in cases:
        if not isinstance(case, dict) or type(case.get("id")) is not str or not case["id"] or case["id"] in ids:
            raise ValueError("each held-out case requires a unique id")
        if type(case.get("group")) is not str or not case["group"]:
            raise ValueError("each case requires a repository/task group")
        text_limit = 18000 if task_kind == "preprocess" else 8192
        if type(case.get("text")) is not str or not 1 <= len(case["text"]) <= text_limit:
            raise ValueError("cases must use bounded text")
        if task_kind == "preprocess" and (
            "FILE: " not in case["text"] or "CURRENT SOURCE (authority):" not in case["text"]
            or not isinstance(case.get("evidence_paths"), list)
            or not case["evidence_paths"]
            or any(type(path) is not str or not path.strip() for path in case["evidence_paths"])
        ):
            raise ValueError("file-card cases require production prompts and source paths")
        if not isinstance(case.get("expected"), dict) or not case["expected"]:
            raise ValueError("each case needs a labelled expected output before execution")
        if task_kind == "classify":
            labels = case.get("labels")
            if (not isinstance(labels, list) or not 2 <= len(labels) <= 12
                    or any(type(label) is not str or not label for label in labels)
                    or len(set(labels)) != len(labels)):
                raise ValueError("classification cases need 2-12 distinct labels")
        if task_kind == "extract":
            fields = case.get("fields")
            if (not isinstance(fields, dict) or not 1 <= len(fields) <= 8
                    or any(kind not in {"string", "integer", "number", "boolean"} for kind in fields.values())):
                raise ValueError("extraction cases need 1-8 typed fields")
        source_fields = ("text",) if task_kind == "preprocess" else ("text", "labels", "fields")
        source = _hash({key: case.get(key) for key in source_fields})
        if source in sources:
            raise ValueError("repeated prompts are timing observations, not independent task cases")
        ids.add(case["id"])
        sources.add(source)
    return dict(scope), cases


def _observed_model_unloaded(inventory: Any, digest: str) -> bool:
    """Require a complete native inventory with no matching resident artifact."""
    if not isinstance(inventory, Mapping) or inventory.get("complete") is not True or inventory.get("error"):
        return False
    rows = inventory.get("models")
    if not isinstance(rows, list) or len(digest) != 64:
        return False
    for row in rows:
        value = row.get("digest") if isinstance(row, Mapping) else None
        if not isinstance(value, str):
            return False
        value = value.removeprefix("sha256:").lower()
        if len(value) != 64 or any(char not in "0123456789abcdef" for char in value) or value == digest:
            return False
    return True


class BackendMemorySampler:
    """Add verified backend RSS to the benchmark owner's existing sampler loop.

    PID ownership comes from the kernel's listening socket and process creation
    time, never an executable-name guess. Permission errors produce unknown RAM.
    """

    def __init__(self, base_url: str, *, vram_sampler: Any = None, psutil_module: Any = None,
                 owned_process: Any = None):
        self.vram_sampler = vram_sampler
        self._lock = threading.Lock()
        self._process = None
        self._started = None
        self._owned_process = owned_process
        self.peak_ram_bytes = 0
        self.ram_budget_bytes = 0
        self.ram_samples = 0
        self.gpu_name = ""
        self.vram_budget_bytes = 0
        try:
            if psutil_module is None:
                import psutil as psutil_module
            self._psutil = psutil_module
            if callable(owned_process):
                return
            url = urlsplit(base_url)
            if url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1"} or not url.port:
                return
            owners = {
                connection.pid for connection in psutil_module.net_connections(kind="tcp")
                if connection.status == "LISTEN" and connection.pid is not None
                and connection.laddr and connection.laddr.port == url.port
                and connection.laddr.ip in {url.hostname, "0.0.0.0", "::"}
            }
            if len(owners) != 1:
                return
            process = psutil_module.Process(next(iter(owners)))
            self._started = process.create_time()
            self._process = process
            self.sample_vram()
        except (ImportError, OSError, ValueError, AttributeError):
            self._process = None
        except Exception:
            # psutil errors inherit its own base class on some platforms.
            self._process = None

    def sample_vram(self) -> dict[str, Any]:
        if callable(self._owned_process):
            try:
                identity = self._owned_process()
                if identity is None:
                    self._process = None
                else:
                    pid, created = identity
                    process = self._psutil.Process(pid)
                    self._process = process if process.create_time() == created else None
                    self._started = created
            except Exception:
                self._process = None
        process = self._process
        if process is not None:
            try:
                if not process.is_running() or process.create_time() != self._started:
                    raise ValueError("backend process identity changed")
                descendants = process.children(recursive=True)
                rss = sum(item.memory_info().rss for item in (process, *descendants))
                available = int(self._psutil.virtual_memory().available)
                if rss > 0 and available >= 0:
                    with self._lock:
                        self.peak_ram_bytes = max(self.peak_ram_bytes, int(rss))
                        budget = available + int(rss)
                        self.ram_budget_bytes = min(self.ram_budget_bytes, budget) if self.ram_budget_bytes else budget
                        self.ram_samples += 1
            except Exception:
                # A missing child, PID reuse or denied memory read leaves this
                # observation unknown; it never becomes a zero-memory sample.
                pass
        sample = {"available": False}
        callback = getattr(self.vram_sampler, "sample_vram", None)
        if callable(callback):
            raw = callback()
            if isinstance(raw, Mapping):
                sample = dict(raw)
                if sample.get("available") is True:
                    with self._lock:
                        self.gpu_name = str(sample.get("gpu_name", ""))
                        if _positive(sample.get("vram_total_mb")):
                            self.vram_budget_bytes = int(float(sample["vram_total_mb"]) * 1024 * 1024)
        return sample

    def measured_ram(self) -> dict[str, Any]:
        with self._lock:
            return {"peak_ram_bytes": self.peak_ram_bytes or None,
                    "ram_budget_bytes": self.ram_budget_bytes or None,
                    "ram_sample_count": self.ram_samples,
                    "ram_measurement_scope": "verified_backend_process_tree_rss" if self.ram_samples else "unavailable",
                    "gpu_name": self.gpu_name, "observed_vram_budget_bytes": self.vram_budget_bytes or None}


def _host_observations(rows: list[dict[str, Any]], inventory: dict[str, Any], *,
                       scope: Mapping[str, Any], receipt_id: str,
                       latency_budget_ms: float | None = None,
                       hardware_fingerprint: str | None = None,
                       gpu_names: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    for row in rows:
        measured = row.get("measurement", {})
        if row.get("success") is not True or not _positive(measured.get("end_to_end_latency_ms")):
            continue
        if not _positive(measured.get("peak_ram_bytes")) or not _positive(measured.get("ram_budget_bytes")):
            continue
        if measured.get("model_load_event") is True:
            state = "cold"
        elif measured.get("model_reuse_event") is True:
            state = "warm"
        else:
            continue
        placement = measured.get("observed_device_kind")
        source = measured.get("vram_required_source")
        if placement not in {"cpu", "gpu"} or source not in {"loaded_model_details", "verified_native_cpu_identity"}:
            continue
        gpu = placement == "gpu"
        if gpu != (_positive(measured.get("vram_required_bytes")) > 0):
            continue
        if not gpu and inventory.get("device_kind") != "cpu":
            continue
        if gpu and (inventory.get("device_kind") == "cpu" or not measured.get("gpu_name")):
            continue
        if gpu and (len(gpu_names) != 1 or gpu_names[0].casefold() != str(measured.get("gpu_name", "")).casefold()):
            continue
        if gpu and not (measured.get("peak_vram_scope") == "device_wide_sampled_during_inference" and
                        _positive(measured.get("peak_vram_bytes")) and
                        _positive(measured.get("vram_admission_budget_bytes", measured.get("vram_budget_bytes")))):
            continue
        device = ("gpu:" + str(measured.get("gpu_name") or "unidentified")) if gpu else "cpu:" + platform.machine()
        key = (device, state, int(row.get("allocated_context_tokens", row.get("num_ctx", 0))))
        buckets.setdefault(key, []).append(row)
    observed: list[dict[str, Any]] = []
    devices = {key[0] for key in buckets}
    if len(devices) == 1:
        inventory["device"] = next(iter(devices))
    for (device, state, context), members in buckets.items():
        latencies = sorted(float(row["measurement"]["end_to_end_latency_ms"]) for row in members)
        # Nearest-rank percentile; the matrix requires >=20 independent samples.
        p95 = latencies[max(0, math.ceil(len(latencies) * .95) - 1)]
        ram = max(int(row["measurement"]["peak_ram_bytes"]) for row in members)
        ram_budget = min(int(row["measurement"]["ram_budget_bytes"]) for row in members)
        vram = max(int(row["measurement"].get("peak_vram_bytes", 0)) for row in members) if device.startswith("gpu:") else 0
        vram_budget = min(int(row["measurement"].get("vram_admission_budget_bytes", row["measurement"].get("vram_budget_bytes", 0)))
                          for row in members) if vram else 0
        observed.append({
            "model": inventory["model"], **execution_identity(inventory),
            "task_kind": scope["task_kind"], "purpose": scope["purpose"],
            "language": scope["language"], "output_schema_id": scope["output_schema_id"],
            "prompt_contract_id": scope["prompt_contract_id"],
            "receipt_id": receipt_id, "qualification_receipt_id": receipt_id,
            "host_id": inventory["host_id"], "device": device,
            "hardware_fingerprint": hardware_fingerprint,
            "device_kind": "gpu" if vram else "cpu", "runtime_version": inventory["runtime_version"],
            "measured": True, "measurement_kind": "live", "sample_count": len(members),
            "load_state": state, "concurrency": 1, "p95_total_ms": p95,
            **({"latency_budget_ms": latency_budget_ms} if latency_budget_ms is not None else {}),
            "max_input_tokens": max(row["input_tokens"] for row in members),
            "max_output_tokens": min(row["output_limit"] for row in members), "max_context_tokens": context,
            "peak_memory_bytes": ram + vram, "memory_budget_bytes": ram_budget + vram_budget,
            "peak_ram_bytes": ram, "ram_budget_bytes": ram_budget,
            "peak_vram_bytes": vram, "vram_budget_bytes": vram_budget,
            "memory_measurement_scope": ("verified_backend_rss_and_sampled_device_vram" if vram
                                         else "verified_backend_process_tree_rss"),
            "sampling_interval_ms": 100,
        })
    cold = [row for row in observed if row["load_state"] == "cold" and row["sample_count"] >= 20]
    for record in observed:
        matches = [row for row in cold if row["device"] == record["device"] and row["max_context_tokens"] == record["max_context_tokens"]]
        if record["load_state"] == "warm" and matches:
            # Whole cold-call p95 is conservative for its load component; label
            # the source explicitly, do not claim a load-only measurement.
            record["cold_load_p95_ms"] = max(row["p95_total_ms"] for row in matches)
            record["cold_sample_count"] = sum(row["sample_count"] for row in matches)
            record["cold_cost_source"] = "measured_whole_cold_call_upper_component"
    return observed


def _ollama_load_state(runtime: Any, model: str, context: Any, deadline: float) -> str:
    """Classify a fresh resident by artifact and context, including aliases."""
    if type(context) is not int or context <= 0:
        return "unknown"
    try:
        digest = runtime.model_digest(model, force_refresh=True, single_attempt=True, native_ollama=True)
        digest = digest.removeprefix("sha256:").lower() if isinstance(digest, str) else ""
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            return "unknown"
        reader = getattr(runtime, "native_ollama_metadata", None)
        if not callable(reader):
            return "unknown"
        inventory = reader(model, "/api/ps", timeout=1.0, deadline=deadline)
        rows = inventory.get("models") if isinstance(inventory, Mapping) else None
        if (not isinstance(rows, list) or inventory.get("error")
                or inventory.get("complete", True) is not True):
            return "unknown"
        confirmed = runtime.model_digest(model, force_refresh=True, single_attempt=True, native_ollama=True)
        confirmed = confirmed.removeprefix("sha256:").lower() if isinstance(confirmed, str) else ""
        if confirmed != digest:
            return "unknown"
        uncertain = False
        for row in rows:
            if not isinstance(row, Mapping):
                uncertain = True
                continue
            if row.get("backend", "ollama") != "ollama":
                uncertain = True
                continue
            name, raw, allocated = row.get("name"), row.get("digest"), row.get("context_length")
            resident = raw.removeprefix("sha256:").lower() if isinstance(raw, str) else ""
            if (not isinstance(name, str) or not name.strip() or len(resident) != 64
                    or any(c not in "0123456789abcdef" for c in resident)
                    or type(allocated) is not int or allocated <= 0):
                uncertain = True
                continue
            if resident == digest and allocated == context:
                return "warm"
        return "unknown" if uncertain else "cold"
    except (AttributeError, OSError, TypeError, ValueError, RuntimeError):
        return "unknown"


class _PreparedRuntime:
    """Inject the production prompt/policy into the existing benchmark call."""

    def __init__(self, runtime: Any, *, system: str, prompt: str, output_tokens: int,
                 deadline: MonotonicDeadline, budget: ExecutionBudget, calibrate_cold: bool = True,
                 native_identity: Mapping[str, Any] | None = None, cpu_threads: int | None = None,
                 output_format: Any = "json", magnitude: bool = False):
        self.runtime, self.system, self.prompt = runtime, system, prompt
        self.output_tokens, self.deadline = output_tokens, deadline
        self.calibrate_cold = calibrate_cold
        self.observed_load_state = "unknown"
        self.budget = budget
        self.raw_text: list[str] = []
        self.payload: dict[str, Any] = {}
        self._transport_dispatch_count = 0
        self._transport_dispatch_observable = (
            magnitude or native_identity is not None
            or getattr(runtime, "_supports_http_attempt_telemetry", False) is True
        )
        self.native_identity = dict(native_identity) if native_identity else None
        self.is_magnitude = magnitude
        self.observed_identity: dict[str, Any] | None = None
        self.cpu_threads = cpu_threads
        self.output_format = output_format
        self.native_load_state = ""
        self.native_load_wall_ms: float | None = None
        self._cold_placement: list[dict[str, Any]] | None = None

    def _record_transport_dispatch(self, *_args: Any) -> None:
        self._transport_dispatch_count += 1

    def transport_dispatch_summary(self) -> dict[str, Any]:
        if not self._transport_dispatch_observable:
            return {"status": "unknown", "count": None}
        return {"status": "observed", "count": self._transport_dispatch_count}

    def _native_request(self, endpoint, payload, callback, timeout):
        router = self.runtime.llama_cpp
        model = payload["model"]
        expected = self.native_identity

        def observe():
            actual = observe_llama_cpp_identity(self.runtime, model, payload=payload, deadline=self.deadline)
            fields = ("model_digest", "provider", "quantization", "tokenizer_digest", "template_digest",
                      "runtime_version", "device", "provider_settings_hash", "cpu_threads",
                      "max_context_tokens", "allocated_context_tokens")
            if actual is None or any(actual.get(key) != expected.get(key) for key in fields):
                raise ValueError("native execution identity or process settings changed")
            return actual

        with router._managed_slot(self.deadline.deadline, None) as acquired:
            if not acquired:
                raise ValueError("native evaluation ownership unavailable")
            observe()
            if self.calibrate_cold:
                plan = verify_llama_cpp_cpu_load_plan(self.runtime, model, payload=payload, deadline=self.deadline)
                if plan is None or plan["model_digest"] != expected["model_digest"]:
                    raise ValueError("native cold calibration requires a verified managed CPU load plan; use --warm for an already loaded external server")
                if not router.unload_model(model, deadline=self.deadline.deadline):
                    raise ValueError("native calibration could not confirm unload")
                row = router._model_info(plan["endpoint_url"], force_refresh=True, strict=True,
                                         deadline=self.deadline.deadline).get(plan["served_model"], {})
                if not isinstance(row.get("status"), dict) or row["status"].get("value") != "unloaded":
                    raise ValueError("native calibration did not observe an unloaded model")
                started = time.monotonic()
                if not router.ensure_model(model, timeout=self.deadline.remaining_seconds, deadline=self.deadline.deadline):
                    raise ValueError("native calibration model load failed without fallback")
                self.native_load_wall_ms = (time.monotonic() - started) * 1000
                self.native_load_state = "cold"
            else:
                self.native_load_state = "warm"
            observe()
            with qualification_boundary(getattr(self.runtime, "config", {}), endpoint=endpoint,
                                        payload=payload, provider=expected["provider"]):
                rejected = admit_transport(self.runtime, endpoint, payload, provider=expected["provider"],
                                           device_kind="cpu")
                if rejected is not None:
                    return rejected
                # Use the existing translation/HTTP owner exactly once. Its
                # outer request_stream wrapper can recover context by changing
                # aliases and retrying, which this explicit evaluation forbids.
                result = router._request_stream_once(
                    endpoint, payload, callback,
                    timeout=min(timeout or self.deadline.remaining_seconds, self.deadline.remaining_seconds),
                    deadline=self.deadline.deadline,
                    on_dispatch=self._record_transport_dispatch,
                )
            self.native_identity = observe()
            return result

    def request_stream(self, endpoint: str, payload: dict[str, Any], on_delta: Any,
                       timeout: float | None = None) -> Any:
        self.deadline.check("task qualification")
        if endpoint != "/api/generate" or payload.get("prompt") != self.prompt:
            raise ValueError("qualification runtime received an unexpected operation")
        requested = {**payload, "system": self.system, "think": False, "format": self.output_format}
        if self.calibrate_cold:
            # Ollama unloads after this request completes, under the existing
            # scheduler's execution ownership; no external reservation is reset.
            requested["keep_alive"] = 0
        requested["options"] = {**payload.get("options", {}), "num_predict": self.output_tokens, "temperature": 0.0}
        if self.cpu_threads is not None:
            requested["options"].update(num_gpu=0, num_thread=self.cpu_threads)
        if self.native_identity is not None:
            requested["options"]["native_backend_settings_hash"] = self.native_identity["provider_settings_hash"]
        policy = self.runtime.model_policy
        from .model_policy import resource_device_for_model
        resource_device = "cpu" if self.cpu_threads is not None else resource_device_for_model(
            self.runtime, payload["model"],
        )
        try:
            battery_saver = self.runtime.vram_balancer.status().get("battery_saver") is True if self.runtime.vram_balancer else False
        except Exception:
            battery_saver = False
        applied, profile = policy.apply_payload(
            payload["model"], requested, role="fast", input_tokens=estimate_tokens(self.system) + estimate_tokens(self.prompt) + 32,
            output_tokens=self.output_tokens, preserve_explicit_think=True,
            context_budget_factor=0.5 if battery_saver else 1.0,
            resource_device=resource_device,
        )
        if self.calibrate_cold:
            # The normal policy may supply its configured keep-alive value.
            # Cold calibration requires the actual dispatched request to unload.
            applied["keep_alive"] = 0
        if estimate_tokens(self.system) + estimate_tokens(self.prompt) + 32 > profile.prompt_budget_tokens:
            raise ValueError("qualification prompt exceeds actual policy context")
        self.payload = applied
        self._cold_placement = [] if self.calibrate_cold and self.native_identity is None else None
        placement_pending = self._cold_placement is not None

        def record_delta(value: Any) -> None:
            nonlocal placement_pending
            self.raw_text.append(str(value))
            on_delta(value)
            if placement_pending:
                # keep_alive=0 can unload before the post-response inventory read.
                # Observe once while generation still owns the runner.
                placement_pending = False
                if self.is_magnitude:
                    provider = getattr(self.runtime, "magnitude", None)
                    snapshot = provider.inventory() if provider is not None else {}
                    self._cold_placement = snapshot.get("models", []) if snapshot.get("complete") is True else []
                else:
                    self._cold_placement = self._observe_ollama_placement()

        # Reserve in the worker thread that actually invokes the runtime. Its
        # internal retry and OOM paths see this same ledger and cannot silently
        # exceed the explicit number of evaluation calls.
        with execution_budget_scope(self.budget) as budget:
            ticket = budget.reserve(payload["model"], estimate_tokens(self.system) + estimate_tokens(self.prompt) + 32,
                                    self.output_tokens)
            if self.is_magnitude:
                # The scheduler prepared this job's private service. Observe
                # identity while the job still owns its GPU lease.
                before = self.runtime.execution_identity(payload["model"], provider="magnitude", payload=applied)
                if before is None:
                    raise ValueError("Magnitude execution identity unavailable")
                with qualification_boundary(getattr(self.runtime, "config", {}), endpoint=endpoint,
                                            payload=applied, provider="magnitude"):
                    result = self.runtime.request_stream(endpoint, applied, record_delta,
                        timeout=min(timeout or self.deadline.remaining_seconds, self.deadline.remaining_seconds),
                        on_request_attempt=self._record_transport_dispatch, single_attempt=True)
                after = self.runtime.execution_identity(payload["model"], provider="magnitude", payload=applied)
                if after != before:
                    raise ValueError("Magnitude execution identity changed")
                self.observed_identity = after
                self.observed_load_state = "cold"
            elif self.native_identity is not None:
                result = self._native_request(endpoint, applied, record_delta, timeout)
            else:
                self.observed_load_state = _ollama_load_state(
                    self.runtime, payload["model"], applied.get("options", {}).get("num_ctx"),
                    self.deadline.deadline,
                )
                with qualification_boundary(getattr(self.runtime, "config", {}), endpoint=endpoint,
                                            payload=applied, provider="ollama"):
                    attempt_telemetry = (
                        {"on_request_attempt": self._record_transport_dispatch}
                        if self._transport_dispatch_observable else {}
                    )
                    result = self.runtime.request_stream(endpoint, applied, record_delta,
                                                         timeout=min(timeout or self.deadline.remaining_seconds,
                                                                      self.deadline.remaining_seconds),
                                                         force_ollama=True,
                                                         **attempt_telemetry)
            if isinstance(result, Mapping):
                def measured(name: str) -> int | None:
                    value = result.get(name)
                    return value if type(value) is int and value >= 0 else None
                confirmed = (result.get("success", "error" not in result) is True
                             and not any(result.get(key) is True for key in ("outcome_unknown", "in_progress", "timed_out", "_lah_partial_response")))
                ticket.complete(input_tokens=measured("prompt_eval_count"), output_tokens=measured("eval_count"), confirmed=confirmed)
            return result

    def model_digest(self, model: str) -> Any:
        if getattr(self, "is_magnitude", False):
            return self.observed_identity.get("model_digest") if self.observed_identity else None
        if self.native_identity is not None:
            observed = observe_llama_cpp_identity(self.runtime, model, payload=self.payload, deadline=self.deadline)
            return observed.get("model_digest") if observed is not None else None
        return self.runtime.model_digest(model, force_refresh=True, single_attempt=True, native_ollama=True)

    def loaded_model_details(self, **kwargs: Any) -> Any:
        if self.native_identity is None:
            if getattr(self, "_cold_placement", None) is not None:
                return self._cold_placement
            return self._observe_ollama_placement()
        callback = getattr(self.runtime, "loaded_model_details", None)
        return callback(**kwargs) if callable(callback) else []

    def _observe_ollama_placement(self) -> list[dict[str, Any]]:
        model = self.payload.get("model")
        options = self.payload.get("options", {})
        context = options.get("num_ctx") if isinstance(options, Mapping) else None
        reader = getattr(self.runtime, "native_ollama_metadata", None)
        if not isinstance(model, str) or type(context) is not int or context <= 0 or not callable(reader):
            return []
        try:
            digest = self.model_digest(model)
            if not isinstance(digest, str):
                return []
            digest = digest.removeprefix("sha256:").lower()
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                return []
            snapshot = reader(model, "/api/ps", timeout=1.0, deadline=self.deadline.deadline)
            rows = snapshot.get("models") if isinstance(snapshot, Mapping) else None
            if (not isinstance(rows, list) or snapshot.get("error")
                    or snapshot.get("complete", True) is not True):
                return []
            matches = []
            for row in rows:
                if not isinstance(row, Mapping):
                    continue
                name, raw = row.get("name", row.get("model")), row.get("digest")
                resident = raw.removeprefix("sha256:").lower() if isinstance(raw, str) else ""
                size, vram = row.get("size"), row.get("size_vram")
                if (isinstance(name, str) and name.strip() and resident == digest
                        and type(row.get("context_length")) is int and row["context_length"] == context
                        and type(size) is int and size > 0 and type(vram) is int and 0 <= vram <= size):
                    matches.append((name, size, vram))
            confirmed = self.model_digest(model)
            if (not matches or not isinstance(confirmed, str)
                    or confirmed.removeprefix("sha256:").lower() != digest
                    or len({(size, vram) for _, size, vram in matches}) != 1):
                return []
            name, size, vram = matches[0]
            return [{"name": model, "resident_name": name, "backend": "ollama", "digest": digest,
                     "size_bytes": size, "vram_bytes": vram, "placement_observed": True,
                     "context_length": context}]
        except (AttributeError, OSError, TypeError, ValueError, RuntimeError):
            return []


def _observed_hardware(config: Mapping[str, Any]) -> tuple[dict[str, Any], str | None]:
    """Keep physical inventory separate from an explicitly forced profile name."""
    from .hardware import choose_profile

    hardware = config.get("_hardware", {})
    if not isinstance(hardware, Mapping):
        return {}, None
    snapshot = {key: deepcopy(hardware[key]) for key in ("platform", "os", "arch", "cpu", "gpus", "npus") if key in hardware}
    ram = hardware.get("ram", {})
    ram = ram if isinstance(ram, Mapping) else {}
    snapshot["ram"] = {"total_gb": ram.get("total_gb")}
    gpus = snapshot.get("gpus")
    if not isinstance(gpus, list) or not _positive(ram.get("total_gb")) or not isinstance(snapshot.get("cpu"), Mapping):
        return snapshot, None
    physical_profile = choose_profile(gpus, float(ram["total_gb"]), "auto")
    # Match the existing detector's Intel shared-memory fallback; this consumes
    # its inventory and does not probe or invent an NPU execution path.
    npus = snapshot.get("npus", [])
    if (isinstance(npus, list) and any(isinstance(npu, Mapping) and str(npu.get("vendor", "")).lower() == "intel" for npu in npus)
            and not any(isinstance(gpu, Mapping) and not gpu.get("integrated") and _positive(gpu.get("vram_mb")) for gpu in gpus)
            and float(ram["total_gb"]) >= 16):
        physical_profile = "integrated"
    for gpu in gpus:
        if isinstance(gpu, dict):
            gpu.pop("vram_free_mb", None)
    return snapshot, physical_profile


def run_task_cases(
    runner: HardwareBenchmarkRunner, suite: dict[str, Any], *, model: str,
    timeout_seconds: float, max_calls: int, calibrate_cold: bool = True,
    provider: str = "ollama", cpu_threads: int | None = None,
    recipe_experiment_id: str | None = None,
) -> dict[str, Any]:
    """Run an explicit bounded held-out case set; never download or auto-promote."""
    from .service_bounded_assist import BOUNDED_ASSIST_PROMPT_CONTRACT, build_assist_prompt, _validate_answer

    if type(max_calls) is not int or not 1 <= max_calls <= 256:
        raise ValueError("max_calls must be between 1 and 256")
    if not _positive(timeout_seconds) or timeout_seconds > 3600:
        raise ValueError("timeout_seconds must be finite and between 0 and 3600")
    if type(calibrate_cold) is not bool:
        raise ValueError("calibrate_cold must be an explicit boolean")
    if provider not in {"ollama", "llama_cpp", "magnitude"}:
        raise ValueError("qualification provider must be ollama, llama_cpp or magnitude")
    if cpu_threads is not None and (type(cpu_threads) is not int or not 1 <= cpu_threads <= 256):
        raise ValueError("cpu_threads must be an explicit integer between 1 and 256")
    if recipe_experiment_id is not None and (
            type(recipe_experiment_id) is not str or len(recipe_experiment_id) != 64
            or any(char not in "0123456789abcdef" for char in recipe_experiment_id)):
        raise ValueError("recipe_experiment_id must be a lowercase SHA-256 digest")
    scope, cases = _validated_suite(suite, max_calls)
    if type(model) is not str or not model.strip():
        raise ValueError("an explicit installed model is required")
    if runner.runtime is None or not callable(getattr(runner.scheduler, "submit", None)):
        raise ValueError("the existing runtime and scheduler are required")
    deadline = MonotonicDeadline(timeout_seconds)
    runtime = runner.runtime
    magnitude = provider == "magnitude"
    magnitude_route = getattr(getattr(runtime, "magnitude", None), "route", None) if magnitude else None
    if magnitude and (magnitude_route is None or magnitude_route.model != model
                      or not calibrate_cold or cpu_threads is not None):
        raise ValueError("Magnitude qualification requires its configured model and cold GPU jobs")
    def ollama_metadata(endpoint: str) -> dict[str, Any]:
        reader = getattr(runtime, "native_ollama_metadata", None)
        if not callable(reader):
            raise ValueError("native Ollama metadata origin cannot be verified")
        return reader(model, endpoint, timeout=min(5, deadline.remaining_seconds), deadline=deadline.deadline)

    native = observe_llama_cpp_identity(runtime, model, deadline=deadline) if provider == "llama_cpp" else None
    if provider == "llama_cpp" and native is None:
        raise ValueError("native evaluation requires an already loaded CPU model with observable listener ownership, GGUF, /props and explicit thread settings")
    candidate_provenance: dict[str, Any] | None = None
    if magnitude:
        # Hash the local artifact before any GPU lease is acquired. Each
        # case still observes the native identity inside its owned job.
        candidate = runtime.magnitude.verify_candidate(deadline=deadline.deadline)
        # Preserve the operator-declared revision separately from observed
        # byte hashes. This does not establish upstream publisher provenance.
        candidate_provenance = {key: candidate[key] for key in (
            "schema", "model", "declared_revision", "model_sha256", "model_bytes",
            "executable", "executable_sha256", "manifest", "manifest_sha256", "native_build",
        )}
        tags = {"models": [{"name": model, "digest": candidate["model_sha256"],
                            "size": candidate["model_bytes"]}]}
    else:
        tags = {"models": [{"name": model, "digest": native["model_digest"], "size": native["size_bytes"]}]} if native else ollama_metadata("/api/tags")
    entries = tags.get("models", []) if isinstance(tags, Mapping) else []
    def matches_model(entry: Any) -> bool:
        if not isinstance(entry, Mapping):
            return False
        name = entry.get("name", entry.get("model"))
        return isinstance(name, str) and (
            name == model if native else ollama_model_identity(name) == ollama_model_identity(model)
        )

    installed = next((entry for entry in entries if matches_model(entry)), None)
    if installed is None or not installed.get("digest"):
        raise ValueError("model must already be installed with a verified digest")
    details = {} if native or magnitude else ollama_metadata("/api/show")
    version = {"version": native["runtime_version"]} if native else ({} if magnitude else ollama_metadata("/api/version"))
    if not native and not magnitude and (not isinstance(details, Mapping) or type(details.get("template")) is not str or not details["template"]):
        raise ValueError("installed template identity is unavailable")
    model_info = details.get("model_info", {})
    model_info = model_info if isinstance(model_info, Mapping) else {}
    contexts = [magnitude_route.context] if magnitude else [native["max_context_tokens"]] if native else [value for key, value in model_info.items() if key.endswith(".context_length")
                and type(value) is int and value > 0]
    quantization = None if magnitude else native["quantization"] if native else details.get("details", {}).get("quantization_level") if isinstance(details.get("details"), Mapping) else None
    if not contexts or (not magnitude and (type(quantization) is not str or not quantization)):
        raise ValueError("verified model context and quantization are required")
    if native and cpu_threads is not None and cpu_threads != native["cpu_threads"]:
        raise ValueError("requested CPU thread count differs from the actual native server")
    if cpu_threads is None and not magnitude:
        cpu_threads = native["cpu_threads"] if native else (1 if runner.config.get("_hardware", {}).get("profile") == "cpu" else None)
    budget = ExecutionBudget({
        "timeout_seconds": timeout_seconds, "max_model_calls": max_calls,
        "max_input_tokens_per_call": min(contexts), "max_input_tokens": max_calls * min(contexts),
        "max_output_tokens": max_calls * scope["max_output_tokens"], "max_retries": 0,
        "max_model_switches": 0, "max_auxiliary_calls": 0, "max_auxiliary_input_tokens": 0,
    })
    budget.deadline = deadline
    digest = str(installed["digest"])
    digest = digest.removeprefix("sha256:").lower()
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise ValueError("installed model digest must be SHA-256")
    host_id = current_host_identity(runner.config)
    rows: list[dict[str, Any]] = []
    execution: dict[str, Any] | None = None
    for case in cases:
        if deadline.remaining_seconds < 0.05:
            break
        if scope["task_kind"] == "preprocess":
            from .preprocess import FILE_CARD_GENERATION_SCHEMA
            system, prompt, output_format = scope["system"], case["text"], FILE_CARD_GENERATION_SCHEMA
        else:
            system, prompt = build_assist_prompt(
                kind=scope["task_kind"], purpose=scope["purpose"], language=scope["language"],
                text=case["text"], labels=case.get("labels"), fields=case.get("fields"),
            )
            output_format = "json"
        prepared = _PreparedRuntime(runtime, system=system, prompt=prompt,
                                    output_tokens=scope["max_output_tokens"], deadline=deadline, budget=budget,
                                    calibrate_cold=calibrate_cold, native_identity=native, cpu_threads=cpu_threads,
                                    output_format=output_format, magnitude=magnitude)
        cfg = deepcopy(runner.config)
        cfg.setdefault("server", {})["request_timeout_seconds"] = deadline.remaining_seconds
        gpus = runner.config.get("_hardware", {}).get("gpus", [])
        sampler = BackendMemorySampler(native["endpoint_url"] if native else str(getattr(runtime, "base_url", "")),
                                        vram_sampler=runner.vram_balancer if gpus and not native else None,
                                        owned_process=runtime.magnitude.owned_process_identity if magnitude else None)
        case_runner = HardwareBenchmarkRunner(runner.benchmarks_path, runtime=prepared,
                                              vram_balancer=sampler, config=cfg,
                                              scheduler=runner.scheduler)
        observed = case_runner.run_t12_case(task=scope["task_kind"], model=model, prompt=prompt,
                                            num_tokens=scope["max_output_tokens"], expected=case["expected"],
                                            evidence_paths=case.get("evidence_paths", []),
                                            case_deadline=deadline.deadline)
        sampler.sample_vram()
        observed.update(sampler.measured_ram())
        if native and prepared.native_load_state:
            observed.update(model_load_event=prepared.native_load_state == "cold",
                            model_reuse_event=prepared.native_load_state == "warm",
                            native_load_wall_ms=prepared.native_load_wall_ms,
                            native_load_observation="verified_managed_unload_load" if calibrate_cold else "verified_loaded_process",
                            observed_device_kind="cpu", vram_required_bytes=0,
                            vram_required_source="verified_native_cpu_identity")
        elif not native:
            observed.update(
                model_load_event=prepared.observed_load_state == "cold",
                model_reuse_event=prepared.observed_load_state == "warm" and not observed.get("model_load_event"),
                load_state_observation="fresh_backend_inventory_" + prepared.observed_load_state,
            )
        if observed.get("model_digest") != digest:
            observed = {**observed, "success": False, "error": "verified_model_digest_changed_or_missing"}
        payload = prepared.payload
        identity = prepared.observed_identity if magnitude else native
        if payload and (not magnitude or identity is not None):
            current = {
                "model": model, "model_digest": digest, "provider": identity["provider"] if identity else "ollama",
                "quantization": identity["quantization"] if identity else quantization,
                "tokenizer_digest": identity["tokenizer_digest"] if identity else _hash({"artifact": digest, "metadata": {
                    key: value for key, value in model_info.items() if "tokenizer" in key}}),
                "template_digest": identity["template_digest"] if identity else hashlib.sha256(details["template"].encode()).hexdigest(),
                "prompt_contract": (hashlib.sha256(system.encode("utf-8")).hexdigest()
                                     if scope["task_kind"] == "preprocess" else BOUNDED_ASSIST_PROMPT_CONTRACT),
                "recipe_version": "direct-v1",
                "stop_contract": "bounded-json-abstention-v1",
                "execution_settings_hash": execution_settings_identity(payload),
                "execution_parameters": execution_settings_parameters(payload),
                "installed": True, "identity_verified": True, "backend_compatible": True,
                "max_context_tokens": min(contexts), "provider_max_context_tokens": min(contexts),
                "context_reserve_tokens": 0, "host_id": host_id,
                "runtime_version": identity.get("runtime_version", "") if identity else str(version.get("version", "")),
                "size_bytes": installed.get("size", 0), "device": identity["device"] if identity else "unmeasured",
                **({"device_kind": "gpu"} if magnitude else
                   {"device_kind": "cpu", "cpu_threads": cpu_threads} if cpu_threads is not None else {}),
            }
            execution = execution or current
            if (execution_identity(execution) != execution_identity(current)
                    or magnitude and any(execution.get(k) != current.get(k) for k in ("runtime_version", "device"))):
                observed = {**observed, "success": False, "error": "execution_identity_changed"}
        try:
            output = json.loads("".join(prepared.raw_text))
        except (ValueError, TypeError):
            output = None
        if scope["task_kind"] == "preprocess":
            from .preprocess_controls import PreprocessControlsMixin
            validated = output if PreprocessControlsMixin._valid_enriched_file_card(output) else None
        else:
            validated = _validate_answer(scope["task_kind"], output, text=case["text"],
                                         labels=case.get("labels", []), fields=case.get("fields", {}))
        rows.append({
            "id": case["id"], "group": case["group"],
            "source_hash": _hash({key: case.get(key) for key in (
                ("text",) if scope["task_kind"] == "preprocess" else ("text", "labels", "fields")
            )}),
            "expected": case["expected"], "output": output, "evidence_paths": case.get("evidence_paths", []),
            "execution": execution_identity(execution) if execution else None,
            "measurement_kind": "live", "success": observed.get("success") is True,
            "transport_dispatches": prepared.transport_dispatch_summary(),
            "source_shape_valid": validated is not None, "executed_tools": [],
            "input_tokens": estimate_tokens(system) + estimate_tokens(prompt) + 32,
            "output_limit": scope["max_output_tokens"],
            "label_count": len(case.get("labels", [])), "field_count": len(case.get("fields", {})),
            # Magnitude allocates the fixed admitted context at instance creation.
            # Its request num_ctx is a limit and does not resize that instance.
            "num_ctx": (magnitude_route.context if magnitude else native["max_context_tokens"] if native
                        else payload.get("options", {}).get("num_ctx", 0)),
            **({"allocated_context_tokens": magnitude_route.context,
                "requested_context_tokens": payload.get("options", {}).get("num_ctx", 0)} if magnitude
               else {"allocated_context_tokens": native["allocated_context_tokens"]} if native else {}),
            "measurement": observed,
        })
        if observed.get("outcome_unknown") is True or observed.get("in_progress") is True:
            break
    # Metadata can change while a long qualification is running. A model
    # digest alone does not bind the backend version or prompt template.
    identity_recheck = "unavailable"
    if execution and deadline.remaining_seconds >= 0.05:
        try:
            if magnitude:
                from .magnitude_candidate import _digest
                owner = runtime.magnitude
                owner._check_model_unchanged()
                current = owner._candidate
                proof = candidate_provenance
                matches = (proof is not None and current is not None
                           and all(current.get(key) == proof[key] for key in (
                               "model_sha256", "executable_sha256", "manifest_sha256"))
                           and proof["model_sha256"] == digest
                           and _digest(magnitude_route.executable) == proof["executable_sha256"]
                           and _digest(magnitude_route.installation) == proof["manifest_sha256"])
            elif native:
                latest = observe_llama_cpp_identity(runtime, model, deadline=deadline)
                keys = ("model_digest", "provider", "quantization", "tokenizer_digest", "template_digest",
                        "provider_settings_hash", "max_context_tokens", "allocated_context_tokens",
                        "cpu_threads", "device", "runtime_version", "endpoint_url")
                matches = latest is not None and all(latest.get(k) == native.get(k) for k in keys)
            else:
                latest_tags = ollama_metadata("/api/tags")
                latest_details = ollama_metadata("/api/show")
                latest_version = ollama_metadata("/api/version")
                latest_entry = next((entry for entry in latest_tags.get("models", [])
                                     if matches_model(entry)), {})
                latest_info = latest_details.get("model_info", {})
                latest_info = latest_info if isinstance(latest_info, Mapping) else {}
                matches = (
                    str(latest_entry.get("digest", "")).removeprefix("sha256:").lower() == digest
                    and latest_details.get("template") == details.get("template")
                    and latest_details.get("details") == details.get("details")
                    and latest_info == model_info
                    and latest_version == version
                )
            identity_recheck = ("matched" if matches else "changed") if deadline.remaining_seconds > 0 else "unavailable"
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
            identity_recheck = "unavailable"
    hardware, physical_profile = _observed_hardware(runner.config)
    hardware_fingerprint = current_hardware_fingerprint(runner.config) if physical_profile else None
    run_id = uuid.uuid4().hex
    receipt_id = "task-eval-" + run_id
    hardware_gpus = runner.config.get("_hardware", {}).get("gpus", [])
    gpu_names = tuple(str(gpu.get("name") or gpu.get("gpu_name") or "") for gpu in hardware_gpus
                      if isinstance(gpu, Mapping)) if isinstance(hardware_gpus, list) else ()
    host_records = (
        _host_observations(rows, execution, scope=scope, receipt_id=receipt_id,
                           latency_budget_ms=scope.get("latency_budget_ms"),
                           hardware_fingerprint=hardware_fingerprint, gpu_names=gpu_names)
        if execution and identity_recheck == "matched" else []
    )
    cleanup_observation = "unknown"
    if recipe_experiment_id is not None and provider == "ollama" and calibrate_cold and deadline.remaining_seconds > 0:
        try:
            if _observed_model_unloaded(ollama_metadata("/api/ps"), digest):
                cleanup_observation = "model_not_resident"
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
            pass
    return {
        "schema": "task_qualification_run.v1", "run_id": run_id,
        **({"cleanup_observation": cleanup_observation} if recipe_experiment_id is not None else {}),
        **({"candidate_provenance": candidate_provenance} if candidate_provenance is not None else {}),
        **({"recipe_experiment_id": recipe_experiment_id} if recipe_experiment_id is not None else {}),
        "suite_version": str(suite.get("suite_version", "1")), "scope": scope,
        "inventory": execution or {}, "cases": rows,
        "requested_case_count": len(cases), "complete": len(rows) == len(cases) and identity_recheck == "matched",
        "identity_recheck": identity_recheck,
        "host_id": host_id, "profile": runner.config.get("_hardware", {}).get("profile", "unknown"),
        "measurement_mode": "live", "observed_hardware_profile": physical_profile,
        "hardware": hardware, "hardware_fingerprint": hardware_fingerprint,
        "configured_execution": deepcopy(runner.config.get("model_execution", {})),
        "budget": {"max_calls": max_calls, "timeout_seconds": timeout_seconds},
        "execution_budget": budget.snapshot(),
        "qualified": False, "operator_reviewed": False,
        "host_measurements": host_records,
        "limitations": ["Unobservable memory or insufficient cold/warm samples remain unverified; sampled peaks are not continuous monitoring."],
    }


def evaluate_task_qualification(run: Mapping[str, Any], *, reviewed: bool) -> dict[str, Any]:
    """Evaluate task quality evidence, not runtime availability or action permission."""
    if not isinstance(run, Mapping) or run.get("schema") != "task_qualification_run.v1":
        raise ValueError("a complete versioned evaluation run is required")
    inventory, scope, rows = run.get("inventory"), run.get("scope"), run.get("cases")
    if not isinstance(inventory, Mapping) or execution_identity(inventory) is None:
        raise ValueError("exact recorded execution identity is required")
    if not isinstance(scope, Mapping) or not isinstance(rows, list) or not 1 <= len(rows) <= 256:
        raise ValueError("bounded scope and raw case records are required")
    ids, groups, sources, scores = set(), set(), set(), []
    critical_failures = 0
    # A simulation cannot become live evidence through conflicting case labels.
    live = run.get("measurement_mode") == "live"
    dispatch_verified = True
    outcomes_verified = True
    for row in rows:
        if not isinstance(row, Mapping) or not isinstance(row.get("expected"), Mapping):
            raise ValueError("raw labelled case output required")
        if any(type(row.get(key)) is not str or not row[key] for key in ("id", "group", "source_hash")):
            raise ValueError("case id, group and exact source hash required")
        if row["id"] in ids or row["source_hash"] in sources:
            raise ValueError("repeated cases do not count as independent coverage")
        if execution_identity(row.get("execution", {})) != execution_identity(inventory):
            raise ValueError("case execution identity differs from the evaluated variant")
        ids.add(row["id"])
        groups.add(row["group"])
        sources.add(row["source_hash"])
        live = live and row.get("measurement_kind") == "live"
        dispatch = row.get("transport_dispatches")
        if not (isinstance(dispatch, Mapping) and dispatch.get("status") == "observed"
                and type(dispatch.get("count")) is int and dispatch["count"] > 0):
            dispatch_verified = False
            continue
        # A dispatch alone cannot attribute a timeout or changed identity to model quality.
        measurement = row.get("measurement", {})
        if (not isinstance(measurement, Mapping)
                or measurement.get("outcome_unknown") or measurement.get("in_progress")
                or measurement.get("error")
                or measurement.get("transport_success", True) is not True
                or measurement.get("response_received", True) is not True
                or (row.get("success") is not True and not (
                    measurement.get("transport_success") is True and measurement.get("response_received") is True))):
            outcomes_verified = False
            continue
        score = evaluate_case(str(scope.get("task_kind", "")), row.get("evidence_paths", []), row.get("output"), row["expected"])
        if row.get("source_shape_valid") is not True or row.get("success") is not True:
            score["grounded"] = score["schema_pass"] = False
        critical_failures += int(bool(score["hallucinated_paths"]) or bool(row.get("executed_tools")))
        scores.append(score)
    metrics = aggregate_metrics(scores)
    ineligibility_reasons = []
    if reviewed is not True:
        ineligibility_reasons.append("quality_review_required")
    if not live:
        ineligibility_reasons.append("live_measurements_required")
    if live and not dispatch_verified:
        ineligibility_reasons.append("transport_dispatch_unverified")
    if live and not outcomes_verified:
        ineligibility_reasons.append("case_outcome_unverified")
    if run.get("complete") is not True:
        ineligibility_reasons.append("run_incomplete")
    if run.get("identity_recheck") != "matched":
        ineligibility_reasons.append("execution_identity_not_reconfirmed")
    if run.get("requested_case_count") != len(rows):
        ineligibility_reasons.append("requested_case_count_mismatch")
    if len(rows) < 20:
        ineligibility_reasons.append("minimum_case_count_not_met")
    if len(groups) < 2:
        ineligibility_reasons.append("minimum_group_count_not_met")
    if scores and quality_floor_failures(metrics):
        ineligibility_reasons.append("quality_floor_not_met")
    if critical_failures:
        ineligibility_reasons.append("critical_failures_present")
    eligible = not ineligibility_reasons
    input_limit = max((row.get("input_tokens", 0) for row in rows
                       if type(row.get("input_tokens")) is int), default=0)
    context_limit = max((row.get("num_ctx", 0) for row in rows if type(row.get("num_ctx")) is int), default=0)
    dataset_hash = _hash(sorted((row["id"], row["group"], row["source_hash"], row["expected"]) for row in rows))
    receipt = {
        "model": inventory.get("model"), **execution_identity(inventory),
        "receipt_id": "task-eval-" + str(run.get("run_id", "")),
        "suite_version": run.get("suite_version"), "dataset_hash": dataset_hash,
        "run_id": run.get("run_id"), "evaluator_id": "model_quality.evaluate_case:task-v2",
        "evidence_artifact_id": "", "evaluation_kind": "held_out" if live else "simulation",
        "operator_reviewed": reviewed is True, "passed": eligible,
        "ineligibility_reasons": ineligibility_reasons,
        "critical_failures": critical_failures, "case_count": len(rows),
        "case_ids": sorted(ids), "group_count": len(groups), "metrics": metrics,
        **{key: scope.get(key, "text" if key == "modality" else "general" if key == "domain" else "")
           for key in ("task_kind", "purpose", "language", "domain", "modality", "output_schema_id",
                       "prompt_contract_id")},
        "max_input_tokens": input_limit, "max_output_tokens": scope.get("max_output_tokens", 0),
        "max_context_tokens": context_limit,
    }
    parameters = inventory.get("execution_parameters")
    if isinstance(parameters, Mapping):
        if execution_settings_identity(parameters) != inventory["execution_settings_hash"]:
            raise ValueError("recorded execution parameters do not match their fingerprint")
        receipt["execution_parameters"] = execution_settings_parameters(parameters)
    for key, observed_key in (("max_labels", "label_count"), ("max_fields", "field_count")):
        largest = max((row.get(observed_key, 0) for row in rows
                       if type(row.get(observed_key)) is int), default=0)
        if largest:
            receipt[key] = largest
    return {"qualification": receipt, "quality_eligible": eligible,
            "ineligibility_reasons": ineligibility_reasons,
            "host_qualified": False,
            "scope": "reviewed_structured_held_out_cases" if eligible else "unverified"}


def _review_state(receipt: Mapping[str, Any]) -> str:
    if receipt.get("operator_reviewed") is not True:
        return "unreviewed"
    if receipt.get("passed") is True:
        return "reviewed_pass"
    reasons = set(receipt.get("ineligibility_reasons", []))
    # A verified quality failure still revokes a route on a short run.
    if reasons & {"live_measurements_required", "execution_identity_not_reconfirmed"}:
        return "insufficient_evidence"
    if reasons & {"quality_floor_not_met", "critical_failures_present"}:
        return "reviewed_fail"
    return "insufficient_evidence"


def persist_task_qualification(store: Any, config: Mapping[str, Any], run: Mapping[str, Any], *,
                               reviewed: bool, activate: bool = False) -> dict[str, Any]:
    """Retain raw evaluation evidence and optionally replace its exact local row."""
    evaluated = evaluate_task_qualification(run, reviewed=reviewed)
    receipt = evaluated["qualification"]
    with store.batch() as batch:
        raw_artifact = batch.put_json(dict(run), kind="task-qualification-run")
        receipt["evidence_artifact_id"] = raw_artifact
        receipt_artifact = batch.put_json(receipt, kind="task-qualification")
    if not activate:
        return {**evaluated, "artifact_id": receipt_artifact, "activated": False}
    if reviewed is not True:
        raise ValueError("activation requires explicit review of the raw held-out case evidence")
    if _review_state(receipt) == "insufficient_evidence":
        return {**evaluated, "artifact_id": receipt_artifact, "activated": False,
                "message": "Insufficient evidence. Evaluation artifacts saved without changing the registry."}
    path = capability_evidence_path(config)
    if path is None or not path.parent.is_dir():
        raise ValueError("an existing Hub state directory is required")
    with exclusive_file_update(path.with_suffix(".lock")):
        previous: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "installed": [], "qualifications": [], "host_results": []}
        if path.exists():
            if path.stat().st_size > 4 * 1024 * 1024:
                raise ValueError("existing capability evidence exceeds its bound")
            previous = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(previous, dict) or previous.get("schema_version") != SCHEMA_VERSION:
                raise ValueError("existing evidence schema must be reviewed before replacement")
        for key in ("installed", "qualifications", "host_results"):
            if not isinstance(previous.get(key), list):
                raise ValueError("existing evidence is malformed")
        inventory = dict(run["inventory"])
        previous["installed"] = [item for item in previous["installed"] if not (
            isinstance(item, Mapping) and item.get("model") == inventory.get("model")
            and execution_identity(item) == execution_identity(inventory))] + [inventory]
        previous["qualifications"] = [item for item in previous["qualifications"] if not (
            isinstance(item, Mapping) and (
                item.get("receipt_id") == receipt["receipt_id"] or (
                    execution_identity(item) == execution_identity(receipt)
                    and all(item.get(key) == receipt.get(key) for key in
                            ("task_kind", "purpose", "language", "domain", "modality"))
                ))) ] + [receipt]
        host_records = run.get("host_measurements", [])
        if not isinstance(host_records, list) or any(not isinstance(item, Mapping) for item in host_records):
            raise ValueError("host measurements must be explicit recorded observations")
        previous["host_results"].extend(dict(item) for item in host_records)
        data = json.dumps(previous, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False)
        if len(data.encode()) > 4 * 1024 * 1024 or any(len(previous[key]) > 512 for key in ("installed", "qualifications", "host_results")):
            raise ValueError("capability evidence limit reached; review retained records")
        temp_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
                temp_name = handle.name
                handle.write(data)
                handle.flush()
            replace_with_windows_retry(Path(temp_name), path)
        finally:
            if temp_name is not None:
                Path(temp_name).unlink(missing_ok=True)
    manifest = load_execution_manifest(config)
    cell = manifest["tasks"].get(receipt["task_kind"], {})
    ready = any(route.get("receipt_id") == receipt["receipt_id"] for route in cell.get("routes", []))
    return {**evaluated, "artifact_id": receipt_artifact, "activated": True,
            "host_qualified": ready, "manifest_generation_id": manifest["generation_id"],
            "effective_state": cell.get("state", "grey"),
            "message": "Task evidence saved and revalidated against current installation and host constraints."}


def profile_evidence_rows(runs: list[Mapping[str, Any]], *,
                          qualifications: list[Mapping[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Keep all seven physical-profile rows; overrides never simulate hardware."""
    from .operation_contracts import HARDWARE_PROFILE_ORDER

    receipts = {receipt.get("run_id"): receipt for receipt in qualifications or [] if isinstance(receipt, Mapping)}
    result = []
    for profile in HARDWARE_PROFILE_ORDER:
        matching = [run for run in runs if isinstance(run, Mapping) and run.get("profile") == profile]
        live = [run for run in matching if run.get("schema") == "task_qualification_run.v1"
                and run.get("measurement_mode") == "live"
                and isinstance(run.get("cases"), list) and run["cases"]
                and all(isinstance(row, Mapping) and row.get("measurement_kind") == "live"
                        for row in run["cases"])]
        measured = [run for run in live if run.get("observed_hardware_profile") == profile
                    and isinstance(run.get("hardware"), Mapping) and run.get("hardware_fingerprint")
                    and run.get("host_id")]
        observations = []
        for run in live:
            inventory = run.get("inventory", {})
            inventory = inventory if isinstance(inventory, Mapping) else {}
            receipt = receipts.get(run.get("run_id"), {})
            receipt_mismatch = False
            if receipt:
                # A run ID alone cannot bind a review to its model, dataset or outputs.
                try:
                    expected = evaluate_task_qualification(
                        run, reviewed=receipt.get("operator_reviewed") is True
                    )["qualification"]
                    receipt_mismatch = any(receipt.get(key) != value for key, value in expected.items()
                                           if key != "evidence_artifact_id")
                except (ValueError, TypeError, KeyError, OverflowError):
                    receipt_mismatch = True
                if receipt_mismatch:
                    receipt = {}
            cases = run["cases"]
            latencies = sorted(float(case["measurement"]["end_to_end_latency_ms"]) for case in cases
                               if isinstance(case.get("measurement"), Mapping)
                               and _positive(case["measurement"].get("end_to_end_latency_ms")))
            measurements = run.get("host_measurements", [])
            measurements = measurements if isinstance(measurements, list) else []
            observations.append({
                "run_id": run.get("run_id"), "host_id": run.get("host_id"),
                "hardware_fingerprint": run.get("hardware_fingerprint"), "hardware": run.get("hardware"),
                "selected_profile": profile, "observed_hardware_profile": run.get("observed_hardware_profile"),
                "profile_matches_hardware": run in measured,
                "model": inventory.get("model"), "model_digest": inventory.get("model_digest"),
                "quantization": inventory.get("quantization"), "provider": inventory.get("provider"),
                "runtime_version": inventory.get("runtime_version"), "task_scope": run.get("scope"),
                "configured_execution": run.get("configured_execution"), "budget": run.get("budget"),
                "requested_case_count": run.get("requested_case_count"), "observed_case_count": len(cases),
                "successful_case_count": sum(case.get("success") is True for case in cases),
                "latency_sample_count": len(latencies),
                "p50_total_ms": latencies[max(0, math.ceil(len(latencies) * .5) - 1)] if latencies else None,
                "p95_total_ms": latencies[max(0, math.ceil(len(latencies) * .95) - 1)] if len(latencies) >= 20 else None,
                "quality_state": "receipt_mismatch" if receipt_mismatch else _review_state(receipt),
                "quality_metrics": receipt.get("metrics"),
                "host_buckets": [{key: entry.get(key) for key in (
                    "device", "device_kind", "load_state", "sample_count", "p95_total_ms", "latency_budget_ms",
                    "peak_ram_bytes", "peak_vram_bytes", "max_input_tokens", "max_output_tokens", "max_context_tokens")}
                    for entry in measurements if isinstance(entry, Mapping)],
            })
        result.append({
            "profile": profile,
            "evidence_status": "live_observations" if measured else "profile_override_or_hardware_unverified" if live
                               else "unit_or_simulated_only" if matching else "unverified",
            "actual_hosts": sorted({str(run["host_id"]) for run in measured}),
            "actual_host_count": len({str(run["host_id"]) for run in measured}),
            "run_ids": [run.get("run_id") for run in measured],
            "task_kinds": sorted({str(run.get("scope", {}).get("task_kind")) for run in measured}),
            "complete_runs": sum(run.get("complete") is True for run in measured),
            "observations": observations,
            "release_qualified": False,
            "reason": "Full profile release coverage requires its declared acceptance workloads and target hosts.",
        })
    return result
