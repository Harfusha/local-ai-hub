"""Owned process boundary for non-preemptible CUDA NLP calls."""
from __future__ import annotations

from contextlib import redirect_stdout
import json
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any, Callable
import weakref

from .process_utils import popen_managed, terminate_tree

_INPUT_LIMIT = 1024 * 1024
_OUTPUT_LIMIT = 32 * 1024 * 1024
_IDLE_WORKER_SECONDS = 60.0
OWNED_NLP_LOAD_TIMEOUT_SECONDS = 120.0


def cuda_storage_bytes(model: Any, device: str) -> int:
    """Count unique tensor storage on one explicit CUDA device."""
    if not isinstance(device, str) or not re.fullmatch(r'cuda:\d+', device.casefold()):
        return 0
    module = getattr(model, 'model', model)
    seen, total = set(), 0
    try:
        for tensors in (module.parameters(), module.buffers()):
            for tensor in tensors:
                if str(tensor.device).casefold() != device.casefold():
                    continue
                storage = tensor.untyped_storage()
                pointer, size = storage.data_ptr(), storage.nbytes()
                if pointer and pointer not in seen and size > 0:
                    seen.add(pointer)
                    total += size
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return 0
    return total


def _windows_avx512_available() -> bool:
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        # Windows feature 41 includes operating-system support for AVX-512F.
        return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(41))
    except (AttributeError, OSError):
        return True


def _cuda_worker_environment(kwargs: dict[str, Any]) -> dict[str, str] | None:
    device = str(kwargs.get("device", "")).lower()
    if (sys.platform != "win32" or not (device == "cuda" or device.startswith("cuda:"))
            or "CUBLASLT_DISABLE_CPU_INSTRUCTIONS_MASK" in os.environ
            or _windows_avx512_available()):
        return None
    # cuBLASLt may otherwise dispatch AVX-512 despite disabled Windows XState.
    env = os.environ.copy()
    env["CUBLASLT_DISABLE_CPU_INSTRUCTIONS_MASK"] = "1"
    return env


def _model_worker_environment(kwargs: dict[str, Any]) -> dict[str, str]:
    # Set native math-library limits before the worker imports NumPy/Torch.
    # Otherwise each concurrent worker may allocate a full BLAS thread pool.
    env = _cuda_worker_environment(kwargs) or os.environ.copy()
    for name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        try:
            requested = int(env.get(name, "1"))
        except (TypeError, ValueError):
            requested = 1
        env[name] = str(max(1, min(4, requested)))
    return env


def _safe_worker_error(value: object) -> str:
    """Return a fixed diagnostic category without exposing worker text."""
    text = str(value).casefold()
    if ("out of memory" in text or "memoryerror" in text or "cuda_error_out_of_memory" in text
            or "os error 1455" in text):
        return "model worker out of memory"
    if "no module named" in text or "modulenotfounderror" in text:
        return "model worker dependency unavailable"
    if "e5 cuda" in text:
        return "model worker precision contract failed"
    if "model response is not valid json" in text:
        return "model response is not valid JSON"
    if "model response exceeds byte limit" in text:
        return "model response exceeds byte limit"
    if "permission denied" in text or "permissionerror" in text:
        return "model worker access denied"
    return "model worker reported an error"


class _ModelProcessCleanupUnconfirmed(RuntimeError):
    def __init__(self, transport: _ModelProcess) -> None:
        super().__init__("model process startup cleanup unconfirmed")
        self.transport = transport


class _ModelProcess:
    def __init__(self, argv: list[str], *, env: dict[str, str] | None = None) -> None:
        self._responses: queue.Queue[Any] = queue.Queue(maxsize=2)
        self._lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._sequence = 0
        self._closed = False
        self.closed_event = threading.Event()
        self._writers: list[threading.Thread] = []
        self._stderr_tail = bytearray()
        self._stderr_lock = threading.Lock()
        self._stderr_ready = threading.Event()
        self._reader = threading.Thread(target=self._read, daemon=True, name="model-response")
        self._stderr_reader = threading.Thread(target=self._read_stderr, daemon=True, name="model-stderr")
        self.process = popen_managed(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self._stdin, self._stdout, self._stderr = self.process.stdin, self.process.stdout, self.process.stderr
        try:
            if self._stdin is None or self._stdout is None or self._stderr is None:
                raise RuntimeError("model process pipes unavailable")
            self._stderr_reader.start()
            self._reader.start()
        except BaseException:
            try:
                self.close()
            except Exception as cleanup_error:
                raise _ModelProcessCleanupUnconfirmed(self) from cleanup_error
            raise

    def _read_stderr(self) -> None:
        try:
            assert self._stderr is not None
            reader = getattr(self._stderr, "read1", self._stderr.read)
            while True:
                chunk = reader(4096)
                if not chunk:
                    return
                with self._stderr_lock:
                    self._stderr_tail.extend(chunk)
                    if len(self._stderr_tail) > 8192:
                        del self._stderr_tail[:-8192]
                self._stderr_ready.set()
        except (OSError, ValueError):
            return

    def _worker_failure_context(self) -> str:
        details = []
        exit_code = self.process.poll()
        if exit_code is None:
            try:
                exit_code = self.process.wait(timeout=0.05)
            except subprocess.TimeoutExpired:
                pass
        if exit_code is not None:
            details.append(f"worker exit code: {exit_code}")
        with self._stderr_lock:
            has_stderr = bool(self._stderr_tail)
        if not has_stderr:
            # Give the bounded stderr reader a chance to catch up when the
            # worker wrote its diagnostic just before the request deadline.
            self._stderr_ready.wait(timeout=0.2)
        with self._stderr_lock:
            stderr = bytes(self._stderr_tail).decode("utf-8", "replace").strip()
        if stderr:
            details.append(_safe_worker_error(stderr))
        return f" ({'; '.join(details)})" if details else ""

    def _read(self) -> None:
        try:
            assert self._stdout is not None
            while True:
                raw = self._stdout.readline(_OUTPUT_LIMIT + 1)
                if not raw:
                    self._stderr_reader.join(timeout=0.2)
                    item = None
                elif len(raw) > _OUTPUT_LIMIT or not raw.endswith(b"\n"):
                    item = ValueError("model response exceeds byte limit")
                else:
                    item = json.loads(raw)
                self._responses.put_nowait(item)
                if item is None or isinstance(item, Exception):
                    return
        except (ValueError, OSError, queue.Full) as exc:
            try:
                self._responses.put_nowait(exc)
            except queue.Full:
                pass

    def request(self, payload: dict[str, Any], *, timeout: float) -> dict[str, Any]:
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 300:
            raise ValueError("model timeout must be finite and within (0,300]")
        raw = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(raw) > _INPUT_LIMIT:
            raise ValueError("model request exceeds byte limit")
        from .auxiliary_execution import auxiliary_timeout, check_auxiliary_budget

        timeout = auxiliary_timeout(timeout)
        deadline = time.monotonic() + timeout
        while not self._lock.acquire(timeout=min(0.05, max(0.0, deadline - time.monotonic()))):
            check_auxiliary_budget("model request lock")
            if time.monotonic() >= deadline:
                raise TimeoutError("model request lock timed out")
        try:
            check_auxiliary_budget("model handoff")
            if self._closed:
                raise RuntimeError("model process is closed")
            self._sequence += 1
            raw = json.dumps({**payload, "request_id": self._sequence}, allow_nan=False, separators=(",", ":")).encode("utf-8") + b"\n"
            if len(raw) > _INPUT_LIMIT:
                raise ValueError("model request exceeds byte limit")
            stdin = self._stdin
            assert stdin is not None
            written, failures = threading.Event(), []

            def write() -> None:
                try:
                    stdin.write(raw)
                    stdin.flush()
                except (OSError, ValueError) as exc:
                    failures.append(exc)
                finally:
                    written.set()

            writer = threading.Thread(target=write, daemon=True, name="model-request")
            self._writers = [thread for thread in self._writers if thread.is_alive()]
            self._writers.append(writer)
            writer.start()
            while not written.wait(min(0.05, max(0.0, deadline - time.monotonic()))):
                check_auxiliary_budget("model request write")
                if time.monotonic() >= deadline:
                    raise TimeoutError("model request write timed out" + self._worker_failure_context())
            if failures:
                raise RuntimeError("model request pipe failed") from failures[0]
            while True:
                check_auxiliary_budget("model response")
                try:
                    response = self._responses.get(timeout=min(0.05, max(0.0, deadline - time.monotonic())))
                    break
                except queue.Empty:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("model operation timed out" + self._worker_failure_context()) from None
            if isinstance(response, Exception):
                raise response
            if not isinstance(response, dict) or response.get("request_id") != self._sequence:
                raise RuntimeError(
                    "model response identity mismatch or unexpected EOF"
                    + self._worker_failure_context()
                )
            if response.get("success") is not True:
                raise RuntimeError(_safe_worker_error(response.get("error", "")))
            return response
        except BaseException:
            self.close()
            raise
        finally:
            self._lock.release()

    def close(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            if not getattr(self, "_tree_drained", False):
                if not terminate_tree(self.process.pid, process_handle=self.process, grace_seconds=0.2):
                    raise RuntimeError("model process tree cleanup unconfirmed")
                self._tree_drained = True
            try:
                self.process.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                raise RuntimeError("model process cleanup unconfirmed") from None
            for thread in [self._reader, self._stderr_reader, *self._writers]:
                if thread is not threading.current_thread() and thread.ident is not None:
                    thread.join(timeout=0.5)
            if any(thread.is_alive() for thread in [self._reader, self._stderr_reader, *self._writers]):
                raise RuntimeError("model pipe cleanup unconfirmed")
            for stream in (self._stdin, self._stdout, self._stderr):
                if stream is not None:
                    stream.close()
            finalizer = getattr(self.process, "_local_ai_job_finalizer", None)
            if finalizer is not None:
                finalizer()
            self._closed = True
            self.closed_event.set()


class DrainedModelLoadTimeout(TimeoutError):
    """The owned worker and its pipes were closed after a load timeout."""


class ModelLoadCleanupUnconfirmed(RuntimeError):
    """A failed constructor whose worker still needs an owner for cleanup."""

    def __init__(self, owner: OwnedNLPModel) -> None:
        super().__init__("model worker cleanup unconfirmed")
        self.owner = owner


class OwnedNLPModel:
    owned_process = True

    def __init__(self, kind: str, model_name: str, kwargs: dict[str, Any], *, max_length: int,
                 allow_downloads: bool = False, cuda_precision_contract: str | None = None,
                 source_current: Callable[[], bool] | None = None) -> None:
        if kind not in ("embedding", "reranker"):
            raise ValueError("unsupported owned model kind")
        source = str(Path(__file__).resolve().parent.parent)
        code = f"import sys;sys.path.insert(0,{source!r});from local_ai_hub.owned_model import worker_main;worker_main()"
        self._argv = [sys.executable, "-u", "-c", code]
        self._env = _model_worker_environment(kwargs)
        self._spec: dict[str, Any] = {"operation": "load", "kind": kind, "model_name": model_name,
                      "kwargs": dict(kwargs), "max_length": max_length, "allow_downloads": allow_downloads is True}
        self._source_current = source_current
        if cuda_precision_contract is not None:
            from .embedding_contracts import _E5_CUDA_PRECISION
            if cuda_precision_contract != _E5_CUDA_PRECISION or not callable(source_current):
                raise ValueError("verified E5 CUDA source contract required")
            self._spec["cuda_precision_contract"] = cuda_precision_contract
        self._worker_lock = threading.RLock()
        self._idle_timer: threading.Timer | None = None
        self._generation = 0
        self._idle_deadline = 0.0
        self._closed = False
        self._transport: _ModelProcess | None = None
        self._worker_ready = False
        self._finalizer: weakref.finalize[[], Any] | None = None
        try:
            with self._worker_lock:
                metadata = self._start_worker()
                self._metadata = metadata
            self.model_name = metadata["model_name"]
            self.prompts = metadata.get("prompts", {})
            self.default_prompt_name = metadata.get("default_prompt_name")
            self.config = SimpleNamespace(_commit_hash=metadata.get("revision"))
            self.max_seq_length = metadata.get("max_seq_length", max_length)
            self.cuda_precision_contract = metadata.get("cuda_precision_contract")
            self.cuda_device = metadata.get("cuda_device")
            self._schedule_idle()
        except BaseException:
            if self._transport is not None:
                try:
                    self._stop_worker()
                except Exception as cleanup_error:
                    raise ModelLoadCleanupUnconfirmed(self) from cleanup_error
            raise

    def _start_worker(self) -> dict[str, Any]:
        precision = self._spec.get("cuda_precision_contract")
        if precision is not None and (self._source_current is None or self._source_current() is not True):
            raise RuntimeError("verified E5 source changed before CUDA load")
        try:
            transport = _ModelProcess(self._argv, env=self._env)
        except _ModelProcessCleanupUnconfirmed as error:
            self._transport = error.transport
            self._finalizer = weakref.finalize(self, error.transport.close)
            raise
        self._transport = transport
        self._finalizer = weakref.finalize(self, transport.close)
        self._worker_ready = False
        try:
            metadata = transport.request(self._spec, timeout=OWNED_NLP_LOAD_TIMEOUT_SECONDS)
            resident_bytes = metadata.pop('resident_cuda_bytes', 0)
            if precision is not None and (metadata.get("cuda_precision_contract") != precision
                    or metadata.get("cuda_device") != self._spec["kwargs"]["device"]
                    or metadata.get("model_name") != self._spec["model_name"]
                    or metadata.get("max_seq_length") != 512 or self._source_current is None
                    or self._source_current() is not True):
                raise RuntimeError("E5 CUDA physical receipt or verified source changed")
            if hasattr(self, "_metadata") and metadata != self._metadata:
                raise RuntimeError("reloaded model identity changed")
        except BaseException as error:
            self._stop_worker()
            if isinstance(error, TimeoutError) and getattr(transport, "closed_event", None) is not None and transport.closed_event.is_set():
                raise DrainedModelLoadTimeout(str(error)) from error
            raise
        self._resident_cuda_bytes = resident_bytes if type(resident_bytes) is int and resident_bytes > 0 else 0
        self._resident_since = time.time()
        self._worker_ready = True
        return metadata

    def worker_alive(self) -> bool:
        """Cheap advisory: the lazy wrapper can outlive its actual native worker."""
        transport = self._transport
        try:
            return bool(not self._closed and transport is not None
                        and not getattr(transport, "_closed", False) and transport.process.poll() is None)
        except (OSError, AttributeError):
            return False

    def resident_cuda_storage(self) -> tuple[int, float | None]:
        with self._worker_lock:
            if self._transport is None or self._transport.process.poll() is not None:
                return 0, None
            return self._resident_cuda_bytes, self._resident_since

    @staticmethod
    def _expire_worker(reference: weakref.ReferenceType[OwnedNLPModel], generation: int) -> None:
        owner = reference()
        if owner is None:
            return
        with owner._worker_lock:
            if owner._closed or generation != owner._generation:
                return
            owner._idle_timer = None
            remaining = owner._idle_deadline - time.monotonic()
            if remaining > 0:
                owner._start_idle_timer(remaining)
                return
            owner._stop_worker()

    def expire_idle_worker(self) -> bool:
        """Apply normal idle expiry early, without waiting behind inference."""
        if not self._worker_lock.acquire(blocking=False):
            return False
        try:
            if self._closed or self._transport is None or not self._worker_ready:
                return False
            self._stop_worker()
            return True
        finally:
            self._worker_lock.release()

    def _schedule_idle(self) -> None:
        self._idle_deadline = time.monotonic() + _IDLE_WORKER_SECONDS
        if self._idle_timer is not None:
            return
        self._start_idle_timer(_IDLE_WORKER_SECONDS)

    def _start_idle_timer(self, delay: float) -> None:
        self._generation += 1
        timer = threading.Timer(delay, self._expire_worker,
                                args=(weakref.ref(self), self._generation))
        timer.daemon = True
        self._idle_timer = timer
        timer.start()

    def _stop_worker(self) -> None:
        self._worker_ready = False
        if self._transport is not None:
            self._transport.close()
            if self._finalizer is not None:
                self._finalizer.detach()
            self._transport = None
            self._resident_cuda_bytes = 0
            self._finalizer = None

    def _request(self, request: dict[str, Any], *, timeout: float) -> dict[str, Any]:
        # Serialize expiry with inference, including lazy reload.
        with self._worker_lock:
            if self._closed:
                raise RuntimeError("model is closed")
            try:
                if self._transport is not None and not self._worker_ready:
                    self._stop_worker()
                if self._transport is None:
                    self._start_worker()
                if self._transport is None:
                    raise RuntimeError("model worker failed to start")
                return self._transport.request(request, timeout=timeout)
            except BaseException:
                self._stop_worker()
                raise
            finally:
                if self._transport is not None:
                    self._schedule_idle()

    def encode(self, items: Any, **kwargs: Any) -> Any:
        if not isinstance(items, (list, tuple)) or not items:
            return self._request({"operation": "encode", "items": items, "kwargs": kwargs}, timeout=60)["value"]
        base_bytes = len(json.dumps(
            {"operation": "encode", "items": [], "kwargs": kwargs},
            allow_nan=False, separators=(",", ":"),
        ).encode("utf-8")) + 64 - 2
        batches: list[list[Any]] = []
        batch: list[Any] = []
        batch_bytes = base_bytes
        for item in items:
            item_bytes = len(json.dumps(item, allow_nan=False, separators=(",", ":")).encode("utf-8"))
            added_bytes = item_bytes + int(bool(batch))
            if batch and batch_bytes + added_bytes > _INPUT_LIMIT:
                batches.append(batch)
                batch = []
                batch_bytes = base_bytes
                added_bytes = item_bytes
            if batch_bytes + added_bytes > _INPUT_LIMIT:
                raise ValueError("model request exceeds byte limit")
            batch.append(item)
            batch_bytes += added_bytes
        if batch:
            batches.append(batch)
        if len(batches) > 1:
            from .request_budget import current_execution_budget

            if current_execution_budget() is not None:
                # The adapter admitted one physical batch. Splitting at the
                # transport boundary would silently add encoder invocations.
                raise ValueError("admitted physical embedding batch exceeds the transport byte limit")
        values: list[Any] = []
        for batch in batches:
            values.extend(self._request(
                {"operation": "encode", "items": batch, "kwargs": kwargs}, timeout=60,
            )["value"])
        return values

    def predict(self, items: Any, **kwargs: Any) -> Any:
        return self._request({"operation": "predict", "items": items, "kwargs": kwargs}, timeout=60)["value"]

    def close(self) -> None:
        with self._worker_lock:
            self._closed = True
            self._generation += 1
            if self._idle_timer is not None:
                self._idle_timer.cancel()
            self._stop_worker()

    @property
    def cleanup_event(self) -> threading.Event | None:
        if self._transport is None:
            event = threading.Event()
            event.set()
            return event
        return self._transport.closed_event


def _load(spec: dict[str, Any]) -> Any:
    from sentence_transformers import CrossEncoder, SentenceTransformer
    kind = spec["kind"]
    if kind not in ("embedding", "reranker"):
        raise ValueError("unsupported model kind")
    constructor = SentenceTransformer if kind == "embedding" else CrossEncoder
    kwargs, name = dict(spec["kwargs"]), spec["model_name"]
    precision = spec.get("cuda_precision_contract")
    if precision is not None:
        from .embedding_contracts import _E5_CUDA_PRECISION, _E5_REVISION
        import torch

        path = Path(name)
        device = kwargs.get("device")
        if (precision != _E5_CUDA_PRECISION or kind != "embedding" or not path.is_absolute()
                or path.name != _E5_REVISION or path.parent.name != "snapshots"
                or path.parent.parent.name != "models--intfloat--multilingual-e5-small"
                or not isinstance(device, str) or re.fullmatch(r"cuda:(?:0|[1-9][0-9]{0,2})", device) is None
                or spec.get("allow_downloads") is not False or kwargs.get("trust_remote_code") is not False
                or spec.get("max_length") != 512 or kwargs.get("model_kwargs")):
            raise ValueError("explicit verified CUDA E5 checkpoint required")
        torch.set_float32_matmul_precision("highest")
        torch.backends.cuda.matmul.allow_tf32 = False
        torch.backends.cudnn.allow_tf32 = False
        kwargs["model_kwargs"] = {"dtype": torch.float32}

    def construct(model_name: str, options: dict[str, Any]) -> Any:
        try:
            return constructor(model_name, local_files_only=True, **options)
        except Exception:
            from pathlib import Path
            import os
            clean_name = str(model_name).replace("/", "--")
            bases = []
            if os.environ.get("HF_HOME"):
                bases.append(Path(os.environ["HF_HOME"]) / "hub")
            bases.extend([
                Path.home() / ".cache" / "huggingface" / "hub",
                Path(os.path.expanduser("~")) / ".cache" / "huggingface" / "hub",
            ])
            user_prof = os.environ.get("USERPROFILE")
            if user_prof:
                bases.append(Path(user_prof) / ".cache" / "huggingface" / "hub")
            if os.name == "nt":
                sys_drive = os.environ.get("SystemDrive", "C:")
                if not sys_drive.endswith(("\\", "/")):
                    sys_drive += "\\"
                usr_name = os.environ.get("USERNAME")
                if usr_name:
                    bases.append(Path(sys_drive) / "Users" / usr_name / ".cache" / "huggingface" / "hub")
            seen = set()
            for base in bases:
                b_str = str(base.resolve(strict=False))
                if b_str in seen:
                    continue
                seen.add(b_str)
                hub_dir = base / f"models--{clean_name}" / "snapshots"
                if hub_dir.is_dir():
                    requested_revision = options.get("revision")
                    for snapshot in hub_dir.iterdir():
                        if requested_revision is not None:
                            # A local directory ignores the loader's revision
                            # argument. Only a full immutable snapshot ID can
                            # prove that this fallback honors the request.
                            if (not isinstance(requested_revision, str)
                                    or len(requested_revision) not in {40, 64}
                                    or any(c not in "0123456789abcdefABCDEF" for c in requested_revision)
                                    or snapshot.name.casefold() != requested_revision.casefold()):
                                continue
                        if snapshot.is_dir() and (snapshot / "config.json").exists() and ((snapshot / "model.safetensors").exists() or (snapshot / "pytorch_model.bin").exists()):
                            return constructor(str(snapshot), **options)
            if spec.get("allow_downloads") is not True:
                raise
            return constructor(model_name, **options)

    # A resolved snapshot already identifies the model. Replacing it after a
    # load failure can mix embedding spaces and conceal the original exception.
    if Path(name).is_absolute() or Path(name).is_dir():
        model = constructor(name, local_files_only=True, **kwargs)
    else:
        try:
            model = construct(name, kwargs)
        except Exception:
            if kind != "embedding" or name == "BAAI/bge-small-en-v1.5" or kwargs.get("revision") is not None:
                raise
            name = "BAAI/bge-small-en-v1.5"
            kwargs["trust_remote_code"] = False
            kwargs.pop("revision", None)
            model = construct(name, kwargs)
    if kind == "embedding" and hasattr(model, "max_seq_length"):
        maximum = model.max_seq_length or 512
        try:
            maximum = getattr(model[0].auto_model.config, "max_position_embeddings", maximum) or maximum
        except (AttributeError, IndexError, TypeError):
            pass
        model.max_seq_length = min(int(spec["max_length"]), int(maximum))
    candidates = [model]
    try:
        candidates.extend([model[0], model[0].auto_model])
    except (AttributeError, IndexError, KeyError, TypeError):
        pass
    revision = next((getattr(getattr(item, "config", None), "_commit_hash", None) for item in candidates
                     if getattr(getattr(item, "config", None), "_commit_hash", None)), None)
    prompts = getattr(model, "prompts", {}) or {}
    default_prompt = getattr(model, "default_prompt_name", None)
    if (not isinstance(prompts, dict) or len(prompts) > 64
            or any(not isinstance(key, str) or not isinstance(value, str) for key, value in prompts.items())
            or len(json.dumps(prompts, ensure_ascii=False).encode("utf-8")) > 65536
            or (default_prompt is not None and (not isinstance(default_prompt, str) or default_prompt not in prompts))):
        raise ValueError("model prompt metadata exceeds its bounded contract")
    receipt = {"model_name": name, "max_seq_length": getattr(model, "max_seq_length", spec["max_length"]),
               "revision": revision, "prompts": prompts, "default_prompt_name": default_prompt}
    if precision is not None:
        model.eval()
        count = 0
        for parameter in model.parameters():
            if str(parameter.device).casefold() != device or parameter.dtype != torch.float32:
                raise RuntimeError("E5 CUDA parameter device or FP32 precision mismatch")
            count += 1
        if (count == 0 or model.get_sentence_embedding_dimension() != 384 or model.max_seq_length != 512
                or torch.get_float32_matmul_precision() != "highest"
                or torch.backends.cuda.matmul.allow_tf32 or torch.backends.cudnn.allow_tf32):
            raise RuntimeError("E5 CUDA physical precision or embedding contract invalid")
        receipt.update(cuda_precision_contract=precision, cuda_device=device)
    return model, receipt


def worker_main() -> None:
    model, kind = None, None
    source, output = sys.stdin.buffer, sys.stdout
    while True:
        raw = source.readline(_INPUT_LIMIT + 1)
        if not raw or len(raw) > _INPUT_LIMIT:
            return
        request_id = None
        try:
            request = json.loads(raw)
            request_id = request["request_id"]
            operation = request["operation"]
            with redirect_stdout(sys.stderr):
                if operation == "load" and model is None:
                    model, value = _load(request)
                    kind = request["kind"]
                    if kind == 'reranker':
                        value['resident_cuda_bytes'] = cuda_storage_bytes(model, request['kwargs'].get('device'))
                elif (operation, kind) in (("encode", "embedding"), ("predict", "reranker")):
                    value = getattr(model, operation)(request["items"], **request["kwargs"])
                    value = {"value": value.tolist() if hasattr(value, "tolist") else value}
                else:
                    raise ValueError("unsupported model operation")
            response = {**value, "success": True, "request_id": request_id}
        except Exception as exc:
            response = {"success": False, "request_id": request_id, "error": f"{type(exc).__name__}: {exc}"[:2000]}
        try:
            encoded = json.dumps(response, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError, OverflowError) as exc:
            # Model output can contain non-finite scores or unsupported scalar
            # objects. Report a request-bound protocol failure instead of
            # letting the worker exit and making the parent see an unexplained EOF.
            response = {
                "success": False,
                "request_id": request_id,
                "error": f"model response is not valid JSON: {type(exc).__name__}: {str(exc)[:1000]}",
            }
            encoded = json.dumps(response, allow_nan=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > _OUTPUT_LIMIT - 1:
            encoded = json.dumps({"success": False, "request_id": request_id, "error": "model response exceeds byte limit"}, separators=(",", ":"))
        output.write(encoded + "\n")
        output.flush()
