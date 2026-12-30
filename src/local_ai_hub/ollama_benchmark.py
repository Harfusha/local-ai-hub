# Benchmark scenario runner extracted from ollama.py
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import threading
import time
from typing import Any, TYPE_CHECKING

from . import model_quality
from .benchmark_sampling import benchmark_sample_interval
from .model_retirement import retired_benchmark_response


class OllamaBenchmarkMixin:
    config: dict[str, Any]

    if TYPE_CHECKING:
        def request_interruptible(self, endpoint: str, payload: dict[str, Any] | None, should_stop: Any, *, timeout: float | None = None, deadline: float | None = None, on_request_attempt: Any | None = None, task_strategy: str | None = None) -> dict[str, Any]: ...

    def run_benchmark_scenario(
        self,
        *,
        name: str,
        contract: dict[str, Any],
        scheduler: Any,
        resource_sampler: Any | None = None,
    ) -> dict[str, Any]:
        """Run bounded synthetic inference and return only observed measurements."""
        scenario_names = {"scheduler", "batch", "deadline", "overload", "cancel", "fallback"}
        if not isinstance(name, str) or name not in scenario_names or not isinstance(contract, dict) or contract.get("scenario") != name:
            return {"success": False, "error_type": "invalid_scenario_contract"}
        required_fields = contract.get("required_fields")
        if (
            not isinstance(required_fields, list)
            or not required_fields
            or any(not isinstance(field, str) or not field for field in required_fields)
        ):
            return {"success": False, "error_type": "invalid_scenario_contract"}
        requested_fields = tuple(required_fields)
        inputs = contract.get("scenario_inputs")
        if not isinstance(inputs, dict):
            return {"success": False, "error_type": "invalid_scenario_inputs"}
        if "tenant" in inputs:
            return {"success": False, "error_type": "retired_scenario_field", "field": "scenario_inputs.tenant"}

        model = inputs.get("model")
        profile = inputs.get("profile")
        items = inputs.get("items")
        if (
            not isinstance(model, str) or not model.strip() or len(model) > 256
            or not isinstance(profile, str) or not profile.strip() or len(profile) > 64
            or not isinstance(items, list) or not 1 <= len(items) <= 32
        ):
            return {"success": False, "error_type": "invalid_scenario_inputs"}

        normalized_items: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                return {"success": False, "error_type": "invalid_scenario_inputs"}
            if "tenant" in item:
                return {"success": False, "error_type": "retired_scenario_field", "field": "scenario_inputs.items.tenant"}
            item_id = item.get("id")
            prompt = item.get("prompt")
            if (
                not isinstance(item_id, str) or not item_id or len(item_id) > 128 or item_id in seen_ids
                or not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4096
            ):
                return {"success": False, "error_type": "invalid_scenario_inputs"}
            seen_ids.add(item_id)
            normalized_items.append({"id": item_id, "prompt": prompt})

        failure_probe_item_id: str | None = None
        if name == "batch":
            if len(normalized_items) < 2:
                return {"success": False, "error_type": "invalid_scenario_inputs"}
            requested_probe = inputs.get("failure_probe_item_id")
            if requested_probe is None and normalized_items:
                requested_probe = normalized_items[-1]["id"]
            if not isinstance(requested_probe, str) or requested_probe not in seen_ids:
                return {"success": False, "error_type": "invalid_scenario_inputs"}
            failure_probe_item_id = requested_probe

        max_tokens = inputs.get("max_tokens", 64)
        source_max_tokens = inputs.get("source_max_tokens", max_tokens)
        fallback_max_tokens = inputs.get("fallback_max_tokens", max_tokens)
        concurrency_limit = inputs.get("max_concurrency", contract.get("concurrency_limit", 1))
        if (
            isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or not 1 <= max_tokens <= 4096
            or isinstance(source_max_tokens, bool) or not isinstance(source_max_tokens, int)
            or not 1 <= source_max_tokens <= 4096
            or isinstance(fallback_max_tokens, bool) or not isinstance(fallback_max_tokens, int)
            or not 1 <= fallback_max_tokens <= 4096
            or isinstance(concurrency_limit, bool) or not isinstance(concurrency_limit, int)
            or not 1 <= concurrency_limit <= 8
        ):
            return {"success": False, "error_type": "invalid_scenario_inputs"}

        configured_timeout = self.config.get("server", {}).get("request_timeout_seconds", 30)
        try:
            configured_timeout = max(0.05, min(120.0, float(configured_timeout)))
        except (TypeError, ValueError, OverflowError):
            configured_timeout = 30.0
        deadline_ms = inputs.get("deadline_ms", round(configured_timeout * 1000))
        if isinstance(deadline_ms, bool) or not isinstance(deadline_ms, int) or not 1 <= deadline_ms <= 120_000:
            return {"success": False, "error_type": "invalid_scenario_inputs"}
        timeout_seconds = deadline_ms / 1000

        cancel_after_ms = inputs.get("cancel_after_ms", 0)
        if name == "cancel" and (
            isinstance(cancel_after_ms, bool) or not isinstance(cancel_after_ms, int)
            or not 1 <= cancel_after_ms < deadline_ms
        ):
            return {"success": False, "error_type": "invalid_scenario_inputs"}
        fallback_model = inputs.get("fallback_model")
        fallback_profile = inputs.get("fallback_profile")
        expected = inputs.get("expected")
        floor = inputs.get("quality_floor_pct", contract.get("quality_floor_pct"))
        if name == "fallback" and (
            not isinstance(fallback_model, str) or not fallback_model.strip() or len(fallback_model) > 256
            or fallback_model.strip() == model.strip()
            or not isinstance(fallback_profile, str) or not fallback_profile.strip() or len(fallback_profile) > 64
            or not isinstance(expected, dict) or isinstance(floor, bool)
            or not isinstance(floor, (int, float)) or not 0 <= float(floor) <= 100
        ):
            return {"success": False, "error_type": "invalid_scenario_inputs"}
        candidates = [model]
        if name == "fallback" and isinstance(fallback_model, str):
            candidates.append(fallback_model)
        for candidate in candidates:
            if rejection := retired_benchmark_response(candidate):
                return {**rejection, "error_type": "retired_benchmark_model"}
        overload_count = inputs.get("overload_count", len(normalized_items))
        if name == "overload" and (
            isinstance(overload_count, bool) or not isinstance(overload_count, int)
            or not 1 <= overload_count <= len(normalized_items)
        ):
            return {"success": False, "error_type": "invalid_scenario_inputs"}

        def queue_depth() -> int | None:
            pending = getattr(scheduler, "_pending", None)
            condition = getattr(scheduler, "_cond", None)
            if not isinstance(pending, list) or condition is None:
                return None
            try:
                with condition:
                    return len(pending)
            except Exception:
                return None

        running_lock = threading.Lock()
        running_count = 0
        maximum_running = 0
        depth_observations: list[int] = []
        cancel_event = threading.Event()
        cancel_observed = threading.Event()
        cancel_signal_at: list[float] = []
        timer: threading.Timer | None = None
        vram_lock = threading.Lock()
        vram_samples: list[dict[str, Any]] = []
        sampler_stop = threading.Event()
        sampler_thread: threading.Thread | None = None

        def capture_vram() -> None:
            callback = getattr(resource_sampler, "sample_vram", None)
            if not callable(callback):
                return
            try:
                sample = callback()
            except Exception:
                return
            if not isinstance(sample, dict) or sample.get("available") is not True:
                return
            used_mb = sample.get("vram_used_mb")
            total_mb = sample.get("vram_total_mb")
            if (
                isinstance(used_mb, bool) or not isinstance(used_mb, (int, float))
                or not math.isfinite(used_mb) or used_mb < 0
                or isinstance(total_mb, bool) or not isinstance(total_mb, (int, float))
                or not math.isfinite(total_mb) or total_mb <= 0
            ):
                return
            available_mb = sample.get("vram_available_mb")
            if (
                isinstance(available_mb, bool) or not isinstance(available_mb, (int, float))
                or not math.isfinite(available_mb) or available_mb < 0
            ):
                available_mb = max(0.0, float(total_mb) - float(used_mb))
            row: dict[str, Any] = {
                "used_mb": float(used_mb),
                "total_mb": float(total_mb),
                "available_mb": min(float(total_mb), float(available_mb)),
            }
            pressure = sample.get("pressure_level")
            if isinstance(pressure, str) and pressure:
                row["pressure_level"] = pressure
            with vram_lock:
                vram_samples.append(row)

        def sample_vram_loop() -> None:
            while not sampler_stop.is_set():
                capture_vram()
                if sampler_stop.wait(benchmark_sample_interval(resource_sampler)):
                    return

        def run_item(
            item: dict[str, str],
            *,
            request_model: str = str(model),
            source_suffix: str = name,
            inject_failure: bool = False,
            token_budget: int | None = None,
        ) -> dict[str, Any]:
            request_started = threading.Event()
            execute_finished = threading.Event()
            execution_finished_at: list[float] = []
            invocation_started_at = time.monotonic()
            absolute_deadline = invocation_started_at + timeout_seconds
            before_depth = queue_depth()
            if before_depth is not None:
                depth_observations.append(before_depth)

            def should_stop() -> bool:
                if cancel_event.is_set():
                    cancel_observed.set()
                    return True
                return False

            def execute() -> dict[str, Any]:
                nonlocal running_count, maximum_running, timer
                with running_lock:
                    running_count += 1
                    maximum_running = max(maximum_running, running_count)
                if inject_failure:
                    try:
                        return {"success": False, "error_type": "t12_injected_item_failure"}
                    finally:
                        with running_lock:
                            running_count = max(0, running_count - 1)
                        execution_finished_at.append(time.monotonic())
                        execute_finished.set()
                request_started.set()
                if name == "cancel" and timer is None:
                    timer = threading.Timer(cancel_after_ms / 1000, request_cancel)
                    timer.daemon = True
                    timer.start()
                try:
                    remaining = max(0.05, absolute_deadline - time.monotonic())
                    payload: dict[str, Any] = {
                        "model": request_model,
                        "prompt": item["prompt"],
                        "stream": False,
                        "options": {
                            "num_predict": token_budget if token_budget is not None else max_tokens,
                            "temperature": 0.0,
                        },
                    }
                    if bool(self.config.get("ollama", {}).get("enabled", False)) and (
                        name != "fallback" or request_model != model
                    ):
                        payload["think"] = False
                    response = self.request_interruptible(
                        "/api/generate",
                        payload,
                        should_stop,
                        timeout=remaining,
                        deadline=absolute_deadline,
                    )
                    return response if isinstance(response, dict) else {"error": "runtime returned non-object"}
                finally:
                    with running_lock:
                        running_count = max(0, running_count - 1)
                    execution_finished_at.append(time.monotonic())
                    execute_finished.set()

            call_started_at = time.monotonic()
            scheduler_error: Exception | None = None
            scheduler_job: Any | None = None
            try:
                result = scheduler.submit(
                    request_model,
                    source=f"t12-{source_suffix}",
                    execute=execute,
                    priority=2,
                    wait_timeout=timeout_seconds,
                    background=False,
                    cancel_event=cancel_event,
                )
            except Exception as exc:
                scheduler_error = exc
                scheduler_job = getattr(exc, "job", None)
                result = {"success": False, "error_type": type(exc).__name__}
                admission = getattr(exc, "admission", None)
                if isinstance(admission, dict):
                    result["admission"] = admission
            finished_at = time.monotonic()
            after_depth = queue_depth()
            if after_depth is not None:
                depth_observations.append(after_depth)
            response = result if isinstance(result, dict) else {"error": "scheduler returned non-object"}
            response_text = response.get("response", response.get("text", ""))
            response_text = response_text if isinstance(response_text, str) else ""
            admission = response.get("admission")
            admission = admission if isinstance(admission, dict) else {}
            queue_wait = response.get("_lah_scheduler_queue_wait_ms")
            queue_age = admission.get("queue_age_ms", queue_wait)
            fairness_wait = admission.get(
                "fairness_wait_ms", response.get("_lah_scheduler_fairness_wait_ms"),
            )
            return {
                "id": item["id"],
                "ok": bool(response_text) and not response.get("error") and not response.get("timed_out")
                and not response.get("preempted") and response.get("success") is not False,
                "response": response,
                "response_text": response_text,
                "elapsed_ms": max(0.0, (finished_at - call_started_at) * 1000),
                "call_started_at": call_started_at,
                "queue_wait_ms": queue_wait,
                "queue_age_ms": queue_age,
                "fairness_wait_ms": fairness_wait,
                "admission": admission,
                "scheduler_error": type(scheduler_error).__name__ if scheduler_error else "",
                "scheduler_job": scheduler_job,
                "request_started": request_started.is_set(),
                "execute_finished": execute_finished,
                "execution_finished_at": execution_finished_at,
                "request_finished_at": finished_at,
            }

        def run_many(selected_items: list[dict[str, str]], limit: int) -> list[dict[str, Any]]:
            with ThreadPoolExecutor(max_workers=max(1, min(limit, len(selected_items)))) as pool:
                futures = [pool.submit(run_item, item) for item in selected_items]
                return [future.result() for future in futures]

        if callable(getattr(resource_sampler, "sample_vram", None)):
            capture_vram()
            sampler_thread = threading.Thread(target=sample_vram_loop, name="t12-scenario-vram", daemon=True)
            sampler_thread.start()

        if name == "cancel":
            def request_cancel() -> None:
                cancel_signal_at.append(time.monotonic())
                cancel_event.set()

        scheduler_bucket_id: str | None = None
        scheduler_batch_size = 0
        if name in {"scheduler", "batch", "overload"}:
            selected_items = normalized_items
            if name == "overload":
                selected_items = normalized_items[:overload_count]
            if name == "scheduler":
                buckets: dict[str, list[dict[str, str]]] = {}
                for item in selected_items:
                    prompt_bytes = len(item["prompt"].encode("utf-8"))
                    bucket_limit = 1 << (max(1, prompt_bytes) - 1).bit_length()
                    bucket_id = f"prompt-bytes-p2-{bucket_limit}"
                    buckets.setdefault(bucket_id, []).append(item)
                scheduler_bucket_id, largest_bucket = max(
                    buckets.items(),
                    key=lambda pair: (len(pair[1]), pair[0]),
                )
                scheduler_batch_size = len(largest_bucket)
                records_by_id: dict[str, dict[str, Any]] = {}
                for bucket_items in buckets.values():
                    for row in run_many(bucket_items, concurrency_limit):
                        records_by_id[row["id"]] = row
                records = [records_by_id[item["id"]] for item in selected_items]
            elif name == "batch":
                with ThreadPoolExecutor(max_workers=max(1, min(concurrency_limit, len(selected_items)))) as pool:
                    futures = [
                        pool.submit(
                            run_item,
                            item,
                            inject_failure=item["id"] == failure_probe_item_id,
                        )
                        for item in selected_items
                    ]
                    records = [future.result() for future in futures]
            else:
                records = run_many(selected_items, concurrency_limit)
        else:
            records = [run_item(
                normalized_items[0],
                token_budget=source_max_tokens if name == "fallback" else None,
            )]
        if timer is not None:
            timer.cancel()
            timer.join(timeout=0.2)
        if sampler_thread is not None:
            sampler_stop.set()
            sampler_thread.join(timeout=1.0)
            capture_vram()

        metrics: dict[str, Any] = {}
        queue_waits = [
            float(row[key])
            for row in records
            for key in ("queue_wait_ms",)
            if isinstance(row.get(key), (int, float)) and not isinstance(row.get(key), bool)
        ]
        queue_ages = [
            float(row["queue_age_ms"])
            for row in records
            if isinstance(row.get("queue_age_ms"), (int, float)) and not isinstance(row.get("queue_age_ms"), bool)
        ]
        if queue_waits:
            metrics["queue_wait_ms"] = round(sum(queue_waits) / len(queue_waits), 2)
        if queue_ages:
            metrics["queue_age_ms"] = round(sum(queue_ages) / len(queue_ages), 2)
        if records:
            metrics["end_to_end_latency_ms"] = round(
                sum(float(row["elapsed_ms"]) for row in records) / len(records), 2
            )
            metrics["batch_item_count"] = len(records)
            metrics["prefill_tokens"] = sum(
                int(row["response"]["prompt_eval_count"])
                for row in records
                if isinstance(row.get("response"), dict)
                and isinstance(row["response"].get("prompt_eval_count"), int)
                and not isinstance(row["response"].get("prompt_eval_count"), bool)
                and row["response"]["prompt_eval_count"] >= 0
            )
            admission_states = [
                str(row["admission"].get("state"))
                for row in records
                if isinstance(row.get("admission"), dict) and row["admission"].get("state")
            ]
            if admission_states:
                metrics["resource_admission"] = admission_states[-1]
            vram_admission_states = [
                row["admission"].get("vram_admission")
                for row in records
                if isinstance(row.get("admission"), dict)
                and row["admission"].get("vram_admission") in {"admitted", "rejected"}
            ]
            if len(vram_admission_states) == len(records):
                metrics["vram_admission"] = (
                    "admitted" if all(state == "admitted" for state in vram_admission_states) else "rejected"
                )
            estimate_sources = [
                str(row["admission"].get("vram_estimate_source", "unknown"))
                for row in records
                if isinstance(row.get("admission"), dict)
            ]
            if estimate_sources:
                recognized_sources = {"measured", "configured", "resident"}
                complete_sources = (
                    len(estimate_sources) == len(records)
                    and all(source in recognized_sources for source in estimate_sources)
                )
                metrics["vram_estimate_source"] = (
                    (estimate_sources[0] if len(set(estimate_sources)) == 1 else "mixed")
                    if complete_sources else "unknown"
                )
            admission_pairs = []
            for row in records:
                admission = row.get("admission")
                if not isinstance(admission, dict):
                    continue
                budget = admission.get("vram_admission_budget_bytes")
                required = admission.get("vram_incremental_required_bytes")
                if (
                    isinstance(budget, int) and not isinstance(budget, bool)
                    and isinstance(required, int) and not isinstance(required, bool)
                ):
                    admission_pairs.append((budget, required))
            if len(admission_pairs) == len(records):
                # Keep budget and demand from same request. Combining smallest
                # resident budget with largest cold demand creates impossible evidence.
                worst_budget, worst_required = max(admission_pairs, key=lambda pair: pair[1])
                metrics["vram_admission_budget_bytes"] = worst_budget
                metrics["vram_incremental_required_bytes"] = worst_required
        if name == "scheduler" and scheduler_bucket_id is not None:
            metrics["bucket_id"] = scheduler_bucket_id
            metrics["batch_size"] = scheduler_batch_size
        with vram_lock:
            observed_vram = list(vram_samples)
        if observed_vram:
            metrics["peak_vram_bytes"] = int(round(max(row["used_mb"] for row in observed_vram) * 1024 * 1024))
            metrics["vram_budget_bytes"] = int(round(min(row["total_mb"] for row in observed_vram) * 1024 * 1024))
            metrics["vram_available_bytes"] = int(
                round(min(row["available_mb"] for row in observed_vram) * 1024 * 1024)
            )
            pressure_levels = [row["pressure_level"] for row in observed_vram if row.get("pressure_level")]
            if pressure_levels:
                metrics["vram_pressure_level"] = pressure_levels[-1]
        runtime_owner = getattr(scheduler, "runtime", self)
        loaded_details = getattr(runtime_owner, "loaded_model_details", None)
        if callable(loaded_details):
            try:
                rows = loaded_details()
            except Exception:
                rows = []
            matching_vram = [
                row["vram_bytes"]
                for row in rows
                if isinstance(row, dict)
                and str(row.get("name", row.get("model", ""))).strip().casefold() == model.strip().casefold()
                and isinstance(row.get("vram_bytes"), (int, float))
                and not isinstance(row.get("vram_bytes"), bool)
                and math.isfinite(row["vram_bytes"])
                and row["vram_bytes"] > 0
            ] if isinstance(rows, list) else []
            if matching_vram:
                metrics["vram_required_bytes"] = int(sum(matching_vram))
        fairness_waits = [
            float(row["fairness_wait_ms"])
            for row in records
            if isinstance(row.get("fairness_wait_ms"), (int, float))
            and not isinstance(row.get("fairness_wait_ms"), bool)
            and math.isfinite(float(row["fairness_wait_ms"]))
        ]
        if fairness_waits:
            metrics["fairness_wait_ms"] = round(sum(fairness_waits) / len(fairness_waits), 2)

        if name == "batch":
            statuses = ["success" if row["ok"] else "failed" for row in records]
            metrics.update({
                "input_item_ids": [item["id"] for item in normalized_items],
                "result_item_ids": [row["id"] for row in records],
                "item_statuses": statuses,
                "partial_failure_count": sum(status == "failed" for status in statuses),
                "max_concurrency": maximum_running,
                "concurrency_limit": concurrency_limit,
                "failure_probe_item_id": failure_probe_item_id,
                "failure_probe_observed": any(
                    row["id"] == failure_probe_item_id and not row["ok"] for row in records
                ),
            })

        if name == "overload":
            rejected_count = sum(
                isinstance(row.get("admission"), dict)
                and row["admission"].get("state") == "rejected"
                and row["admission"].get("reason") == "queue_limit"
                for row in records
            )
            resource_rejected_count = sum(
                isinstance(row.get("admission"), dict)
                and row["admission"].get("state") == "rejected"
                and row["admission"].get("reason") != "queue_limit"
                for row in records
            )
            queued_count = sum(
                any(
                    isinstance(row.get(field), (int, float))
                    and not isinstance(row.get(field), bool)
                    and row[field] > 0
                    for field in ("queue_wait_ms", "queue_age_ms")
                )
                for row in records
            )
            queue_depth_max = max(depth_observations) if depth_observations else None
            metrics["overloaded"] = bool(rejected_count or queued_count or (queue_depth_max or 0) > 0)
            metrics["queue_admission"] = (
                "rejected" if rejected_count
                else "queued" if queued_count or (queue_depth_max or 0) > 0
                else "resource_rejected" if resource_rejected_count
                else "not_observed"
            )
            metrics["queued_count"] = queued_count
            metrics["rejected_count"] = rejected_count
            metrics["resource_rejected_count"] = resource_rejected_count
            if queue_depth_max is not None:
                metrics["queue_depth"] = queue_depth_max

        if name == "deadline":
            record = records[0]
            response = record["response"]
            stage_timings: dict[str, float] = {}
            if isinstance(record.get("queue_age_ms"), (int, float)) and not isinstance(record.get("queue_age_ms"), bool):
                stage_timings["queue"] = round(float(record["queue_age_ms"]), 2)
            load_duration = response.get("load_duration") if isinstance(response, dict) else None
            if isinstance(load_duration, (int, float)) and not isinstance(load_duration, bool) and load_duration >= 0:
                stage_timings["model_load"] = round(float(load_duration) / 1_000_000, 2)
            eval_duration = response.get("eval_duration") if isinstance(response, dict) else None
            if isinstance(eval_duration, (int, float)) and not isinstance(eval_duration, bool) and eval_duration >= 0:
                stage_timings["generation"] = round(float(eval_duration) / 1_000_000, 2)
            within_deadline = bool(record["elapsed_ms"] <= deadline_ms)
            stage_names = [stage for stage in ("queue", "model_load", "generation") if stage in stage_timings]
            if record["elapsed_ms"] > deadline_ms:
                queue_ms = stage_timings.get("queue", 0.0)
                load_ms = stage_timings.get("model_load", 0.0)
                if queue_ms >= deadline_ms:
                    deadline_stage = "queue"
                elif queue_ms + load_ms >= deadline_ms:
                    deadline_stage = "model_load"
                else:
                    deadline_stage = "generation"
            else:
                deadline_stage = stage_names[-1] if stage_names else "queue"
            metrics.update({
                "deadline_ms": deadline_ms,
                "stages": stage_names,
                "stage_timings_ms": stage_timings,
                "deadline_stage": deadline_stage,
                "completed_within_deadline": within_deadline,
                "request_succeeded": bool(record["ok"]),
            })

        if name == "cancel":
            record = records[0]
            cancellation_requested = cancel_event.is_set()
            scheduler_job = record["scheduler_job"]
            scheduler_job_done = getattr(scheduler_job, "done", None)
            if cancellation_requested and isinstance(scheduler_job_done, threading.Event):
                scheduler_job_done.wait(timeout=min(2.0, timeout_seconds))
                cleanup_complete = bool(scheduler_job_done.is_set()) and (
                    not record["request_started"] or record["execute_finished"].is_set()
                )
            elif cancellation_requested and record["request_started"]:
                record["execute_finished"].wait(timeout=min(2.0, timeout_seconds))
                cleanup_complete = record["execute_finished"].is_set()
            else:
                cleanup_complete = False
            cancelled = bool(
                cancellation_requested
                and (cancel_observed.is_set() or not record["request_started"] and cleanup_complete)
            )
            metrics.update({
                "cancel_requested": cancellation_requested,
                "cancelled": cancelled,
                "cleanup_complete": cleanup_complete,
            })
            if cancellation_requested and cancel_signal_at and cleanup_complete:
                # The end of our bounded wait is not an observed stop.
                stopped_at = (record["execution_finished_at"][0] if record["execution_finished_at"]
                              else getattr(scheduler_job, "finished_at", None))
                if (isinstance(stopped_at, (int, float)) and not isinstance(stopped_at, bool)
                        and math.isfinite(stopped_at) and stopped_at >= cancel_signal_at[0]):
                    metrics["cancel_to_stop_ms"] = round((stopped_at - cancel_signal_at[0]) * 1000, 2)

        if name == "fallback":
            assert isinstance(fallback_model, str) and isinstance(expected, dict) and isinstance(floor, (int, float))
            primary = records[0]
            def quality(row: dict[str, Any]) -> float | None:
                if not row["ok"]:
                    return None
                try:
                    output = json.loads(row["response_text"])
                    evaluation = model_quality.evaluate_case("benchmark", [], output, expected)
                    return round(float(evaluation.get("grounded_relevance", 0.0)) * 100, 2)
                except (TypeError, ValueError, AttributeError):
                    return 0.0

            primary_quality = quality(primary)
            fallback_record: dict[str, Any] | None = None
            if primary_quality is None or primary_quality < float(floor):
                fallback_record = run_item(
                    normalized_items[0],
                    request_model=fallback_model,
                    source_suffix="fallback",
                    token_budget=fallback_max_tokens,
                )
            fallback_quality = quality(fallback_record) if fallback_record is not None else None
            fallback_response = fallback_record["response"] if fallback_record is not None else {}
            fallback_provider = fallback_response.get("_lah_provider") if isinstance(fallback_response, dict) else None
            if not isinstance(fallback_provider, str) or not fallback_provider:
                fallback_provider = "ollama" if bool(self.config.get("ollama", {}).get("enabled", False)) else "llama.cpp"
            metrics.update({
                "fallback_used": fallback_record is not None,
                "fallback_visible": bool(fallback_record and fallback_record["ok"] and isinstance(fallback_provider, str) and fallback_provider),
                "quality_floor_met": bool(
                    fallback_quality is not None and fallback_quality >= float(floor)
                    or fallback_record is None and primary_quality is not None and primary_quality >= float(floor)
                ),
                "source_profile": profile,
                "fallback_profile": fallback_profile,
                "quality_floor_pct": float(floor),
                "source_model": model,
                "fallback_model": fallback_model,
                "source_max_tokens": source_max_tokens,
                "fallback_max_tokens": fallback_max_tokens,
                "source_quality_pct": primary_quality if primary_quality is not None else 0.0,
                "source_quality_status": "scored" if primary_quality is not None else "no_valid_response",
            })
            if fallback_record is not None:
                metrics["fallback_latency_ms"] = round(float(fallback_record["elapsed_ms"]), 2)
                metrics["fallback_total_latency_ms"] = round(
                    max(0.0, (time.monotonic() - float(primary["call_started_at"])) * 1000), 2
                )
            if fallback_quality is not None:
                metrics["fallback_quality_pct"] = fallback_quality
            source_provider = primary["response"].get("_lah_provider")
            if not isinstance(source_provider, str) or not source_provider:
                source_provider = "ollama" if bool(self.config.get("ollama", {}).get("enabled", False)) else "llama.cpp"
            metrics["source_backend"] = source_provider
            metrics["fallback_backend"] = fallback_provider

        if name == "deadline" and set(metrics.get("stage_timings_ms", {})) != {"queue", "model_load", "generation"}:
            missing_fields = [
                stage for stage in ("queue", "model_load", "generation")
                if stage not in metrics.get("stage_timings_ms", {})
            ]
            return {"success": False, "scenario": name, "status": "unmeasured", "metrics": metrics, "missing_fields": missing_fields}
        complete = all(field in metrics and metrics[field] is not None for field in requested_fields)
        if not complete:
            missing_fields = [field for field in requested_fields if field not in metrics or metrics[field] is None]
            return {"success": False, "scenario": name, "status": "unmeasured", "metrics": metrics, "missing_fields": missing_fields}
        observed_fields = {
            "queue_wait_ms", "queue_age_ms", "resource_admission", "prefill_tokens", "fairness_wait_ms",
            "peak_vram_bytes", "vram_budget_bytes", "vram_available_bytes", "vram_required_bytes", "vram_pressure_level",
            "end_to_end_latency_ms", "fallback_latency_ms", "fallback_total_latency_ms",
            "item_statuses", "partial_failure_count", "max_concurrency",
            "failure_probe_item_id", "failure_probe_observed",
            "overloaded", "queue_admission", "queue_depth", "stage_timings_ms", "deadline_stage",
            "completed_within_deadline", "cancel_requested", "cancelled", "cleanup_complete", "cancel_to_stop_ms",
            "fallback_used", "fallback_visible", "fallback_quality_pct", "source_backend", "fallback_backend",
            "source_model", "fallback_model", "source_profile", "fallback_profile", "source_quality_pct",
            "source_quality_status", "quality_floor_pct", "quality_floor_met",
        }
        receipt_fields = observed_fields.union(requested_fields)
        observed_metrics = {field: metrics[field] for field in sorted(receipt_fields) if field in metrics}
        if not observed_metrics:
            return {"success": False, "error_type": "scenario_observation_unavailable"}
        try:
            receipt_material = json.dumps(
                {"scenario": name, "model": model, "profile": profile, "observed_metrics": observed_metrics},
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError):
            return {"success": False, "error_type": "scenario_measurement_invalid"}
        receipt_id = "t12:" + hashlib.sha256(receipt_material).hexdigest()
        return {
            "success": True,
            "scenario": name,
            "status": "measured",
            "metrics": metrics,
            "receipt_id": receipt_id,
        }

