from __future__ import annotations

import json
import time
from http.server import ThreadingHTTPServer
from threading import Thread
from types import MappingProxyType
from types import SimpleNamespace
from urllib.request import Request, urlopen

import pytest

from local_ai_hub import http_server
from local_ai_hub.http_ollama_compat import ps_response, show_response, tags_response
from local_ai_hub.http_routes_post import services_module
from local_ai_hub.http_routes_post import _proxy_result_status
from local_ai_hub.http_route_registry import select_http_routes
from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize("result,status", [
    ({"success": False, "error_code": "model_not_configured", "operation_not_started": True}, 502),
    ({"success": False, "retryable": True}, 503),
    ({"success": False, "in_progress": True}, 202),
    ({"success": False, "outcome_unknown": True}, 503),
    ({"cancelled": True}, 409),
    ({"error_code": "model_identity_changed"}, 409),
    ({"done": False}, 502),
    ({"done": True, "message": {"tool_calls": [{}]}}, 200),
    (None, 502),
])
def test_proxy_http_status_preserves_operation_outcome(result, status):
    assert _proxy_result_status(result) == status


class _Runtime:
    def __init__(self) -> None:
        self.details = [
            {
                "name": "exact-model:latest",
                "size_bytes": 4096,
                "context_length": 8192,
                "digest": "a" * 64,
            }
        ]
        self.digests = {"exact-model:latest": "a" * 64}
        self.loaded_rows = [
            {
                "name": "exact-model:latest",
                "digest": "a" * 64,
                "placement_observed": True,
                "size_bytes": 12_000,
                "vram_bytes": 7_000,
                "cpu_bytes": 5_000,
                "context_length": 8192,
                "placement_source": "ollama_process_inventory",
            },
            {
                "name": "unknown-placement:latest",
                "placement_observed": False,
                "size_bytes": None,
                "vram_bytes": None,
                "cpu_bytes": None,
            },
        ]
        self.show_calls: list[tuple[str, dict[str, str], float]] = []

    def model_listing_details(self) -> list[dict[str, object]]:
        return self.details

    def model_listing_digest(self, model: str) -> str | None:
        return self.digests.get(model)

    def model_digest(self, model: str, *, force_refresh: bool = False) -> str | None:
        return self.digests.get(model)

    def loaded_model_inventory(self, **_kwargs: object) -> dict[str, object]:
        return {
            "complete": True,
            "models": self.loaded_rows,
        }

    def request(self, path: str, payload: dict[str, str], *, timeout: float) -> MappingProxyType:
        self.show_calls.append((path, payload, timeout))
        return MappingProxyType({"details": {"format": "gguf"}})


def test_show_binds_metadata_to_current_installed_identity() -> None:
    runtime = _Runtime()
    status, result = show_response(runtime, "exact-model:latest")
    assert status == 200 and result["digest"] == "a" * 64
    assert result["identity_available"] is True

    def changed_show(*_args, **_kwargs):
        runtime.digests["exact-model:latest"] = "b" * 64
        return {"details": {"format": "gguf"}}

    runtime.request = changed_show
    status, result = show_response(runtime, "exact-model:latest")
    assert status == 409 and result["error_code"] == "model_identity_changed"


def test_show_never_invents_digest_for_unknown_identity() -> None:
    runtime = _Runtime()
    status, result = show_response(runtime, "unknown")
    assert status == 200 and not result.get("digest")


def test_tags_preserves_known_identity_and_unknown_metadata() -> None:
    runtime = _Runtime()
    runtime.details.append({"name": "identity-unknown:latest", "size_bytes": 0})
    runtime.digests["identity-unknown:latest"] = "b" * 64

    result = tags_response(runtime)

    assert result["complete"] is True
    assert result["identity_complete"] is False
    assert result["models"] == [
        {
            "name": "exact-model:latest",
            "model": "exact-model:latest",
            "size": 4096,
            "digest": "a" * 64,
            "context_length": 8192,
            "identity_available": True,
        },
        {
            "name": "identity-unknown:latest",
            "model": "identity-unknown:latest",
            "size": None,
            "digest": None,
            "context_length": None,
            "identity_available": False,
        },
    ]


def test_tags_keeps_missing_atomic_inventory_identity_unknown() -> None:
    class PartialRuntime:
        def model_listing_inventory(self) -> dict[str, object]:
            return {
                "complete": False,
                "models": [{"name": "fast-model", "size_bytes": 4096}],
            }

        def model_listing_digest(self, _model: str) -> str:
            return "a" * 64

    result = tags_response(PartialRuntime())

    assert result["complete"] is False
    assert result["models"][0]["digest"] is None
    assert result["models"][0]["identity_available"] is False


def test_tags_prefers_digest_from_the_inventory_snapshot_row() -> None:
    class SnapshotRuntime(_Runtime):
        def model_listing_inventory(self) -> dict[str, object]:
            return {
                "complete": True,
                "models": [{
                    "name": "exact-model:latest",
                    "size_bytes": 4096,
                    "context_length": 8192,
                    "digest": "b" * 64,
                }],
            }

    result = tags_response(SnapshotRuntime())

    assert result["complete"] is True
    assert result["models"][0]["digest"] == "b" * 64


def test_tags_does_not_replace_explicit_unknown_snapshot_digest() -> None:
    class SnapshotRuntime(_Runtime):
        def model_listing_inventory(self) -> dict[str, object]:
            return {
                "complete": True,
                "models": [{"name": "exact-model:latest", "digest": None}],
            }

    result = tags_response(SnapshotRuntime())

    assert result["complete"] is True
    assert result["identity_complete"] is False
    assert result["models"][0]["digest"] is None
    assert result["models"][0]["identity_available"] is False


def test_tags_route_serves_complete_inventory_with_unknown_identity(monkeypatch) -> None:
    class UnknownIdentityRuntime(_Runtime):
        def model_listing_inventory(self) -> dict[str, object]:
            return {
                "complete": True,
                "models": [{"name": "cold-model:latest", "size_bytes": 4096}],
            }

    runtime = UnknownIdentityRuntime()
    monkeypatch.setattr(
        services_module, "APP", SimpleNamespace(runtime=runtime, recovery=None, debug_traces=None),
    )
    monkeypatch.setattr(services_module, "_http_mode_gate_error", lambda *_args, **_kwargs: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/tags"
    handler.headers = {}
    handler._reject_identity_fields = lambda _query: True
    handler._reject_retired_http_fields = lambda *_args: None
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda *_args: None
    responses: list[tuple[int, object]] = []
    handler._send = lambda status, body: responses.append((status, body))

    handler.do_GET()

    assert len(responses) == 1
    status, body = responses[0]
    assert status == 200
    assert body["complete"] is True
    assert body["identity_complete"] is False
    assert body["models"][0]["name"] == "cold-model:latest"
    assert body["models"][0]["digest"] is None
    assert body["models"][0]["identity_available"] is False


def test_ps_keeps_confirmed_hybrid_and_unknown_placement_distinct() -> None:
    status, result = ps_response(_Runtime())

    assert status == 503
    hybrid, unknown = result["models"]
    assert hybrid["placement_observed"] is True
    assert hybrid["digest"] == "a" * 64
    assert hybrid["identity_state"] == "verified"
    assert hybrid["size"] == 12_000
    assert hybrid["size_vram"] == 7_000
    assert hybrid["context_length"] == 8192
    assert hybrid["placement_source"] == "ollama_process_inventory"
    assert unknown["placement_observed"] is False
    assert unknown["identity_state"] == "unknown"
    assert unknown["size"] is unknown["size_vram"] is unknown["context_length"] is None
    assert result["inventory_complete"] is True
    assert result["identity_complete"] is False
    assert result["complete"] is False


def test_ps_confirms_exact_resident_identity_and_effective_context() -> None:
    runtime = _Runtime()
    runtime.loaded_rows = [runtime.loaded_rows[0]]

    status, result = ps_response(runtime)

    assert status == 200
    assert result["complete"] is True
    assert result["models"][0]["digest"] == "a" * 64
    assert result["models"][0]["context_length"] == 8192
    assert result["models"][0]["identity_matches_installed"] is True


def test_installed_cold_model_is_listed_without_becoming_resident() -> None:
    runtime = _Runtime()
    runtime.loaded_rows = []

    tags = tags_response(runtime)
    show_status, show = show_response(runtime, "exact-model:latest")
    ps_status, ps = ps_response(runtime)

    assert tags["models"][0]["digest"] == "a" * 64
    assert show_status == 200 and show["details"]["format"] == "gguf"
    assert ps_status == 200 and ps["models"] == []
    assert ps["complete"] is True
    assert [call[0] for call in runtime.show_calls] == ["/api/show"]


@pytest.mark.parametrize("complete", [True, False])
def test_empty_residency_does_not_probe_installed_inventory(complete):
    calls = []
    runtime = SimpleNamespace(
        loaded_model_inventory=lambda **kwargs: {"complete": complete, "models": []},
        model_listing_inventory=lambda: calls.append("listing") or {"complete": False},
    )
    status, result = ps_response(runtime)
    assert status == (200 if complete else 503)
    assert result["complete"] is complete and result["models"] == []
    assert calls == []


def test_old_resident_alias_digest_is_not_reported_as_current_model() -> None:
    runtime = _Runtime()
    runtime.loaded_rows = [{
        "name": "exact-model:latest",
        "digest": "b" * 64,
        "placement_observed": True,
        "size_bytes": 12_000,
        "vram_bytes": 7_000,
        "context_length": 8192,
    }]

    status, result = ps_response(runtime)

    assert status == 503
    assert result["models"][0]["digest"] == "b" * 64
    assert result["models"][0]["identity_matches_installed"] is False
    assert result["models"][0]["identity_state"] == "stale"
    assert result["complete"] is False


def test_generation_rechecks_expected_digest_and_strips_contract_field() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    calls: list[tuple[str, bool]] = []

    def digest(model: str, *, force_refresh: bool = False) -> str:
        calls.append((model, force_refresh))
        return "a" * 64

    runtime.model_digest = digest
    payload, error = runtime._recheck_expected_model_digest("/api/chat", {
        "model": "exact-model:latest", "expected_model_digest": "sha256:" + "a" * 64,
        "messages": [{"role": "user", "content": "fixture"}],
    })

    assert error is None
    assert payload == {"model": "exact-model:latest", "messages": [{"role": "user", "content": "fixture"}]}
    assert calls == [("exact-model:latest", True)]


def test_generation_digest_change_is_rejected_before_provider_dispatch() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    calls: list[tuple[str, bool]] = []
    runtime.model_digest = lambda model, *, force_refresh=False: calls.append((model, force_refresh)) or "b" * 64

    result = runtime._request_stream_tracked("/api/chat", {
        "model": "alias:latest", "expected_model_digest": "a" * 64,
        "messages": [{"role": "user", "content": "fixture"}],
    }, None, timeout=1.0)

    assert result["error_code"] == "model_identity_changed"
    assert result["expected_model_digest"] == "a" * 64
    assert result["actual_model_digest"] == "b" * 64
    assert result["request_not_sent"] is True
    assert result["operation_not_started"] is True
    assert calls == [("alias:latest", True)]


@pytest.mark.parametrize("requested", ["alias:latest", "alias"])
def test_ollama_dispatch_rejects_stale_worker_after_alias_moves(requested) -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "llama_cpp": {"mode": "off"}}
    runtime.timeout = 1.0
    inventory_calls: list[dict[str, object]] = []

    def inventory(**kwargs: object) -> dict[str, object]:
        inventory_calls.append(kwargs)
        return {"complete": True, "models": [{
            "name": "alias:latest", "digest": "b" * 64,
            "placement_observed": True, "context_length": 8192,
        }]}

    runtime.loaded_model_inventory = inventory
    runtime.model_digest = lambda model, **_kwargs: "a" * 64

    result = runtime._request_stream_impl("/api/chat", {
        "model": requested,
        "messages": [{"role": "user", "content": "fixture"}],
    }, None, timeout=1.0)

    assert result["error_code"] == "model_identity_changed"
    assert result["expected_model_digest"] == "a" * 64
    assert result["actual_model_digest"] == "b" * 64
    assert result["request_not_sent"] is True
    assert len(inventory_calls) == 1
    assert inventory_calls[0]["should_stop"] is None
    assert isinstance(inventory_calls[0]["deadline"], float)
    assert inventory_calls[0]["force_refresh"] is True
    assert inventory_calls[0]["include_llama"] is False
    assert inventory_calls[0]["single_attempt"] is True


def test_ollama_dispatch_reports_unknown_identity_for_same_name_resident() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "llama_cpp": {"mode": "off"}}
    runtime.timeout = 1.0
    runtime.loaded_model_inventory = lambda **_kwargs: {
        "complete": True, "models": [{"name": "alias:latest", "digest": None}],
    }
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64

    result = runtime._request_stream_tracked("/api/chat", {
        "model": "alias:latest", "expected_model_digest": "a" * 64,
        "messages": [{"role": "user", "content": "fixture"}],
    }, None, timeout=1.0)

    assert result["error_code"] == "model_identity_unknown"
    assert result["request_not_sent"] is True
    assert result["operation_not_started"] is True


def test_ollama_dispatch_refuses_unavailable_resident_inventory() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "llama_cpp": {"mode": "off"}}
    runtime.timeout = 1.0

    def unavailable(**_kwargs: object) -> dict[str, object]:
        return {"complete": False, "models": [], "errors": {"ollama": "unavailable"}}

    runtime.loaded_model_inventory = unavailable
    runtime.model_digest = lambda _model, **_kwargs: "a" * 64

    result = runtime._request_stream_impl("/api/chat", {
        "model": "alias:latest", "messages": [{"role": "user", "content": "fixture"}],
    }, None, timeout=1.0)

    assert result["error_code"] == "model_identity_unknown"
    assert result["status_code"] == 503
    assert result["request_not_sent"] is True
    assert result["operation_not_started"] is True


def test_cold_model_identity_check_does_not_probe_digest_or_load_model() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.loaded_model_inventory = lambda **_kwargs: {"complete": True, "models": []}
    calls: list[str] = []
    runtime.model_digest = lambda model, *, force_refresh=False: calls.append(model) or "a" * 64

    assert runtime._stale_loaded_alias_error("cold:latest", deadline=time.monotonic() + 1.0) is None
    assert calls == []


@pytest.mark.parametrize("resident_digest,context,accepted", [
    ("a" * 64, 4096, True), ("b" * 64, 4096, False),
    ("a" * 64, 8192, False), ("a" * 64, None, False), (None, 4096, False),
])
def test_fallback_resident_alias_requires_fresh_digest_and_exact_context(resident_digest, context, accepted):
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    calls = []
    runtime.model_digest = lambda model, **kwargs: calls.append((model, kwargs)) or "a" * 64
    rows = [{"backend": "ollama", "name": "warm:latest", "digest": resident_digest,
             "context_length": context}]
    assert runtime._has_verified_ollama_resident(rows, "requested:latest", 4096) is accepted
    assert calls == [("requested:latest", {"force_refresh": True, "single_attempt": True, "native_ollama": True})]


def test_http_chat_surfaces_stale_model_identity_as_conflict(monkeypatch) -> None:
    payload = {
        "model": "alias:latest", "expected_model_digest": "a" * 64,
        "messages": [{"role": "user", "content": "fixture"}],
    }
    services = SimpleNamespace(proxy_request=lambda *_args, **_kwargs: {
        "success": False, "error_code": "model_identity_changed", "status_code": 409,
        "request_not_sent": True, "operation_not_started": True,
    })
    monkeypatch.setattr(services_module, "APP", SimpleNamespace(services=services, recovery=None))
    monkeypatch.setattr(services_module, "_http_mode_gate_error", lambda *_args, **_kwargs: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/chat"
    handler.headers = {"Content-Type": "application/json"}
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda *_args: None
    handler._read_json = lambda: payload
    handler._validate_payload = lambda *_args: None
    handler._async_delivery = lambda *_args: None
    responses: list[tuple[int, object]] = []
    handler._send = lambda status, body: responses.append((status, body))

    handler.do_POST()

    assert responses[0][0] == 409
    assert responses[0][1]["error_code"] == "model_identity_changed"


def test_ps_inventory_failure_is_incomplete() -> None:
    class BrokenRuntime:
        def loaded_model_inventory(self, *, deadline: float, force_refresh: bool) -> dict[str, object]:
            raise RuntimeError("synthetic failure")

    status, result = ps_response(BrokenRuntime())

    assert status == 503
    assert result["complete"] is False
    assert result["error"] == "loaded model inventory unavailable"


def test_show_delegates_to_native_provider_and_reports_unsupported() -> None:
    runtime = _Runtime()

    status, result = show_response(runtime, "exact-model:latest")

    assert status == 200
    assert result == {"details": {"format": "gguf"}, "digest": "a" * 64, "identity_available": True}
    assert runtime.show_calls[0][0:2] == ("/api/show", {"model": "exact-model:latest", "verbose": False})

    unsupported_status, unsupported = show_response(object(), "exact-model:latest")
    assert unsupported_status == 501
    assert unsupported["unsupported"] is True
    assert unsupported["terminal"] is True


def test_ollama_metadata_routes_are_registered() -> None:
    assert select_http_routes("POST", "/api/show") == ("post_ollama_show_1",)


@pytest.mark.parametrize("options, verbose", [({}, False), ({"verbose": False}, False), ({"verbose": True}, True)])
def test_post_show_route_reaches_selected_runtime_native_metadata(monkeypatch, options, verbose) -> None:
    runtime = _Runtime()
    monkeypatch.setattr(services_module, "APP", SimpleNamespace(runtime=runtime, recovery=None))
    monkeypatch.setattr(services_module, "_http_mode_gate_error", lambda *_args, **_kwargs: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/show"
    handler.headers = {"Content-Type": "application/json"}
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda *_args: None
    handler._read_json = lambda: {"model": "exact-model:latest", **options}
    handler._validate_payload = lambda *_args: None
    handler._async_delivery = lambda *_args: None
    responses: list[tuple[int, object]] = []
    handler._send = lambda status, body: responses.append((status, body))

    handler.do_POST()

    assert responses == [(200, {"details": {"format": "gguf"}, "digest": "a" * 64, "identity_available": True})]
    assert runtime.show_calls[0][0:2] == ("/api/show", {"model": "exact-model:latest", "verbose": verbose})


def test_show_accepts_ollama_name_and_rejects_conflicting_identity(monkeypatch) -> None:
    runtime = _Runtime()
    monkeypatch.setattr(services_module, "APP", SimpleNamespace(runtime=runtime))
    handler = http_server.Handler.__new__(http_server.Handler)
    responses = []
    handler._send = lambda status, body: responses.append((status, body))
    handler._handle_post_ollama_show({"name": "exact-model:latest"})
    handler._handle_post_ollama_show({"name": "other", "model": "exact-model:latest"})
    handler._handle_post_ollama_show({"name": "exact-model:latest", "verbose": "false"})
    assert [status for status, _ in responses] == [200, 400, 400]
    assert len(runtime.show_calls) == 1


@pytest.mark.parametrize("path", ["/api/tags", "/api/ps"])
def test_get_ollama_inventory_routes_reach_selected_runtime(path, monkeypatch) -> None:
    runtime = _Runtime()
    runtime.loaded_rows = [runtime.loaded_rows[0]]
    monkeypatch.setattr(
        services_module, "APP", SimpleNamespace(runtime=runtime, recovery=None, debug_traces=None),
    )
    monkeypatch.setattr(services_module, "_http_mode_gate_error", lambda *_args, **_kwargs: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = path
    handler.headers = {}
    handler._reject_identity_fields = lambda _query: True
    handler._reject_retired_http_fields = lambda *_args: None
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda *_args: None
    responses: list[tuple[int, object]] = []
    handler._send = lambda status, body: responses.append((status, body))

    handler.do_GET()

    assert len(responses) == 1
    status, body = responses[0]
    assert status == 200
    assert body["complete"] is True
    assert body["models"][0]["name"] == "exact-model:latest"
    if path == "/api/ps":
        assert body["models"][0]["identity_state"] == "verified"


def test_native_metadata_can_read_the_observed_tier_without_rerouting() -> None:
    from local_ai_hub.tiered_ollama import TieredOllamaRuntime

    class Origin:
        def __init__(self, label):
            self.label = label

        def native_ollama_metadata(self, model, endpoint, **_kwargs):
            return {"origin": self.label, "model": model, "endpoint": endpoint}

    runtime = TieredOllamaRuntime.__new__(TieredOllamaRuntime)
    runtime.fast, runtime.smart = Origin("fast"), Origin("smart")
    assert runtime.native_ollama_metadata("same", "/api/tags", timeout=1, tier="smart")["origin"] == "smart"
    assert runtime.native_ollama_metadata("same", "/api/tags", timeout=1, tier="fast")["origin"] == "fast"
    assert "error" in runtime.native_ollama_metadata("same", "/api/tags", timeout=1, tier="other")


def test_ps_uses_native_tags_from_each_resident_tier_when_names_collide() -> None:
    class Runtime:
        def __init__(self):
            self.calls = []

        def loaded_model_inventory(self, **_kwargs):
            return {"complete": True, "models": [
                {"name": "same:latest", "backend": "ollama", "tier": tier, "digest": "a" * 64,
                 "size": 100, "size_vram": 100, "context_length": 4096}
                for tier in ("fast", "smart")
            ]}

        def model_listing_inventory(self):
            return {"complete": True, "models": [{"name": "same:latest", "digest": "b" * 64,
                                                  "backend": "basalt-cuda"}]}

        def native_ollama_metadata(self, model, endpoint, *, timeout, deadline, tier):
            self.calls.append((model, endpoint, tier))
            return {"models": [{"name": model, "digest": ("a" if tier == "fast" else "c") * 64}]}

    runtime = Runtime()
    status, result = ps_response(runtime)
    assert status == 503
    assert [row["identity_state"] for row in result["models"]] == ["verified", "stale"]
    assert runtime.calls == [("same:latest", "/api/tags", "fast"), ("same:latest", "/api/tags", "smart")]


def test_alias_tags_show_ps_rebind_execution_identity_by_digest() -> None:
    digest = "a" * 64
    requested = "requested-alias:latest"
    resident = "warm-alias:latest"
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "_hardware": {"gpus": [{"name": "test-gpu"}]}}
    runtime.details = [
        {"name": requested, "size_bytes": 100, "context_length": 4096, "digest": digest},
        {"name": resident, "size_bytes": 100, "context_length": 4096, "digest": digest},
    ]
    runtime.digests = {requested: digest, resident: digest}
    runtime.loaded_rows = [{
        "name": resident, "digest": digest, "placement_observed": True,
        "size_bytes": 100, "vram_bytes": 100, "context_length": 4096,
        "placement_source": "ollama_process_inventory",
    }]
    runtime.model_listing_details = lambda: runtime.details
    runtime.model_listing_inventory = lambda: {"complete": True, "models": runtime.details}
    runtime.model_listing_digest = lambda model: runtime.digests.get(model)
    runtime.loaded_model_inventory = lambda **_kwargs: {"complete": True, "models": runtime.loaded_rows}
    runtime.model_digest = lambda model, **_kwargs: runtime.digests.get(model)
    native_responses = {
        "/api/show": {"template": "actual template", "model_info": {},
                      "details": {"quantization_level": "Q4_K_M"}},
        "/api/version": {"version": "test-runtime"},
        "/api/ps": {"models": [{"name": resident, "digest": digest, "size": 100,
                                  "size_vram": 100, "context_length": 4096}]},
    }
    runtime._request_json_interruptible = (
        lambda endpoint, _payload, **_kwargs: native_responses[endpoint]
    )
    runtime.request = lambda endpoint, _payload, *, timeout, single_attempt=False: MappingProxyType(native_responses[endpoint])

    tags = tags_response(runtime)
    show_status, show = show_response(runtime, requested)
    ps_status, ps = ps_response(runtime)
    identity = runtime.execution_identity(requested, provider="ollama", payload={"options": {"num_ctx": 4096}})

    assert tags["complete"] is True
    assert {row["name"]: row["digest"] for row in tags["models"]} == {
        requested: digest, resident: digest,
    }
    assert show_status == 200 and show["details"]["quantization_level"] == "Q4_K_M"
    assert ps_status == 200
    assert ps["models"][0]["name"] == resident
    assert ps["models"][0]["identity_state"] == "verified"
    assert identity is not None
    assert identity["model_digest"] == digest
    assert identity["device_kind"] == "gpu"


def test_ollama_compat_routes_work_over_local_http(monkeypatch) -> None:
    runtime = _Runtime()
    runtime.loaded_rows = [runtime.loaded_rows[0]]
    assistant_text = "Synthetic completed answer from the selected local route."
    proxy_calls: list[tuple[str, dict[str, object], str, object]] = []

    def proxy_request(endpoint, payload, *, source, repository_root=None):
        proxy_calls.append((endpoint, payload, source, repository_root))
        return {
            "success": True, "done": True, "model": "exact-model:latest",
            "message": {"role": "assistant", "content": assistant_text},
            "prompt_eval_count": 5, "eval_count": 9,
        }

    monkeypatch.setattr(
        services_module,
        "APP",
        SimpleNamespace(
            runtime=runtime,
            services=SimpleNamespace(proxy_request=proxy_request),
            recovery=None,
            config={"server": {}},
        ),
    )
    monkeypatch.setattr(services_module, "_http_mode_gate_error", lambda *_args, **_kwargs: None)

    class LocalHandler(http_server.Handler):
        def _require_authorized(self):
            return True

        def _begin_trace(self, *_args):
            return None

        def _reject_identity_fields(self, _query):
            return True

        def _reject_retired_http_fields(self, *_args):
            return None

        def _validate_payload(self, *_args):
            return None

        def _async_delivery(self, *_args):
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urlopen(f"{base}/api/tags", timeout=3) as response:
            tags = json.loads(response.read())
        with urlopen(f"{base}/api/ps", timeout=3) as response:
            ps = json.loads(response.read())
        request = Request(
            f"{base}/api/show",
            data=json.dumps({"model": "exact-model:latest"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=3) as response:
            show = json.loads(response.read())
        chat_request = Request(
            f"{base}/api/chat",
            data=json.dumps({
                "model": "exact-model:latest",
                "messages": [{"role": "user", "content": "Return a short synthetic answer."}],
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(chat_request, timeout=3) as response:
            chat = json.loads(response.read())
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()

    assert tags["complete"] is True
    assert tags["models"][0]["name"] == "exact-model:latest"
    assert ps["complete"] is True
    assert ps["models"][0]["identity_state"] == "verified"
    assert show["details"]["format"] == "gguf"
    assert runtime.show_calls[0][0:2] == ("/api/show", {"model": "exact-model:latest", "verbose": False})
    assert chat["done"] is True
    assert chat["message"] == {"role": "assistant", "content": assistant_text}
    assert (chat["prompt_eval_count"], chat["eval_count"]) == (5, 9)
    assert proxy_calls == [(
        "/api/chat",
        {"model": "exact-model:latest", "messages": [{"role": "user", "content": "Return a short synthetic answer."}]},
        "proxy:/api/chat",
        None,
    )]
