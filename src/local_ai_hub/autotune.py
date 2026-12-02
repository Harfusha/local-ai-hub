from __future__ import annotations

from .json_utils import dumps as json_dumps

from . import __version__
import json
import hashlib
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from numbers import Real
from typing import Any

from .state_paths import configured_state_dir


_EXECUTION_STATE_VERSION = 2
_EXECUTION_HISTORY_LIMIT = 128
_EXECUTION_SCOPE_LIMIT = 256
_EXECUTION_MIN_SAMPLES = 20
_EXECUTION_MAX_AGE_SECONDS = 7 * 86400
_EXECUTION_STATE_MAX_BYTES = 32 * 1024 * 1024
_EXECUTION_METRICS = (
    "total_ms", "queue_ms", "load_ms", "prefill_ms", "generation_ms", "validation_ms", "service_ms", "execution_ms",
)


def _execution_identity(value: Mapping[str, Any]) -> dict[str, Any] | None:
    from .model_capability_matrix import execution_identity

    identity = execution_identity(value)
    if identity is None or any(len(text) > 512 for text in identity.values()):
        return None
    result: dict[str, Any] = dict(identity)
    for field in ("host_id", "device", "runtime_version"):
        text = value.get(field)
        if not isinstance(text, str) or not text.strip() or len(text) > 512 or "\0" in text:
            return None
        result[field] = text
    performance = value.get("performance")
    memory = value.get("memory_budget_bytes")
    if memory is None and isinstance(performance, Mapping):
        memory = performance.get("memory_budget_bytes")
    if type(memory) is not int or not 1 <= memory <= 2**60:
        return None
    result["memory_budget_bytes"] = memory
    return result


def _execution_bucket(input_tokens: Any, output_tokens: Any, context_tokens: Any,
                      concurrency: Any, load_state: Any) -> dict[str, Any] | None:
    for tokens in (input_tokens, output_tokens, context_tokens):
        if type(tokens) is not int or not 0 <= tokens <= 2**24:
            return None
    if context_tokens < 1 or input_tokens + output_tokens > context_tokens:
        return None
    if (type(concurrency) is not int or not 1 <= concurrency <= 1024
            or not isinstance(load_state, str) or load_state not in {"cold", "warm"}):
        return None
    return {
        "input_tokens": 0 if input_tokens == 0 else max(32, 1 << (input_tokens - 1).bit_length()),
        "output_tokens": 0 if output_tokens == 0 else max(32, 1 << (output_tokens - 1).bit_length()),
        "context_tokens": context_tokens, "concurrency": concurrency, "load_state": load_state,
    }


def _execution_key(identity: Mapping[str, Any], bucket: Mapping[str, Any]) -> str:
    data = json.dumps({"identity": identity, "bucket": bucket}, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _p95(values: list[float]) -> float | None:
    return sorted(values)[max(0, math.ceil(len(values) * 0.95) - 1)] if values else None


def _finite_config_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"autotune.{field} must be a finite number")
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        raise ValueError(f"autotune.{field} must be a finite number") from None
    if not math.isfinite(number):
        raise ValueError(f"autotune.{field} must be a finite number")
    return number


def _finite_nonnegative_metric(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


class RuntimeTuner:
    """Bounded host measurements for qualified execution and residency decisions.

    Model-name EMA profiles remain diagnostic summaries. Admission and preference
    use exact execution identity/bucket measurements; timing never grants quality.
    """

    def __init__(self, config: Mapping[str, Any] | None = None):
        if config is None:
            config = {}
        if not isinstance(config, Mapping):
            raise TypeError("config must be a mapping or None")
        cfg = config.get("autotune", {})
        if not isinstance(cfg, Mapping):
            raise TypeError("config.autotune must be a mapping")
        self.enabled = bool(cfg.get("enabled", True))
        alpha = _finite_config_number(cfg.get("ema_alpha", 0.20), "ema_alpha")
        resident_ratio = _finite_config_number(
            cfg.get("resident_latency_ratio", 1.15), "resident_latency_ratio"
        )
        persist_interval = _finite_config_number(
            cfg.get("persist_interval_seconds", 15.0), "persist_interval_seconds"
        )
        min_samples = cfg.get("min_samples", 2)
        if (
            isinstance(min_samples, bool)
            or not isinstance(min_samples, int)
            or min_samples < 1
        ):
            raise ValueError("autotune.min_samples must be a positive integer")
        self.alpha = min(1.0, max(0.01, alpha))
        self.min_samples = min_samples
        self.resident_latency_ratio = max(0.5, resident_ratio)
        self._lock = threading.RLock()
        self._models: dict[str, dict[str, float]] = {}
        self._executions: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._physical_ids: OrderedDict[str, None] = OrderedDict()
        self._execution_preferences: OrderedDict[str, bool] = OrderedDict()
        from .model_capability_matrix import current_host_identity
        self._host_id = current_host_identity(config)
        self._persist_enabled = bool(cfg.get("persist", True))
        self._persist_interval_seconds = max(0.0, persist_interval)
        state_dir = configured_state_dir(config, create=False)
        self._state_path = state_dir / "runtime-tuner.json"
        self._last_persist_seconds = 0.0
        self._load_state()

    @staticmethod
    def _profile(data: Any) -> dict[str, float] | None:
        if not isinstance(data, dict):
            return None
        profile: dict[str, float] = {}
        for key in ("latency_ms", "load_ms", "tps", "samples"):
            raw_value = data.get(key)
            if key not in data or isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
                return None
            try:
                value = float(raw_value)
            except (OverflowError, TypeError, ValueError):
                return None
            if not math.isfinite(value) or value < 0:
                return None
            profile[key] = value
        return profile

    def _load_state(self) -> None:
        if not self.enabled or not self._persist_enabled:
            return
        try:
            if self._state_path.stat().st_size > _EXECUTION_STATE_MAX_BYTES:
                return
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return
            rows = raw.get("models", {}) if str(raw.get("version", "")) == __version__ else {}
        except (OSError, ValueError, TypeError):
            return
        if not isinstance(rows, dict):
            return
        restored: dict[str, dict[str, float]] = {}
        for model, data in rows.items():
            name = str(model)
            profile = self._profile(data)
            if profile is not None and name and len(name) <= 256:
                restored[name] = profile
        with self._lock:
            self._models = restored
            if raw.get("execution_schema_version") == _EXECUTION_STATE_VERSION:
                self._restore_executions(raw.get("executions"))

    def _restore_executions(self, records: Any) -> None:
        if not isinstance(records, dict) or len(records) > _EXECUTION_SCOPE_LIMIT:
            return
        now = time.time()
        for key, record in records.items():
            if not isinstance(record, dict) or not isinstance(record.get("identity"), Mapping):
                continue
            identity = _execution_identity(record["identity"])
            bucket = record.get("bucket")
            if identity is None or identity["host_id"] != self._host_id or not isinstance(bucket, dict):
                continue
            if set(bucket) != {"input_tokens", "output_tokens", "context_tokens", "concurrency", "load_state"}:
                continue
            if _execution_bucket(0, 0, bucket["context_tokens"], bucket["concurrency"], bucket["load_state"]) is None:
                continue
            if any(type(bucket[field]) is not int or not 0 <= bucket[field] <= 2**24
                   or (bucket[field] != 0 and (bucket[field] < 32 or bucket[field] & (bucket[field] - 1)))
                   for field in ("input_tokens", "output_tokens")):
                continue
            if key != _execution_key(identity, bucket):
                continue
            observations = record.get("observations")
            if not isinstance(observations, list) or len(observations) > _EXECUTION_HISTORY_LIMIT:
                continue
            accepted = []
            for observation in observations:
                if not isinstance(observation, dict):
                    continue
                physical_id = observation.get("physical_id")
                observed_at = _finite_nonnegative_metric(observation.get("observed_at"))
                if (not isinstance(physical_id, str) or not 1 <= len(physical_id) <= 256
                        or "\0" in physical_id or physical_id in self._physical_ids
                        or observed_at is None or not 0 <= now - observed_at <= _EXECUTION_MAX_AGE_SECONDS
                        or type(observation.get("completed")) is not bool
                        or any(_finite_nonnegative_metric(observation.get(metric)) is None for metric in _EXECUTION_METRICS)):
                    continue
                if any(type(observation.get(field)) is not int or observation[field] < 0
                       for field in ("input_tokens", "output_tokens")):
                    continue
                accepted.append({
                    "physical_id": physical_id, "observed_at": observed_at,
                    "completed": observation["completed"],
                    "input_tokens": observation["input_tokens"], "output_tokens": observation["output_tokens"],
                    **{metric: observation[metric] for metric in _EXECUTION_METRICS},
                })
                self._physical_ids[physical_id] = None
            if accepted:
                self._executions[key] = {"identity": identity, "bucket": bucket, "observations": accepted}
                model_name = record.get("model")
                if isinstance(model_name, str) and 0 < len(model_name) <= 256 and "\0" not in model_name:
                    self._executions[key]["model"] = model_name

    def _persist_locked(self, *, force: bool = False) -> None:
        if not self.enabled or not self._persist_enabled:
            return
        now = time.monotonic()
        if not force and now - self._last_persist_seconds < self._persist_interval_seconds:
            return
        payload = {
            "version": __version__, "models": self._models,
            "execution_schema_version": _EXECUTION_STATE_VERSION, "executions": self._executions,
        }
        temporary = self._state_path.with_suffix(self._state_path.suffix + ".tmp")
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json_dumps(payload, sort_keys=True, separators=(",", ":")), encoding="utf-8")
            temporary.replace(self._state_path)
            self._last_persist_seconds = now
        except OSError:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def observe(self, model: str, result: Mapping[str, Any], elapsed_ms: float) -> None:
        if not self.enabled:
            return
        if not isinstance(model, str) or not model.strip() or not isinstance(result, Mapping):
            return
        latency_ms = _finite_nonnegative_metric(elapsed_ms)
        if latency_ms is None:
            return
        metrics = {}
        for key in ("load_duration_ns", "eval_count", "eval_duration_ns"):
            value = _finite_nonnegative_metric(result[key]) if key in result else 0.0
            if value is None:
                return
            metrics[key] = value
        load_ms = metrics["load_duration_ns"] / 1e6
        tokens = metrics["eval_count"]
        eval_seconds = metrics["eval_duration_ns"] / 1e9
        if tokens == 0 or eval_seconds == 0:
            tps = 0.0
        else:
            try:
                tps = tokens / max(0.001, eval_seconds)
            except (OverflowError, ZeroDivisionError):
                return
            if not math.isfinite(tps):
                return
        with self._lock:
            current = self._models.setdefault(
                model,
                {"latency_ms": latency_ms, "load_ms": load_ms, "tps": tps, "samples": 0.0},
            )
            samples_before = float(current.get("samples", 0.0))
            alpha = self.alpha
            for key, value in (("latency_ms", latency_ms), ("load_ms", load_ms), ("tps", tps)):
                current[key] = (1 - alpha) * float(current[key]) + alpha * value
            current["samples"] = float(current.get("samples", 0.0)) + 1.0
            self._persist_locked(force=samples_before < self.min_samples <= current["samples"])

    def observe_execution(
        self, identity: Mapping[str, Any], result: Mapping[str, Any], elapsed_ms: float, *,
        input_tokens: int, output_tokens: int, context_tokens: int, physical_id: str,
        concurrency: int = 1, load_state: str = "warm", queue_ms: float = 0.0, validation_ms: float = 0.0,
        preparation_ms: float = 0.0,
    ) -> bool:
        """Record one actual attempt, without treating timing as task qualification.

        ``elapsed_ms`` belongs to this physical attempt, not a whole fallback
        chain. Queue/load/prefill/generation/validation remain separate. A timeout
        is a censored lower bound and never enters a successful latency percentile.
        """
        if not self.enabled or not isinstance(identity, Mapping) or not isinstance(result, Mapping):
            return False
        exact = _execution_identity(identity)
        bucket = _execution_bucket(input_tokens, output_tokens, context_tokens, concurrency, load_state)
        if exact is None or exact["host_id"] != self._host_id or bucket is None:
            return False
        if not isinstance(physical_id, str) or not 1 <= len(physical_id) <= 256 or "\0" in physical_id:
            return False
        shared = result.get("shared_work")
        if (result.get("cache_hit") or result.get("coalesced") or result.get("fallback_used") or result.get("_lah_retry_count")
                or result.get("cache_layer") in ("exact", "semantic", "single-flight", "stale-on-error")
                or result.get("_lah_cache_origin") in ("semantic", "stale", "exact")
                or (isinstance(shared, Mapping) and shared.get("role") in ("subscriber", "cache"))):
            return False
        metrics = {
            "total_ms": _finite_nonnegative_metric(elapsed_ms),
            "queue_ms": _finite_nonnegative_metric(queue_ms),
            "validation_ms": _finite_nonnegative_metric(validation_ms),
        }
        for field, raw_name in (("load_ms", "load_duration"), ("prefill_ms", "prompt_eval_duration"),
                                ("generation_ms", "eval_duration")):
            value = _finite_nonnegative_metric(result.get(f"{raw_name}_ns", result.get(raw_name, 0)))
            metrics[field] = None if value is None else value / 1e6
        if any(value is None for value in metrics.values()):
            return False
        preparation = _finite_nonnegative_metric(preparation_ms)
        if preparation is None:
            return False
        measured = {key: float(value) for key, value in metrics.items() if value is not None}
        measured["load_ms"] += preparation
        if measured["total_ms"] < measured["queue_ms"] + measured["validation_ms"]:
            return False
        measured["service_ms"] = measured["total_ms"] - measured["queue_ms"] - measured["validation_ms"]
        if measured["load_ms"] > measured["service_ms"]:
            return False
        measured["execution_ms"] = measured["service_ms"] - measured["load_ms"]
        completed = bool(result.get("success", "error" not in result)) and not any(
            result.get(field) for field in ("timed_out", "cancelled", "in_progress", "outcome_unknown", "cleanup_unconfirmed")
        ) and result.get("terminal") is not False and result.get("final_response_produced") is not False
        observation = {
            "physical_id": physical_id, "observed_at": time.time(), "completed": completed,
            "input_tokens": (result["prompt_eval_count"] if type(result.get("prompt_eval_count")) is int
                             and result["prompt_eval_count"] >= 0 else input_tokens),
            "output_tokens": (result["eval_count"] if type(result.get("eval_count")) is int
                              and result["eval_count"] >= 0 else output_tokens), **measured,
        }
        key = _execution_key(exact, bucket)
        with self._lock:
            if physical_id in self._physical_ids:
                return False
            self._physical_ids[physical_id] = None
            while len(self._physical_ids) > _EXECUTION_HISTORY_LIMIT * _EXECUTION_SCOPE_LIMIT:
                self._physical_ids.popitem(last=False)
            profile = self._executions.setdefault(key, {"identity": exact, "bucket": bucket, "observations": []})
            model_name = identity.get("model")
            if isinstance(model_name, str) and 0 < len(model_name) <= 256 and "\0" not in model_name:
                profile["model"] = model_name
            self._executions.move_to_end(key)
            profile["observations"].append(observation)
            profile["observations"] = profile["observations"][-_EXECUTION_HISTORY_LIMIT:]
            while len(self._executions) > _EXECUTION_SCOPE_LIMIT:
                self._executions.popitem(last=False)
            completed_count = sum(row["completed"] for row in profile["observations"])
            self._persist_locked(force=completed_count == max(_EXECUTION_MIN_SAMPLES, self.min_samples))
        return True

    def execution_estimate(
        self, identity: Mapping[str, Any], *, input_tokens: int, output_tokens: int, context_tokens: int,
        concurrency: int = 1, load_state: str = "warm",
    ) -> dict[str, Any]:
        """Return only a matching host/shape bucket, retaining sparse-data uncertainty."""
        exact = _execution_identity(identity) if isinstance(identity, Mapping) else None
        bucket = _execution_bucket(input_tokens, output_tokens, context_tokens, concurrency, load_state)
        if exact is None or exact["host_id"] != self._host_id or bucket is None:
            return {"state": "unknown", "reason": "execution_identity_or_bucket_invalid", "sample_count": 0}
        key = _execution_key(exact, bucket)
        with self._lock:
            profile = self._executions.get(key)
            observations = list(profile["observations"]) if profile is not None else []
        now = time.time()
        fresh = [row for row in observations if 0 <= now - row["observed_at"] <= _EXECUTION_MAX_AGE_SECONDS]
        completed = [row for row in fresh if row["completed"]]
        censored = [row for row in fresh if not row["completed"]]
        state = "measured" if len(completed) >= max(_EXECUTION_MIN_SAMPLES, self.min_samples) else "insufficient_evidence"
        if state == "measured" and any(not row["completed"] for row in fresh[-max(3, self.min_samples):]):
            state = "degraded"
        if observations and not fresh:
            state = "stale"
        if not self.enabled:
            state = "disabled"
        return {
            "state": state, "scope_id": key, "bucket": dict(bucket),
            "sample_count": len(completed), "observation_count": len(fresh), "censored_count": len(censored),
            "required_samples": max(_EXECUTION_MIN_SAMPLES, self.min_samples),
            "latest_observation_at": max((row["observed_at"] for row in fresh), default=None),
            "unfinished_lower_bound_ms": max((row["service_ms"] for row in censored), default=None),
            **{f"p95_{metric}": _p95([float(row[metric]) for row in completed]) for metric in _EXECUTION_METRICS},
        }

    def prefer_resident_execution(
        self, desired: Mapping[str, Any], resident: Mapping[str, Any], *,
        input_tokens: int, output_tokens: int, context_tokens: int, concurrency: int = 1,
    ) -> bool:
        """Compare qualified routes using measured cold/warm costs and hysteresis.

        Both candidates must already be task eligible. The first preference needs
        a measured improvement; an accepted preference tolerates the configured
        small latency variation before reverting. No execution setting is changed.
        """
        bucket = {"input_tokens": input_tokens, "output_tokens": output_tokens,
                  "context_tokens": context_tokens, "concurrency": concurrency}
        cold = self.execution_estimate(desired, **bucket, load_state="cold")
        warm = self.execution_estimate(resident, **bucket, load_state="warm")
        if cold["state"] != "measured" or warm["state"] != "measured":
            return False
        key = f"{cold['scope_id']}:{warm['scope_id']}"
        desired_cost = float(cold["p95_service_ms"])
        resident_cost = float(warm["p95_service_ms"])
        with self._lock:
            accepted = self._execution_preferences.get(key, False)
            ratio = self.resident_latency_ratio if accepted else min(0.95, self.resident_latency_ratio)
            preferred = resident_cost <= desired_cost * ratio
            self._execution_preferences[key] = preferred
            self._execution_preferences.move_to_end(key)
            while len(self._execution_preferences) > _EXECUTION_SCOPE_LIMIT:
                self._execution_preferences.popitem(last=False)
        return preferred

    def estimated_ms(self, model: str, active: str | None = None) -> float:
        with self._lock:
            data = dict(self._models.get(model, {}))
        base = float(data.get("latency_ms", 10_000.0))
        if active and active != model:
            base += float(data.get("load_ms", 0.0))
        return base

    def ready(self, *models: str) -> bool:
        if not self.enabled or not models:
            return False
        with self._lock:
            return all(float(self._models.get(model, {}).get("samples", 0)) >= self.min_samples for model in models if model)

    def prefer_resident(self, desired: str, resident: str) -> bool:
        """Return True only when enough observations suggest residency is faster."""
        if not self.enabled or not desired or not resident or desired == resident:
            return desired == resident
        with self._lock:
            desired_data = dict(self._models.get(desired, {}))
            resident_data = dict(self._models.get(resident, {}))
        if min(float(desired_data.get("samples", 0)), float(resident_data.get("samples", 0))) < self.min_samples:
            return False
        desired_cost = self.estimated_ms(desired, active=resident)
        resident_cost = self.estimated_ms(resident, active=resident)
        return resident_cost <= desired_cost * self.resident_latency_ratio

    def stats(self) -> dict[str, Any]:
        with self._lock:
            models = {
                model: {key: (round(value, 2) if isinstance(value, (int, float)) else value) for key, value in data.items()}
                for model, data in self._models.items()
            }
            executions = [
                {"scope_id": key, "identity": dict(data["identity"]), "bucket": dict(data["bucket"]),
                 "sample_count": sum(row["completed"] for row in data["observations"]),
                 "censored_count": sum(not row["completed"] for row in data["observations"])}
                for key, data in list(self._executions.items())[-32:]
            ]
            execution_count = len(self._executions)
        return {
            "enabled": self.enabled,
            "min_samples": self.min_samples,
            "resident_latency_ratio": self.resident_latency_ratio,
            "persistence_enabled": self._persist_enabled,
            "models": models,
            "execution_scope_count": execution_count,
            "recent_execution_profiles": executions,
        }

    def has_model(self, model: str) -> bool:
        if not model or not isinstance(model, str):
            return False
        with self._lock:
            return model in self._models

    def get_model_profile(self, model: str) -> dict[str, float] | None:
        with self._lock:
            profile = self._models.get(model)
            return dict(profile) if profile is not None else None

    def model_names(self) -> list[str]:
        with self._lock:
            return list(self._models.keys())

    def reset(self, model: str | None = None) -> None:
        with self._lock:
            if model is None:
                self._models.clear()
                self._executions.clear()
                self._physical_ids.clear()
                self._execution_preferences.clear()
            else:
                self._models.pop(model, None)
                for key, record in list(self._executions.items()):
                    if record.get("model") == model:
                        self._executions.pop(key)
            self._persist_locked(force=True)

    def reset_execution(self, identity: Mapping[str, Any]) -> None:
        """Forget affected host performance while leaving unrelated buckets intact."""
        exact = _execution_identity(identity) if isinstance(identity, Mapping) else None
        if exact is None:
            return
        with self._lock:
            for key, record in list(self._executions.items()):
                if record["identity"] == exact:
                    self._executions.pop(key)
            self._persist_locked(force=True)

