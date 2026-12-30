"""Local adapter for active Laya advisories and scoped outcome capture.

LocalAIApp keeps the Laya service available for its lifetime and schedules
eligible advisory evaluation during ordinary context retrieval. The provider is
loaded on demand from the selected local checkpoint, then retained for the
configured idle window after the latest completed Laya request. Decisions use
typed signals and authorized evidence IDs, with separately bounded and redacted
task/context text when useful for `context_source`. Actual outcomes are captured
through the scoped recorder. The adapter never changes Hub decisions, trains,
downloads, or executes tools.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import inspect
import json
import logging
import math
import os
import queue
import re
import subprocess
import threading
import time
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .process_utils import hidden_run_kwargs, popen_managed, terminate_tree
from .external_gpu_reservation import GPU_CAPACITY_SNAPSHOT_REASONS
from .request_budget import BudgetExceededError, ExecutionBudget, current_execution_budget, execution_budget_scope
from .auxiliary_execution import (
    auxiliary_call, auxiliary_timeout, auxiliary_tokens, canonical_json, check_auxiliary_budget,
)
from .trained_models import _valid_hash_manifest, verified_hash_manifest_receipt
from .opencode_priority import opencode_has_priority

from .laya_decisions import (
    ContextSourceEvidence,
    DecisionCategory,
    DecisionInput,
    DecisionMode,
    DecisionRequest,
    DecisionResult,
    DecisionStatus,
    _CATEGORY_INSTRUCTIONS,
)

_DEVICE_PRIORITY = {"npu": 0, "dgpu": 1, "igpu": 2, "cpu": 3}
_LOGGER = logging.getLogger(__name__)
_WORKER = Path(__file__).resolve().parents[2] / "tools" / "laya_runtime_worker.py"


@dataclass(frozen=True)
class DeviceCandidate:
    """Runtime evidence supplied by one installed provider adapter."""

    provider: str
    device: str
    device_class: str
    device_name: str
    runtime_version: str
    available: bool
    supports_laya: bool
    quality_passed: bool | None = None

    def __post_init__(self) -> None:
        if self.device_class not in _DEVICE_PRIORITY:
            raise ValueError("unsupported Laya device class")
        for name in ("provider", "device", "device_name", "runtime_version"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value or len(value) > 160:
                raise ValueError(f"invalid {name}")
        if type(self.available) is not bool or type(self.supports_laya) is not bool:
            raise ValueError("invalid runtime capability flags")
        if self.quality_passed is not None and type(self.quality_passed) is not bool:
            raise ValueError("quality_passed must be true, false, or unknown")


class _LayaRouterSession:
    """Own one local checkpoint through Laya's public Router lifecycle API."""

    def __init__(self, router: Any, model_name: str) -> None:
        self._router = router
        self._model_name = model_name

    def predict(self, state: Any, questions: Any) -> Any:
        return self._router.predict(state, questions, model=self._model_name)

    def close(self) -> bool:
        self._router.unload(self._model_name)
        loaded = self._router.loaded
        return self._model_name not in loaded


def _dispatch_digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class _ManagedNpuReceipt(dict):
    """In-process receipt issued only after the managed worker dispatch completes."""


class _LayaWorkerSession:
    """Keep Laya's incompatible ML stack in a dedicated managed Python process."""

    def __init__(
        self,
        *,
        python: Path,
        worker: Path,
        checkpoint_path: Path,
        revision: str,
        expected_sha256: Mapping[str, str],
        device: str,
        startup_timeout: float = 300.0,
        verified_checkpoint: Mapping[str, Any] | None = None,
        openvino_graph: Mapping[str, Any] | None = None,
        initial_decision: Mapping[str, Any] | None = None,
    ) -> None:
        if not python.is_absolute() or not python.is_file():
            raise LayaRuntimeUnavailable("isolated Laya Python environment is not installed")
        if not worker.is_absolute() or not worker.is_file():
            raise LayaRuntimeUnavailable("isolated Laya worker is missing")
        command = [str(python), "-I", str(worker)]
        if verified_checkpoint is not None:
            command.append("--managed-verified-checkpoint")
        self._process = popen_managed(
            command,
            job_name="Local AI Hub Laya runtime",
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self._responses: queue.Queue[str | None] = queue.Queue(maxsize=8)
        self._stderr_tail: list[str] = []
        self._write_lock = threading.Lock()
        self._closed = False
        threading.Thread(target=self._read_stdout, daemon=True, name="laya-worker-stdout").start()
        threading.Thread(target=self._read_stderr, daemon=True, name="laya-worker-stderr").start()
        try:
            response = self._request({
                "action": "load",
                "checkpoint_path": str(checkpoint_path),
                "revision": revision,
                "expected_sha256": dict(expected_sha256),
                "device": device,
                **({"verified_checkpoint": dict(verified_checkpoint)} if verified_checkpoint is not None else {}),
                **({"openvino_graph": dict(openvino_graph)} if openvino_graph is not None else {}),
                **({"initial_decision": dict(initial_decision)} if initial_decision is not None else {}),
            }, timeout=startup_timeout)
        except Exception as exc:
            if not self._terminate():
                raise _LayaCleanupUnconfirmed(
                    "isolated Laya worker cleanup after startup failure was unconfirmed"
                ) from exc
            raise
        if response.get("success") is not True or response.get("loaded") is not True:
            error = LayaRuntimeUnavailable(
                str(response.get("error", "isolated Laya model load failed"))[:512]
            )
            if not self._terminate():
                raise _LayaCleanupUnconfirmed(
                    "isolated Laya worker cleanup after model load failure was unconfirmed"
                ) from error
            if (openvino_graph is not None and response.get("success") is False
                    and response.get("error_code") == "laya_npu_runtime_not_ready"
                    and response.get("operation_not_started") is True):
                raise _LayaNpuRuntimeNotReady("Optional OpenVINO runtime is not installed yet")
            if openvino_graph is not None and response.get("error_code") == "laya_npu_cache_not_ready":
                raise _LayaCapacityUnavailable("npu_cache_not_ready")
            if (openvino_graph is not None and response.get("error_code") == "laya_openvino_shape_unqualified"
                    and response.get("operation_not_started") is True):
                raise _LayaCapacityUnavailable("npu_input_shape_unqualified")
            raise LayaRuntimeUnavailable(str(response.get("error", "isolated Laya model load failed"))[:512])
        actual_device = response.get("device")
        actual_version = response.get("version")
        actual_name = response.get("device_name")
        if (not isinstance(actual_device, str) or not actual_device
                or (openvino_graph is not None and (actual_device != "NPU"
                    or response.get("execution_devices") != ["NPU"]
                    or not isinstance(actual_name, str) or not actual_name.strip()
                    or not isinstance(actual_version, str) or not actual_version.strip()
                    or actual_version in {"unreported", "pending_worker_load"}))):
            if not self._terminate():
                raise _LayaCleanupUnconfirmed(
                    "isolated Laya worker cleanup after invalid device report was unconfirmed"
                )
            raise LayaRuntimeUnavailable("isolated Laya worker did not report device placement")
        self.device = actual_device
        self.runtime_version = str(response.get("version", "unreported"))[:160]
        self.device_name = str(response.get("device_name") or "")[:160]
        self._openvino_npu = openvino_graph is not None and verified_checkpoint is not None
        self._last_npu_dispatch = None

    def _read_stdout(self) -> None:
        stream = self._process.stdout
        if stream is None:
            return
        try:
            for line in stream:
                try:
                    self._responses.put(line, timeout=2.0)
                except queue.Full:
                    try:
                        self._responses.put_nowait(None)
                    except queue.Full:
                        pass
                    return
        finally:
            try:
                self._responses.put_nowait(None)
            except queue.Full:
                pass

    def _read_stderr(self) -> None:
        stream = self._process.stderr
        if stream is None:
            return
        for line in stream:
            self._stderr_tail.append(line[-1024:])
            if len(self._stderr_tail) > 12:
                del self._stderr_tail[:-12]

    def _request(self, payload: Mapping[str, Any], *, timeout: float) -> dict[str, Any]:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(raw.encode("utf-8")) > 64 * 1024:
            raise ValueError("isolated Laya request exceeds the size limit")
        # Cleanup has its own finite drain allowance even after the caller's
        # request budget expires.
        cleanup = payload.get("action") == "close"
        timeout = timeout if cleanup else auxiliary_timeout(timeout)
        deadline = time.monotonic() + timeout
        while not self._write_lock.acquire(timeout=min(0.05, max(0.0, deadline - time.monotonic()))):
            if not cleanup:
                check_auxiliary_budget("Laya worker request lock")
            if time.monotonic() >= deadline:
                raise TimeoutError("isolated Laya request lock timed out")
        try:
            if self._closed or self._process.poll() is not None or self._process.stdin is None:
                raise LayaRuntimeUnavailable("isolated Laya worker is not running")
            written, failures = threading.Event(), []
            def write() -> None:
                try:
                    self._process.stdin.write(raw + "\n")
                    self._process.stdin.flush()
                except (OSError, ValueError) as error:
                    failures.append(error)
                finally:
                    written.set()
            writer = threading.Thread(target=write, name="laya-worker-request", daemon=True)
            self._writers = [thread for thread in getattr(self, "_writers", []) if thread.is_alive()]
            self._writers.append(writer)
            writer.start()
            while not written.wait(min(0.05, max(0.0, deadline - time.monotonic()))):
                if not cleanup:
                    check_auxiliary_budget("Laya worker request write")
                if time.monotonic() >= deadline:
                    raise TimeoutError("isolated Laya request write timed out")
            if failures:
                raise LayaRuntimeUnavailable("isolated Laya request pipe failed") from failures[0]
        except (BudgetExceededError, TimeoutError) as error:
            if not self._terminate():
                raise _LayaCleanupUnconfirmed("isolated Laya worker cleanup unconfirmed") from error
            raise
        finally:
            self._write_lock.release()
        try:
            while True:
                if not cleanup:
                    check_auxiliary_budget("Laya worker response")
                try:
                    line = self._responses.get(timeout=min(0.05, max(0.0, deadline - time.monotonic())))
                    break
                except queue.Empty:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("isolated Laya worker response timed out") from None
        except (BudgetExceededError, TimeoutError) as exc:
            if not self._terminate():
                raise _LayaCleanupUnconfirmed("isolated Laya worker cleanup unconfirmed") from exc
            raise
        if line is None:
            stderr = "".join(self._stderr_tail)[-2048:]
            raise LayaRuntimeUnavailable("isolated Laya worker exited" + (f": {stderr.strip()}" if stderr else ""))
        try:
            response = json.loads(line)
        except json.JSONDecodeError as exc:
            raise LayaRuntimeUnavailable("isolated Laya worker returned invalid JSON") from exc
        if type(response) is not dict:
            raise LayaRuntimeUnavailable("isolated Laya worker returned an invalid response")
        return response

    def predict(self, state: Any, questions: Any) -> Any:
        self._last_npu_dispatch = None
        response = self._request(
            {"action": "predict", "state": state, "questions": questions},
            timeout=300.0,
        )
        if (getattr(self, "_openvino_npu", False) and response.get("error_code") == "laya_openvino_shape_unqualified"
                and response.get("operation_not_started") is True):
            raise _LayaUnqualifiedShape("Laya NPU shape is not cached and parity-qualified")
        if (response.get("success") is not True or type(response.get("result")) is not dict
                or (getattr(self, "_openvino_npu", False) and response.get("execution_devices") != ["NPU"])):
            raise LayaRuntimeUnavailable(str(response.get("error", "isolated Laya inference failed"))[:512])
        if getattr(self, "_openvino_npu", False) and response.get("execution_devices") == ["NPU"]:
            # The managed worker checked placement after this successful dispatch.
            self._last_npu_dispatch = (_dispatch_digest([state, questions]), _dispatch_digest(response["result"]))
        return response["result"]

    def close(self) -> bool:
        if self._closed:
            return self._process.poll() is not None
        try:
            response = self._request({"action": "close"}, timeout=15.0)
            if response.get("success") is not True or response.get("closed") is not True:
                return self._terminate()
            self._process.wait(timeout=10.0)
            self._closed = True
            return self._process.returncode == 0
        except (OSError, RuntimeError, TimeoutError, subprocess.TimeoutExpired):
            return self._terminate()

    def _terminate(self) -> bool:
        if self._process.poll() is not None:
            self._closed = True
            terminated = True
        else:
            self._closed = True
            try:
                terminated = terminate_tree(
                    self._process.pid, grace_seconds=2.0, process_handle=self._process
                )
            except Exception:
                return False
        for writer in getattr(self, "_writers", []):
            if writer is not threading.current_thread():
                writer.join(timeout=0.5)
        return (terminated is True or self._process.poll() is not None) and not any(
            writer.is_alive() for writer in getattr(self, "_writers", []))


def select_laya_device(candidates: Sequence[DeviceCandidate]) -> DeviceCandidate:
    """Choose the best currently available device compatible with Laya."""
    if isinstance(candidates, (str, bytes)):
        raise ValueError("device candidates must be a sequence of candidates")
    usable = [
        candidate
        for candidate in candidates
        if isinstance(candidate, DeviceCandidate)
        and candidate.available
        and candidate.supports_laya
    ]
    if not usable:
        raise RuntimeError("no available device supports Laya")
    return min(usable, key=lambda item: (_DEVICE_PRIORITY[item.device_class], item.provider, item.device))


def discover_torch_devices(
    *,
    torch_module: Any | None = None,
    quality_results: Mapping[str, bool] | None = None,
) -> tuple[DeviceCandidate, ...]:
    """Probe only Laya's installed Torch devices; no drivers or providers are loaded."""
    if torch_module is None:
        torch_module = importlib.import_module("torch")
    if quality_results is not None and not isinstance(quality_results, Mapping):
        raise ValueError("quality_results must be a mapping")
    qualities = quality_results or {}
    version = str(getattr(torch_module, "__version__", "unreported"))[:160]
    candidates: list[DeviceCandidate] = []

    cuda = getattr(torch_module, "cuda", None)
    try:
        cuda_available = bool(cuda and cuda.is_available())
        cuda_count = int(cuda.device_count()) if cuda_available else 0
    except Exception:
        cuda_available, cuda_count = False, 0
    if cuda_available:
        for index in range(min(cuda_count, 16)):
            device = f"cuda:{index}"
            try:
                properties = cuda.get_device_properties(index)
                name = str(getattr(properties, "name", None) or cuda.get_device_name(index))[:160]
                # CUDA/ROCm names that identify a discrete product are explicit
                # enough to distinguish them from a generic "GPU" label.
                discrete = bool(re.search(r"(?i)(geforce|rtx|quadro|tesla|radeon pro|instinct|firepro)", name))
                if not discrete:
                    discrete = getattr(properties, "is_discrete", None) is True
                if discrete:
                    candidates.append(DeviceCandidate(
                        provider="torch.cuda", device=device, device_class="dgpu",
                        device_name=name, runtime_version=version, available=True,
                        supports_laya=True, quality_passed=qualities.get(device),
                    ))
            except Exception:
                continue

    xpu = getattr(torch_module, "xpu", None)
    try:
        xpu_available = bool(xpu and xpu.is_available())
        xpu_count = int(xpu.device_count()) if xpu_available else 0
    except Exception:
        xpu_available, xpu_count = False, 0
    if xpu_available:
        for index in range(min(xpu_count, 16)):
            device = f"xpu:{index}"
            try:
                properties = xpu.get_device_properties(index)
                name = str(getattr(properties, "name", None) or xpu.get_device_name(index))[:160]
                integrated_gpu = getattr(properties, "is_integrated_gpu", None)
                integrated = integrated_gpu is True or (integrated_gpu is None and getattr(properties, "is_integrated", None) is True)
                discrete = getattr(properties, "is_discrete", None) is True
                raw_type = str(getattr(properties, "device_type", "")).lower()
                gpu_type = str(getattr(properties, "type", "")).lower()
                if integrated_gpu is True or (integrated_gpu is None and (integrated or raw_type in {"igpu", "integrated"})):
                    device_class = "igpu"
                elif (integrated_gpu is False and gpu_type == "gpu") or (integrated_gpu is None and (discrete or raw_type in {"dgpu", "discrete"})):
                    device_class = "dgpu"
                else:
                    # Device name alone is not enough to distinguish an Intel
                    # integrated GPU from a discrete Arc device.
                    continue
                candidates.append(DeviceCandidate(
                    provider="torch.xpu", device=device, device_class=device_class,
                    device_name=name, runtime_version=version, available=True,
                    supports_laya=True, quality_passed=qualities.get(device),
                ))
            except Exception:
                continue

    candidates.append(DeviceCandidate(
        provider="torch", device="cpu", device_class="cpu",
        device_name="CPU", runtime_version=version, available=True,
        supports_laya=True, quality_passed=qualities.get("cpu"),
    ))
    return tuple(candidates)


def discover_openvino_npu_devices(ov_module: Any | None = None) -> tuple[DeviceCandidate, ...]:
    """Probe a qualified local OpenVINO route, without compiling or falling back to CPU."""
    try:
        if ov_module is None:
            ov_module = importlib.import_module("openvino")
        core = ov_module.Core()
        if "NPU" not in core.available_devices:
            return ()
        return (DeviceCandidate(provider="openvino", device="NPU", device_class="npu",
            device_name=str(core.get_property("NPU", "FULL_DEVICE_NAME"))[:160],
            runtime_version=str(ov_module.get_version())[:160], available=True, supports_laya=True),)
    except (ImportError, OSError, RuntimeError, TypeError, ValueError, AttributeError):
        return ()


def _probe_managed_torch_devices(
    python: Path, worker: Path, *, allow_cpu: bool, config: Mapping[str, Any] | None,
) -> tuple[tuple[DeviceCandidate, ...], float]:
    started = time.perf_counter()
    try:
        result = subprocess.run(
            [str(python), "-I", str(worker), "--devices"],
            check=True, capture_output=True,
            encoding="utf-8", timeout=auxiliary_timeout(45), **hidden_run_kwargs(),
        )
        devices = tuple(DeviceCandidate(**device) for device in json.loads(result.stdout))
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        raise LayaRuntimeUnavailable("isolated Laya runtime could not report its devices") from exc
    probe_ms = max(0.0, (time.perf_counter() - started) * 1000.0)
    devices = tuple(candidate for candidate in devices if allow_cpu or candidate.device_class != "cpu")
    excluded = (config or {}).get("laya", {}).get("runtime", {}).get("disabled_devices", [])
    if isinstance(excluded, list):
        devices = tuple(candidate for candidate in devices if candidate.device not in excluded)
    if (config or {}).get("_hardware", (config or {}).get("hardware", {})).get("profile") == "cpu":
        devices = tuple(candidate for candidate in devices if candidate.device_class == "cpu")
    return devices, probe_ms


def managed_laya_adapter(
    install_dir: Path, *, checkpoint_path: str, revision: str,
    expected_sha256: Mapping[str, str], allow_cpu: bool, cpu_only: bool = False,
    capacity_manager: Any | None = None,
    config: Mapping[str, Any] | None = None,
) -> LayaRuntimeAdapter:
    install_root = install_dir.resolve()
    bin_dir, executable = ("Scripts", "python.exe") if os.name == "nt" else ("bin", "python")
    python = install_root / "tool-envs" / "laya" / bin_dir / executable
    worker = install_root / "tools" / "laya_runtime_worker.py"
    from .laya_openvino import configured_npu_graph
    openvino_npu = None if cpu_only else configured_npu_graph(config)
    excluded = (config or {}).get("laya", {}).get("runtime", {}).get("disabled_devices", [])
    deferred_npu = bool(openvino_npu and not (isinstance(excluded, list) and "NPU" in excluded))
    if cpu_only or deferred_npu:
        # Exact CPU-only and pinned NPU-first routes can verify actual placement
        # in their owned load handshake. Probe Torch only if NPU needs fallback.
        if not python.is_file() or not worker.is_file():
            raise LayaRuntimeUnavailable("isolated Laya runtime could not report its devices")
        devices = ()
        probe_ms = 0.0
    else:
        devices, probe_ms = _probe_managed_torch_devices(python, worker, allow_cpu=allow_cpu, config=config)
    return LayaRuntimeAdapter(
        checkpoint_path=checkpoint_path, revision=revision, expected_sha256=expected_sha256,
        device_candidates=devices, runtime_python=python, runtime_worker=worker,
        capacity_manager=capacity_manager,
        config=config,
        deferred_managed_cpu=(cpu_only and allow_cpu
                              and not (isinstance(excluded, list) and "cpu" in excluded)),
        deferred_managed_npu=deferred_npu,
        deferred_fallback_allow_cpu=allow_cpu,
        adapter_device_probe_ms=probe_ms,
        openvino_npu=openvino_npu,
    )


@dataclass(frozen=True)
class LayaRuntimeMetadata:
    model_id: str
    revision: str
    provider: str
    runtime_version: str
    device: str
    device_class: str
    device_name: str
    parameter_device: str
    execution_verification: str
    quality_status: str
    latency_ms: float
    adapter_queue_wait_ms: float
    inference_latency_ms: float
    input_tokens: int | None
    output_tokens: int | None
    fallback_reason: str | None
    model_digest: str | None = None
    tokenizer_digest: str | None = None
    # Probe is one-time per adapter. Cold-load stages are None on warm requests.
    adapter_device_probe_ms: float | None = None
    checkpoint_verification_ms: float | None = None
    provider_session_load_ms: float | None = None
    execution_receipt: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class LayaRuntimeOutcome:
    decision: DecisionResult
    runtime: LayaRuntimeMetadata | None
    capture_status: str = "not_requested"
    execution_error: dict[str, Any] | None = None


class LayaRuntimeUnavailable(RuntimeError):
    """The pinned local checkpoint or all eligible provider attempts failed."""


class _LayaNpuRuntimeNotReady(LayaRuntimeUnavailable):
    """The owned worker confirmed optional provider absence before model load."""


class _LayaUnqualifiedShape(LayaRuntimeUnavailable):
    """The owned NPU worker confirmed no inference was started for this input."""


class _LayaCleanupUnconfirmed(LayaRuntimeUnavailable):
    """Stop fallback when a failed provider may still retain its session."""


class _LayaCapacityUnavailable(LayaRuntimeUnavailable):
    """A transient admission denial that must not retire an otherwise valid device."""

    def __init__(self, reason: Any, detail: Any = None):
        reasons = {
            "gpu_capacity_rejected", "gpu_capacity_store_unavailable", "gpu_capacity_unknown",
            "vram_telemetry_stale", "vram_telemetry_unavailable", "opencode_gpu_headroom",
            "insufficient_capacity", "system_memory_pressure", "system_memory_telemetry_unavailable", "npu_cache_not_ready",
        }
        self.reason = reason if isinstance(reason, str) and reason in reasons else "gpu_capacity_rejected"
        self.detail = detail if isinstance(detail, str) and detail in GPU_CAPACITY_SNAPSHOT_REASONS else None
        super().__init__(self.reason + (f":{self.detail}" if self.detail else ""))


def _laya_failure_category(error: BaseException) -> str:
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen and len(chain) < 8:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__
    if any(isinstance(item, _LayaCapacityUnavailable) and item.reason in {
        "system_memory_pressure", "system_memory_telemetry_unavailable",
    } for item in chain):
        return "host_capacity"
    if any(isinstance(item, _LayaCapacityUnavailable) for item in chain):
        return "gpu_capacity"
    if any(isinstance(item, FileNotFoundError) for item in chain):
        return "missing_file"
    if any(isinstance(item, (TimeoutError, subprocess.TimeoutExpired)) for item in chain):
        return "worker_timeout"
    if any(isinstance(item, (OSError, subprocess.SubprocessError)) for item in chain):
        return "worker_startup"
    if any(isinstance(item, LayaRuntimeUnavailable) for item in chain):
        return "runtime_unavailable"
    return "other"


class LayaRuntimeAdapter:
    """Run typed active-advisory decisions against a local checkpoint.

    Callers supply validated requests and inputs. There is no import-time or
    startup model load; the shared session lifecycle loads on first inference.
    ``device_candidates`` come from installed providers and include quality evidence.
    """

    def __init__(
        self,
        *,
        checkpoint_path: str | Path,
        revision: str,
        expected_sha256: Mapping[str, str],
        device_candidates: Sequence[DeviceCandidate],
        enabled: bool = True,
        loader: Callable[..., Any] | None = None,
        runtime_python: str | Path | None = None,
        runtime_worker: str | Path | None = None,
        capacity_manager: Any | None = None,
        capacity_request_bytes: int | None = None,
        config: Mapping[str, Any] | None = None,
        clock: Callable[[], float] = time.perf_counter,
        deferred_managed_cpu: bool = False,
        deferred_managed_npu: bool = False,
        deferred_fallback_allow_cpu: bool = True,
        adapter_device_probe_ms: float | None = None,
        openvino_npu: Mapping[str, Any] | None = None,
    ) -> None:
        self.checkpoint_path = Path(checkpoint_path)
        if not self.checkpoint_path.is_absolute():
            raise ValueError("Laya checkpoint path must be absolute")
        if not isinstance(revision, str) or not revision or len(revision) > 128:
            raise ValueError("invalid Laya revision")
        if self.checkpoint_path.name != revision:
            raise ValueError("local checkpoint directory must match its installed revision")
        if (
            not isinstance(expected_sha256, Mapping)
            or not _valid_hash_manifest(expected_sha256)
            or not {"model.safetensors", "tokenizer/tokenizer.json"}.issubset(expected_sha256)
        ):
            raise ValueError("installed model and tokenizer hashes are required")
        hashes: dict[str, str] = {}
        for name, digest in expected_sha256.items():
            if (
                not isinstance(name, str)
                or not name
                or Path(name).is_absolute()
                or ".." in Path(name).parts
                or not isinstance(digest, str)
                or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest.lower())
            ):
                raise ValueError("invalid installed checkpoint hash")
            hashes[name] = digest.lower()
        self.revision = revision
        self.expected_sha256 = hashes
        self._model_digest: str | None = None
        self._tokenizer_digest: str | None = None
        self.device_candidates = tuple(device_candidates)
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        self.enabled = enabled
        self._loader = loader
        self.config = dict(config or {})
        self._runtime_python = Path(runtime_python) if runtime_python is not None else None
        if self._runtime_python is not None and not self._runtime_python.is_absolute():
            raise ValueError("isolated Laya Python path must be absolute")
        self._runtime_worker = Path(runtime_worker) if runtime_worker is not None else _WORKER
        if not self._runtime_worker.is_absolute():
            raise ValueError("isolated Laya worker path must be absolute")
        if deferred_managed_cpu and (self.device_candidates or self._runtime_python is None or loader is not None):
            raise ValueError("deferred CPU discovery requires an isolated managed worker without probed devices")
        self._deferred_managed_cpu = deferred_managed_cpu
        if deferred_managed_npu and (self.device_candidates or self._runtime_python is None
                                     or loader is not None or not openvino_npu or deferred_managed_cpu):
            raise ValueError("deferred NPU discovery requires an isolated graph-pinned managed worker")
        self._deferred_managed_npu = deferred_managed_npu
        self._deferred_fallback_allow_cpu = deferred_fallback_allow_cpu
        self._managed_fallback_devices_probed = False
        self._adapter_device_probe_ms = adapter_device_probe_ms
        self._openvino_npu = dict(openvino_npu) if openvino_npu else None
        if capacity_manager is not None and not callable(
            getattr(capacity_manager, "acquire_gpu_capacity_lease", None)
        ):
            raise TypeError("capacity_manager must expose acquire_gpu_capacity_lease")
        if capacity_manager is not None and not callable(
            getattr(capacity_manager, "release_gpu_capacity_lease", None)
        ):
            raise TypeError("capacity_manager must expose release_gpu_capacity_lease")
        if capacity_request_bytes is not None and (
            isinstance(capacity_request_bytes, bool)
            or not isinstance(capacity_request_bytes, int)
            or capacity_request_bytes <= 0
        ):
            raise ValueError("capacity_request_bytes must be a positive integer")
        self._capacity_manager = capacity_manager
        self._capacity_request_bytes = capacity_request_bytes
        self._capacity_owner = f"laya-runtime:{os.getpid()}:{revision}"
        self._capacity_lease: dict[str, str] | None = None
        self._capacity_lease_release_pending = False
        self._capacity_provider_cleanup_unconfirmed = False
        self._clock = clock
        self._selected_device: DeviceCandidate | None = None
        self._failed_devices: set[tuple[str, str]] = set()
        self._loaded_device_fallback: str | None = None
        self._call_lock = threading.Lock()

    def _stage_elapsed_ms(self, started: float) -> float:
        elapsed = max(0.0, (self._clock() - started) * 1000.0)
        return elapsed if math.isfinite(elapsed) else 0.0

    def publish_npu_cache_candidate(self, candidate: DeviceCandidate) -> None:
        """Refresh an optional provider installed during startup, after cache preparation."""
        excluded = self.config.get("laya", {}).get("runtime", {}).get("disabled_devices", [])
        if (self._openvino_npu is None or candidate.provider != "openvino" or candidate.device != "NPU"
                or candidate.device_class != "npu" or not candidate.available or not candidate.supports_laya
                or isinstance(excluded, list) and candidate.device in excluded):
            return
        with self._call_lock:
            self.device_candidates = tuple(item for item in self.device_candidates
                                           if (item.provider, item.device) != (candidate.provider, candidate.device)) + (candidate,)

    def _probe_deferred_fallback(self) -> None:
        if not self._deferred_managed_npu or self._managed_fallback_devices_probed:
            return
        devices, elapsed = _probe_managed_torch_devices(self._runtime_python, self._runtime_worker,
            allow_cpu=self._deferred_fallback_allow_cpu, config=self.config)
        self.device_candidates = tuple(item for item in self.device_candidates if item.provider == "openvino") + devices
        self._adapter_device_probe_ms = elapsed
        self._managed_fallback_devices_probed = True

    def _load(self, *, stages: dict[str, float] | None = None,
              excluded_devices: frozenset[tuple[str, str]] = frozenset(),
              initial_decision: Mapping[str, Any] | None = None) -> Any:
        if self._capacity_provider_cleanup_unconfirmed:
            raise _LayaCleanupUnconfirmed(
                "previous Laya provider cleanup remains unconfirmed; refusing a second load"
            )
        path = self.checkpoint_path.resolve(strict=True)
        required = ("rl_agent_config.json", "model.safetensors", "tokenizer/tokenizer.json")
        if not path.is_dir() or any(not (path / item).is_file() for item in required):
            raise FileNotFoundError("installed Laya checkpoint is incomplete")
        verification_started = self._clock()
        verified_hashes, observations = verified_hash_manifest_receipt(
            path, self.expected_sha256, identity=("Harfusha/local-ai-hub-laya-run-expanded", self.revision),
        )
        if stages is not None:
            stages["checkpoint_verification_ms"] = self._stage_elapsed_ms(verification_started)
        verified_checkpoint = None if observations is None else {
            "path": str(path), "revision": self.revision, "hashes": verified_hashes,
            "files": [[relative, resolved, list(identity)] for relative, resolved, identity in observations],
        }
        model_files = {name: digest for name, digest in verified_hashes.items() if not name.startswith("tokenizer/")}
        tokenizer_files = {name: digest for name, digest in verified_hashes.items() if name.startswith("tokenizer/")}
        self._model_digest = hashlib.sha256(canonical_json({"revision": self.revision, "files": model_files}).encode("utf-8")).hexdigest()
        self._tokenizer_digest = hashlib.sha256(canonical_json({"revision": self.revision, "files": tokenizer_files}).encode("utf-8")).hexdigest()
        provider_started = self._clock()
        def eligible_candidates() -> list[DeviceCandidate]:
            return sorted(
                (
                    candidate
                    for candidate in self.device_candidates
                    if candidate.available
                    and candidate.supports_laya
                    and (candidate.device_class != "npu" or self._openvino_npu is not None or self._loader is not None)
                    and (not opencode_has_priority() or candidate.device_class in {"cpu", "igpu", "npu"}
                         or (candidate.device_class == "dgpu" and self._capacity_manager is not None))
                    and (candidate.provider, candidate.device) not in self._failed_devices
                    and (candidate.provider, candidate.device) not in excluded_devices
                ),
                key=lambda item: (_DEVICE_PRIORITY[item.device_class], item.provider, item.device),
            )
        candidates = eligible_candidates()
        npu_identity = ("openvino", "NPU")
        if self._deferred_managed_npu:
            npu_eligible = npu_identity not in self._failed_devices and npu_identity not in excluded_devices
            if npu_eligible and not any((item.provider, item.device) == npu_identity for item in candidates):
                # Attempt a declared graph-pinned NPU route privately; do not
                # advertise availability until the actual cache/device handshake.
                candidates.insert(0, DeviceCandidate(provider="openvino", device="NPU", device_class="npu",
                    device_name="NPU", runtime_version="pending_worker_load", available=True, supports_laya=True))
            elif not npu_eligible:
                self._probe_deferred_fallback()
                candidates = eligible_candidates()
        if self._deferred_managed_cpu and ("torch", "cpu") not in self._failed_devices:
            # This is the sole attempted route, not a probed or resident device.
            # It is kept out of device_candidates and only published after the
            # worker verifies that actual model parameter placement is CPU.
            candidates.append(DeviceCandidate(
                provider="torch", device="cpu", device_class="cpu", device_name="CPU",
                runtime_version="pending_worker_load", available=True, supports_laya=True,
            ))
        if not candidates:
            raise LayaRuntimeUnavailable("no compatible and eligible Laya device is available")
        loader = self._loader
        laya_module = None
        runtime_version = "injected"
        if loader is None and self._runtime_python is None:
            laya_module = importlib.import_module("laya")
            try:
                runtime_version = importlib.metadata.version("laya")
            except importlib.metadata.PackageNotFoundError:
                runtime_version = str(getattr(laya_module, "__version__", "unreported"))
        errors: list[str] = []
        last_error: Exception | None = None
        for selected in candidates:
            if (opencode_has_priority() and selected.device_class == "dgpu"
                    and self._capacity_manager is None):
                continue
            model = None
            capacity_lease = None
            try:
                if selected.device_class == "dgpu" and self._capacity_manager is not None:
                    if self._capacity_lease is not None:
                        if not self._release_capacity_lease(self._capacity_lease):
                            self._capacity_lease_release_pending = True
                            raise _LayaCleanupUnconfirmed(
                                "previous GPU capacity lease release is pending"
                            )
                        self._capacity_lease = None
                        self._capacity_lease_release_pending = False
                    requested_bytes = self._capacity_request_bytes
                    if requested_bytes is None:
                        # Reserve three times the pinned weight artifact, with a
                        # 2 GiB floor for provider context and inference workspace.
                        weight_bytes = (path / "model.safetensors").stat().st_size
                        requested_bytes = max(2 * 1024**3, weight_bytes * 3)
                    capacity_lease = self._capacity_manager.acquire_gpu_capacity_lease(
                        self._capacity_owner, requested_bytes
                    )
                    if not isinstance(capacity_lease, Mapping) or capacity_lease.get("state") != "admitted":
                        reason = (
                            capacity_lease.get("reason", "gpu_capacity_rejected")
                            if isinstance(capacity_lease, Mapping)
                            else "gpu_capacity_rejected"
                        )
                        detail = capacity_lease.get("detail") if isinstance(capacity_lease, Mapping) else None
                        capacity_lease = None
                        raise _LayaCapacityUnavailable(reason, detail)
                    if not all(
                        isinstance(capacity_lease.get(key), str) and capacity_lease[key]
                        for key in ("lease_id", "generation")
                    ):
                        raise _LayaCleanupUnconfirmed("GPU capacity lease identity is invalid")
                    self._shared_gpu_admitted = capacity_lease.get("opencode_shared") is True
                if loader is None:
                    if self._runtime_python is not None:
                        graph_receipt = None
                        if selected.device_class == "cpu":
                            from .background_gpu import _host_memory_admission
                            # Exact managed CPU e392 qualification peaked at 2.15 GiB
                            # owned RSS; use the existing 3 GiB cold host/commit
                            # admission floor. Warm sessions never re-enter _load.
                            reason = _host_memory_admission(3 * 1024**3)
                            if reason is not None:
                                raise _LayaCapacityUnavailable(reason)
                        if selected.device_class == "npu":
                            from .laya_openvino import verified_npu_graph
                            from .background_gpu import _host_memory_admission
                            if self._openvino_npu is None or verified_checkpoint is None:
                                raise LayaRuntimeUnavailable("NPU Laya requires a verified local decision graph")
                            # Cached native NPU qualification peaked at 2.54 GiB
                            # owned RSS. Check actual physical / commit headroom,
                            # not a percentage-used threshold, before loading.
                            reason = _host_memory_admission(3 * 1024**3)
                            if reason is not None:
                                raise _LayaCapacityUnavailable(reason)
                            graph_receipt = verified_npu_graph(self._openvino_npu, verified_hashes)
                        model = _LayaWorkerSession(
                            python=self._runtime_python,
                            worker=self._runtime_worker,
                            checkpoint_path=path,
                            revision=self.revision,
                            expected_sha256=self.expected_sha256,
                            device=selected.device,
                            verified_checkpoint=verified_checkpoint,
                            **({"openvino_graph": graph_receipt} if graph_receipt is not None else {}),
                            **({"initial_decision": initial_decision} if graph_receipt is not None and initial_decision is not None else {}),
                        )
                        actual_device = model.device
                        runtime_version = model.runtime_version
                        if graph_receipt is not None:
                            if selected.runtime_version != "pending_worker_load" and runtime_version != selected.runtime_version:
                                raise LayaRuntimeUnavailable("OpenVINO runtime changed after device discovery")
                            if not getattr(model, "device_name", "") and selected.runtime_version == "pending_worker_load":
                                raise LayaRuntimeUnavailable("Isolated OpenVINO worker did not report native device name")
                    else:
                        model, agent = self._load_router_session(laya_module, path, selected)
                        actual_device = self._parameter_device(agent)
                        del agent
                else:
                    model = loader(
                        str(path), device=selected.device,
                        expected_sha256=dict(self.expected_sha256),
                    )
                    actual_device = self._parameter_device(model)
                if actual_device != selected.device:
                    raise RuntimeError("device mismatch")
            except BudgetExceededError:
                raise
            except _LayaCleanupUnconfirmed:
                if capacity_lease is not None:
                    self._capacity_lease = {
                        key: str(capacity_lease[key])
                        for key in ("lease_id", "generation")
                    }
                    self._capacity_provider_cleanup_unconfirmed = True
                raise
            except Exception as exc:
                last_error = exc
                if isinstance(exc, _LayaNpuRuntimeNotReady):
                    _LOGGER.info("Laya optional NPU runtime is not installed yet")
                elif not isinstance(exc, _LayaCapacityUnavailable):
                    self._failed_devices.add((selected.provider, selected.device))
                else:
                    capacity_kind = "host" if exc.reason in {
                        "system_memory_pressure", "system_memory_telemetry_unavailable",
                    } else "GPU"
                    _LOGGER.warning("Laya %s capacity unavailable; reason=%s detail=%s", capacity_kind, exc.reason, exc.detail)
                errors.append(type(exc).__name__)
                if model is not None:
                    try:
                        closed = self._close(model)
                    except Exception as close_exc:
                        raise _LayaCleanupUnconfirmed(
                            "provider cleanup after load failure was unconfirmed; refusing device fallback"
                        ) from close_exc
                    if closed is not True:
                        raise _LayaCleanupUnconfirmed(
                            "provider cleanup after load failure was unconfirmed; refusing device fallback"
                        ) from exc
                if capacity_lease is not None and not self._release_capacity_lease(capacity_lease):
                    raise _LayaCleanupUnconfirmed(
                        "GPU capacity lease release after failed load was unconfirmed"
                    ) from exc
                if self._deferred_managed_npu and (selected.provider, selected.device) == npu_identity:
                    self._probe_deferred_fallback()
                    candidates.extend(item for item in eligible_candidates()
                                      if (item.provider, item.device) != npu_identity and item not in candidates)
                continue
            self._capacity_lease = (
                {key: str(capacity_lease[key]) for key in ("lease_id", "generation")}
                if capacity_lease is not None
                else None
            )
            # Capacity denial is transient, not a failed provider identity. It
            # must still report the actual fallback for this loaded session.
            self._loaded_device_fallback = "EARLIER_DEVICE_UNAVAILABLE" if errors or self._failed_devices else None
            self._selected_device = DeviceCandidate(
                provider=selected.provider,
                device=selected.device,
                device_class=selected.device_class,
                device_name=(model.device_name if selected.device_class == "npu" and getattr(model, "device_name", "")
                             else selected.device_name),
                runtime_version=(runtime_version if selected.runtime_version == "pending_worker_load"
                                 else selected.runtime_version or runtime_version),
                available=selected.available,
                supports_laya=selected.supports_laya,
                quality_passed=None,
            )
            if stages is not None:
                stages["provider_session_load_ms"] = self._stage_elapsed_ms(provider_started)
            return model
        raise LayaRuntimeUnavailable("all eligible Laya devices failed: " + ",".join(errors)) from last_error

    def verify_installation(self) -> None:
        model = self._load()
        if not self._close_with_capacity(model):
            raise LayaRuntimeUnavailable("Laya setup check could not confirm worker shutdown")

    def _load_router_session(
        self, module: Any, path: Path, selected: DeviceCandidate
    ) -> tuple[_LayaRouterSession, Any]:
        router_type = getattr(module, "Router", None)
        if not callable(router_type):
            raise LayaRuntimeUnavailable("installed Laya runtime does not expose Router.unload")
        try:
            parameters = inspect.signature(router_type).parameters
        except (TypeError, ValueError) as exc:
            raise LayaRuntimeUnavailable("cannot verify the installed Laya Router API") from exc
        accepts_extra = any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        )

        def accepts(name: str) -> bool:
            return name in parameters or accepts_extra

        model_name = "local-ai-hub-multilingual"
        router_options: dict[str, Any] = {
            "models": {model_name: str(path)},
            "device": selected.device,
            "default": model_name,
            "max_loaded": 1,
            "preload": False,
        }
        if accepts("sha256_digests"):
            router_options["sha256_digests"] = {model_name: dict(self.expected_sha256)}
        elif accepts("agent_kwargs"):
            router_options["agent_kwargs"] = {
                "expected_sha256": dict(self.expected_sha256)
            }
        else:
            raise LayaRuntimeUnavailable(
                "installed Laya Router cannot receive installed checkpoint hashes"
            )
        if accepts("vega"):
            # Keep this integration scoped to the one approved multilingual checkpoint.
            router_options["vega"] = False

        router = router_type(**router_options)
        unload = getattr(router, "unload", None)
        loaded = getattr(router, "loaded", None)
        load = getattr(router, "load", None)
        if not callable(unload) or not callable(load) or loaded is None:
            raise LayaRuntimeUnavailable("installed Laya Router lacks its public load/unload API")
        if loaded:
            try:
                unload()
            except Exception as exc:
                raise _LayaCleanupUnconfirmed(
                    "preloaded Laya Router cleanup was unconfirmed; refusing device fallback"
                ) from exc
            if getattr(router, "loaded", None):
                raise _LayaCleanupUnconfirmed(
                    "preloaded Laya Router cleanup was unconfirmed; refusing device fallback"
                )
            raise LayaRuntimeUnavailable("Laya Router unexpectedly preloaded another checkpoint")
        agent = None
        session = _LayaRouterSession(router, model_name)
        try:
            agent = load(model_name)
            if agent is None or model_name not in router.loaded:
                raise RuntimeError("Laya Router did not retain the requested local checkpoint")
            actual_device = self._parameter_device(agent)
            if actual_device != selected.device:
                raise RuntimeError("device mismatch")
            return session, agent
        except Exception as exc:
            agent = None
            try:
                closed = session.close()
            except Exception as close_exc:
                raise _LayaCleanupUnconfirmed(
                    "Laya Router cleanup after load failure was unconfirmed; refusing device fallback"
                ) from close_exc
            if closed is not True:
                raise _LayaCleanupUnconfirmed(
                    "Laya Router cleanup after load failure was unconfirmed; refusing device fallback"
                ) from exc
            raise

    @staticmethod
    def _parameter_device(model: Any) -> str:
        model_body = getattr(model, "model", None)
        parameters = getattr(model_body, "parameters", None)
        if not callable(parameters):
            raise RuntimeError("Laya model does not expose parameter placement")
        try:
            first = next(iter(parameters()))
        except StopIteration as exc:
            raise RuntimeError("Laya model has no parameters") from exc
        device = getattr(first, "device", None)
        if device is None:
            raise RuntimeError("Laya parameter device is unavailable")
        return str(device)

    def _release_capacity_lease(self, lease: Mapping[str, Any]) -> bool:
        manager = self._capacity_manager
        release = getattr(manager, "release_gpu_capacity_lease", None)
        if not callable(release):
            return False
        return release(lease.get("lease_id"), self._capacity_owner, lease.get("generation")) is True

    @staticmethod
    def _close(model: Any) -> bool:
        close = getattr(model, "close", None)
        if not callable(close):
            return False
        return close() is True

    def _close_with_capacity(self, model: Any) -> bool:
        if not self._close(model):
            return False
        self._selected_device = None
        lease = self._capacity_lease
        if lease is not None:
            if not self._release_capacity_lease(lease):
                # Provider unload is confirmed, so lifecycle may drop this
                # session. Keep the lease accounted until a later release retry.
                self._capacity_lease_release_pending = True
                return True
            self._capacity_lease = None
            self._capacity_lease_release_pending = False
        return True

    def gpu_session_selected(self) -> bool:
        selected = self._selected_device
        return selected is not None and selected.device_class in {"dgpu", "igpu"}

    def gpu_session_should_yield(self) -> bool:
        # OpenCode process presence does not establish contention on an iGPU.
        if (self._selected_device is None or self._selected_device.device_class != "dgpu"
                or not opencode_has_priority()):
            return False
        if not getattr(self, "_shared_gpu_admitted", False) or self._capacity_lease is None:
            return True
        from .gpu_monitor import get_gpu_telemetry
        from .gpu_sharing import sharing_budget

        budget = sharing_budget(get_gpu_telemetry(), self.config)
        return budget is None or budget[1] <= 0

    @staticmethod
    def _decision_input(
        request: DecisionRequest,
        decision_input: ContextSourceEvidence | DecisionInput,
    ) -> tuple[str, dict[str, dict[str, Any]]]:
        # Use the same flat state and question ID as the training export.
        state = decision_input.model_input() if isinstance(decision_input, ContextSourceEvidence) else decision_input.model_state()
        serialized = json.dumps(state, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        category = request.category.value
        question = {
            "id": category,
            "type": "choice",
            "instructions": _CATEGORY_INSTRUCTIONS[request.category],
            "criteria": {option: option.replace("_", " ") for option in request.options},
        }
        return serialized, {category: question}

    @staticmethod
    def _tokens(result: Mapping[str, Any], field: str) -> int | None:
        usage = result.get("usage")
        if not isinstance(usage, Mapping):
            return None
        value = usage.get(field)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        return value

    def evaluate_decision(
        self, request: DecisionRequest, decision_input: ContextSourceEvidence | DecisionInput,
        *, session_lifecycle: Any, outcome_recorder: Any = None,
    ) -> LayaRuntimeOutcome:
        try:
            budget = current_execution_budget() or ExecutionBudget.from_request(self.config)
            with execution_budget_scope(budget):
                budget.check("Laya advisory")
                return self._evaluate_decision(request, decision_input, session_lifecycle=session_lifecycle, outcome_recorder=outcome_recorder)
        except BudgetExceededError as error:
            result = error.result()
            return LayaRuntimeOutcome(decision=DecisionResult(request=request, success=False,
                status=DecisionStatus.SKIPPED, suggestion=None, reason_codes=("BUDGET_EXHAUSTED",)),
                runtime=None, execution_error=result)

    def _evaluate_decision(
        self,
        request: DecisionRequest,
        decision_input: ContextSourceEvidence | DecisionInput,
        *,
        session_lifecycle: Any,
        outcome_recorder: Callable[[DecisionRequest, Any, LayaRuntimeOutcome], Any] | None = None,
    ) -> LayaRuntimeOutcome:
        """Evaluate one typed request; callers own auth, identity, and application policy."""
        if not isinstance(request, DecisionRequest):
            raise ValueError("validated Laya decision request is required")
        if request.mode is not DecisionMode.ADVISORY:
            raise ValueError("only active Laya advisory decisions are supported")
        if request.category is DecisionCategory.CONTEXT_SOURCE:
            if not isinstance(decision_input, ContextSourceEvidence):
                raise ValueError("validated context-source evidence is required")
            if request.evidence_ids != decision_input.evidence_ids or request.options != decision_input.decision_options:
                raise ValueError("request does not match its validated context-source evidence")
        elif not isinstance(decision_input, DecisionInput):
            raise ValueError("validated typed decision input is required")
        if outcome_recorder is not None and not callable(outcome_recorder):
            raise TypeError("outcome_recorder must be callable")
        if not callable(getattr(session_lifecycle, "inference_session", None)):
            raise TypeError("shared Laya session lifecycle is required")
        if not self.enabled:
            skipped = DecisionResult(
                request=request,
                success=False,
                status=DecisionStatus.SKIPPED,
                suggestion=None,
                reason_codes=("DISABLED",),
            )
            return LayaRuntimeOutcome(decision=skipped, runtime=None)
        started = self._clock()
        lock_deadline = time.monotonic() + auxiliary_timeout()
        while not self._call_lock.acquire(timeout=min(0.05, max(0.0, lock_deadline - time.monotonic()))):
            check_auxiliary_budget("Laya adapter queue")
            if time.monotonic() >= lock_deadline:
                raise BudgetExceededError("deadline", current_execution_budget())

        failed_device = None
        try:
            acquired = self._clock()
            check_auxiliary_budget("Laya session admission")
            if self._capacity_provider_cleanup_unconfirmed:
                raise _LayaCleanupUnconfirmed("previous Laya provider cleanup remains unconfirmed")
            if self.gpu_session_should_yield():
                released = session_lifecycle.poll_idle_unload(force=True)
                if released not in {"unloaded", "no_session"}:
                    return LayaRuntimeOutcome(decision=DecisionResult(
                        request=request, success=False, status=DecisionStatus.SKIPPED,
                        suggestion=None, reason_codes=("MODEL_UNAVAILABLE",),
                    ), runtime=None)
            queue_wait = max(0.0, (acquired - started) * 1000.0)
            if not math.isfinite(queue_wait):
                queue_wait = 0.0
            lifecycle_status = getattr(session_lifecycle, "status", None)
            provider_close_configured = (
                lifecycle_status.get("provider_close_configured") is True
                if isinstance(lifecycle_status, Mapping)
                else False
            )
            if not provider_close_configured:
                bind_close_session = getattr(session_lifecycle, "bind_close_session", None)
                if not callable(bind_close_session):
                    raise RuntimeError("provider close callback unavailable")
                bind_close_session(self._close_with_capacity)
            state, questions = self._decision_input(request, decision_input)
            load_stages: dict[str, float] = {}
            with ExitStack() as session_scope:
                model = session_scope.enter_context(session_lifecycle.inference_session(lambda: self._load(
                    stages=load_stages, initial_decision={"state": state, "questions": questions})))
                inference_started = self._clock()
                try:
                    selected = self._selected_device
                    if selected is None:
                        raise LayaRuntimeUnavailable("selected Laya device metadata is unavailable")
                    record_device = getattr(session_lifecycle, "record_session_device", None)
                    if callable(record_device):
                        record_device(model, selected.device_class, self._loaded_device_fallback)
                    def predict(session: Any) -> Any:
                        with auxiliary_call(model="convaiinnovations/laya-multilingual", kind="laya",
                                input_tokens=auxiliary_tokens({"state": state, "questions": questions, "options": {"advisory": True}})):
                            return session.predict(state, questions)
                    try:
                        result = predict(model)
                    except _LayaUnqualifiedShape:
                        if selected.device_class != "npu":
                            raise
                        # The owned worker explicitly confirmed zero inference.
                        # Close the exact session before the next eligible device,
                        # holding the adapter lock throughout. No uncertain retry.
                        excluded = frozenset({(selected.provider, selected.device)})
                        session_scope.close()
                        if session_lifecycle.poll_idle_unload(force=True) not in {"unloaded", "no_session"}:
                            raise _LayaCleanupUnconfirmed("Laya NPU cleanup after shape admission was unconfirmed")
                        model = session_scope.enter_context(session_lifecycle.inference_session(
                            lambda: self._load(stages=load_stages, excluded_devices=excluded)))
                        selected = self._selected_device
                        if selected is None:
                            raise LayaRuntimeUnavailable("Laya shape fallback device was not verified")
                        self._loaded_device_fallback = "EARLIER_DEVICE_UNAVAILABLE"
                        if callable(record_device):
                            record_device(model, selected.device_class, self._loaded_device_fallback)
                        inference_started = self._clock()
                        result = predict(model)
                except BudgetExceededError:
                    raise
                except _LayaCleanupUnconfirmed:
                    self._capacity_provider_cleanup_unconfirmed = True
                    raise
                except Exception as exc:
                    failure_signature = f"{type(exc).__name__} {exc}".casefold()
                    fatal_gpu_failure = selected is not None and selected.device_class in {"igpu", "dgpu"} and any(
                        marker in failure_signature for marker in (
                            "device_lost", "device lost", "out_of_resources", "device removed",
                        )
                    )
                    if selected is not None and selected.device_class == "igpu" and "no layout format available for gather" in failure_signature:
                        # Exact reported native compilation failure; quarantine this device, not the architecture.
                        fatal_gpu_failure = True
                    if selected is not None and selected.device_class == "npu":
                        # A failure other than confirmed pre-inference shape
                        # admission has an uncertain native outcome; retire it
                        # only after the current request has ended.
                        fatal_gpu_failure = True
                    if fatal_gpu_failure:
                        failed_device = (selected.provider, selected.device)
                        self._failed_devices.add(failed_device)
                    capacity_failure = isinstance(exc, MemoryError) or any(
                        marker in failure_signature
                        for marker in ("out of memory", "outofmemory", "allocation failed", "resource exhausted")
                    )
                    if capacity_failure or fatal_gpu_failure:
                        raise
                    inference_elapsed = max(0.0, (self._clock() - inference_started) * 1000.0)
                    if not math.isfinite(inference_elapsed):
                        inference_elapsed = 0.0
                    elapsed = max(0.0, (self._clock() - started) * 1000.0)
                    if not math.isfinite(elapsed):
                        elapsed = 0.0
                    selected = self._selected_device
                    if selected is None:
                        raise
                    _LOGGER.warning(
                        "Laya decision failed; category=%s", _laya_failure_category(exc),
                    )
                    failed = DecisionResult(
                        request=request,
                        success=False,
                        status=DecisionStatus.ERROR,
                        suggestion=None,
                        reason_codes=("MODEL_UNAVAILABLE",),
                    )
                    runtime = LayaRuntimeMetadata(
                        model_id="convaiinnovations/laya-multilingual",
                        revision=self.revision,
                        provider=selected.provider,
                        runtime_version=selected.runtime_version,
                        device=selected.device,
                        device_class=selected.device_class,
                        device_name=selected.device_name,
                        parameter_device=selected.device,
                        execution_verification="NOT_VERIFIED",
                        quality_status="NOT_EVALUATED",
                        latency_ms=elapsed,
                        adapter_queue_wait_ms=queue_wait,
                        inference_latency_ms=inference_elapsed,
                        input_tokens=None,
                        output_tokens=None,
                        fallback_reason="PREDICTION_FAILED",
                        model_digest=self._model_digest,
                        tokenizer_digest=self._tokenizer_digest,
                        adapter_device_probe_ms=self._adapter_device_probe_ms,
                        checkpoint_verification_ms=load_stages.get("checkpoint_verification_ms"),
                        provider_session_load_ms=load_stages.get("provider_session_load_ms"),
                    )
                    outcome = LayaRuntimeOutcome(decision=failed, runtime=runtime)
                    if outcome_recorder is not None:
                        try:
                            outcome_recorder(request, decision_input, outcome)
                            outcome = LayaRuntimeOutcome(
                                decision=failed, runtime=runtime, capture_status="captured"
                            )
                        except Exception:
                            outcome = LayaRuntimeOutcome(
                                decision=failed, runtime=runtime, capture_status="failed"
                            )
                    return outcome
                inference_elapsed = max(0.0, (self._clock() - inference_started) * 1000.0)
                if not math.isfinite(inference_elapsed):
                    inference_elapsed = 0.0
                elapsed = max(0.0, (self._clock() - started) * 1000.0)
                if not math.isfinite(elapsed):
                    elapsed = 0.0
                decision = self._decode(request, result)
                selected = self._selected_device
                if selected is None:
                    raise RuntimeError("selected Laya device metadata is unavailable")
                receipt = None
                if (type(model) is _LayaWorkerSession and getattr(model, "_openvino_npu", False)
                        and selected.provider == "openvino" and selected.device == "NPU"
                        and selected.device_class == "npu" and decision.status is DecisionStatus.SUCCESS
                        and self._model_digest and self._tokenizer_digest):
                    dispatch = (_dispatch_digest([state, questions]), _dispatch_digest(result))
                    if getattr(model, "_last_npu_dispatch", None) == dispatch:
                        receipt = _ManagedNpuReceipt({
                            "schema": "laya-npu-dispatch/1", "decision_id": request.decision_id,
                            "model_id": "convaiinnovations/laya-multilingual", "revision": self.revision,
                            "repository_id": request.repository_id, "task_id": request.task_id, "session_id": request.session_id,
                            "evidence_ids": list(request.evidence_ids),
                            "category": request.category.value, "suggestion": decision.suggestion,
                            "input_sha256": dispatch[0],
                            "result_sha256": _dispatch_digest({"category": request.category.value, "suggestion": decision.suggestion}),
                            "model_digest": self._model_digest, "tokenizer_digest": self._tokenizer_digest,
                            "provider": selected.provider, "device": selected.device,
                            "runtime_version": selected.runtime_version, "execution_devices": ["NPU"],
                        })
                runtime = LayaRuntimeMetadata(
                    model_id="convaiinnovations/laya-multilingual",
                    revision=self.revision,
                    provider=selected.provider,
                    runtime_version=selected.runtime_version,
                    device=selected.device,
                    device_class=selected.device_class,
                    device_name=selected.device_name,
                    parameter_device=selected.device,
                    execution_verification="VERIFIED" if receipt is not None else "NOT_VERIFIED",
                    quality_status="NOT_EVALUATED",
                    latency_ms=elapsed,
                    adapter_queue_wait_ms=queue_wait,
                    inference_latency_ms=inference_elapsed,
                    execution_receipt=receipt,
                    input_tokens=self._tokens(result, "input_tokens") if isinstance(result, Mapping) else None,
                    output_tokens=self._tokens(result, "output_tokens") if isinstance(result, Mapping) else None,
                    fallback_reason=self._loaded_device_fallback,
                    model_digest=self._model_digest,
                    tokenizer_digest=self._tokenizer_digest,
                    adapter_device_probe_ms=self._adapter_device_probe_ms,
                    checkpoint_verification_ms=load_stages.get("checkpoint_verification_ms"),
                    provider_session_load_ms=load_stages.get("provider_session_load_ms"),
                )
                outcome = LayaRuntimeOutcome(decision=decision, runtime=runtime)
                if outcome_recorder is not None:
                    try:
                        outcome_recorder(request, decision_input, outcome)
                        outcome = LayaRuntimeOutcome(
                            decision=decision, runtime=runtime, capture_status="captured"
                        )
                    except Exception:
                        # Outcome capture cannot alter the active advisory decision.
                        outcome = LayaRuntimeOutcome(
                            decision=decision, runtime=runtime, capture_status="failed"
                        )
                return outcome
        except BudgetExceededError:
            raise
        except _LayaCleanupUnconfirmed as error:
            failed = DecisionResult(request=request, success=False, status=DecisionStatus.ERROR,
                suggestion=None, reason_codes=("OUTCOME_UNKNOWN",))
            return LayaRuntimeOutcome(decision=failed, runtime=None, execution_error={
                "success": False, "error": str(error), "outcome_unknown": True,
                "cleanup_unconfirmed": True, "terminal": False, "retryable": False})
        except Exception as exc:
            _LOGGER.warning(
                "Laya decision unavailable; category=%s", _laya_failure_category(exc),
            )
            reason = "MODEL_UNAVAILABLE"
            failed = DecisionResult(
                request=request,
                success=False,
                status=DecisionStatus.ERROR,
                suggestion=None,
                reason_codes=(reason,),
            )
            return LayaRuntimeOutcome(decision=failed, runtime=None)
        finally:
            try:
                if failed_device is not None:
                    # The request ended and the inference context released its
                    # slot. Retire only the failed provider after confirmed cleanup;
                    # never repeat the uncertain decision on another device.
                    try:
                        released = session_lifecycle.poll_idle_unload(force=True)
                    except Exception:
                        released = "close_failed"
                    if released not in {"unloaded", "no_session"}:
                        self._capacity_provider_cleanup_unconfirmed = True
            finally:
                self._call_lock.release()

    @staticmethod
    def _decode(request: DecisionRequest, result: Any) -> DecisionResult:
        if not isinstance(result, Mapping):
            return DecisionResult(
                request=request, success=False, status=DecisionStatus.ERROR,
                suggestion=None, reason_codes=("INVALID_OUTPUT",),
            )
        answers = result.get("answers")
        answer = answers.get(request.category.value) if isinstance(answers, Mapping) else None
        if not isinstance(answer, Mapping):
            return DecisionResult(
                request=request, success=True, status=DecisionStatus.ABSTAIN,
                suggestion=None, reason_codes=("LOW_SIGNAL",),
            )
        suggestion = answer.get("choice")
        if not isinstance(suggestion, str) or suggestion not in request.options:
            return DecisionResult(
                request=request, success=False, status=DecisionStatus.ERROR,
                suggestion=None, reason_codes=("INVALID_OUTPUT",),
            )
        return DecisionResult(
            request=request, success=True, status=DecisionStatus.SUCCESS,
            suggestion=suggestion, reason_codes=("EVIDENCE_SUFFICIENT",),
        )
