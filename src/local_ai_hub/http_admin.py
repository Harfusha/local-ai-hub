from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping


def _admin_audit_disabled(telemetry: Any) -> bool:
    """An explicit operator opt-out differs from a failed active audit sink."""
    return getattr(telemetry, "enabled", None) is False and getattr(telemetry, "mode", None) == "off"


def _save_settings_with_revision(
    config_path: str, patch: dict[str, Any], *, reset: bool = False,
    expected_revision: str | None = None,
) -> tuple[Path, str]:
    """Return the revision of this write while competing writers are excluded."""
    from . import http_server as services_module
    from .config import EMPTY_RUNTIME_REVISION, runtime_override_path
    from .file_locks import exclusive_file_update

    target = runtime_override_path(config_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_file_update(target, reentrant=True):
        saved = services_module.save_runtime_overrides(
            config_path, patch, reset=reset, expected_revision=expected_revision,
        )
        revision = EMPTY_RUNTIME_REVISION if reset else services_module.runtime_override_revision(config_path)
        return saved, revision


def _deferred_agent_assets_refresh(revision: str) -> dict[str, Any]:
    """A settings write is not authority to regenerate the installed active generation."""
    return {"skipped": True, "reason": "pending_restart_and_refresh",
            "settings_revision": revision, "published": False,
            "skills": {"skipped": True, "updated": []}, "policy": {"skipped": True}}


@lru_cache(maxsize=1)
def _installed_hub_version() -> str | None:
    try:
        import importlib.metadata

        return importlib.metadata.version("local-ai-hub")
    except Exception:
        return None


_HOLDOUT_RESULT_FIELDS = {
    "success", "schema", "dataset_sha256", "operator_id", "held_out_claimed_by_operator",
    "host_fingerprint", "model_digest", "backend", "device", "runtime_fingerprint",
    "request_count", "requests", "total_elapsed_ms", "candidate_measurement",
    "ranked_document_ids", "retrieval_metrics", "retrieval_metrics_by_query_language",
    "retrieval_metrics_by_query_content_type", "retrieval_judgment_scope",
    "cleanup_confirmed", "candidate_only", "production_authorized",
    "qualification_receipt_issued", "activation_allowed",
}


def _valid_nomic_holdout_submission(
    result: dict[str, Any], raw: bytes, *, run_id: str, operator_id: str,
    attestation_sha256: str, cpu: bool,
) -> bool:
    """Bind the owner response to immutable inputs captured before dispatch."""
    import re
    from .embedding_retrieval_eval import evaluate_retrieval_rankings, parse_heldout_retrieval_dataset
    from .nomic_candidate_measurements import canonical_digest, holdout_request_identities, validated_cuda_holdout_session

    fields = {"producer", "cold_load_ms", "peak_memory_bytes", "peak_memory_basis",
              "runtime_manifest_sha256", "owner_identity_sha256", "terminal_sha256",
              "operator_attestation_sha256", "provenance_status"}
    fields.update({"cpu_capabilities_sha256", "preclose_peak_rss_bytes", "runtime_roster_sha256",
                   "cpu_runtime_receipt", "cpu_terminal_receipt"} if cpu else {"observation_sha256", "cuda_session"})
    try:
        measurement = result["candidate_measurement"]
        producer = measurement["producer"]
        if (result.get("schema") != "nomic_embedding_retrieval_candidate.v1"
                or result.get("operator_id") != operator_id
                or measurement["operator_attestation_sha256"] != attestation_sha256
                or not measurement.keys() <= fields
                or type(producer) is not dict
                or set(producer) != {"source_sha256", "service_sha256", "evaluator_sha256"}
                or any(type(value) is not str or not re.fullmatch(r"[a-f0-9]{64}", value)
                       for value in producer.values())):
            return False
        dataset, digest = parse_heldout_retrieval_dataset(raw)
        if dataset["operator_id"] != operator_id or digest != result["dataset_sha256"]:
            return False
        # The parser requires exhaustive, disjoint judgments over every document.
        # A partial or foreign ranking degrades to known-positive scoring or raises.
        replay = evaluate_retrieval_rankings(dataset["cases"], result["ranked_document_ids"], full_relevance=True)
        if (replay["retrieval_judgment_scope"] != "full_relevance"
                or ("retrieval_metrics_by_query_content_type" in result)
                != ("retrieval_metrics_by_query_content_type" in replay)
                or any(canonical_digest(result[key]) != canonical_digest(value)
                       for key, value in replay.items() if key != "ranked_document_ids")):
            return False
        if not cpu:
            return validated_cuda_holdout_session(result, dataset, digest)["run_id"] == run_id
        expected = holdout_request_identities(dataset, run_id)
        return len(expected) == len(result["requests"]) and all(
            key == row["request_id"] and identity == (row["role"], row["language"], row["input_sha256"])
            for (key, identity), row in zip(expected.items(), result["requests"], strict=True)
        )
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return False


def _valid_nomic_cpu_candidate_receipts(
    result: Any, *, expected_dataset_sha256: str, expected_manifest_sha256: str,
    expected_run_id: str, expected_count: int,
) -> bool:
    """Revalidate the complete registered-owner CPU receipt bundle at HTTP egress."""
    try:
        import re
        from .nomic_candidate_measurements import (
            NOMIC_CPU_HELDOUT_RUNNER_VERSION, PEAK_BASIS,
            canonical_digest, cpu_heldout_terminal_receipt,
        )
        from .nomic_retrieval_config import (
            NOMIC_CPU_RUNTIME_ROSTER_SHA, parse_nomic_cpu_runtime_receipt,
        )
        from .nomic_managed_preset import NOMIC_Q5_SHA256

        measurement = result.get("candidate_measurement")
        if type(measurement) is not dict:
            return False
        runtime = measurement.get("cpu_runtime_receipt")
        terminal = measurement.get("cpu_terminal_receipt")
        if type(runtime) is not dict or type(terminal) is not dict:
            return False
        parsed = parse_nomic_cpu_runtime_receipt(
            runtime, expected_host_fingerprint=result.get("host_fingerprint"))
        if (
            terminal.get("schema") != "nomic_cpu_heldout_terminal.v2"
            or terminal.get("runner_version") != NOMIC_CPU_HELDOUT_RUNNER_VERSION
            or terminal.get("run_id") != expected_run_id
            or terminal.get("dataset_sha256") != expected_dataset_sha256
            or terminal.get("model_digest") != NOMIC_Q5_SHA256
            or terminal.get("backend") != "llama_cpp"
            or terminal.get("device") != "cpu"
            or terminal.get("runtime_manifest_sha256") != expected_manifest_sha256
            or parsed.runtime_manifest_sha256 != expected_manifest_sha256
            or terminal.get("runtime_roster_sha256") != NOMIC_CPU_RUNTIME_ROSTER_SHA
            or parsed.runtime_roster_sha256 != NOMIC_CPU_RUNTIME_ROSTER_SHA
            or terminal.get("runtime_fingerprint") != parsed.runtime_fingerprint
            or terminal.get("cpu_runtime_receipt") != runtime
            or terminal.get("cleanup_receipt_id") != parsed.cleanup_receipt_id
            or terminal.get("candidate_only") is not True
            or terminal.get("production_authorized") is not False
            or terminal.get("qualification_receipt_issued") is not False
            or terminal.get("activation_allowed") is not False
            or terminal.get("fallback") is not False
            or terminal.get("cleanup_confirmed") is not True
        ):
            return False
        process_created = terminal.get("owner_process_created")
        if type(process_created) not in (int, float) or not math.isfinite(process_created) or process_created <= 0:
            return False
        rebuilt = cpu_heldout_terminal_receipt(
            run_id=expected_run_id, dataset_sha256=expected_dataset_sha256,
            runtime_receipt=runtime, process_identity=(parsed.owner_pid, process_created),
            cpu_capabilities=terminal.get("cpu_capabilities"),
            cpu_capabilities_sha256=terminal.get("cpu_capabilities_sha256"),
            measured_at=terminal.get("measured_at"), valid_until=terminal.get("valid_until"),
            now=terminal.get("measured_at"), request_rows=terminal.get("requests"),
            preclose_peak_rss_bytes=terminal.get("preclose_peak_rss_bytes"),
            retained_job_peak_bytes=terminal.get("retained_job_peak_bytes"),
            cold_started_ns=terminal.get("cold_started_ns"), ready_ns=terminal.get("ready_ns"),
            terminal_ns=terminal.get("terminal_ns"),
        )
        # Python container equality conflates 80 with 80.0 and True with 1.
        # Check the exact received JSON types against the rebuilt digest too.
        if rebuilt != terminal or rebuilt["terminal_sha256"] != canonical_digest(
                {k: v for k, v in terminal.items() if k != "terminal_sha256"}):
            return False
        requests = result.get("requests")
        if type(requests) is not list or len(requests) != expected_count or expected_count != terminal.get("request_count"):
            return False
        terminal_requests = terminal.get("requests")
        if type(terminal_requests) is not list or len(terminal_requests) != expected_count:
            return False
        public_fields = {"request_id", "input_sha256", "role", "language", "latency_ms",
                         "owner_identity_sha256", "runtime_fingerprint", "cleanup_confirmed", "cleanup_receipt_id"}
        for public, measured in zip(requests, terminal_requests, strict=True):
            if (type(public) is not dict or set(public) != public_fields
                    or type(public.get("latency_ms")) is not float
                    or public.get("request_id") != measured.get("request_id")
                    or public.get("input_sha256") != measured.get("input_sha256")
                    or public.get("role") != measured.get("role")
                    or public.get("language") != measured.get("language")
                    or public.get("latency_ms") != measured.get("latency_ms")
                    or public.get("owner_identity_sha256") != terminal.get("owner_identity_sha256")
                    or public.get("runtime_fingerprint") != parsed.runtime_fingerprint
                    or public.get("cleanup_confirmed") is not True
                    or public.get("cleanup_receipt_id") != parsed.cleanup_receipt_id):
                return False
        cold_ms = (terminal["ready_ns"] - terminal["cold_started_ns"]) / 1e6
        return (
            result.get("success") is True
            and result.get("dataset_sha256") == expected_dataset_sha256
            and result.get("host_fingerprint") == parsed.host_fingerprint
            and result.get("runtime_fingerprint") == parsed.runtime_fingerprint
            and result.get("model_digest") == NOMIC_Q5_SHA256
            and result.get("backend") == "llama_cpp" and result.get("device") == "cpu"
            and result.get("candidate_only") is True
            and result.get("production_authorized") is False
            and result.get("qualification_receipt_issued") is False
            and result.get("activation_allowed") is False
            and result.get("cleanup_confirmed") is True
            and result.get("fallback", False) is False
            and type(measurement.get("peak_memory_bytes")) is int
            and type(measurement.get("preclose_peak_rss_bytes")) is int
            and measurement.get("runtime_manifest_sha256") == expected_manifest_sha256
            and measurement.get("runtime_roster_sha256") == NOMIC_CPU_RUNTIME_ROSTER_SHA
            and measurement.get("terminal_sha256") == terminal.get("terminal_sha256")
            and measurement.get("owner_identity_sha256") == terminal.get("owner_identity_sha256")
            and measurement.get("cpu_capabilities_sha256") == terminal.get("cpu_capabilities_sha256")
            and measurement.get("peak_memory_bytes") == terminal.get("retained_job_peak_bytes")
            and measurement.get("peak_memory_basis") == PEAK_BASIS
            and measurement.get("preclose_peak_rss_bytes") == terminal.get("preclose_peak_rss_bytes")
            and type(measurement.get("cold_load_ms")) in (int, float)
            and math.isfinite(measurement["cold_load_ms"]) and measurement["cold_load_ms"] >= 0
            and math.isclose(measurement["cold_load_ms"], cold_ms, rel_tol=0, abs_tol=0.001)
            and type(measurement.get("operator_attestation_sha256")) is str
            and re.fullmatch(r"[a-f0-9]{64}", measurement["operator_attestation_sha256"]) is not None
            and measurement.get("provenance_status") == "unverified_operator_assertion"
        )
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return False


class HTTPAdminMixin:
    @staticmethod
    def _operator_settings_provenance(config: dict[str, Any]) -> dict[str, Any]:
        import hashlib
        import tomllib

        from .config import _read_toml
        from .operator_settings_contracts import operator_settings_provenance

        paths = (config.get("_defaults_path"), config.get("_config_path"),
                 config.get("_runtime_override_path"))
        if not all(isinstance(path, str) and path for path in paths):
            return {"available": False, "entries": []}
        try:
            defaults = _read_toml(Path(paths[0]), required=True)
            user = _read_toml(Path(paths[1]))
            # Read one generation so even a malformed override can be reset
            # using its exact revision without exposing its contents.
            try:
                raw = Path(paths[2]).read_bytes()
            except FileNotFoundError:
                raw = b""
            revision = hashlib.sha256(raw).hexdigest()
            try:
                runtime = tomllib.loads(raw.decode("utf-8"))
            except (UnicodeError, tomllib.TOMLDecodeError):
                return {"available": False, "entries": [], "revision": revision,
                        "recovery_required": True}
            result = operator_settings_provenance(
                defaults=defaults, user=user, runtime=runtime, effective=config,
            )
            result["revision"] = revision
            return result
        except Exception:
            # Configuration provenance is advisory; never fail a safe config read.
            return {"available": False, "entries": []}

    def _handle_post_project_config(self, payload: dict[str, Any]) -> None:
        from .project_config import ProjectConfigError, patch_project_config

        if not self._bind_repository_root_payload(payload):
            return
        if payload.get("confirmed") is not True:
            self._send(400, {"success": False, "error": "explicit confirmation required", "terminal": True, "retryable": False})
            return
        expected_revision = payload.get("expected_revision")
        patch = payload.get("patch")
        if not isinstance(expected_revision, str) or not isinstance(patch, dict):
            self._send(400, {"success": False, "error": "expected_revision and patch are required", "terminal": True, "retryable": False})
            return
        try:
            result = patch_project_config(
                payload["root"], expected_revision=expected_revision, patch=patch
            )
        except ProjectConfigError as exc:
            conflict = exc.code == "revision_conflict"
            self._send(409 if conflict else 400, {
                "success": False,
                "error": exc.code,
                "error_code": exc.code,
                "terminal": not conflict,
                "retryable": conflict,
            })
            return
        if result.get("changed") is True:
            # The watcher may be disabled or offline. Request a full inventory
            # for registered roots so the new policy takes effect promptly.
            from . import http_server as services_module

            preprocessor = getattr(getattr(services_module, "APP", None), "preprocessor", None)
            request_inventory = getattr(preprocessor, "request_project_inventory", None)
            refresh = "unavailable"
            if callable(request_inventory):
                try:
                    refresh = "accepted" if request_inventory(payload["root"]) else "not_scheduled"
                except Exception:
                    # The configuration write already committed. Report the
                    # scheduling failure without suggesting the write failed.
                    refresh = "unavailable"
            result = {**result, "inventory_refresh": refresh}
        self._send(200, result)

    def _handle_post_config_update(self, payload: dict[str, Any]) -> None:
        from . import http_server as services_module
        from .operator_settings_contracts import operator_settings_patch

        app = services_module.APP
        action = str(payload.get("action", "update")).strip().lower()
        config_path = str(app.config.get("_config_path", ""))
        if not config_path:
            self._send(500, {"success": False, "error": "active config path unavailable"})
            return
        expected_revision = payload.get("expected_revision")
        if (expected_revision is not None and
                (not isinstance(expected_revision, str) or len(expected_revision) != 64
                 or any(char not in "0123456789abcdef" for char in expected_revision))):
            self._send(400, {"success": False, "error": "invalid settings revision", "error_code": "revision_invalid", "terminal": True, "retryable": False})
            return
        from .config import runtime_override_path
        from .file_locks import exclusive_file_update

        if action == "reset":
            # Validate the base and publish the reset under the same writer lock.
            failure_stage = "persistence"
            try:
                with exclusive_file_update(runtime_override_path(config_path), reentrant=True):
                    failure_stage = "reload"
                    services_module.load_config(
                        config_path, probe_hardware=False, include_capability_evidence=False,
                        include_runtime_overrides=False,
                    )
                    failure_stage = "persistence"
                    target, revision = _save_settings_with_revision(
                        config_path, {}, reset=True, expected_revision=expected_revision
                    )
            except (services_module.ConfigError, OSError) as exc:
                if isinstance(exc, getattr(services_module, "RuntimeOverrideConflict", ())):
                    self._send(409, {"success": False, "error": "Settings changed since they were loaded; reload before editing.", "error_code": "revision_conflict", "terminal": False, "retryable": True})
                    return
                failure = services_module._config_update_failure_payload(exc)
                failure["failure_stage"] = failure_stage
                self._send(400, failure)
                return
            self._send(200, {
                "success": True, "restart_required": True,
                "runtime_override_path": services_module._safe_config_file_label(target),
                "revision": revision,
                "agent_assets": {"status": "pending_restart_and_refresh", "settings_revision": revision,
                                 "published": False},
                "reset": True,
                "agent_assets_refresh": _deferred_agent_assets_refresh(revision),
            })
            return
        requested = payload.get("settings", {})
        if not isinstance(requested, dict):
            self._send(400, {"success": False, "error": "settings must be an object"})
            return
        try:
            patch = operator_settings_patch(requested)
        except ValueError as exc:
            self._send(400, {"success": False, "error": str(exc)})
            return
        failure_stage = "validation"
        try:
            # Validate the saved configuration, including earlier changes awaiting
            # restart. Keep competing override writers excluded through publication.
            with exclusive_file_update(runtime_override_path(config_path), reentrant=True):
                saved_config = services_module.load_config(
                    config_path, probe_hardware=False, include_capability_evidence=False,
                )
                prospective = services_module.deep_merge(saved_config, patch)
                services_module.validate_config(prospective)
                failure_stage = "persistence"
                target, revision = _save_settings_with_revision(
                    config_path, patch, expected_revision=expected_revision
                )
                # The persisted prospective config is not the active generation.
                # Defer rendering until exact post-ready owner/source proof exists.
                from .agent_asset_sync import settings_affect_agent_assets
                asset_sync = (_deferred_agent_assets_refresh(revision)
                              if settings_affect_agent_assets(requested.keys()) else None)
        except (services_module.ConfigError, OSError, ValueError) as exc:
            if isinstance(exc, getattr(services_module, "RuntimeOverrideConflict", ())):
                self._send(409, {"success": False, "error": "Settings changed since they were loaded; reload before editing.", "error_code": "revision_conflict", "terminal": False, "retryable": True})
                return
            logger = getattr(app, "logger", None)
            if logger is not None:
                logger.error(
                    "config update rejected stage=%s error_type=%s",
                    failure_stage,
                    type(exc).__name__,
                )
            failure = services_module._config_update_failure_payload(exc)
            failure["failure_stage"] = failure_stage
            self._send(400, failure)
            return
        live_trace_toggle = services_module._apply_live_debug_trace_toggle(app, requested)
        # A trace switch cannot start or stop the telemetry writer. Only
        # acknowledge a live save when the running collector matches it.
        applied_live = (
            live_trace_toggle and set(requested) == {"telemetry.mode"}
            and getattr(getattr(app, "telemetry", None), "mode", None) == requested["telemetry.mode"]
        )
        response_payload: dict[str, Any] = {
            "success": True,
            "restart_required": not applied_live,
            "applied_live": applied_live,
            "runtime_override_path": services_module._safe_config_file_label(target),
            "revision": revision,
            "agent_assets": {"status": "not_required_for_this_update" if applied_live else "pending_restart_and_refresh",
                             "settings_revision": revision, "published": False},
            "settings": requested,
        }
        if asset_sync is not None:
            response_payload["agent_assets_refresh"] = asset_sync
        self._send(200, response_payload)

    def _handle_telemetry_post(self, path: str, payload: dict[str, Any]) -> bool:
        from . import http_server as services_module

        app = services_module.APP
        if path == "/api/telemetry/endpoint-stats/reset":
            store = getattr(app, "endpoint_stats", None)
            if store is None:
                self._send(200, {"success": True, "reset": False, "available": False})
                return True
            req_root = str(payload.get("root", "") or "")
            ok = store.reset(root=req_root)
            if payload.get("purge_telemetry", False) or req_root in ("", "all", "__all__"):
                t_store = getattr(app, "telemetry", None)
                if t_store is not None and hasattr(t_store, "reset"):
                    t_store.reset()
            self._send(200, {"success": ok, "reset": ok, "root": req_root})
            return True
        if path != "/api/telemetry/tool-accounting":
            return False
        # Accounting is best-effort telemetry and needs no mutation journal claim.
        self._telemetry_finished = True
        from .operation_contracts import mcp_accounting_labels
        accepted = rejected = 0
        rejection_reasons: dict[str, int] = {}
        for event in payload.get("events", []):
            try:
                scoped_event = dict(event) if isinstance(event, dict) else event
                if isinstance(scoped_event, dict) and scoped_event.get("tool") != "local_ai_telemetry":
                    # Reject retired self-accounting at the recorder as before;
                    # otherwise never forward arbitrary client labels to sinks.
                    tool, action = mcp_accounting_labels(
                        scoped_event.get("tool"), scoped_event.get("operation", scoped_event.get("action")),
                        recorded_labels=True,
                    )
                    scoped_event["tool"], scoped_event["operation"] = tool, action
                    scoped_event.pop("action", None)
                recorded = app.telemetry.record_tool_accounting(scoped_event)
                if recorded is False:
                    rejected += 1
                    tool = event.get("tool") if isinstance(event, dict) else None
                    reason = "self_accounting" if isinstance(tool, str) and tool[:160] == "local_ai_telemetry" else (
                        "telemetry_disabled" if getattr(app.telemetry, "enabled", True) is False else "queue_full"
                    )
                    rejection_reasons[reason] = rejection_reasons.get(reason, 0) + 1
                    continue
                accepted += 1
                if (app is not None and getattr(app, "endpoint_stats", None) is not None
                        and isinstance(scoped_event.get("event_id"), str)
                        and 0 < len(scoped_event["event_id"]) <= 128
                        and type(scoped_event.get("success")) in (bool, type(None))):
                    try:
                        tool_name = str(scoped_event.get("tool", ""))
                        op_name = str(scoped_event.get("operation", scoped_event.get("action", "")))
                        mcp_name = f"{tool_name}:{op_name}" if op_name and op_name not in ("default", tool_name) else tool_name
                        app.endpoint_stats.record_call(
                            item_type="mcp", item_name=mcp_name,
                            duration_ms=float(scoped_event.get("duration_ms", 0.0) or 0.0),
                            success=(scoped_event.get("success")
                                     if type(scoped_event.get("success")) is bool else None),
                            root=str(scoped_event.get("root", "") or ""),
                            event_id=scoped_event["event_id"],
                        )
                    except Exception:
                        pass
            except Exception as exc:
                rejected += 1
                reason = "invalid_event" if isinstance(exc, (TypeError, ValueError)) else "record_failed"
                rejection_reasons[reason] = rejection_reasons.get(reason, 0) + 1
        self._send(200, {
            "success": True, "accepted": accepted, "rejected": rejected,
            "rejection_reasons": rejection_reasons,
        })
        return True

    def _handle_health_route(self, path: str) -> bool:
        from . import http_server as services_module
        if path == "/health":
            installed_version = _installed_hub_version()
            self._send(
                200,
                {
                    "success": True,
                    "hub_online": True,
                    "version": services_module.__version__,
                    "installed_version": installed_version,
                },
            )
            return True
        if path == "/ready":
            if services_module.APP is None and not self._loopback_client():
                self._send(403, {"success": False, "ready": False, "error": "readiness is loopback-only"})
                return True
            if services_module.APP is not None and not self._require_authorized("monitor"):
                return True
            app = services_module.APP
            stores_ready = app is not None and all(
                getattr(app, name, None) is not None
                for name in services_module.READINESS_COMPONENTS
            )
            recovery_ready = getattr(getattr(app, "recovery", None), "available", False) is True
            ready = app is not None and not bool(getattr(app, "_closed", False)) and stores_ready and recovery_ready
            retryable = not ready
            reason = "ready" if ready else "app_initializing_or_closed"
            if app is not None and not bool(getattr(app, "_closed", False)) and not stores_ready:
                reason = "required_store_unavailable"
            elif app is not None and not bool(getattr(app, "_closed", False)) and not recovery_ready:
                reason = "recovery_journal_unavailable"
                retryable = False
            self._send(
                200 if ready else 503,
                {
                    "success": ready,
                    "ready": ready,
                    "reason": reason,
                    "retryable": retryable,
                    "version": services_module.__version__,
                    "install_id": getattr(app, "runtime_install_id", None),
                    "runtime_source_sha256": getattr(app, "runtime_source_sha256", None),
                },
            )
            return True
        return False

    def _audit_admin_authorization(self, action: str, *, allowed: bool) -> bool:
        from . import http_server as services_module
        if services_module.APP is None:
            return False
        telemetry = getattr(services_module.APP, "telemetry", None)
        if _admin_audit_disabled(telemetry):
            return True
        recorder = getattr(telemetry, "record_system", None)
        if not callable(recorder):
            return False
        try:
            request_path = services_module.urlparse(str(getattr(self, "path", ""))).path
            accepted = recorder(
                "admin.authorization",
                success=allowed,
                component="http_admin",
                operation=action,
                route=request_path,
                stage=action,
            )
            return accepted is not False
        except Exception:
            return False

    def _audit_admin_result(self, status: int) -> bool:
        from . import http_server as services_module
        action = str(getattr(self, "_admin_action", "") or "")
        if not action:
            return True
        if getattr(self, "_admin_result_audited", False):
            return bool(getattr(self, "_admin_result_audit_accepted", False)
                        or getattr(self, "_admin_result_audit_skipped", False))
        self._admin_result_audited = True
        self._admin_result_audit_accepted = False
        self._admin_result_audit_skipped = False
        telemetry = getattr(services_module.APP, "telemetry", None) if services_module.APP is not None else None
        if _admin_audit_disabled(telemetry):
            self._admin_result_audit_skipped = True
            return True
        recorder = getattr(telemetry, "record_system", None)
        if not callable(recorder):
            return False
        try:
            request_path = services_module.urlparse(str(getattr(self, "path", ""))).path
            accepted = recorder(
                "admin.action.result",
                success=200 <= int(status) < 400,
                component="http_admin",
                operation=action,
                route=request_path,
                stage=action,
                status_code=int(status),
            )
            self._admin_result_audit_accepted = accepted is not False
        except Exception:
            # Audit transport failure is reported, never silently accepted.
            self._admin_result_audit_accepted = False
        return self._admin_result_audit_accepted

    def _handle_get_live(self, query: Mapping[str, list[str]]) -> None:
        from . import http_server as services_module
        after = int((query.get("after") or [0])[0])
        before_values = query.get("before")
        before = int(before_values[0]) if before_values else None
        if not 0 <= after < (1 << 63) or (before is not None and (not 1 <= before < (1 << 63) or after != 0)):
            self._send(400, {"success": False, "error": "Invalid activity cursor"})
            return
        limit_param = query.get("limit")
        default_limit = 50 if after == 0 else 200
        limit = int((limit_param or [default_limit])[0])
        compact_param = (query.get("compact") or ["1"])[0].lower() in {"1", "true", "yes"}
        max_batch = int(services_module.APP.config.get("monitoring", {}).get("live_max_batch", 200))
        self._send(200, services_module.APP.telemetry.live(after, min(limit, max_batch),
                                                           compact=compact_param, before=before))

    def _handle_get_live_status(self, query: Mapping[str, list[str]]) -> None:
        from . import http_server as services_module
        light = str((query.get("light") or ["0"])[0]).lower() in {"1", "true", "yes"}
        health_values = query.get("health_only", ["false"])
        if len(health_values) != 1 or str(health_values[0]).lower() not in {"0", "1", "false", "true"}:
            self._send(400, {"success": False, "error": "Invalid health_only", "terminal": True, "retryable": False})
            return
        health_only = str(health_values[0]).lower() in {"1", "true"}
        if health_only:
            light = True
        if not services_module.detailed_diagnostics_enabled(getattr(services_module.APP, "config", {}), store=getattr(services_module.APP, "debug_traces", None)):
            light = True
        scopes = query.get("scope", ["process"])
        if len(scopes) != 1 or scopes[0] not in {"process", "window"}:
            self._send(400, {
                "success": False, "error": "scope must be 'process' or 'window'",
                "terminal": True, "retryable": False,
            }); return
        scope = scopes[0]
        page_offset = None
        if "active_offset" in query or "active_limit" in query:
            offsets = query.get("active_offset", ["0"])
            limits = query.get("active_limit", ["24"])
            try:
                if len(offsets) != 1 or len(limits) != 1:
                    raise ValueError
                page_offset, page_limit = int(offsets[0]), int(limits[0])
                if not 0 <= page_offset <= 1_000_000 or not 1 <= page_limit <= 24:
                    raise ValueError
            except (TypeError, ValueError):
                self._send(400, {"success": False, "error": "Invalid active request page", "terminal": True, "retryable": False})
                return
        if health_only and page_offset is not None:
            self._send(400, {"success": False, "error": "Active request pages are unavailable in health_only view", "terminal": True, "retryable": False})
            return
        status = (services_module.APP.realtime_status(light=True, scope=scope, health_only=True)
                  if health_only else services_module.APP.realtime_status(light=light, scope=scope))
        if page_offset is not None:
            source = status.get("dependency_status", {}).get("telemetry.summary", {})
            observability = status.get("observability")
            if (isinstance(observability, dict) and observability.get("enabled") is True
                    and not source.get("stale") and not source.get("degraded")
                    and not status.get("snapshot_stale") and not status.get("snapshot_warming")):
                page = services_module.APP.telemetry.active_request_page(offset=page_offset, limit=page_limit)
                if page is not None:
                    status = dict(status)
                    status["observability"] = {**observability, **page}
        if isinstance(self.server, services_module.LocalAIHTTPServer):
            status["http_concurrency"] = self.server.concurrency_stats()
        self._send(200, status)

    def _handle_api_status(self, path: str, query: Mapping[str, list[str]], detail_enabled: bool) -> None:
        from . import http_server as services_module
        detail = str((query.get("detail") or [""])[0]).strip().lower()
        if detail == "agent_state":
            # The dependency-backed branch reads durable projections.
            # Without an already-bound root it must stay capability-only;
            # global task IDs/counts are never a valid monitor projection.
            if not getattr(self, "_authorization_root", None):
                requested_root = (query.get("root") or [""])[0]
                if requested_root:
                    if not self._bind_repository_root_query(query):
                        return
            if getattr(self, "_authorization_root", None) and hasattr(services_module.APP, "_status_dependency_lock"):
                dependency_status: dict[str, dict[str, services_module.Any]] = {}
                deadline = services_module.time.monotonic() + services_module._STATUS_TOTAL_BUDGET_SECONDS

                def read_agent_detail(key: str, callback, fallback):
                    timeout = min(services_module._STATUS_DEPENDENCY_TIMEOUT_SECONDS, max(0.0, deadline - services_module.time.monotonic()))
                    value, healthy = services_module._status_dependency(
                        callback, fallback, key=f"detail.agent_state.{key}",
                        lock=services_module.APP._status_dependency_lock, inflight=services_module.APP._status_dependency_inflight,
                        slots=services_module.APP._status_dependency_slots, timeout_seconds=timeout,
                    )
                    dependency_status[key] = {"deadline_ms": max(0, int(timeout * 1000)), "degraded": not healthy, "status": "ok" if healthy else "degraded"}
                    return value

                scoped_root = str(getattr(self, "_authorization_root", "") or "")
                tasks = read_agent_detail("tasks", services_module.APP.agent_tasks.list_tasks, []) if getattr(services_module.APP, "agent_tasks", None) else []
                scoped_tasks = [
                    task for task in tasks
                    if self._task_matches_request(task, scoped_root)
                ]
                active_tasks = [getattr(t, "task_id", "") for t in scoped_tasks if getattr(t, "status", None) == services_module.TaskStatus.ACTIVE]
                scoped_incidents = read_agent_detail(
                    "incidents",
                    lambda: services_module.APP.agent_incidents.list_incidents(root=scoped_root),
                    [],
                ) if getattr(services_module.APP, "agent_incidents", None) else []
                # Candidates lack repository provenance; do not project
                # the owner's global candidates into a repository view.
                scoped_candidates: list[services_module.Any] = []
                degraded = any(item["degraded"] for item in dependency_status.values())
                self._send(200, {
                    "success": not degraded,
                    "degraded": degraded,
                    "status": "degraded" if degraded else "ok",
                    "dependency_status": dependency_status,
                    "snapshot_cached": False,
                    "enabled": bool(getattr(services_module.APP, "agent_state", None) and services_module.APP.agent_state.enabled),
                    "active_tasks": active_tasks,
                    "tasks_count": len(scoped_tasks),
                    "incidents_count": len(scoped_incidents),
                    "candidates_count": len(scoped_candidates),
                }); return
            # Capability readiness only: global projection counts would
            # mix other repositories and require an unbounded scan.
            state = getattr(services_module.APP, "agent_state", None)
            enabled = bool(state is not None and state.enabled)
            initialized = bool(enabled and getattr(state, "_initialized", False))
            self._send(200, {
                "success": True,
                "enabled": enabled,
                "initialized": initialized,
                "status": "ok" if enabled else "disabled",
                "active_tasks": [],
                "tasks_count": 0,
                "incidents_count": 0,
                "candidates_count": 0,
            }); return
        scope = str((query.get("scope") or ["process"])[0])
        if not detail_enabled or detail in {"brief", "summary", "light"}:
            status = services_module.APP.realtime_status(light=True, scope=scope)
            status["detail_level"] = "summary"
        else:
            status = services_module.APP.status(scope=scope)
            status["detail_level"] = "full"
        if isinstance(self.server, services_module.LocalAIHTTPServer):
            status["http_concurrency"] = self.server.concurrency_stats()
        self._send(200, status); return


    def _handle_repair_priorities(self, path: str, query: Mapping[str, list[str]]) -> None:
        from . import http_server as services_module
        diagnostics_enabled = services_module.detailed_diagnostics_enabled(services_module.APP.config, store=services_module.APP.debug_traces)
        try:
            error_offset = int((query.get("error_offset") or [0])[0])
        except (TypeError, ValueError, OverflowError):
            self._send(400, {"success": False, "error": "error_offset must be an integer between 0 and 100000", "terminal": True, "retryable": False}); return
        if not 0 <= error_offset <= 100_000:
            self._send(400, {"success": False, "error": "error_offset must be an integer between 0 and 100000", "terminal": True, "retryable": False}); return
        status = services_module.project_status_response(services_module.APP.status(scope="process"), enabled=diagnostics_enabled)
        telemetry = services_module.project_aggregate_response(
            services_module.APP.telemetry.report(
                days=7, recent_errors=100, _error_offset=error_offset, scope="window", _repair_only=True,
            ),
            enabled=diagnostics_enabled,
        )
        endpoint_stats = getattr(services_module.APP, "endpoint_stats", None)
        stats = endpoint_stats.get_stats(include_unused=True) if endpoint_stats is not None else {"success": False, "items": []}
        priorities: list[dict[str, services_module.Any]] = []
        def add_priority(priority: str, kind: str, name: str, evidence: dict[str, services_module.Any], action: str, score: int, confidence: str) -> None:
            priorities.append({"priority": priority, "priority_score": score, "confidence": confidence, "kind": kind, "name": name, "evidence": evidence, "action": action})

        if status.get("hub_online") is False:
            add_priority("P0", "hub", "runtime", {"hub_online": False}, "Restore the Hub process.", 100, "high")
        for name, component in (status.get("dependency_status") or {}).items():
            if isinstance(component, dict) and (component.get("degraded") or component.get("status") == "degraded"):
                add_priority("P1", "component", str(name), component, "Inspect component health and restore dependency.", 85, "high")
        if status.get("degraded") and not any(item["kind"] == "component" for item in priorities):
            add_priority("P1", "hub", "runtime", {"success": status.get("success"), "degraded": True}, "Inspect Hub runtime status and degraded dependencies.", 85, "high")
        for error in (telemetry.get("error_fingerprints") or []):
            if not isinstance(error, dict):
                continue
            count = max(0, int(error.get("count", 0) or 0))
            recovered = max(0, int(error.get("recovered_count", 0) or 0))
            unresolved = max(0, count - recovered)
            if not unresolved:
                continue
            critical = str(error.get("error_type", "")) in {"MemoryError", "SystemExit", "FatalError"}
            priority = "P1" if critical or unresolved >= 5 else ("P2" if unresolved >= 2 else "P3")
            evidence = {key: error.get(key) for key in ("fingerprint", "error_type", "component", "operation", "last_seen") if key in error}
            evidence.update({"occurrences": count, "unresolved_occurrences": unresolved, "recovered_occurrences": recovered})
            if diagnostics_enabled and error.get("safe_message"):
                evidence["safe_message"] = error["safe_message"]
            add_priority(priority, "error", str(error.get("component") or error.get("operation") or error.get("error_type") or "unknown"), evidence,
                         "Resolve this unresolved error group.", {"P1": 75, "P2": 50, "P3": 25}[priority] + min(24, unresolved * 3), "high" if unresolved >= 10 else "medium" if unresolved >= 3 else "low")
        route_stats = ((telemetry.get("http_tail_latency") or {}).get("by_action") or [])
        observed_routes = {str(item.get("action", "")) for item in route_stats if isinstance(item, dict) and item.get("action")}
        for item in route_stats:
            if not isinstance(item, dict) or item.get("action") == path:
                continue
            events = max(0, int(item.get("events", 0) or 0))
            failures = max(0, int(item.get("failures", 0) or 0))
            observed = max(0, int(item.get("outcomes_observed", events) or 0))
            rate = float(item.get("failure_rate", failures / observed if observed else 0.0) or 0.0)
            confidence = "high" if events >= 20 else "medium" if events >= 5 else "low"
            route = str(item.get("action", "unknown"))
            if failures and observed:
                priority = "P1" if (observed >= 3 and rate >= 0.8) or (observed >= 5 and rate >= 0.5) else ("P2" if observed >= 5 and rate >= 0.1 else "P3")
                add_priority(priority, "endpoint_error_rate", route,
                             {key: item.get(key) for key in ("events", "failures", "failure_rate")},
                             "Investigate recent endpoint failures.", {"P1": 75, "P2": 50, "P3": 25}[priority] + min(24, int(rate * 20) + events // 10), confidence)
            p95 = item.get("p95_duration_ms")
            if events >= 10 and isinstance(p95, (int, float)) and p95 >= 2500:
                priority = "P1" if p95 >= 30000 else "P2" if p95 >= 10000 else "P3"
                add_priority(priority, "endpoint_latency", route,
                             {"events": events, "p95_duration_ms": p95},
                             "Investigate endpoint tail latency against its service objective.", {"P1": 75, "P2": 50, "P3": 25}[priority] + min(24, int(p95 // 2500)), confidence)
            queue_p95 = item.get("p95_queue_wait_ms")
            if events >= 5 and isinstance(queue_p95, (int, float)) and queue_p95 >= 500:
                priority = "P1" if queue_p95 >= 5000 else "P2" if queue_p95 >= 1000 else "P3"
                add_priority(priority, "endpoint_queue", route,
                             {"events": events, "p95_queue_wait_ms": queue_p95},
                             "Reduce time spent waiting in the request queue.", {"P1": 75, "P2": 50, "P3": 25}[priority] + min(24, int(queue_p95 // 500)), confidence)
        for hotspot in (telemetry.get("hotspots") or []):
            if isinstance(hotspot, dict):
                kind = str(hotspot.get("type", "quality"))
                priority = "P1" if kind in {"reliability", "observability"} else "P2"
                add_priority(priority, kind, str(hotspot.get("signal", "hotspot")), hotspot, "Investigate telemetry hotspot.", 80 if priority == "P1" else 55, "medium")
        quality = ((telemetry.get("evaluation") or {}).get("cohorts") or {}).get("hub_on", {})
        quality_rate = quality.get("quality_pass_rate")
        quality_samples = int(quality.get("quality_evaluated", 0) or 0)
        if quality_samples >= 10 and isinstance(quality_rate, (int, float)) and quality_rate < 0.8:
            priority = "P1" if quality_rate < 0.5 else "P2"
            add_priority(priority, "quality", "hub_on", {"evaluated": quality_samples, "pass_rate": quality_rate, "matched_tasks": (telemetry.get("evaluation") or {}).get("matched_tasks", 0), "endpoint_attribution": False}, "Investigate failed quality evaluations and improve the affected workflows.", 80 if priority == "P1" else 55, "high")
        priorities.sort(key=lambda item: (-item["priority_score"], item["kind"], item["name"]))
        telemetry_available = bool(telemetry) and telemetry.get("success", True) is not False and not telemetry.get("error") and telemetry.get("enabled", True) is True
        registered_routes = {str(item.get("name")) for item in (stats.get("items") or []) if isinstance(item, dict) and item.get("type") == "endpoint" and item.get("name") != path}
        unobserved_routes = sorted(registered_routes - observed_routes)
        error_page = telemetry.get("error_fingerprints_page") or {}
        complete = bool(status) and telemetry_available and bool(stats.get("success")) and diagnostics_enabled and error_page.get("next_offset") is None and telemetry.get("flush_complete") is not False
        self._send(200, {
            "success": True, "generated_at": services_module.datetime.now(services_module.timezone.utc).isoformat(),
            "window": {"telemetry_days": 7, "endpoint_stats": "catalog_only; lifetime counts excluded from priority"},
            "complete": complete,
            "health": {"success": status.get("success"), "degraded": status.get("degraded"), "runtime_online": status.get("ollama_online"), "runtime_status": status.get("ollama_status"), "dependencies": status.get("dependency_status", {})},
            "telemetry_available": telemetry_available,
            "endpoint_stats_available": bool(stats.get("success")),
            "diagnostic_details_available": diagnostics_enabled,
            "coverage": {"observed_routes_7d": len(observed_routes), "registered_routes": len(registered_routes), "unobserved_routes": unobserved_routes[:100], "unobserved_route_count": len(unobserved_routes), "unobserved_truncated": len(unobserved_routes) > 100, "error_groups_total": error_page.get("total"), "error_groups_returned": len(telemetry.get("error_fingerprints") or []), "error_offset": error_offset, "next_error_offset": error_page.get("next_offset"), "error_groups_more": bool(error_page.get("next_offset") is not None) if diagnostics_enabled else None},
            "quality_evidence": {"available": diagnostics_enabled and quality_samples >= 10, "evaluated": quality_samples, "minimum_samples": 10, "endpoint_attribution": False, "reason": "diagnostics disabled" if not diagnostics_enabled else "quality and test evaluations are cohort-level, not endpoint-level" if quality_samples >= 10 else "fewer than 10 evaluation samples"},
            "priority_policy": {"endpoint_error_p1": "failure_rate >= 80% with >=3 samples, or >=50% with >=5 samples", "endpoint_error_p2": "failure_rate >=10% with >=5 samples", "latency_samples": 10, "latency_p3_p95_ms": 2500, "latency_p2_p95_ms": 10000, "latency_p1_p95_ms": 30000},
            "priorities": priorities,
        }); return



    def _handle_admin_get(self, path: str, query: Mapping[str, list[str]]) -> bool:
        from . import http_server as services_module

        app = services_module.APP
        if path == "/api/models/manage":
            self._send(200, self._handle_models_list())
        elif path == "/api/models/resident":
            if query.get("role") == ["general"]:
                from .resident_model_projection import resident_general_route
                self._send(200, resident_general_route(app))
            elif query.get("role") == ["vision"]:
                from .resident_model_projection import resident_vision_route
                self._send(200, resident_vision_route(app))
            elif "role" in query:
                self._send(400, {"success": False, "error_code": "unsupported_resident_role"})
            else:
                self._send(200, self._resident_model_snapshot(app.runtime))
        elif path == "/api/security_audit":
            root = (query.get("root") or ["."])[0]
            limit = int((query.get("limit") or [50])[0])
            if app.deterministic is not None:
                self._send(200, app.services.security_audit(root, limit))
            else:
                self._send(200, {"success": False, "error": "deterministic engine disabled"})
        elif path in {"/api/maintenance/optimize_db", "/api/maintenance/purge_cache", "/api/maintenance/resolve_errors"}:
            self._send(405, {"success": False, "error": "method not allowed"}, headers={"Allow": "POST"})
        elif path == "/api/config":
            self._send(200, {
                "success": True,
                "config": services_module._redact_config_secrets(app.config),
                "config_path": services_module._safe_config_file_label(app.config.get("_config_path", "")),
                "runtime_override_path": services_module._safe_config_file_label(app.config.get("_runtime_override_path", "")),
                "settings_provenance": self._operator_settings_provenance(app.config),
            })
        elif path in {"/api/logs/sources", "/api/logs/tail"}:
            from .operational_logs import LogReadError, list_log_sources, read_log_tail

            try:
                state_dir = app.config["server"]["state_dir"]
                if path == "/api/logs/sources":
                    result = list_log_sources(state_dir, hub_backup_count=app.config.get("logging", {}).get("backup_count", 5))
                else:
                    if any(len(query.get(field, [])) > 1 for field in ("source", "before", "lines", "limit")):
                        raise LogReadError("invalid_log_query", "Log selectors must have a single value.")
                    lines = int((query.get("lines") or query.get("limit") or [50])[0])
                    result = read_log_tail(
                        state_dir, lines=lines, source=(query.get("source") or ["hub"])[0],
                        before=(query.get("before") or [None])[0],
                    )
                self._send(200, result)
            except LogReadError as exc:
                self._send(exc.status, exc.response())
            except (OSError, ValueError):
                self._send(400, {
                    "success": False,
                    "error": "log tail unavailable",
                    "error_code": "log_tail_unavailable",
                    "terminal": True,
                    "retryable": False,
                })
        elif path == "/api/doctor":
            self._send(200, app.services.run_doctor())
        elif path == "/api/preprocess/projects":
            if "page" in query:
                from .preprocess_project_page import preprocessing_projects_page

                try:
                    if (set(query) - {"page", "offset", "limit", "revision"} or query["page"] != ["1"]
                            or any(len(values) != 1 for values in query.values())):
                        raise ValueError
                    offset, limit = query.get("offset", ["0"])[0], query.get("limit", ["4"])[0]
                    if not offset.isascii() or not offset.isdecimal() or not limit.isascii() or not limit.isdecimal():
                        raise ValueError
                    status, result = preprocessing_projects_page(app.preprocessor, config=app.config, offset=int(offset), limit=int(limit),
                                                               revision=query.get("revision", [None])[0])
                except ValueError:
                    status, result = 400, {"success": False, "error_code": "invalid_inventory_page"}
                self._send(status, result)
            else:
                from .preprocess_project_page import public_preprocess_status
                status, result = public_preprocess_status(app.preprocessor, app.config)
                self._send(status, result)
        elif path in {"/api/preprocess", "/api/preprocess/status"}:
            from .preprocess_project_page import public_preprocess_status
            status, result = public_preprocess_status(app.preprocessor, app.config, (query.get("root") or [None])[0])
            self._send(status, result)
        else:
            return False
        return True

    @staticmethod
    def _resident_model_snapshot(runtime: Any) -> dict[str, Any]:
        from .resident_model_projection import resident_model_snapshot

        return resident_model_snapshot(runtime)

    def _handle_models_list(self) -> dict[str, Any]:
        from . import http_server as services_module
        if services_module.APP is None:
            return {"success": False, "error": "Hub app not initialized", "models": []}
        try:
            ollama_url = services_module.APP.config["server"]["ollama_url"].rstrip("/")
            req = services_module.urllib.request.Request(f"{ollama_url}/api/tags")
            with services_module.urllib.request.urlopen(req, timeout=3) as resp:
                tags_data = services_module.json.loads(resp.read().decode("utf-8"))
            models = tags_data.get("models")
            if not isinstance(models, list) or any(not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"] for item in models):
                return {"success": False, "error": "Invalid Ollama model inventory", "models": []}
            running: dict[str, services_module.Any] = {}
            running_status_available = False
            try:
                req_ps = services_module.urllib.request.Request(f"{ollama_url}/api/ps")
                with services_module.urllib.request.urlopen(req_ps, timeout=2) as resp_ps:
                    ps_data = services_module.json.loads(resp_ps.read().decode("utf-8"))
                    records = ps_data.get("models")
                    inventory_complete = (
                        ps_data.get("complete", True) is True and ps_data.get("partial", False) is False
                        and "error" not in ps_data and ps_data.get("success", True) is True
                    )
                    if inventory_complete and isinstance(records, list) and all(
                        isinstance(item, dict) and isinstance(item.get("model"), str) and item["model"]
                        for item in records
                    ):
                        running = {m["model"]: m for m in records}
                        running_status_available = True
            except Exception:
                pass

            enriched = []
            for m in models:
                name = str(m.get("name", ""))
                # Ollama names include tags. Prefix matches confuse distinct
                # models (e.g. qwen:7b and qwen:7b-large).
                is_running = (name in running) if running_status_available else None
                run_info = running.get(name, {})
                vram = run_info.get("size_vram")
                raw_size = m.get("size")
                size_gb = (
                    round(raw_size / (1024**3), 2)
                    if type(raw_size) in (int, float) and math.isfinite(raw_size) and raw_size > 0
                    else None
                )
                enriched.append({
                    "name": name,
                    "size_gb": size_gb,
                    "modified_at": m.get("modified_at", ""),
                    "running": is_running,
                    "vram_mb": (round(vram / (1024**2), 1)
                                if is_running and type(vram) in (int, float) and 0 <= vram <= 2**64 - 1
                                else 0 if is_running is False else None),
                })
            return {"success": True, "models": enriched, "count": len(enriched),
                    "running_status_available": running_status_available}
        except Exception as exc:
            return {"success": False, "error": f"Ollama query failed: {exc}", "models": []}

    def _handle_nomic_recipe_review(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Review or explicitly publish local Nomic evidence. Never activate a route."""
        import re
        from . import http_server as services_module
        from .state_paths import configured_state_dir
        from .recipe_nomic_review import review_recorded_nomic_observations
        from .recipe_nomic_publication import publish_owned_nomic_recipe

        def reject(code: str, status: int = 400) -> dict[str, Any]:
            return {"success": False, "error_code": code, "status_code": status,
                    "operation_not_started": True, "terminal": True, "retryable": False}

        if (getattr(self, "_authorization_actor", None) != "local" or not self._loopback_client()
                or self.headers.get("X-LocalAI-Client") != "desktop"
                or any(self.headers.get(name) for name in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"))):
            return reject("recipe_nomic_local_operator_required", 403)
        fields = {"action", "observation_sha256s", "minimum_quality", "maximum_quality_spread", "maximum_duration_ratio"}
        publish = type(payload) is dict and payload.get("action") == "publish_nomic_recipe"
        if (type(payload) is not dict or type(payload.get("action")) is not str
                or payload["action"] not in {"review_nomic_recipe", "publish_nomic_recipe"}
                or set(payload) != (fields | {"confirm", "approved_review_sha256"} if publish else fields)):
            return reject("recipe_nomic_review_request_invalid")
        if publish:
            request_id = self.headers.get("X-LocalAI-Request-ID")
            if (payload["confirm"] is not True or type(payload["approved_review_sha256"]) is not str
                    or re.fullmatch(r"[a-f0-9]{64}", payload["approved_review_sha256"]) is None
                    or self.headers.get("X-LocalAI-Cancel-On-Disconnect") != "1"
                    or type(request_id) is not str or re.fullmatch(r"[a-f0-9]{32}", request_id) is None
                    or getattr(self, "_journal_request_id", None) != request_id
                    or getattr(self, "_journal_finished", True) is not False):
                return reject("recipe_nomic_publication_confirmation_required")
        try:
            state = configured_state_dir(services_module.APP.config, create=False)
            options = {key: payload[key] for key in ("minimum_quality", "maximum_quality_spread", "maximum_duration_ratio")}
            if publish:
                result = publish_owned_nomic_recipe(
                    state, payload["observation_sha256s"], **options,
                    approved_review_sha256=payload["approved_review_sha256"], operator_confirmed=True,
                )
                return {"success": True, **result}
            return {"success": True, "review": review_recorded_nomic_observations(
                state, payload["observation_sha256s"], **options)}
        except (ValueError, KeyError, TypeError, OSError):
            return reject("recipe_nomic_review_or_publication_rejected", 409)

    def _handle_nomic_shadow_index_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Prepare one private Nomic index candidate; never make it production-ready."""
        import re
        import threading
        from datetime import datetime, timedelta, timezone
        from . import http_server as services_module
        from .request_budget import ExecutionBudget, execution_budget_scope

        def held(code: str, status: int = 409, *, unknown: bool = False) -> dict[str, Any]:
            result = {"success": False, "error_code": code, "status_code": status,
                      "candidate_only": True, "production_authorized": False,
                      "qualified": False, "activation_allowed": False,
                      "terminal": not unknown, "retryable": False}
            if unknown:
                result.update(outcome_unknown=True, cleanup_unconfirmed=True)
            else:
                result.update(operation_not_started=True, request_not_sent=True)
            return result

        headers = self.headers
        if (getattr(self, "_authorization_actor", None) != "local" or not self._loopback_client()
                or headers.get("X-LocalAI-Client") != "desktop"
                or any(headers.get(name) for name in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"))
                or headers.get("X-LocalAI-Cancel-On-Disconnect") != "1"):
            return held("nomic_shadow_local_operator_required", 403)
        from .nomic_retrieval_config import valid_nomic_shadow_workspace
        from .rag_outcomes import shadow_outcome_unconfirmed, shadow_refusal_not_sent

        required = {"action", "confirm", "workspace", "device", "run_id", "valid_until"}
        if (type(payload) is not dict or set(payload) != required
                or payload.get("action") != "prepare_nomic_shadow_index_candidate"
                or payload.get("confirm") is not True
                or not valid_nomic_shadow_workspace(payload.get("workspace"))
                or type(payload.get("device")) is not str
                or payload["device"] not in {"cpu", "cuda:0"}):
            return held("nomic_shadow_request_invalid", 400)
        run_id = payload["run_id"]
        if (type(run_id) is not str or re.fullmatch(r"[a-f0-9]{32}", run_id) is None
                or headers.get("X-LocalAI-Request-ID") != run_id
                or getattr(self, "_journal_request_id", None) != run_id
                or getattr(self, "_journal_finished", True) is not False):
            return held("nomic_shadow_durable_request_required", 400)
        try:
            valid_until = payload["valid_until"]
            if type(valid_until) is not str or not 1 <= len(valid_until) <= 40:
                return held("nomic_shadow_expiry_invalid", 400)
            expiry = datetime.fromisoformat(valid_until.replace("Z", "+00:00"))
            now = datetime.now(timezone.utc)
            if expiry.utcoffset() != timedelta(0) or not now < expiry <= now + timedelta(minutes=15):
                return held("nomic_shadow_expiry_invalid", 400)
        except (OverflowError, TypeError, ValueError):
            return held("nomic_shadow_expiry_invalid", 400)
        repository = getattr(services_module.APP, "services", None)
        services = getattr(repository, "prepare_nomic_shadow_index_candidate", None)
        if not callable(services):
            return held("nomic_shadow_service_unavailable", 503)
        try:
            # Use the established index ceilings. Keep stricter operator
            # overrides and the HTTP deadline, and fund no generation calls.
            config = repository.config
            limits = ExecutionBudget.from_request(config, action="rag_index").limits
            overrides = config.get("execution_budget", {}).get("limits", {})
            wait_timeout = min(300.0, (expiry - datetime.now(timezone.utc)).total_seconds(),
                               limits["timeout_seconds"], overrides.get("timeout_seconds", 300.0),
                               config.get("server", {}).get("request_timeout_seconds", 300.0))
            if wait_timeout <= 0:
                return held("nomic_shadow_request_expired")
            auxiliary = {key: min(limits[key], overrides.get(key, limits[key]))
                         for key in ("max_auxiliary_calls", "max_auxiliary_input_tokens")}
            if auxiliary["max_auxiliary_calls"] < 1 or auxiliary["max_auxiliary_input_tokens"] < 512:
                return held("nomic_shadow_budget_unavailable")
            budget = ExecutionBudget({"timeout_seconds": wait_timeout, "max_model_calls": 0,
                                      "max_input_tokens_per_call": 0, "max_input_tokens": 0,
                                      "max_output_tokens": 0, "max_retries": 0, "max_model_switches": 0,
                                      **auxiliary})
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            return held("nomic_shadow_budget_unavailable")

        def run(_payload: dict[str, Any], *, cancel_event: threading.Event) -> dict[str, Any]:
            if cancel_event.is_set():
                return held("nomic_shadow_cancelled", 409)
            try:
                with execution_budget_scope(budget):
                    result = services(payload["workspace"], payload["device"], run_id, valid_until,
                                      wait_timeout=wait_timeout, cancel_event=cancel_event)
            except Exception:
                return held("nomic_shadow_operation_unconfirmed", 503, unknown=True)
            if type(result) is not dict:
                return held("nomic_shadow_result_unconfirmed", 503, unknown=True)
            if shadow_refusal_not_sent(result) and re.fullmatch(r"[a-z0-9_]{1,96}", result["error_code"]):
                return {**held(result["error_code"]), "terminal": result["terminal"], "retryable": result["retryable"]}
            if shadow_outcome_unconfirmed(result):
                return held("nomic_shadow_cleanup_unconfirmed", 503, unknown=True)
            if any(result.get(key, False) is not False for key in ("operation_not_started", "request_not_sent")):
                return held("nomic_shadow_result_unconfirmed", 503, unknown=True)
            if result["success"] is False:
                code = result.get("error_code")
                code = code if type(code) is str and re.fullmatch(r"[a-z0-9_]{1,96}", code) else "nomic_shadow_candidate_held"
                response = {"success": False, "error_code": code, "status_code": 409,
                            "candidate_only": True, "production_authorized": False, "qualified": False,
                            "activation_allowed": False, "terminal": True, "retryable": False,
                            "request_dispatched": True}
                if result.get("cancelled") is True:
                    response["cancelled"] = True
                if result.get("staging_retained") is True:
                    response["staging_retained"] = True
                binding = result.get("artifact_binding")
                if (result.get("stale_candidate_retained") is True and type(binding) is dict
                        and type(binding.get("artifact_sha256")) is str
                        and re.fullmatch(r"[a-f0-9]{64}", binding["artifact_sha256"])):
                    response.update(stale_candidate_retained=True, artifact_sha256=binding["artifact_sha256"])
                return response
            if (result.get("candidate_only") is not True or result.get("production_authorized") is not False
                    or result.get("qualified") is not False or result.get("activation_allowed") is not False
                    or result.get("owner_receipt_verified") is not True):
                return held("nomic_shadow_result_unconfirmed", 503, unknown=True)
            identity = result.get("identity")
            binding = result.get("artifact_binding")
            if (type(identity) is not dict or identity.get("device") != payload["device"]
                    or type(binding) is not dict
                    or type(result.get("source_count")) is not int or result["source_count"] < 0):
                return held("nomic_shadow_result_unconfirmed", 503, unknown=True)
            receipts = {"candidate_identity_sha256": identity.get("identity_sha256"),
                        "owner_receipt_sha256": binding.get("terminal_receipt_sha256"),
                        "artifact_sha256": binding.get("artifact_sha256")}
            if any(type(value) is not str or re.fullmatch(r"[a-f0-9]{64}", value) is None
                   for value in receipts.values()):
                return held("nomic_shadow_result_unconfirmed", 503, unknown=True)
            safe: dict[str, Any] = {
                "success": True, "status": "candidate_index_prepared_unqualified",
                "candidate_only": True, "production_authorized": False,
                "qualified": False, "activation_allowed": False, "terminal": True, "retryable": False,
                "source_count": result["source_count"], **receipts,
            }
            return safe

        try:
            return services_module._invoke_cancellable_request(
                services_module._ACTIVE_DELEGATES, run, {}, connection=self.connection,
            )
        except Exception:
            return held("nomic_shadow_operation_unconfirmed", 503, unknown=True)

    def _handle_nomic_measurement_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Local operator-only Nomic candidate measurements; never promote a route."""
        import base64
        import binascii
        import hashlib
        import math
        import os
        import re
        import threading
        from pathlib import Path
        from datetime import datetime, timedelta, timezone
        from . import http_server as services_module
        from .nomic_candidate_measurements import RUNTIME_ROSTER_SHA, canonical_digest
        from .nomic_candidate_workload import SYNTHETIC_MANIFEST_SHA
        from .nomic_contract import NOMIC_V2_MOE_MODEL
        from .nomic_managed_preset import NOMIC_Q5_SHA256
        from .request_budget import ExecutionBudget, execution_budget_scope

        def hold(reason: str, status: int = 409, *, uncertain: bool = False):
            out = {"success": False, "error_code": reason, "status_code": status,
                   "candidate_only": True, "production_authorized": False,
                   "terminal": not uncertain, "retryable": False}
            if uncertain:
                out["outcome_unknown"] = True
            else:
                out.update(operation_not_started=True, request_not_sent=True)
            return out

        headers = self.headers
        if (getattr(self, "_authorization_actor", None) != "local" or not self._loopback_client()
                or headers.get("X-LocalAI-Client") != "desktop"
                or any(headers.get(name) for name in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest"))
                or headers.get("X-LocalAI-Cancel-On-Disconnect") != "1"):
            return hold("nomic_measurement_local_operator_required", 403)
        holdout_action = type(payload) is dict and payload.get("action") == "evaluate_nomic_holdout_candidate"
        cpu_holdout = holdout_action and payload.get("device") == "cpu"
        synthetic_required = {"action", "model", "confirm", "approved_manifest_sha256",
                              "runtime_manifest_b64", "run_id", "valid_until"}
        holdout_required = {"action", "model", "confirm", "device", "dataset_path",
                            "dataset_sha256", "approved_manifest_sha256", "runtime_manifest_b64",
                            "heldout_attestation", "run_id", "valid_until"}
        required = holdout_required if holdout_action else synthetic_required
        allowed_payloads = ((required, required | {"recipe_experiment"}) if cpu_holdout
                            else (required,) if holdout_action
                            else (required, required | {"measurement_encoding_format"}))
        if (type(payload) is not dict or set(payload) not in allowed_payloads
                or (not holdout_action and "measurement_encoding_format" in payload and (
                    type(payload["measurement_encoding_format"]) is not str
                    or payload["measurement_encoding_format"] not in ("float", "base64")))
                or payload.get("action") != ("evaluate_nomic_holdout_candidate" if holdout_action
                                              else "measure_nomic_cuda_candidate")
                or payload.get("model") != NOMIC_V2_MOE_MODEL or payload.get("confirm") is not True
                or (not holdout_action and payload.get("approved_manifest_sha256") != SYNTHETIC_MANIFEST_SHA)
                or (holdout_action and (payload.get("device") not in ("cpu", "cuda:0")
                    or (not cpu_holdout and payload.get("approved_manifest_sha256") != RUNTIME_ROSTER_SHA)
                    or type(payload.get("heldout_attestation")) is not dict))):
            return hold("nomic_measurement_explicit_approval_required", 400)
        recipe_request = payload.get("recipe_experiment")
        if recipe_request is not None and (
                type(recipe_request) is not dict or set(recipe_request) != {"candidate_id", "spec", "experiment_id"}
                or recipe_request.get("candidate_id") != "nomic-notebook-cpu-batch8-t4"
                or type(recipe_request.get("spec")) is not dict
                or type(recipe_request.get("experiment_id")) is not str
                or re.fullmatch(r"[a-f0-9]{64}", recipe_request["experiment_id"]) is None):
            return hold("recipe_nomic_cpu_request_invalid", 400)
        run_id = payload["run_id"]
        if (type(run_id) is not str or re.fullmatch(r"[a-f0-9]{32}", run_id) is None
                or headers.get("X-LocalAI-Request-ID") != run_id
                or getattr(self, "_journal_request_id", None) != run_id
                or getattr(self, "_journal_finished", True) is not False):
            return hold("nomic_measurement_durable_request_required", 400)
        try:
            now = datetime.now(timezone.utc)
            valid_until = payload["valid_until"]
            if type(valid_until) is not str or not 1 <= len(valid_until) <= 40:
                return hold("nomic_measurement_manifest_or_expiry_invalid", 400)
            expiry = datetime.fromisoformat(valid_until.replace("Z", "+00:00"))
            if expiry.utcoffset() != timedelta(0) or not now < expiry <= now + timedelta(minutes=15):
                return hold("nomic_measurement_manifest_or_expiry_invalid", 400)
            encoded = payload["runtime_manifest_b64"]
            # CPU owner rechecks this digest against its installed manifest and every module before launch.
            expected_runtime_sha = payload["approved_manifest_sha256"] if cpu_holdout else RUNTIME_ROSTER_SHA
            if (type(encoded) is not str or not 0 < len(encoded) <= 349528
                    or (not cpu_holdout and len(encoded) != 6868)):
                return hold("nomic_measurement_manifest_or_expiry_invalid", 400)
            runtime_manifest_raw = base64.b64decode(encoded, validate=True)
            if (len(runtime_manifest_raw) > 256 * 1024
                    or (not cpu_holdout and len(runtime_manifest_raw) != 5149)
                    or hashlib.sha256(runtime_manifest_raw).hexdigest() != expected_runtime_sha
                    or base64.b64encode(runtime_manifest_raw).decode("ascii") != encoded):
                return hold("nomic_measurement_manifest_or_expiry_invalid", 400)
            if cpu_holdout:
                import json
                manifest = json.loads(runtime_manifest_raw)
                if (type(manifest) is not dict or type(manifest.get("schema")) is not int
                        or manifest.get("schema") != 1
                        or manifest.get("device") != "cpu" or manifest.get("backend") != "llama_cpp"):
                    return hold("nomic_measurement_manifest_or_expiry_invalid", 400)
            if holdout_action:
                attestation = payload["heldout_attestation"]
                if (set(attestation) != {"schema", "operator_id", "dataset_sha256", "held_out_confirmed",
                                         "label_provenance", "attested_at", "valid_until"}
                        or attestation.get("schema") != "nomic_operator_heldout_attestation.v1"
                        or type(attestation.get("operator_id")) is not str
                        or type(attestation.get("dataset_sha256")) is not str
                        or attestation.get("dataset_sha256") != payload.get("dataset_sha256")
                        or type(attestation.get("held_out_confirmed")) is not bool
                        or attestation.get("held_out_confirmed") is not True
                        or type(attestation.get("label_provenance")) is not str
                        or not attestation["label_provenance"].strip()
                        or len(attestation["label_provenance"]) > 2048
                        or type(attestation.get("attested_at")) is not str
                        or attestation.get("valid_until") != valid_until):
                    return hold("nomic_holdout_attestation_invalid", 400)
                dataset_path = payload["dataset_path"]
                expected_operator = attestation["operator_id"]
                expected_attestation_sha = canonical_digest(attestation)
                expected_dataset_sha = payload["dataset_sha256"]
                if (type(dataset_path) is not str or not dataset_path or type(expected_dataset_sha) is not str
                        or re.fullmatch(r"[a-f0-9]{64}", expected_dataset_sha) is None):
                    return hold("nomic_holdout_dataset_reference_invalid", 400)
                try:
                    root = Path(r"C:\AI\benchmarks").resolve(strict=True)
                    requested = Path(dataset_path)
                    resolved = requested.resolve(strict=True)
                    if (not requested.is_absolute() or requested.absolute() != resolved
                            or not resolved.is_file() or not resolved.is_relative_to(root)
                            or resolved.stat().st_size > 3_000_000):
                        return hold("nomic_holdout_dataset_reference_invalid", 400)
                    with resolved.open("rb") as stream:
                        raw = stream.read(3_000_001)
                except (OSError, RuntimeError, TypeError, ValueError):
                        return hold("nomic_holdout_dataset_reference_invalid", 400)
                if len(raw) > 3_000_000:
                    return hold("nomic_holdout_dataset_reference_invalid", 400)
                if hashlib.sha256(raw).hexdigest() != expected_dataset_sha:
                    return hold("nomic_holdout_dataset_digest_mismatch", 409)
            else:
                raw = runtime_manifest_raw
        except (AttributeError, TypeError, ValueError, UnicodeError, OSError, binascii.Error, OverflowError, RecursionError):
            return hold("nomic_measurement_manifest_or_expiry_invalid", 400)
        app = services_module.APP
        if (os.name != "nt" or (not cpu_holdout and os.environ.get("COMPUTERNAME", "").casefold() != "adampc")
                or app is None or getattr(app, "recovery", None) is None):
            return hold("nomic_measurement_exact_host_or_journal_unavailable")
        jobs = getattr(app, "async_jobs", None)
        scheduler = getattr(app, "scheduler", None)
        services = getattr(app, "services", None)
        if not all(callable(fn) for fn in (getattr(jobs, "try_begin_exclusive_resource_release", None),
                    getattr(jobs, "end_resource_release", None), getattr(jobs, "register_resource_release_worker", None),
                    getattr(jobs, "inference_actions_active", None), getattr(jobs, "stats", None),
                    getattr(scheduler, "status", None),
                    getattr(services, "evaluate_nomic_embedding_candidate_holdout" if holdout_action
                            else "probe_nomic_embedding_measurement_workload", None))):
            return hold("nomic_measurement_owner_unavailable")
        token = None
        dispatched = False
        try:
            token = jobs.try_begin_exclusive_resource_release()
            if type(token) is not str or re.fullmatch(r"[a-f0-9]{32}", token) is None:
                return hold("nomic_measurement_resource_busy")
            if jobs.register_resource_release_worker(token, threading.current_thread()) is not True:
                return hold("nomic_measurement_resource_busy")
            status = scheduler.status()
            stats = jobs.stats()
            counts = stats.get("counts") if type(stats) is dict else None
            if (jobs.inference_actions_active() is not False or type(status) is not dict
                    or any(type(status.get(key)) is not int or status[key] != 0
                           for key in ("inflight", "queued", "pending_jobs_total"))
                    or status.get("switching") is not False or status.get("background_gpu_lease") is not False
                    or status.get("gpu_admission_state") != "available"
                    or type(status.get("background_cpu")) is not dict
                    or type(status["background_cpu"].get("active_leases")) is not int
                    or status["background_cpu"]["active_leases"] != 0
                    or type(counts) is not dict or stats.get("counts_truncated") is not False
                    or any(type(counts.get(key, 0)) is not int or counts.get(key, 0) != 0 for key in ("queued", "running"))):
                return hold("nomic_measurement_resource_busy")
            delegate_count = services_module._ACTIVE_DELEGATES.active_count()
            if type(delegate_count) is not int or delegate_count != 0:
                return hold("nomic_measurement_resource_busy")
            expected_calls = 160 if holdout_action else 80
            budget = ExecutionBudget({"timeout_seconds": 600.0, "max_model_calls": 0,
                        "max_input_tokens_per_call": 65536, "max_input_tokens": 262144,
                        "max_output_tokens": 0, "max_retries": 0, "max_model_switches": 0,
                        "max_auxiliary_calls": expected_calls, "max_auxiliary_input_tokens": 102400})
            def run(_payload, *, cancel_event):
                nonlocal dispatched
                if cancel_event.is_set():
                    return hold("nomic_measurement_cancelled")
                with execution_budget_scope(budget) as effective:
                    before = effective.snapshot()["usage"]
                    dispatched = True
                    recipe_summary = None
                    if recipe_request is not None:
                        from .recipe_nomic_cpu_benchmark import run_recorded_nomic_cpu_recipe
                        from .selected_pack_installer import selected_stock_recipe_candidates
                        from .state_paths import configured_state_dir

                        candidate = next(c for c in selected_stock_recipe_candidates("embedding")
                                         if c["id"] == recipe_request["candidate_id"])
                        recipe_summary = run_recorded_nomic_cpu_recipe(
                            configured_state_dir(services.config, create=False), services, candidate,
                            recipe_request["spec"], recipe_request["experiment_id"],
                            authorized_experiment_id=recipe_request["experiment_id"],
                            dataset_raw=raw, runtime_manifest_raw=runtime_manifest_raw,
                            approved_runtime_manifest_sha256=payload["approved_manifest_sha256"],
                            heldout_attestation=payload["heldout_attestation"], run_id=run_id,
                            valid_until=valid_until, wait_timeout=600.0, cancel_event=cancel_event,
                            _include_owner_result=True)
                        result = recipe_summary.pop("owner_result", None)
                        status = recipe_summary.get("status")
                        if status == "already_claimed_or_attempted" and result is None:
                            return hold("recipe_nomic_cpu_already_claimed_or_attempted")
                        # The recipe runner returns a reduced lifecycle record on failure.
                        # It has no success field and must not reach the HTTP 200 path.
                        if (status != "observed_unreviewed" or type(result) is not dict
                                or result.get("success") is not True):
                            confirmed = (status == "not_completed" and type(result) is dict
                                         and result.get("terminal") is True
                                         and all(result.get(field) is None or result[field] is False
                                                 for field in ("outcome_unknown", "retryable")))
                            if not confirmed:
                                return hold("recipe_nomic_cpu_not_completed", 503, uncertain=True)
                            return {"success": False, "error_code": "recipe_nomic_cpu_not_completed",
                                    "status_code": 409, "candidate_only": True, "production_authorized": False,
                                    "terminal": True, "retryable": False, "outcome_unknown": False,
                                    **({"operation_not_started": True}
                                       if result.get("operation_not_started") is True else {})}
                    elif holdout_action:
                        result = services.evaluate_nomic_embedding_candidate_holdout(
                            raw, expected_device=payload["device"], run_id=run_id,
                            approved_runtime_manifest_sha256=payload["approved_manifest_sha256"],
                            runtime_manifest_raw=runtime_manifest_raw,
                            heldout_attestation=payload["heldout_attestation"],
                            valid_until=valid_until, priority=3, wait_timeout=600.0,
                            cancel_event=cancel_event)
                    else:
                        result = services.probe_nomic_embedding_measurement_workload(
                            approved_manifest_sha256=SYNTHETIC_MANIFEST_SHA, runtime_manifest_raw=raw,
                            run_id=run_id, valid_until=expiry.isoformat(), priority=3, wait_timeout=600.0,
                            cancel_event=cancel_event, measurement_model_dir=r"C:\AI\models\research\moe-20261222",
                            measurement_url="http://127.0.0.1:12675",
                            **({"measurement_encoding_format": payload["measurement_encoding_format"]}
                               if "measurement_encoding_format" in payload else {}))
                    after = effective.snapshot()["usage"]
                if type(result) is not dict:
                    return hold("nomic_measurement_result_unconfirmed", 503, uncertain=True)
                usage = {k: after[k] - before[k] for k in ("auxiliary_calls", "auxiliary_input_tokens",
                                                              "physical_calls", "physical_input_tokens")}
                if holdout_action:
                    if result.get("success") is not True:
                        # Keep only the service's typed refusal and lifecycle evidence.
                        flags = {"operation_not_started", "request_not_sent", "terminal", "retryable",
                                 "outcome_unknown", "cleanup_unconfirmed", "cleanup_confirmed", "cancelled",
                                 "timed_out", "in_progress", "candidate_only", "production_authorized",
                                 "qualification_receipt_issued", "activation_allowed"}
                        if (result.get("success") is not False
                                or type(result.get("error_code")) is not str
                                or not re.fullmatch(r"[a-z0-9_]{1,128}", result["error_code"])
                                or set(result) - flags - {"success", "error_code", "dataset_sha256"}
                                or any(type(result[key]) is not bool for key in flags.intersection(result))
                                or result.get("candidate_only", True) is not True
                                or any(result.get(key) for key in (
                                    "production_authorized", "qualification_receipt_issued", "activation_allowed"))
                                or (result.get("cleanup_confirmed") and result.get("cleanup_unconfirmed"))
                                or (result.get("terminal") and (result.get("outcome_unknown") or result.get("in_progress")))
                                or result.get("dataset_sha256", expected_dataset_sha) != expected_dataset_sha):
                            return hold("nomic_holdout_result_unconfirmed", 503, uncertain=True)
                        return {**result, "measurement_budget_usage": usage}

                    count = result.get("request_count")
                    requests = result.get("requests")
                    valid_requests = (type(count) is int and 80 <= count <= 160
                        and type(requests) is list and len(requests) == count
                        and all(type(row) is dict and type(row.get("request_id")) is str
                            and re.fullmatch(r"[a-f0-9]{64}", row["request_id"]) is not None
                            and type(row.get("input_sha256")) is str
                            and re.fullmatch(r"[a-f0-9]{64}", row["input_sha256"]) is not None
                            and type(row.get("latency_ms")) in (int, float)
                            and math.isfinite(row["latency_ms"]) and row["latency_ms"] >= 0
                            and row.get("role") in ("query", "document")
                            and type(row.get("owner_identity_sha256")) is str
                            and re.fullmatch(r"[a-f0-9]{64}", row["owner_identity_sha256"]) is not None
                            and row.get("runtime_fingerprint") == result.get("runtime_fingerprint")
                            and row.get("cleanup_confirmed") is True
                            and (type(row.get("cleanup_receipt_id")) is str
                                 and re.fullmatch(r"[a-f0-9]{64}", row["cleanup_receipt_id"]) is not None
                                 if payload["device"] == "cpu" else row.get("cleanup_receipt_id") is None)
                            for row in requests)
                        and len({row.get("request_id") for row in requests if type(row) is dict}) == count)
                    if (not valid_requests or not result.keys() <= _HOLDOUT_RESULT_FIELDS
                            or usage["auxiliary_calls"] != count or usage["physical_calls"] != count
                            or usage["auxiliary_input_tokens"] != count * 512
                            or usage["physical_input_tokens"] != count * 512
                            or result.get("candidate_only") is not True
                            or result.get("production_authorized") is not False
                            or result.get("cleanup_confirmed") is not True
                            or result.get("held_out_claimed_by_operator") is not True
                            or result.get("dataset_sha256") != expected_dataset_sha
                            or type(result.get("host_fingerprint")) is not str
                            or re.fullmatch(r"[a-f0-9]{64}", result["host_fingerprint"]) is None
                            or type(result.get("runtime_fingerprint")) is not str
                            or re.fullmatch(r"[a-f0-9]{64}", result["runtime_fingerprint"]) is None
                            or type(result.get("total_elapsed_ms")) not in (int, float)
                            or not math.isfinite(result["total_elapsed_ms"])
                            or type(result.get("candidate_measurement")) is not dict
                            or type(result["candidate_measurement"].get("peak_memory_bytes")) is not int
                            or result["candidate_measurement"]["peak_memory_bytes"] <= 0
                            or result["candidate_measurement"].get("peak_memory_basis") != "retained_windows_job_peak_memory_used_bytes"
                            or type(result["candidate_measurement"].get("cold_load_ms")) not in (int, float)
                            or not math.isfinite(result["candidate_measurement"]["cold_load_ms"])
                            or (payload["device"] == "cuda:0" and (
                                type(result["candidate_measurement"].get("observation_sha256")) is not str
                                or re.fullmatch(r"[a-f0-9]{64}", result["candidate_measurement"]["observation_sha256"]) is None))
                            or (payload["device"] == "cpu" and not _valid_nomic_cpu_candidate_receipts(
                                result, expected_dataset_sha256=expected_dataset_sha,
                                expected_manifest_sha256=payload["approved_manifest_sha256"],
                                expected_run_id=run_id, expected_count=count))
                            or type(result["candidate_measurement"].get("terminal_sha256")) is not str
                            or re.fullmatch(r"[a-f0-9]{64}", result["candidate_measurement"]["terminal_sha256"]) is None
                            or result["candidate_measurement"].get("provenance_status") != "unverified_operator_assertion"
                            or result.get("qualification_receipt_issued") is not False
                            or result.get("activation_allowed") is not False
                            or result.get("model_digest") != NOMIC_Q5_SHA256
                            or result.get("backend") != "llama_cpp" or result.get("device") != payload["device"]):
                        return hold("nomic_holdout_result_unconfirmed", 503, uncertain=True)
                    if not _valid_nomic_holdout_submission(
                            result, raw, run_id=run_id, operator_id=expected_operator,
                            attestation_sha256=expected_attestation_sha, cpu=cpu_holdout):
                        return hold("nomic_holdout_result_unconfirmed", 503, uncertain=True)
                    return {**result, "measurement_budget_usage": usage,
                            **({"recipe_experiment": recipe_summary} if recipe_summary is not None else {})}
                if result.get("success") is True and (usage != {"auxiliary_calls": 80,
                        "auxiliary_input_tokens": 102400, "physical_calls": 80, "physical_input_tokens": 102400}
                        or result.get("candidate_only") is not True or result.get("synthetic_only") is not True
                        or result.get("production_authorized") is not False or result.get("cleanup_confirmed") is not True
                        or result.get("qualification_receipt_issued") is not False
                        or result.get("activation_allowed") is not False or "embeddings" in result
                         or ("measurement_encoding_format" in payload and (
                             type(result.get("wire_comparison")) is not dict
                             or result["wire_comparison"].get("encoding_format") != payload["measurement_encoding_format"]
                             or type(result["wire_comparison"].get("requests")) is not list
                             or len(result["wire_comparison"]["requests"]) != 80))):
                    return hold("nomic_measurement_result_unconfirmed", 503, uncertain=True)
                return {**result, "measurement_budget_usage": usage}
            return services_module._invoke_cancellable_request(
                services_module._ACTIVE_DELEGATES, run, {}, connection=self.connection)
        except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError):
            return hold("nomic_measurement_operation_unconfirmed", 503, uncertain=dispatched)
        finally:
            # Release only this administrative fence; the original GPU owner
            # independently preserves any unconfirmed durable Job/capacity state.
            if type(token) is str and re.fullmatch(r"[a-f0-9]{32}", token):
                jobs.end_resource_release(token)

    def _handle_models_action(self, action: str, model_name: str) -> dict[str, Any]:
        from . import http_server as services_module
        if not model_name:
            return {"success": False, "error": "model parameter required", "status_code": 400,
                    "operation_not_started": True, "terminal": True, "retryable": False}
        if services_module.APP is None:
            return {"success": False, "error": "Hub app not initialized"}
        if action == "pull":
            from .model_retirement import is_retired_model_on_host
            if is_retired_model_on_host(model_name):
                return {"success": False, "error": "Model is retired on this host",
                        "error_code": "model_retired_on_host", "operation_not_started": True,
                        "terminal": True, "retryable": False}
        try:
            ollama_url = services_module.APP.config["server"]["ollama_url"].rstrip("/")
            if action == "delete":
                async_jobs = getattr(services_module.APP, "async_jobs", None)
                begin_release = getattr(async_jobs, "begin_resource_release", None)
                end_release = getattr(async_jobs, "end_resource_release", None)
                inference_active = getattr(async_jobs, "inference_actions_active", None)
                if not all(callable(method) for method in (begin_release, end_release, inference_active)):
                    return {"success": False, "error": "Model deletion cannot verify inference ownership"}
                release_token = begin_release()
                try:
                    if inference_active():
                        return {"success": False, "retryable": True, "error": "Model deletion deferred while inference is active"}
                    inventory = self._handle_models_list()
                    rows = inventory.get("models")
                    matches = [
                        row for row in rows
                        if isinstance(row, dict) and row.get("name") == model_name
                    ] if isinstance(rows, list) else []
                    if (inventory.get("success") is not True
                            or inventory.get("running_status_available") is not True
                            or len(matches) != 1
                            or matches[0].get("running") is not False):
                        return {"success": False, "error": "Model deletion requires a verified non-resident installed model"}
                    req = services_module.urllib.request.Request(f"{ollama_url}/api/delete", data=services_module.json_dumps({"name": model_name}).encode("utf-8"), headers={"Content-Type": "application/json"}, method="DELETE")
                    with services_module.urllib.request.urlopen(req, timeout=5):
                        return {"success": True, "deleted": model_name}
                finally:
                    end_release(release_token)
            elif action == "pull":
                req = services_module.urllib.request.Request(f"{ollama_url}/api/pull", data=services_module.json_dumps({"name": model_name, "stream": False}).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
                timeout = max(0.001, min(float(services_module._MODEL_PULL_TIMEOUT_SECONDS), 600.0))
                deadline = services_module.time.monotonic() + timeout
                timed_out = services_module.threading.Event()
                response_holder: dict[str, services_module.Any] = {}

                def _expire_pull() -> None:
                    timed_out.set()
                    response = response_holder.get("response")
                    if response is not None:
                        try:
                            response.close()
                        except Exception:
                            pass

                timer = services_module.threading.Timer(timeout, _expire_pull)
                timer.daemon = True
                timer.start()
                try:
                    response = services_module.urllib.request.urlopen(req, timeout=max(0.001, deadline - services_module.time.monotonic()))
                    response_holder["response"] = response
                    remaining = deadline - services_module.time.monotonic()
                    if timed_out.is_set() or remaining <= 0:
                        return {"success": False, "outcome_unknown": True, "retryable": False, "error": "model pull time budget exceeded"}
                    sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
                    if sock is not None:
                        sock.settimeout(remaining)
                    body = response.read(max(1, min(int(services_module._MODEL_PULL_MAX_RESPONSE_BYTES), 4 * 1024 * 1024)) + 1)
                    if timed_out.is_set() or services_module.time.monotonic() >= deadline:
                        return {"success": False, "outcome_unknown": True, "retryable": False, "error": "model pull time budget exceeded"}
                    if len(body) > services_module._MODEL_PULL_MAX_RESPONSE_BYTES:
                        return {"success": False, "outcome_unknown": True, "retryable": False,
                                "error": "model pull response exceeded byte limit"}
                    try:
                        payload = services_module.json_loads(body) if body else {}
                    except (ValueError, TypeError):
                        payload = {}
                    if isinstance(payload, dict):
                        if payload.get("error"):
                            return {"success": False, "error": str(payload["error"])}
                        if payload.get("status") == "success":
                            return {"success": True, "pulled": model_name}
                    return {
                        "success": False, "outcome_unknown": True, "retryable": False,
                        "error": "Ollama did not confirm model pull completion",
                    }
                finally:
                    timer.cancel()
                    response = response_holder.get("response")
                    if response is not None:
                        try:
                            response.close()
                        except Exception:
                            pass
            return {"success": False, "error": f"Unknown action: {action}"}
        except Exception as exc:
            timed_out_event = locals().get("timed_out")
            deadline = locals().get("deadline")
            pull_timed_out = action == "pull" and (
                bool(timed_out_event and timed_out_event.is_set())
                or (deadline is not None and services_module.time.monotonic() >= deadline)
            )
            if pull_timed_out:
                return {"success": False, "outcome_unknown": True, "retryable": False, "error": "model pull time budget exceeded"}
            if action == "pull":
                return {"success": False, "outcome_unknown": True, "retryable": False,
                        "error": "model pull response unavailable"}
            return {"success": False, "error": str(exc)}

    def _handle_decision_artifact_admin_action(self, payload: Any) -> dict[str, Any]:
        """Apply one explicit local decision-artifact action through the admin surface."""
        def hold(code: str, status: int = 400) -> dict[str, Any]:
            return {"success": False, "error_code": code, "status_code": status,
                    "operation_not_started": True, "terminal": True, "retryable": False}

        headers = getattr(self, "headers", {})
        if (getattr(self, "_authorization_actor", None) != "local"
                or not callable(getattr(self, "_loopback_client", None)) or not self._loopback_client()
                or headers.get("X-LocalAI-Client") != "desktop"
                or any(headers.get(name) for name in (
                    "Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest",
                ))):
            return hold("decision_artifact_local_operator_required", 403)
        if type(payload) is not dict:
            return hold("decision_artifact_request_invalid")

        action = payload.get("action")
        if action == "activate_decision_candidate":
            required = {"action", "role", "artifact_path", "qualification_path", "contract_version",
                        "operator_reason", "expected_revision", "confirm_role"}
            if set(payload) != required:
                return hold("decision_artifact_request_invalid")
            role = payload["role"]
            if (type(role) is not str or not role or payload["confirm_role"] != role
                    or type(payload["confirm_role"]) is not str):
                return hold("decision_artifact_role_confirmation_required", 403)
            if (type(payload["artifact_path"]) is not str or not payload["artifact_path"]
                    or type(payload["qualification_path"]) is not str or not payload["qualification_path"]
                    or type(payload["contract_version"]) is not str
                    or not payload["contract_version"] or len(payload["contract_version"]) > 128
                    or type(payload["operator_reason"]) is not str
                    or not payload["operator_reason"].strip() or len(payload["operator_reason"]) > 1000
                    or type(payload["expected_revision"]) is not int or payload["expected_revision"] < 0):
                return hold("decision_artifact_request_invalid")
        elif action == "rollback_decision_role":
            required = {"action", "role", "target_revision", "expected_revision", "operator_reason", "confirm_role"}
            if set(payload) != required:
                return hold("decision_artifact_request_invalid")
            role = payload["role"]
            if (type(role) is not str or not role or payload["confirm_role"] != role
                    or type(payload["confirm_role"]) is not str):
                return hold("decision_artifact_role_confirmation_required", 403)
            if (type(payload["target_revision"]) is not int or payload["target_revision"] < 0
                    or type(payload["expected_revision"]) is not int or payload["expected_revision"] < 0
                    or type(payload["operator_reason"]) is not str
                    or not payload["operator_reason"].strip() or len(payload["operator_reason"]) > 1000):
                return hold("decision_artifact_request_invalid")
        else:
            return hold("decision_artifact_action_unsupported", 404)

        from . import http_server as services_module
        app = services_module.APP
        config = getattr(app, "config", None)
        server_config = config.get("server") if isinstance(config, dict) else None
        state_dir = server_config.get("state_dir") if isinstance(server_config, dict) else None
        if type(state_dir) is not str or not state_dir or not Path(state_dir).is_absolute():
            return hold("decision_artifact_state_unavailable", 503)

        try:
            from .decision_artifacts import activate_candidate, rollback_role

            if action == "activate_decision_candidate":
                result = activate_candidate(
                    state_dir, role=role, artifact_path=payload["artifact_path"],
                    qualification_path=payload["qualification_path"],
                    contract_version=payload["contract_version"],
                    operator_reason=payload["operator_reason"], operator_approved=True,
                    expected_revision=payload["expected_revision"],
                )
            else:
                result = rollback_role(
                    state_dir, role=role, target_revision=payload["target_revision"],
                    expected_revision=payload["expected_revision"],
                    operator_reason=payload["operator_reason"],
                )
            return {"success": True, "action": action, **result}
        except PermissionError:
            return hold("decision_artifact_operator_approval_required", 403)
        except ValueError as exc:
            if str(exc) == "active decision manifest revision changed":
                return hold("decision_manifest_revision_conflict", 409)
            return hold("decision_artifact_candidate_invalid", 400)
        except FileNotFoundError:
            return hold("decision_artifact_candidate_missing", 404)
        except OSError:
            return hold("decision_artifact_state_unavailable", 503)
        except Exception:
            return hold("decision_artifact_operation_unavailable", 503)



    def _handle_post_diagnostics_export(self, payload: dict[str, Any]) -> None:
        from . import http_server as services_module
        export = None
        response_started = False

        def export_cancelled() -> bool:
            try:
                ready, _, _ = services_module.select.select([self.connection], [], [], 0)
                return bool(ready and self.connection.recv(1, services_module.socket.MSG_PEEK) == b"")
            except (BlockingIOError, InterruptedError):
                return False
            except OSError:
                return True

        try:
            candidate_export = None
            if payload:
                if set(payload) != {"root", "laya_candidate_export"}:
                    raise services_module.RequestBodyError("diagnostics export accepts only root and laya_candidate_export")
                if type(payload["root"]) is not str or not payload["root"]:
                    raise services_module.RequestBodyError("candidate export root must be an absolute repository path")
                operation = payload["laya_candidate_export"]
                if type(operation) is not dict or set(operation) != {"snapshot_id"}:
                    raise services_module.RequestBodyError("laya_candidate_export requires exactly snapshot_id")
                candidate_export = payload
            export = services_module.APP.export_diagnostics(cancelled=export_cancelled, candidate_export=candidate_export)
            services_module.APP.logger.info(
                "diagnostic support archive exported",
                extra={
                    "diagnostics_export_bytes": export.size,
                    "diagnostics_export_files": export.manifest["included_files"],
                },
            )
            from .diagnostics_export import open_diagnostic_download

            with open_diagnostic_download(export) as archive_stream:
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self._common_headers()
                self.send_header("Cache-Control", "no-store")
                self.send_header("Pragma", "no-cache")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Local-AI-Export-Password", export.password)
                self.send_header("Content-Disposition", 'attachment; filename="local-ai-hub-support.zip"')
                self.send_header("Content-Length", str(export.size))
                response_started = True
                self.end_headers()
                while True:
                    chunk = archive_stream.read(1024 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            self.wfile.flush()
        except services_module.RequestBodyError as exc:
            if not response_started:
                self._send(exc.status, {
                    "success": False,
                    "error": str(exc),
                    "error_code": "diagnostics_export_request_invalid",
                    "terminal": True,
                    "retryable": False,
                })
        except ValueError as exc:
            if not response_started:
                self._send(400, {
                    "success": False,
                    "error": str(exc),
                    "error_code": "diagnostics_export_scope_invalid",
                    "terminal": True,
                    "retryable": False,
                })
        except Exception as exc:
            services_module.APP.logger.exception("diagnostic support archive export failed")
            if not services_module._is_client_disconnect(exc) and not response_started:
                self._send(500, {
                    "success": False,
                    "error": "diagnostics export unavailable",
                    "error_code": "diagnostics_export_unavailable",
                    "terminal": True,
                    "retryable": False,
                })
            elif response_started or services_module._is_client_disconnect(exc):
                self.close_connection = True
        finally:
            if export is not None:
                export.close()
        return
