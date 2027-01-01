"""Windows-contained CPU owner for explicitly authorized stock comparisons.

Only already staged, pinned Gemma CPU packs are accepted. This owner never
downloads, installs, activates or promotes a model. A failed cleanup retains
the capacity lease for operator recovery.
"""
from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import subprocess
import threading
import time
from typing import Any, Callable, Mapping

import psutil

from .managed_stock_smoke import _free_local_port, _http_model_ids, _http_ok, _verify_stage, SelectedStockLlamaServerCommandFactory
from .nomic_managed_owner import NomicCpuCapacityLease
from .process_utils import popen_managed, process_identity, windows_job_contains_process
from .recipe_llama_measurement import measure_owned_llama_chat
from .recipe_stock_command import RecipeStockCommandFactory
from .selected_pack_installer import compose_portable_stock_pack
from .paired_preprocessing_exclusive import _stop_job


class CpuPreprocessingOwner:
    """Own one contained server at a time under a scheduler CPU lease.

    Construct only after operator authorization of the exact experiment IDs.
    authority_current must check that authorization and operational mode remain
    valid. The caller supplies existing stage receipts, never download URLs.
    """

    def __init__(
        self, *, scheduler: Any, stages: Mapping[str, Any], authorized_ids: frozenset[str],
        hardware_sha256: str, memory_limit_mib: int, authority_current: Callable[[], bool],
        power_sampler: Callable[[], float] | None = None,
        startup_timeout: int = 60, request_timeout: int = 120,
    ) -> None:
        if (type(memory_limit_mib) is not int or not 1 <= memory_limit_mib <= 65536
                or type(startup_timeout) is not int or not 1 <= startup_timeout <= 300
                or type(request_timeout) is not int or not 1 <= request_timeout <= 300):
            raise ValueError("recipe_cpu_owner_limits_invalid")
        self.scheduler, self.stages = scheduler, dict(stages)
        self.authorized_ids, self.hardware_sha256 = authorized_ids, hardware_sha256
        self.memory_limit_mib, self.authority_current = memory_limit_mib, authority_current
        self.power_sampler = power_sampler
        self.startup_timeout, self.request_timeout = startup_timeout, request_timeout
        self._lock = threading.RLock()
        self._lease = self._process = self._born = self._identity = None
        self._experiment = self._port = self._alias = self._seed = self._started_ms = None
        self._used = False
        self._startup_energy_j = None
        self._binding = None
        self._cleanup_unknown = False

    def _live(self) -> bool:
        try:
            process, lease = self._process, self._lease
            return (not self._cleanup_unknown and self.authority_current() is True
                    and lease is not None and lease.current() and process is not None
                    and process.poll() is None and self._born is not None
                    and process_identity(process.pid) == self._born
                    and windows_job_contains_process(getattr(process, "_local_ai_job_handle", None),
                                                     process.pid, self._born))
        except (OSError, ValueError, RuntimeError, TypeError):
            return False

    def current(self, experiment_id: str) -> bool:
        with self._lock:
            return self._experiment == experiment_id and self._live()

    def _listener_owned(self) -> bool:
        try:
            if not self._live():
                return False
            return any(row.status == psutil.CONN_LISTEN and row.laddr
                       and row.laddr.ip == "127.0.0.1" and row.laddr.port == self._port
                       for row in psutil.Process(self._process.pid).net_connections(kind="tcp"))
        except (OSError, psutil.Error):
            return False

    def _profile_allowed(self, candidate: dict, spec: dict) -> bool:
        return candidate.get("source_profile_id") == "gemma-cpu-short-4k" and spec.get("role") == "preprocessing"

    def _stage_allowed(self, profile: Mapping) -> bool:
        return (profile["runtime"].get("accelerator") == "cpu"
                and profile["route_settings"].get("gpu_layers") == 0)

    def _acquire_lease(self, experiment_id: str, threads: int):
        return NomicCpuCapacityLease.acquire(
            self.scheduler, owner="recipe-preprocessing-" + experiment_id,
            required_memory_bytes=self.memory_limit_mib * 1024**2, cpu_threads=threads,
            allow_during_foreground=False,
        )

    def admit(self, candidate: dict, spec: dict, experiment_id: str) -> bool:
        from .recipe_candidate_store import canonical_experiment_identity

        with self._lock:
            if (os.name != "nt" or experiment_id not in self.authorized_ids
                    or experiment_id not in self.stages or self.authority_current() is not True
                    or canonical_experiment_identity(candidate, spec) != experiment_id
                    or not self._profile_allowed(candidate, spec)):
                return False
            if self._experiment == experiment_id:
                return self.current(experiment_id) and self._listener_owned()
            if not self.close():
                return False
            stage = self.stages[experiment_id]
            pack = compose_portable_stock_pack(candidate["source_profile_id"])
            if (getattr(stage, "profile_id", None) != pack.profile_id
                    or getattr(stage, "manifest_sha256", None) != pack.manifest_sha256):
                return False
            profile, paths, _, alias = _verify_stage(stage)
            if not self._stage_allowed(profile):
                return False
            executable = Path(paths["runtime:llama-server.exe"])
            threads = spec["config"].get("threads", candidate["recipe"].get("threads"))
            if type(threads) is not int or not 1 <= threads <= 256:
                return False
            command = RecipeStockCommandFactory(
                candidate, spec, experiment_id, authorized_experiment_id=experiment_id,
                stock_factory=SelectedStockLlamaServerCommandFactory(),
            )
            lease = self._acquire_lease(experiment_id, threads)
            if lease is None:
                return False
            self._lease = lease
            try:
                port = _free_local_port()
                invocation = command(profile, paths, executable, port, alias)
                if not lease.current() or self.authority_current() is not True:
                    raise RuntimeError("recipe_cpu_owner_admission_lost")
                started = time.monotonic()
                power_samples = [(started, self.power_sampler())] if self.power_sampler is not None else []
                try:
                    self._process = popen_managed(
                        list(invocation.argv), cwd=str(executable.parent), shell=False,
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        job_memory_limit_mb=self.memory_limit_mib,
                    )
                except BaseException as exc:
                    self._process = getattr(exc, "cleanup_process", None)
                    self._cleanup_unknown = getattr(exc, "cleanup_unconfirmed", False) is True
                    raise
                self._born = process_identity(self._process.pid)
                self._experiment, self._port, self._alias = experiment_id, port, alias
                self._seed = spec["seed"]
                self._identity = {
                    "artifact_sha256": candidate["model_identity"]["sha256"],
                    "runtime_sha256": candidate["runtime_identity"]["closure_sha256"],
                    "hardware_sha256": self.hardware_sha256,
                    "generation_sha256": self._config_digest(spec["config"]),
                }
                deadline = started + self.startup_timeout
                while time.monotonic() < deadline and self._live():
                    if power_samples and time.monotonic() - power_samples[-1][0] >= 0.25:
                        power_samples.append((time.monotonic(), self.power_sampler()))
                    base = f"http://127.0.0.1:{port}"
                    if (self._listener_owned() and _http_ok(base + "/health", 0.25)
                            and alias in (_http_model_ids(base + "/v1/models", 0.5) or set())):
                        ready = time.monotonic()
                        self._started_ms = (ready - started) * 1000
                        if power_samples:
                            from .recipe_energy import integrate_power_samples
                            power_samples.append((ready, self.power_sampler()))
                            self._startup_energy_j = integrate_power_samples(power_samples)
                        else:
                            self._startup_energy_j = None
                        self._used = False
                        self._binding = deepcopy((candidate, spec))
                        return self.current(experiment_id)
                    time.sleep(0.05)
                raise RuntimeError("recipe_cpu_owner_startup_failed")
            except BaseException:
                if not self.close():
                    raise RuntimeError("recipe_cpu_owner_cleanup_unconfirmed") from None
                raise

    @staticmethod
    def _config_digest(config: dict) -> str:
        from .recipe_llama_measurement import _digest
        return _digest(config)

    def _sample(self) -> tuple[int, int]:
        if not self._live():
            raise RuntimeError("recipe_cpu_owner_lost")
        try:
            process = psutil.Process(self._process.pid)
            processes = [process, *process.children(recursive=True)]
            return sum(p.memory_info().rss for p in processes), 0
        except psutil.Error as exc:
            raise RuntimeError("recipe_cpu_owner_memory_unavailable") from exc

    def execute(self, prompt: dict, arm: str, experiment_id: str) -> dict:
        with self._lock:
            if arm not in ("baseline", "candidate") or not self.current(experiment_id) or not self._listener_owned():
                raise RuntimeError("recipe_cpu_owner_lost")
            # Each cold case requires a newly started process. Warm cases
            # require a completed request in the same process.
            if prompt.get("phase") == "cold" and self._used:
                if self._binding is None:
                    raise RuntimeError("recipe_cpu_owner_binding_missing")
                candidate, spec = self._binding
                if not self.close() or not self.admit(candidate, spec, experiment_id):
                    raise RuntimeError("recipe_cpu_owner_cold_restart_failed")
            if prompt.get("phase") == "warm" and not self._used:
                warmup = {"id": "warmup", "language": "en", "phase": "warm",
                          "messages": [{"role": "user", "content": "Reply with OK."}]}
                warm = measure_owned_llama_chat(
                    port=self._port, model_alias=self._alias, identity=self._identity, prompt=warmup,
                    seed=self._seed, max_tokens=8, timeout_seconds=self.request_timeout,
                    current=lambda: self.current(experiment_id), sample_memory=self._sample,
                )
                if not warm["complete"]:
                    raise RuntimeError("recipe_cpu_owner_warmup_failed")
                self._used = True
            result = measure_owned_llama_chat(
                port=self._port, model_alias=self._alias, identity=self._identity, prompt=prompt,
                seed=self._seed, max_tokens=512, timeout_seconds=self.request_timeout,
                    current=lambda: self.current(experiment_id), sample_memory=self._sample,
                    sample_power=self.power_sampler,
            )
            if not self._listener_owned():
                raise RuntimeError("recipe_cpu_owner_listener_lost")
            if prompt.get("phase") == "cold":
                result["cold_start_ms"] = self._started_ms
                result["energy_j"] = (result.get("energy_j") + self._startup_energy_j
                                      if result.get("energy_j") is not None and self._startup_energy_j is not None
                                      else None)
                result["elapsed_ms"] += self._started_ms
                if result["ttft_ms"] is not None:
                    result["ttft_ms"] += self._started_ms
            self._used = True
            return result

    def close(self) -> bool:
        with self._lock:
            if self._cleanup_unknown:
                return False
            if self._process is not None:
                if not _stop_job(self._process):
                    self._cleanup_unknown = True
                    return False
                self._process = None
            if self._lease is not None:
                if not self._lease.release(cleanup_confirmed=True):
                    return False
                self._lease = None
            self._experiment = self._born = self._identity = None
            self._port = self._alias = self._seed = self._started_ms = None
            self._startup_energy_j = None
            self._used = False
            self._binding = None
            return True
