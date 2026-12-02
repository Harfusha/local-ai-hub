from __future__ import annotations

import hashlib
import math
import os
from pathlib import Path
import threading
import time
from typing import Any

from .cache import SQLiteCache, SingleFlightGroup, TieredCache, stable_hash
from .priority_gate import CooperativePriorityGate
from .accelerators import automatic_embedding_candidates, openvino_cache_dir, openvino_device_candidates
from .state_paths import configured_state_dir
from .model_lifecycle import acquire_locks, load_model, release_model, uses_torch_cuda
from .execution_admission import installed_policy, request_budgeted
from .request_budget import BudgetExceededError, current_execution_budget
from .auxiliary_execution import (
    AuxiliaryAdmissionError, admit_auxiliary, auxiliary_call, auxiliary_identity,
    auxiliary_model_tokens, auxiliary_preflight, auxiliary_timeout, auxiliary_tokens, check_auxiliary_budget, run_auxiliary_shared,
)


def _safe_int(val: Any, default: int, min_val: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        if isinstance(val, float) and not math.isfinite(val):
            return default
        i = int(val)
        return max(min_val, i)
    except (ValueError, TypeError, OverflowError):
        return default


class Reranker:
    def __init__(self, config: dict[str, Any] | None = None, *, training_collector: Any = None):
        cfg = config if isinstance(config, dict) else {}
        self.config = cfg
        self.training_collector = training_collector
        models_cfg = cfg.get("models", {}) if isinstance(cfg.get("models"), dict) else {}
        features_cfg = cfg.get("features", {}) if isinstance(cfg.get("features"), dict) else {}
        cpu_cfg = cfg.get("cpu_retrieval", {}) if isinstance(cfg.get("cpu_retrieval"), dict) else {}
        cache_cfg = cfg.get("cache", {}) if isinstance(cfg.get("cache"), dict) else {}

        raw_model = models_cfg.get("reranker")
        self.model_name = str(raw_model or "BAAI/bge-reranker-base").replace("\x00", "").strip() or "BAAI/bge-reranker-base"
        self.device = str(models_cfg.get("reranker_device", "cpu")).replace("\x00", "").strip() or "cpu"
        self.backend = str(models_cfg.get("reranker_backend", "torch")).replace("\x00", "").strip().lower() or "torch"
        self.active_backend: str | None = None
        self.active_device: str | None = None
        self._candidates: list[tuple[str, str]] | None = None
        self._candidate_index = -1
        self.enabled = bool(features_cfg.get("reranker", True))
        self.batch_size = max(1, _safe_int(cpu_cfg.get("reranker_batch_size"), 16))
        self.max_length = max(128, _safe_int(cpu_cfg.get("reranker_max_length"), 1024))
        self._model = None
        self._load_lock = threading.Lock()
        self._predict_lock = threading.Lock()
        self._cpu_gate = CooperativePriorityGate(_safe_int(cpu_cfg.get("foreground_priority"), 3))
        self._load_error: str | None = None
        self._load_error_time: float = 0.0
        self._fallback_reason: str | None = None
        self.flight_group = SingleFlightGroup(shards=16, default_timeout_seconds=60.0)
        self._gpu_reservation_path = configured_state_dir(cfg) / "external-gpu-reservation"
        from .external_gpu_reservation import ExternalGpuReservationStore

        self._gpu_reservation_store = ExternalGpuReservationStore(self._gpu_reservation_path)
        self.cache_enabled = bool(cache_cfg.get("reranker", True))
        self.cache = TieredCache(
            SQLiteCache(
                configured_state_dir(cfg) / "cache.sqlite",
                namespace=f"rerank:{self.model_name}",
                ttl_seconds=_safe_int(cache_cfg.get("reranker_ttl_seconds"), 14 * 86400),
                max_entries=_safe_int(cache_cfg.get("reranker_max_entries"), 100_000),
            ),
            l1_entries=_safe_int(cache_cfg.get("l1_reranker_entries"), 4096),
            l1_ttl_seconds=_safe_int(cache_cfg.get("l1_reranker_ttl_seconds"), 3600),
        )
        self._cache_hits = 0
        self._computed = 0
        self._execution_local = threading.local()

    def set_training_collector(self, collector: Any) -> None:
        self.training_collector = collector

    def is_enabled(self) -> bool:
        return self.enabled

    def is_loaded(self) -> bool:
        return self._model is not None

    def prewarm(self) -> bool:
        """Preload the configured reranker model onto its target device."""
        if not self.enabled:
            return False
        return self._ensure_model()

    def active_model_name(self) -> str:
        return self.model_name

    def _loaded_model_revision(self) -> str | None:
        model = self._model
        for candidate in (model, getattr(model, "model", None)):
            config = getattr(candidate, "config", None)
            revision = getattr(config, "_commit_hash", None)
            if isinstance(revision, str) and revision.strip():
                value = revision.strip().lower()
                if len(value) in {40, 64} and all(char in "0123456789abcdef" for char in value):
                    return value
        return None

    def _execution_identity(self) -> str:
        backend = self.active_backend or self.backend
        device = str(self.active_device or self.device or "cpu").strip().lower()
        revision = self._loaded_model_revision() or ""
        return stable_hash({
            "backend": backend,
            "device": device,
            "model": self.model_name,
            "revision": revision,
            "max_length": self.max_length,
        })

    def _cache_identity(self, *, allow_cpu_fallback: bool = True) -> str | None:
        if self._loaded_model_revision() is None:
            return None
        return stable_hash({
            "execution": self._execution_identity(),
            "allow_cpu_fallback": allow_cpu_fallback,
            "qualification": getattr(getattr(self, "_execution_local", None), "qualification_id", ""),
        })

    def _candidate_specs(self) -> list[tuple[str, str]]:
        if self.backend == "auto":
            requested = str(self.device).strip()
            if requested.lower() != "auto":
                if requested.lower() == "cpu":
                    return [("torch", "cpu")]
                if requested.upper().startswith(("NPU", "GPU")):
                    selected = [("openvino", item) for item in openvino_device_candidates(self.config, requested)]
                    if requested.upper().startswith("NPU") and not selected:
                        selected = [candidate for candidate in automatic_embedding_candidates(self.config)
                                    if candidate[0] == "onnx-vitisai"]
                    return selected
                if requested.lower() in {"directml", "dml", "dmlexecutionprovider"}:
                    return [("onnx-directml", "DmlExecutionProvider")]
                if requested.lower() in {"vitisai", "vitisai-executionprovider"}:
                    return [("onnx-vitisai", "VitisAIExecutionProvider")]
                return [("torch", requested)]
            routed = automatic_embedding_candidates(self.config)
            candidates = [("torch" if backend == "sentence-transformers" else backend, device)
                          for backend, device in routed]
            candidates.append(("torch", "cpu"))
            return candidates
        if self.backend == "openvino":
            candidates = [("openvino", device) for device in openvino_device_candidates(self.config, self.device)]
            openvino_cfg = self.config.get("openvino") if isinstance(self.config, dict) else None
            cpu_fallback = bool(openvino_cfg.get("cpu_fallback", False)) if isinstance(openvino_cfg, dict) else False
            if cpu_fallback:
                candidates.append(("torch", "cpu"))
            result: list[tuple[str, str]] = []
            seen: set[tuple[str, str]] = set()
            for backend, device in candidates:
                key = (backend, str(device).upper())
                if key not in seen:
                    seen.add(key)
                    result.append((backend, device))
            return result
        candidates = [("torch", self.device)]
        if str(self.device).lower().startswith("cuda"):
            candidates.append(("torch", "cpu"))
        return candidates

    def _load_candidate(self, index: int) -> bool:
        candidates = self._candidate_specs()
        if index < 0 or index >= len(candidates):
            return False
        backend, device = candidates[index]
        self._candidates = candidates
        self._candidate_index = index
        try:
            if (backend == "torch" or str(device).lower() == "cpu") and not uses_torch_cuda(backend, device):
                try:
                    import torch
                    if hasattr(torch, "set_num_threads") and torch.get_num_threads() > 4:
                        torch.set_num_threads(max(1, min(4, (os.cpu_count() or 4) // 2)))
                except Exception:
                    pass
            kwargs: dict[str, Any] = {
                "device": str(device).lower(),
                "max_length": self.max_length,
            }
            resolved_model_name = self.model_name
            if self.model_name == "Harfusha/local-ai-hub-bge-reranker-v2-m3-code":
                models_cfg = self.config.get("models", {})
                from .trained_models import download_trained_model
                resolved_model_name = str(download_trained_model(
                    self.model_name,
                    models_cfg.get("reranker_revision", ""),
                    models_cfg.get("reranker_sha256", ""),
                    allow_download=models_cfg.get("allow_hf_downloads") is True,
                ))
            if backend == "openvino":
                # See EmbeddingModel: accelerator placement belongs to the
                # Optimum/OpenVINO model, while the SentenceTransformers wrapper
                # remains on CPU. This works even when torch has no native NPU
                # device registered.
                kwargs["device"] = "cpu"
                kwargs["backend"] = "openvino"
                ov_model_kwargs: dict[str, Any] = {"device": str(device).lower()}
                npu_static = str(device).upper().startswith("NPU")
                if npu_static:
                    # OpenVINO's NPU plugin requires static shapes. Defer its
                    # first compile until the CrossEncoder transformer is reshaped.
                    ov_model_kwargs["compile"] = False
                cache_dir = openvino_cache_dir(self.config)
                if cache_dir is not None:
                    ov_model_kwargs["ov_config"] = {"CACHE_DIR": str(cache_dir)}
                kwargs["model_kwargs"] = ov_model_kwargs
            elif backend.startswith("onnx-"):
                kwargs["device"] = "cpu"
                kwargs["backend"] = "onnx"
                kwargs["model_kwargs"] = {"provider": str(device)}
            def _create_cross_encoder():
                if uses_torch_cuda(backend, device):
                    from .owned_model import OwnedNLPModel
                    models_cfg = self.config.get("models", {})
                    return OwnedNLPModel("reranker", resolved_model_name, kwargs,
                        max_length=self.max_length,
                        allow_downloads=(resolved_model_name == self.model_name
                                         and models_cfg.get("allow_hf_downloads") is True))
                from sentence_transformers import CrossEncoder
                try:
                    model = CrossEncoder(resolved_model_name, local_files_only=True, **kwargs)
                except Exception:
                    if resolved_model_name != self.model_name:
                        raise
                    # Check local snapshot cache across standard directories
                    clean_name = str(self.model_name).replace("/", "--")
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
                    snapshot_found = None
                    seen = set()
                    for base in bases:
                        b_str = str(base.resolve(strict=False))
                        if b_str in seen:
                            continue
                        seen.add(b_str)
                        hub_dir = base / f"models--{clean_name}" / "snapshots"
                        if hub_dir.is_dir():
                            for snapshot in hub_dir.iterdir():
                                if snapshot.is_dir() and (snapshot / "config.json").exists() and ((snapshot / "model.safetensors").exists() or (snapshot / "pytorch_model.bin").exists()):
                                    snapshot_found = str(snapshot)
                                    break
                        if snapshot_found:
                            break
                    if snapshot_found:
                        model = CrossEncoder(snapshot_found, **kwargs)
                    else:
                        models_cfg = self.config.get("models") if isinstance(self.config, dict) else None
                        allow_hf = models_cfg.get("allow_hf_downloads") is True if isinstance(models_cfg, dict) else False
                        if not allow_hf:
                            raise
                        model = CrossEncoder(self.model_name, **kwargs)
                if backend == "openvino" and str(device).upper().startswith("NPU"):
                    ov_model = getattr(model, "transformers_model", None)
                    if ov_model is None:
                        raise RuntimeError("OpenVINO NPU reranker does not expose a reshapeable transformer")
                    ov_model.reshape(self.batch_size, self.max_length)
                    ov_model.compile()
                return model

            self._model = load_model(
                self,
                uses_cuda=uses_torch_cuda(backend, device),
                factory=_create_cross_encoder,
            )
            self.active_backend = backend
            self.active_device = str(device)
            self._fallback_reason = self._load_error if index > 0 else None
            self._load_error = None
            return True
        except Exception as exc:
            self._model = None
            self._load_error = f"{backend}/{device}: {exc}"
            self._load_error_time = time.time()
            self.active_backend = None
            self.active_device = None
            return False

    def _ensure_model(self, *, allow_cpu_fallback: bool = True) -> bool:
        if not self.enabled:
            return False
        if self._model is not None:
            return True
        with self._load_lock:
            if self._model is not None:
                return True
            candidates = self._candidate_specs()
            start = max(0, self._candidate_index + 1) if self._candidates == candidates else 0
            if self._load_error is not None and start >= len(candidates) and time.time() - self._load_error_time < 15.0:
                return False
            for index in range(start, len(candidates)):
                if (
                    not allow_cpu_fallback
                    and index > 0
                    and str(candidates[index][1]).strip().lower().startswith("cpu")
                ):
                    continue
                if self._load_candidate(index):
                    return True
            return False

    def release(self, timeout_seconds: float = 3.0) -> bool:
        """Detach the reranker model; CUDA allocator cleanup remains best-effort."""
        with acquire_locks((self._predict_lock, self._load_lock), timeout_seconds) as acquired:
            if not acquired:
                return False
            model = self._model
            if model is None:
                return False
            if getattr(model, "owned_process", False) is True:
                model.close()
            used_cuda = uses_torch_cuda(self.active_backend, self.active_device)
            self._model = None
            self.active_backend = None
            self.active_device = None
            self._fallback_reason = None
            self._candidates = None
            self._candidate_index = -1
            del model
            release_model(self, used_cuda=used_cuda)
            return True

    def close(self, timeout_seconds: float = 3.0) -> bool:
        if self._model is None:
            return True
        return self.release(timeout_seconds) or self._model is None

    def _predict(
        self, pairs: list[tuple[str, str]], *, priority: int, allow_cpu_fallback: bool = True
    ) -> Any | None:
        while True:
            if not self._ensure_model(allow_cpu_fallback=allow_cpu_fallback):
                return None

            if self._model is None:
                continue
            try:
                with self._cpu_gate.slot(priority, timeout=auxiliary_timeout(120.0)):
                    with self._predict_lock:
                        model = self._model
                        if model is None:
                            continue
                        is_openvino_npu = (
                            self.active_backend == "openvino"
                            and str(self.active_device or "").upper().startswith("NPU")
                        )
                        predict_pairs = pairs
                        predict_kwargs: dict[str, Any] = {"batch_size": self.batch_size}
                        if is_openvino_npu:
                            remainder = len(pairs) % self.batch_size
                            if pairs and remainder:
                                predict_pairs = pairs + [pairs[-1]] * (self.batch_size - remainder)
                            predict_kwargs["processing_kwargs"] = {
                                "text": {
                                    "padding": "max_length",
                                    "max_length": self.max_length,
                                    "truncation": True,
                                }
                            }
                        payload = self._prediction_payload(pairs)
                        self._admit_pairs(pairs)
                        with auxiliary_call(model=self.model_name, kind="rerank", input_tokens=self._reranking_input_tokens(payload)):
                            scores = model.predict(predict_pairs, show_progress_bar=False, **predict_kwargs)
                        return scores[:len(pairs)] if is_openvino_npu else scores
            except (AuxiliaryAdmissionError, BudgetExceededError):
                raise
            except Exception as exc:
                if current_execution_budget() is not None:
                    raise AuxiliaryAdmissionError({"success": False, "results": [], "error": str(exc),
                        "error_code": "reranker_backend_failed", "terminal": True, "retryable": False,
                        "cleanup_unconfirmed": "cleanup unconfirmed" in str(exc),
                        "outcome_unknown": "cleanup unconfirmed" in str(exc)}) from exc
                failed = self.active_device or self.backend
                self._load_error = f"{self.active_backend or self.backend}/{failed} inference failed: {exc}"
                self._load_error_time = time.time()
                self._model = None
                self.active_backend = None
                self.active_device = None
                if self._ensure_model(allow_cpu_fallback=allow_cpu_fallback):
                    continue
                return None

    @staticmethod
    def _uses_gpu_route(backend: Any, device: Any) -> bool:
        backend_name = str(backend or "").lower()
        device_name = str(device or "").upper()
        return (
            uses_torch_cuda(backend_name, device)
            or (backend_name == "openvino" and device_name.startswith("GPU"))
            or backend_name == "onnx-directml"
        )

    def _needs_gpu_admission(self) -> bool:
        if self._uses_gpu_route(self.active_backend, self.active_device):
            return True
        if self.active_backend is not None:
            return False
        candidates = self._candidate_specs()
        index = self._candidate_index if self._candidates == candidates else 0
        return 0 <= index < len(candidates) and self._uses_gpu_route(*candidates[index])

    def _claim_gpu_reservation(self) -> tuple[str, str] | bool:
        store = getattr(self, "_gpu_reservation_store", None)
        if store is None:
            return False
        digest = hashlib.sha256(os.urandom(32)).hexdigest()
        try:
            from .external_gpu_reservation import conservative_gpu_capacity_budget_bytes

            owner_budget = conservative_gpu_capacity_budget_bytes()
            if owner_budget is None:
                return False
            record = store.reserve(
                digest,
                owner=f"reranker:{os.getpid()}:{threading.get_ident()}",
                owner_vram_budget_bytes=owner_budget,
            )
            generation = record.get("generation") if isinstance(record, dict) else None
            if not isinstance(generation, str) or not generation:
                return False
            if not store.renew(digest, generation, state="active"):
                store.release(digest, generation)
                return False
        except (OSError, ValueError):
            return False
        return digest, generation

    def _release_gpu_reservation(self, reservation: tuple[str, str]) -> bool:
        store = getattr(self, "_gpu_reservation_store", None)
        if store is None:
            return False
        digest, generation = reservation
        try:
            return bool(
                store.renew(digest, generation, state="idle")
                and store.release(digest, generation)
            )
        except (OSError, ValueError):
            return False

    def _prediction_payload(self, pairs: list[tuple[str, str]]) -> dict[str, Any]:
        npu = self.active_backend == "openvino" and str(self.active_device or "").upper().startswith("NPU")
        padded = pairs
        if npu and pairs and len(pairs) % self.batch_size:
            padded = pairs + [pairs[-1]] * (self.batch_size - len(pairs) % self.batch_size)
        return {"input": padded, "options": {"batch_size": self.batch_size,
            "max_length": self.max_length, "padding": "max_length" if npu else "longest",
            "truncation": True}}

    def _admit_pairs(self, pairs: list[tuple[str, str]]) -> dict[str, Any]:
        payload = self._prediction_payload(pairs)
        execution = auxiliary_identity(model_digest=self._loaded_model_revision(),
            provider=self.active_backend or self.backend, device=str(self.active_device or self.device),
            payload=payload, contract="reranking-v1")
        decision = admit_auxiliary(self.config, kind="reranking", model=self.model_name,
            purpose="relevance", payload=payload, execution=execution,
            input_tokens=self._reranking_input_tokens(payload), resource_counts={"candidates": len(payload["input"])})
        self._execution_local.qualification_id = decision["qualification"].get("qualification_id", "")
        return decision

    def _reranking_input_tokens(self, payload: dict[str, Any]) -> int:
        if installed_policy(self.config):
            return auxiliary_model_tokens(self._model, payload["input"], max_length=self.max_length)
        return auxiliary_tokens(payload["input"])

    @request_budgeted
    def rerank(
        self, query: str, documents: list[str], top_k: int | None = None,
        priority: int = 3, allow_cpu_fallback: bool | None = None,
    ) -> dict[str, Any]:
        if current_execution_budget() is None or not self.enabled or not documents:
            return self._rerank_owned(query, documents, top_k, priority, allow_cpu_fallback)
        try:
            auxiliary_preflight(self.config, kind="reranking", model=self.model_name, purpose="relevance")
            if not self._ensure_model(allow_cpu_fallback=allow_cpu_fallback is not False):
                return {"success": False, "results": [], "error": self._load_error or "reranker disabled"}
            clean_query = str(query or "").replace("\x00", "").strip()
            clean_docs = [str(document or "").replace("\x00", "") for document in documents if document is not None]
            if top_k is not None:
                top_k = _safe_int(top_k, len(clean_docs), 1)
            pairs = [(clean_query, document) for document in clean_docs]
            batches = [pairs[start:start + 2] for start in range(0, len(pairs), 2)]
            for batch in batches:
                self._admit_pairs(batch)
            cached = self._rerank_uncached(clean_query, clean_docs, top_k=top_k, priority=priority,
                allow_cpu_fallback=allow_cpu_fallback is not False, cache_only=True)
            if isinstance(cached, dict):
                check_auxiliary_budget("cached reranking")
                return cached
            key = stable_hash({"execution": self._execution_identity(), "query": clean_query,
                "documents": clean_docs, "top_k": top_k, "allow_cpu_fallback": allow_cpu_fallback,
                "qualification": getattr(self._execution_local, "qualification_id", "")})
            return run_auxiliary_shared(self.flight_group, key,
                lambda: self._rerank_owned(clean_query, clean_docs, top_k, priority, allow_cpu_fallback),
                model=self.model_name, kind="rerank",
                batch_input_tokens=[self._reranking_input_tokens(self._prediction_payload(batch)) for batch in batches],
                drain_event=lambda: getattr(self._model, "cleanup_event", None))
        except (AuxiliaryAdmissionError, BudgetExceededError) as error:
            return {**error.result(), "results": []}

    def _rerank_owned(
        self,
        query: str,
        documents: list[str],
        top_k: int | None = None,
        priority: int = 3,
        allow_cpu_fallback: bool | None = None,
    ) -> dict[str, Any]:
        if allow_cpu_fallback is None:
            openvino_cfg = self.config.get("openvino") if isinstance(self.config, dict) else None
            allow_cpu_fallback = (
                self.device.strip().lower().startswith("cpu")
                or (self.backend == "auto" and self.device.strip().lower() == "auto")
            ) or (
                self.backend == "openvino"
                and isinstance(openvino_cfg, dict)
                and openvino_cfg.get("cpu_fallback") is True
            )
        if not self.enabled or not documents or not isinstance(documents, (list, tuple)):
            return self._rerank_without_admission(
                query,
                documents,
                top_k=top_k,
                priority=priority,
                allow_cpu_fallback=allow_cpu_fallback,
            )
        reservation = self._claim_gpu_reservation() if self._needs_gpu_admission() else None
        if reservation is False:
            return {
                "success": False,
                "error_code": "gpu_reserved",
                "error": "GPU admission is unavailable",
                "retryable": True,
                "results": [],
            }
        result: dict[str, Any] | None = None
        lease_lost: threading.Event | None = None
        try:
            if isinstance(reservation, tuple):
                store = getattr(self, "_gpu_reservation_store", None)
                if store is None:
                    return {
                        "success": False,
                        "error_code": "gpu_reservation_lost",
                        "error": "GPU reservation store is unavailable",
                        "retryable": True,
                        "results": [],
                    }
                with store.keepalive(reservation[0], reservation[1], state="active") as lease_lost:
                    if lease_lost.is_set():
                        return {
                            "success": False,
                            "error_code": "gpu_reservation_lost",
                            "error": "GPU reservation was lost before reranking started",
                            "retryable": True,
                            "results": [],
                        }
                    result = self._rerank_without_admission(
                        query,
                        documents,
                        top_k=top_k,
                        priority=priority,
                        allow_cpu_fallback=allow_cpu_fallback,
                    )
                    if lease_lost.is_set():
                        result = {
                            "success": False,
                            "error_code": "gpu_reservation_lost",
                            "error": "GPU reservation was lost during reranking; results were discarded",
                            "retryable": True,
                            "results": [],
                        }
                return result
            result = self._rerank_without_admission(
                query,
                documents,
                top_k=top_k,
                priority=priority,
                allow_cpu_fallback=allow_cpu_fallback,
            )
            return result
        except (AuxiliaryAdmissionError, BudgetExceededError) as error:
            result = {**error.result(), "results": []}
            return result
        finally:
            uncertain = isinstance(result, dict) and any(result.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress"))
            if isinstance(reservation, tuple) and not uncertain and not (lease_lost is not None and lease_lost.is_set()):
                self._release_gpu_reservation(reservation)
            elif isinstance(reservation, tuple) and uncertain:
                drained = getattr(self._model, "cleanup_event", None)
                if isinstance(drained, threading.Event):
                    def release_after_drain() -> None:
                        drained.wait()
                        self._release_gpu_reservation(reservation)
                    threading.Thread(target=release_after_drain, name="reranker-gpu-drain", daemon=True).start()

    def _rerank_without_admission(
        self,
        query: str,
        documents: list[str],
        top_k: int | None = None,
        priority: int = 3,
        allow_cpu_fallback: bool = True,
    ) -> dict[str, Any]:
        if not documents or not isinstance(documents, (list, tuple)):
            return {"success": True, "model": self.model_name, "results": []}
        clean_docs = [str(d or "").replace("\x00", "") for d in documents if d is not None]
        if not clean_docs:
            return {"success": True, "model": self.model_name, "results": []}
        if not self._ensure_model(allow_cpu_fallback=allow_cpu_fallback):
            return {"success": False, "error": self._load_error or "reranker disabled", "results": []}
        if not allow_cpu_fallback and str(self.active_device or "").strip().lower().startswith("cpu"):
            return {"success": False, "error": "CPU reranking disabled for this request", "results": []}

        clean_query = str(query or "").replace("\x00", "").strip()
        clean_priority = _safe_int(priority, 3)
        clean_top_k: int | None = None
        if top_k is not None and not isinstance(top_k, bool):
            try:
                if isinstance(top_k, float) and not math.isfinite(top_k):
                    clean_top_k = len(clean_docs)
                else:
                    clean_top_k = max(1, int(top_k))
            except (ValueError, TypeError, OverflowError):
                clean_top_k = len(clean_docs)

        request_key = stable_hash({
            "execution": self._execution_identity(),
            "query": clean_query,
            "documents": clean_docs,
            "top_k": clean_top_k,
            "allow_cpu_fallback": allow_cpu_fallback,
        })
        result, _coalesced = self.flight_group.do(
            request_key,
            lambda: self._rerank_uncached(
                clean_query,
                clean_docs,
                top_k=clean_top_k,
                priority=clean_priority,
                allow_cpu_fallback=allow_cpu_fallback,
            ),
        )
        output = dict(result)
        if isinstance(output.get("results"), list):
            output["results"] = [dict(item) if isinstance(item, dict) else item for item in output["results"]]
        output.setdefault("reranker_backend", self.active_backend)
        output.setdefault("reranker_device", self.active_device)
        if self._fallback_reason:
            output.setdefault("fallback_reason", self._fallback_reason)

        if (
            isinstance(output, dict)
            and output.get("success") is True
            and getattr(self, "training_collector", None)
            and getattr(self.training_collector, "enabled", False)
        ):
            try:
                ranked = output.get("results")
                if isinstance(ranked, list) and len(ranked) >= 2 and len(clean_docs) >= 2 and clean_query:
                    top_item = ranked[0]
                    bot_item = ranked[-1]
                    top_idx = int(top_item.get("index", 0))
                    bot_idx = int(bot_item.get("index", len(clean_docs) - 1))
                    if 0 <= top_idx < len(clean_docs) and 0 <= bot_idx < len(clean_docs) and top_idx != bot_idx:
                        pos_text = clean_docs[top_idx]
                        neg_text = clean_docs[bot_idx]
                        if pos_text and neg_text and pos_text != neg_text:
                            self.training_collector.record_retrieval_triplet(
                                query=clean_query,
                                positive=pos_text,
                                negative=neg_text,
                                metadata={
                                    "model": str(self.model_name),
                                    "pos_score": float(top_item.get("score", 1.0)),
                                    "neg_score": float(bot_item.get("score", 0.0)),
                                },
                            )
            except Exception:
                pass

        return output

    def _rerank_uncached(
        self,
        query: str,
        documents: list[str],
        top_k: int | None = None,
        priority: int = 3,
        allow_cpu_fallback: bool = True,
        *, cache_only: bool = False,
    ) -> dict[str, Any] | None:

        # OpenVINO may compile successfully for NPU and then reject a real input
        # shape at predict time.  Keep each logical ranking on exactly one
        # backend/device: if inference falls through NPU -> GPU -> CPU, restart
        # lookups/computation under the new identity instead of mixing scores or
        # writing GPU results into NPU cache keys.
        max_restarts = max(1, len(self._candidate_specs()) + 1)
        for _restart in range(max_restarts):
            if installed_policy(self.config):
                for start in range(0, len(documents), 2):
                    self._admit_pairs([(query, document) for document in documents[start:start + 2]])
            execution_identity = self._execution_identity()
            cache_identity = self._cache_identity(allow_cpu_fallback=allow_cpu_fallback)
            use_cache = self.cache_enabled and cache_identity is not None
            scores: list[float | None] = [None] * len(documents)
            missing_pairs: list[tuple[str, str]] = []
            missing_indices: list[int] = []
            missing_keys: list[str] = []
            local_cache_hits = 0

            cache_keys = [
                stable_hash({"identity": cache_identity, "q": query, "d": doc}) if use_cache else ""
                for doc in documents
            ]
            cached_scores: dict[str, Any] = {}
            if use_cache:
                get_many = getattr(self.cache, "get_many", None)
                if callable(get_many):
                    cached_scores = get_many(cache_keys)
                else:
                    for key in dict.fromkeys(cache_keys):
                        cached = self.cache.get(key)
                        if cached is not None:
                            cached_scores[key] = cached

            for i, doc in enumerate(documents):
                key = cache_keys[i]
                cached = cached_scores.get(key) if use_cache else None
                try:
                    cached_score = float(cached)
                except (TypeError, ValueError, OverflowError):
                    cached_score = float("nan")
                if isinstance(cached, (int, float)) and not isinstance(cached, bool) and math.isfinite(cached_score):
                    scores[i] = cached_score
                    local_cache_hits += 1
                else:
                    missing_pairs.append((query, doc))
                    missing_indices.append(i)
                    missing_keys.append(key)

            pending_writes: list[tuple[str, float]] = []
            switched = False
            if missing_pairs:
                if cache_only:
                    return None
                micro_batch_size = 2
                for start in range(0, len(missing_pairs), micro_batch_size):
                    stop = min(len(missing_pairs), start + micro_batch_size)
                    predicted = self._predict(
                        missing_pairs[start:stop],
                        priority=priority,
                        allow_cpu_fallback=allow_cpu_fallback,
                    )
                    if predicted is None:
                        return {"success": False, "error": self._load_error or "reranker backend unavailable", "results": []}
                    try:
                        predicted_count = len(predicted)
                    except TypeError:
                        predicted_count = -1
                    if predicted_count != stop - start:
                        return {"success": False, "error": "reranker returned invalid score count", "results": []}
                    if self._execution_identity() != execution_identity:
                        switched = True
                        break
                    for idx, key, score in zip(missing_indices[start:stop], missing_keys[start:stop], predicted):
                        if isinstance(score, bool):
                            return {"success": False, "error": "reranker returned invalid score", "results": []}
                        try:
                            value = float(score)
                        except (TypeError, ValueError, OverflowError):
                            return {"success": False, "error": "reranker returned invalid score", "results": []}
                        if not math.isfinite(value):
                            return {"success": False, "error": "reranker returned invalid score", "results": []}
                        scores[idx] = value
                        pending_writes.append((key, value))

            if switched:
                continue

            if any(score is None for score in scores):
                return {"success": False, "error": "reranker returned incomplete scores", "results": []}

            if use_cache:
                if pending_writes:
                    set_many = getattr(self.cache, "set_many", None)
                    if callable(set_many):
                        set_many(dict(pending_writes))
                    else:
                        for key, value in pending_writes:
                            self.cache.set(key, value)
            self._cache_hits += local_cache_hits
            self._computed += len(pending_writes)

            ranked = sorted(
                ({"index": i, "score": float(score), "text": documents[i]} for i, score in enumerate(scores)),
                key=lambda x: x["score"], reverse=True,
            )
            if top_k is not None:
                ranked = ranked[: max(1, int(top_k))]
            return {
                "success": True, "model": self.model_name, "backend": self.active_backend or self.backend,
                "device": self.active_device or self.device, "results": ranked,
                "cache_hits": local_cache_hits, "computed": len(pending_writes),
                "cache_enabled": use_cache,
                **({} if use_cache else {"cache_bypass_reason": "loaded_model_revision_unavailable"}),
            }

        return {"success": False, "error": "reranker accelerator repeatedly changed", "results": []}

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "model": self.model_name,
            "backend": self.backend,
            "active_backend": self.active_backend,
            "device": self.device,
            "active_device": self.active_device,
            "loaded": self._model is not None,
            "load_error": self._load_error,
            "fallback_reason": self._fallback_reason,
            "cache_enabled": self.cache_enabled,
            "cache": self.cache.stats(),
            "cache_hits_runtime": self._cache_hits,
            "computed_runtime": self._computed,
            "batch_size": self.batch_size,
            "max_length": self.max_length,
            "priority_gate": self._cpu_gate.status(),
        }
