from __future__ import annotations

from typing import Any, Literal

from .telemetry_modes import telemetry_mode_settings


def local_ai_status(
    detail: Literal["brief"] = "brief",
    extra_fields: list[str] | None = None,
    max_response_tokens: int | None = None,
    response_profile: str = "",
    reuse_key: str = "",
) -> dict[str, Any]:
    """Report compact Hub health; transport status and degraded health stay distinct."""
    from . import mcp_server as services_module
    from .agent_diagnostics import scheduler_activity_stale

    if detail != "brief":
        return services_module.contract_error("detail supports only brief")
    if not services_module.FEATURES.status:
        return {**services_module.contract_error("local_ai_status is disabled in configuration", status_code=403), "unsupported": True}
    status = services_module.CLIENT.get("/api/live/status?light=1&health_only=true")
    if not isinstance(status, dict):
        return services_module.contract_error("live status endpoint returned an invalid payload", status_code=502)
    scheduler = status.get("scheduler")
    scheduler = scheduler if isinstance(scheduler, dict) else {}
    success = status.get("success", status.get("hub_online") is True)
    raw_capabilities = status.get("capabilities")
    catalog_reconnect = services_module._STATIC_RECONNECT_REVISION is not None
    observation_unavailable = catalog_reconnect and not isinstance(raw_capabilities, dict)
    if not isinstance(raw_capabilities, dict):
        # A failed read is no evidence that configured actions are available.
        # A warming response after a known catalog revision change is likewise
        # not evidence for the old process's configured capabilities.
        raw_capabilities = services_module.FEATURES.capability_status() if success is True and not catalog_reconnect else {}
    else:
        raw_capabilities = services_module._effective_mcp_capabilities(raw_capabilities, services_module.FEATURES.capability_status())
    valid_capabilities = {
        name: item for name, item in raw_capabilities.items()
        if isinstance(name, str) and isinstance(item, dict) and type(item.get("available")) is bool
    }
    compact_profile = not response_profile or response_profile in ("compact", "minimal")
    if compact_profile:
        capabilities = {}
        for name, item in valid_capabilities.items():
            is_avail = item["available"]
            cap: dict[str, Any] = {"available": is_avail}
            for k in ("state", "operational_state"):
                if isinstance(item.get(k), str):
                    cap[k] = item[k]
            if not is_avail:
                for k in ("reason", "minimum_profile"):
                    if k in item and item[k] is not None:
                        cap[k] = item[k]
            capabilities[name] = cap
    else:
        capabilities = {
            name: {
                key: item[key]
                for key in (
                    "available", "state", "operational_state",
                    "reason", "evidence_reason", "backend", "feature_gate", "provider_readiness", "authority",
                    "eligible_actions", "eligible_kinds",
                    "model_digest", "receipt_id", "host_fingerprint",
                )
                if key in item and (key != "evidence_reason" or item[key] is not None)
            }
            for name, item in valid_capabilities.items()
        }
    gpu_admission_state = status.get("gpu_admission_state")
    admission_current = (not scheduler_activity_stale(status) and isinstance(gpu_admission_state, str)
                         and scheduler.get("gpu_admission_state") == gpu_admission_state and gpu_admission_state in {
        "available", "external_reservation", "background_lease",
        "preparing_model", "inference_active", "outcome_unknown",
    })
    if not admission_current:
        gpu_admission_state = "unknown"
    result: dict[str, Any] = {
        "success": success,
        "version": status.get("version"),
        "ollama_online": status.get("ollama_online"),
        "active_model": scheduler.get("active_model"),
        # Scheduler selection can outlive provider residency. Consult /api/ps
        # for a fresh provider inventory instead of treating this as proof.
        "active_model_source": "scheduler",
        "active_model_is_residency_proof": False,
        "gpu_admission_state": gpu_admission_state,
        "gpu_admission_scope": "scheduler_advisory",
        "degraded": (status.get("degraded") is True or status.get("snapshot_stale") is True
                     or observation_unavailable or len(valid_capabilities) != len(raw_capabilities)),
        "capabilities": capabilities,
    }
    capacity_sharing = scheduler.get("capacity_sharing_active")
    if admission_current and type(capacity_sharing) is bool:
        # True also covers unavailable capacity accounting, not just live sharing.
        result["capacity_sharing_active"] = capacity_sharing
        if capacity_sharing:
            result["gpu_capacity_hint"] = (
                "Capacity is per-job or unknown; inspect local_ai_coord(action='gpu_reservation_status')."
            )
    if catalog_reconnect:
        result["mcp_catalog_reconnect_required"] = True
        if observation_unavailable:
            result["mcp_capability_observation"] = "unavailable"
    if "hub_online" in status:
        result["hub_online"] = status["hub_online"]
    op_mode = status.get("operational_mode") if isinstance(status.get("operational_mode"), str) else status.get("mode")
    if isinstance(op_mode, str) and op_mode in {"active", "gaming", "maintenance", "preprocessing"}:
        result["operational_mode"] = op_mode
    for stale_key in ("snapshot_cached", "snapshot_stale"):
        value = status.get(stale_key)
        result[stale_key] = value if type(value) is bool else None
    age = status.get("status_age_ms")
    result["status_age_ms"] = age if type(age) is int and age >= 0 else None
    vram_pressure = status.get("vram_pressure")
    if not isinstance(vram_pressure, str) or vram_pressure not in {
        "nominal", "moderate", "high", "critical", "unknown",
    }:
        vram_pressure = "unknown"
    result["vram_pressure"] = vram_pressure
    wants_accounting = response_profile == "debug" or "mcp_accounting" in (extra_fields or ())
    if wants_accounting and services_module.detailed_diagnostics_enabled(services_module.CFG):
        result["mcp_accounting"] = services_module._ACCOUNTING_REPORTER.diagnostic_snapshot(
            enabled=telemetry_mode_settings(services_module.CFG)[1],
        )
        result["mcp_accounting"]["adoption"] = services_module._ADOPTION_REPORTER.diagnostic_snapshot(
            enabled=True, available=services_module.ADOPTION_METRICS is not None,
        )
    vram = status.get("vram_balancer")
    if isinstance(vram, dict):
        factor = vram.get("context_budget_factor")
        result["context_budget_factor"] = (
            float(factor) if type(factor) in (int, float) and 0 <= factor <= 1 else None
        )
        telemetry_error = vram.get("telemetry_error")
        safe_telemetry_error = (
            telemetry_error
            if isinstance(telemetry_error, str) and telemetry_error in {
                "sample_failed", "sample_wait_timeout", "sample_pending",
                "sample_start_failed", "sample_invalid", "sample_unavailable",
            }
            else None
        )
        result["vram_telemetry"] = {
            "available": vram.get("available") if type(vram.get("available")) is bool else None,
            "error": safe_telemetry_error,
            "sampling": vram.get("telemetry_sampling") if type(vram.get("telemetry_sampling")) is bool else None,
            "stale": vram.get("telemetry_stale") if type(vram.get("telemetry_stale")) is bool else None,
            "wait_timed_out": vram.get("telemetry_wait_timed_out") if type(vram.get("telemetry_wait_timed_out")) is bool else None,
        }
    dependencies = status.get("dependency_status")
    if isinstance(dependencies, dict):
        failed = {
            name: diagnostic for name, diagnostic in dependencies.items()
            if isinstance(name, str) and isinstance(diagnostic, dict) and diagnostic.get("degraded") is True
        }
        if failed:
            result["dependency_status"] = failed
    if isinstance(extra_fields, list) and "endpoint_stats" in extra_fields:
        try:
            raw_endpoint_stats = services_module.CLIENT.get(
                "/api/telemetry/endpoint-stats?scope=active&buckets=0", timeout=2.0
            )
        except Exception:
            raw_endpoint_stats = None
        result["endpoint_stats"] = services_module._compact_endpoint_stats(raw_endpoint_stats)
    if isinstance(extra_fields, list) and "scheduler" in extra_fields:
        compact_scheduler = services_module._compact_scheduler_status(scheduler)
        if not admission_current:
            # Preserve historical counts with explicit provenance. Admission
            # from a stale probe cannot establish current GPU availability.
            if scheduler_activity_stale(status):
                compact_scheduler["stale"] = True
            compact_scheduler["gpu_admission_state"] = "unknown"
            compact_scheduler.pop("background_allowed", None)
            compact_scheduler.pop("capacity_sharing_active", None)
            compact_scheduler.pop("visible_background_blockers", None)
            compact_scheduler.pop("background_block_reason_incomplete", None)
        result["scheduler"] = compact_scheduler
    projected = services_module._preserve_contract_state(status, result)
    # The upstream health flag may predate the cached snapshot becoming stale.
    if isinstance(projected, dict) and status.get("snapshot_stale") is True:
        projected["degraded"] = True
    if (
        isinstance(projected, dict)
        and "status_code" not in projected
        and status.get("hub_online") is True
        and isinstance(status.get("version"), str)
        and bool(status["version"])
    ):
        # A valid status payload can report degraded service health while the
        # read-only HTTP request itself completed successfully.
        projected["status_code"] = 200
    return projected
