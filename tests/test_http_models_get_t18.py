from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import Mock

from local_ai_hub.http_api_get import _model_list_response
from local_ai_hub.http_admin import HTTPAdminMixin
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.tiered_ollama import TieredOllamaRuntime


def test_model_list_defers_execution_identity_and_keeps_model_ids() -> None:
    runtime = SimpleNamespace(
        installed_models=lambda: ["model-a", "model-b"],
        model_digest=Mock(side_effect=AssertionError("execution identity is detail-only")),
    )

    assert _model_list_response(runtime) == {
        "object": "list",
        "data": [
            {"id": "model-a", "object": "model", "owned_by": "ollama", "installed": True,
             "loaded": None, "size_bytes": None, "size_bytes_scope": "on_disk",
             "context_length": None, "backend": None},
            {"id": "model-b", "object": "model", "owned_by": "ollama", "installed": True,
             "loaded": None, "size_bytes": None, "size_bytes_scope": "on_disk",
             "context_length": None, "backend": None},
        ],
    }
    runtime.model_digest.assert_not_called()


def test_loaded_model_http_projection_preserves_unknown_placement() -> None:
    runtime = SimpleNamespace(loaded_model_inventory=lambda **_kwargs: {
        "backend_available": True,
        "complete": True,
        "models": [{
            "name": "moe-model", "backend": "llama.cpp-cuda", "status": "loaded",
            "placement_observed": False, "size_bytes": None, "vram_bytes": None,
            "cpu_bytes": None, "gpu_fraction": None, "cpu_offload_fraction": None,
            "context_length": None,
        }],
    })

    result = HTTPAdminMixin._resident_model_snapshot(runtime)

    assert result["loaded_model_details"] == [{
        "name": "moe-model", "backend": "llama.cpp-cuda", "placement_observed": False,
        "placement_source": "unknown",
        "size_bytes": None, "vram_bytes": None, "cpu_bytes": None,
        "gpu_fraction": None, "cpu_offload_fraction": None, "context_length": None,
        "parameter_size": None, "quantization": None,
        "runner_memory_status": "unavailable", "runner_memory_effective_state": "unknown",
        "runner_memory_effective": None,
        "runner_resize_capabilities": None,
    }]


def test_loaded_model_http_projection_preserves_runner_measured_hybrid_placement() -> None:
    runtime = SimpleNamespace(loaded_model_inventory=lambda **_kwargs: {
        "backend_available": True,
        "complete": True,
        "models": [{
            "name": "moe-model", "backend": "llama.cpp-cuda", "status": "loaded",
            "placement_observed": True, "placement_source": "runner_memory_effective",
            "size_bytes": 33 * 1024**3, "vram_bytes": 9 * 1024**3,
            "cpu_bytes": 24 * 1024**3, "context_length": 8192,
            "gpu_fraction": 9 / 33, "cpu_offload_fraction": 24 / 33,
            "runner_memory_status": "measured", "runner_memory_effective_state": "observed",
            "runner_memory_effective": {
                "context_length": 8192,
                "devices": [
                    {"kind": "device", "name": "CUDA0", "total_bytes": 16 * 1024**3,
                     "free_bytes": 3 * 1024**3, "model_bytes": 9 * 1024**3,
                     "context_bytes": 1024**2, "compute_bytes": 512 * 1024**2},
                    {"kind": "host", "name": "CPU", "total_bytes": None,
                     "free_bytes": None, "model_bytes": 24 * 1024**3,
                     "context_bytes": 1024**2, "compute_bytes": 512 * 1024**2},
                ],
            },
        }],
    })

    result = HTTPAdminMixin._resident_model_snapshot(runtime)

    assert result["loaded_model_details"] == [{
        "name": "moe-model", "backend": "llama.cpp-cuda", "placement_observed": True,
        "placement_source": "runner_memory_effective",
        "size_bytes": 33 * 1024**3, "vram_bytes": 9 * 1024**3,
        "cpu_bytes": 24 * 1024**3, "gpu_fraction": 9 / 33,
        "cpu_offload_fraction": 24 / 33, "context_length": 8192,
        "parameter_size": None, "quantization": None,
        "runner_memory_status": "measured", "runner_memory_effective_state": "observed",
        "runner_memory_effective": {
            "context_length": 8192,
            "devices": [
                {"kind": "device", "name": "CUDA0", "total_bytes": 16 * 1024**3,
                 "free_bytes": 3 * 1024**3, "model_bytes": 9 * 1024**3,
                 "context_bytes": 1024**2, "compute_bytes": 512 * 1024**2},
                {"kind": "host", "name": "CPU", "total_bytes": None,
                 "free_bytes": None, "model_bytes": 24 * 1024**3,
                 "context_bytes": 1024**2, "compute_bytes": 512 * 1024**2},
            ],
        },
        "runner_resize_capabilities": None,
    }]


def test_loaded_model_http_projection_hides_inconsistent_runner_memory() -> None:
    runtime = SimpleNamespace(loaded_model_inventory=lambda **_kwargs: {
        "backend_available": True,
        "complete": True,
        "models": [{
            "name": "moe-model", "backend": "llama.cpp-cuda", "status": "loaded",
            "placement_observed": False, "runner_memory_status": "unmeasured",
            "runner_memory_effective_state": "observed",
            "runner_memory_effective": {"context_length": 8192, "devices": []},
        }],
    })

    result = HTTPAdminMixin._resident_model_snapshot(runtime)

    row = result["loaded_model_details"][0]
    assert row["runner_memory_status"] == "unmeasured"
    assert row["runner_memory_effective_state"] == "invalid"
    assert row["runner_memory_effective"] is None


def test_loaded_model_http_projection_preserves_known_runner_resize_limits() -> None:
    runtime = SimpleNamespace(loaded_model_inventory=lambda **_kwargs: {
        "backend_available": True,
        "complete": True,
        "models": [{
            "name": "moe-model", "backend": "llama.cpp-cuda", "status": "loaded",
            "runner_resize_capabilities": {
                "in_place_context_resize": False,
                "in_place_moe_placement_resize": False,
            },
        }],
    })

    result = HTTPAdminMixin._resident_model_snapshot(runtime)

    assert result["loaded_model_details"][0]["runner_resize_capabilities"] == {
        "in_place_context_resize": False,
        "in_place_moe_placement_resize": False,
    }


def test_loaded_model_http_projection_rejects_unknown_placement_source() -> None:
    runtime = SimpleNamespace(loaded_model_inventory=lambda **_kwargs: {
        "backend_available": True,
        "complete": True,
        "models": [{
            "name": "moe-model", "backend": "llama.cpp-cuda", "status": "loaded",
            "placement_observed": True, "placement_source": ["unexpected"],
        }],
    })

    result = HTTPAdminMixin._resident_model_snapshot(runtime)

    assert result["loaded_model_details"][0]["placement_observed"] is True
    assert result["loaded_model_details"][0]["placement_source"] == "unknown"


def test_model_list_projects_only_known_inventory_metadata() -> None:
    runtime = SimpleNamespace(
        model_listing_details=lambda: [
            {"name": "installed", "installed": True, "backend": "ollama",
             "size_bytes": 4096, "context_length": 8192},
            {"name": "remote", "installed": None, "backend": "llama.cpp",
             "size_bytes": None, "context_length": None},
        ],
    )

    rows = _model_list_response(runtime)["data"]
    assert rows == [
        {"id": "installed", "object": "model", "owned_by": "ollama", "installed": True,
         "loaded": None, "size_bytes": 4096, "size_bytes_scope": "on_disk",
         "context_length": 8192, "backend": "ollama"},
        {"id": "remote", "object": "model", "owned_by": "ollama", "installed": None,
         "loaded": None, "size_bytes": None, "size_bytes_scope": "on_disk",
         "context_length": None, "backend": "llama.cpp"},
    ]


def test_ollama_listing_metadata_comes_from_same_tags_inventory() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"_execution_manifest": {}}
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.request = Mock(return_value={"models": [
        {"name": "known", "size": 4096, "details": {"context_length": 8192}},
        {"name": "unknown", "size": 0},
    ]})

    assert runtime.model_listing_details() == [
        {"name": "known", "installed": True, "backend": "ollama",
         "size_bytes": 4096, "context_length": 8192, "digest": None},
        {"name": "unknown", "installed": True, "backend": "ollama",
         "size_bytes": None, "context_length": None, "digest": None},
    ]
    runtime.request.assert_called_once_with("/api/tags", timeout=1.0)


def test_model_list_uses_only_listing_safe_optional_digest() -> None:
    runtime = SimpleNamespace(
        installed_models=lambda: ["model-a"],
        model_listing_digest=lambda _model: "a" * 64,
        model_digest=Mock(side_effect=AssertionError("do not probe execution identity")),
    )

    assert _model_list_response(runtime)["data"][0]["digest"] == "a" * 64
    runtime.model_digest.assert_not_called()


def test_installed_policy_uses_digest_from_cached_tags_inventory_only() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"_execution_manifest": {}}
    runtime._meta_cache = {
        "installed": ["listed-model"],
        "model_listing_snapshot": {
            "complete": True,
            "names": ["listed-model"],
            "models": [{"name": "listed-model", "digest": "d" * 64}],
        },
    }
    runtime._meta_cache_at = {"installed": time.monotonic()}
    runtime.model_digest = Mock(side_effect=AssertionError("must not inspect a serving model"))

    assert runtime.model_listing_digest("LISTED-MODEL") == "d" * 64
    runtime.model_digest.assert_not_called()


def test_installed_model_inventory_caches_all_listing_digests_in_one_tags_request() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"_execution_manifest": {}}
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.request = Mock(return_value={"models": [
        {"name": "first", "digest": "sha256:" + "a" * 64},
        {"name": "second", "digest": "b" * 64},
        {"name": "bad", "digest": "short"},
    ]})

    assert runtime.installed_models() == ["first", "second", "bad"]
    assert runtime.model_listing_digest("first") == "a" * 64
    assert runtime.model_listing_digest("second") == "b" * 64
    assert runtime.model_listing_digest("bad") is None
    runtime.request.assert_called_once_with("/api/tags", timeout=1.0)


def test_llama_cpp_fallback_does_not_reuse_stale_ollama_listing_digest() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"_execution_manifest": {}}
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.request = Mock(return_value={"error": "Ollama unavailable"})
    runtime.llama_cpp = SimpleNamespace(
        is_online=Mock(return_value=True),
        available_models=Mock(return_value=["shared-name"]),
    )

    assert runtime.installed_models() == ["shared-name"]
    assert runtime.model_listing_digest("shared-name") is None
    assert runtime.model_listing_details() == [
        {"name": "shared-name", "installed": None, "backend": "llama.cpp",
         "size_bytes": None, "context_length": None},
    ]


def test_source_mode_keeps_the_existing_cached_digest_path_for_model_listing() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {}
    runtime.model_digest = Mock(return_value="c" * 64)

    assert runtime.model_listing_digest("listed-model") == "c" * 64
    runtime.model_digest.assert_called_once_with("listed-model")


def test_model_listing_inventory_distinguishes_empty_from_unavailable() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.request = lambda *_args, **_kwargs: {"models": []}
    runtime._online_llama_cpp_models = lambda: None

    empty = runtime.model_listing_inventory()

    assert empty == {"complete": True, "models": []}

    runtime._meta_cache.clear()
    runtime._meta_cache_at.clear()
    runtime.request = lambda *_args, **_kwargs: {"error": "synthetic offline"}
    unavailable = runtime.model_listing_inventory()

    assert unavailable == {"complete": False, "models": []}


def test_model_listing_inventory_keeps_digest_in_the_source_snapshot() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.request = lambda *_args, **_kwargs: {
        "models": [{
            "name": "snapshot-model:latest",
            "digest": "sha256:" + "a" * 64,
            "size": 4096,
            "context_length": 8192,
        }],
    }
    runtime._online_llama_cpp_models = lambda: None

    inventory = runtime.model_listing_inventory()

    assert inventory == {
        "complete": True,
        "models": [{
            "name": "snapshot-model:latest",
            "installed": True,
            "backend": "ollama",
            "size_bytes": 4096,
            "context_length": 8192,
            "digest": "a" * 64,
        }],
    }


def test_model_listing_inventory_uses_one_snapshot_when_legacy_caches_diverge() -> None:
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"_execution_manifest": {}}
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.request = lambda *_args, **_kwargs: {
        "models": [{"name": "snapshot-model", "digest": "a" * 64, "size": 4096}],
    }
    runtime._online_llama_cpp_models = lambda: None

    assert runtime.model_listing_inventory() == {
        "complete": True,
        "models": [{
            "name": "snapshot-model", "installed": True, "backend": "ollama",
            "size_bytes": 4096, "context_length": None, "digest": "a" * 64,
        }],
    }
    runtime._meta_cache["installed"] = ["snapshot-model"]
    runtime._meta_cache["model_listing_details"] = {
        "snapshot-model": {"size_bytes": 9999, "digest": "b" * 64},
    }
    runtime._meta_cache["model_listing_digests"] = {"snapshot-model": "b" * 64}

    inventory = runtime.model_listing_inventory()

    assert inventory["models"][0]["size_bytes"] == 4096
    assert inventory["models"][0]["digest"] == "a" * 64
    assert runtime.model_listing_digest("snapshot-model") == "a" * 64


def test_tiered_model_listing_reads_optional_digest_from_inventory_tier() -> None:
    runtime = TieredOllamaRuntime.__new__(TieredOllamaRuntime)
    runtime.config = {"models": {"general": "listed-model"}, "smart_ollama": {"model": "other-model"}}
    runtime.policy = SimpleNamespace(tier_for=lambda _model: "fast")
    reader = Mock(return_value="b" * 64)
    runtime.fast = SimpleNamespace(model_listing_digest=reader)
    runtime.smart = SimpleNamespace(model_listing_digest=Mock(side_effect=AssertionError()))

    assert runtime.model_listing_digest("listed-model") == "b" * 64
    reader.assert_called_once_with("listed-model")
    runtime.smart.model_listing_digest.assert_not_called()


def test_basalt_api_list_and_resident_projection_preserve_native_identity():
    runtime = SimpleNamespace(
        model_listing_details=lambda: [{"name": "basalt:qwen4", "backend": "basalt-cuda", "installed": True,
                                        "size_bytes": 1234, "context_length": 32768}],
        loaded_model_inventory=lambda **_kwargs: {"backend_available": True, "complete": True,
            "models": [{"name": "basalt:qwen4", "backend": "basalt-cuda", "status": "loaded",
                        "placement_observed": False, "placement_source": "basalt_native_plan",
                        "context_length": 32768}]},
    )
    listing = _model_list_response(runtime)["data"][0]
    assert listing["owned_by"] == "basalt" and listing["backend"] == "basalt-cuda"
    resident = HTTPAdminMixin._resident_model_snapshot(runtime)["loaded_model_details"][0]
    assert resident["backend"] == "basalt-cuda" and resident["context_length"] == 32768
    assert resident["placement_observed"] is False and resident["vram_bytes"] is None


def test_native_basalt_plan_projection_exposes_only_safe_estimates():
    from types import SimpleNamespace
    row = {"name":"basalt:qwen4", "served_model":"Qwen4-35B-A3B", "backend":"basalt-cuda",
           "status":"loaded", "placement_observed":False, "context_length":32768,
           "native_plan":{"spec":8,"memory":{"context":32768,"kv":"int8",
                "cards":[{"used":12*1024**3,"path":"private"}],
                "host":{"expert_bytes":8*1024**3,"pinned":123,"private":"secret"}},
                "path":"secret"}}
    runtime=SimpleNamespace(loaded_model_inventory=lambda **kw:{"backend_available":True,"complete":True,"models":[row]})
    projected=HTTPAdminMixin._resident_model_snapshot(runtime)["loaded_model_details"][0]
    assert projected["served_model"] == "Qwen4-35B-A3B" and projected["status"] == "loaded"
    assert projected["native_plan_settings"] == {"kv":"int8","spec":8,"gpu_planned_bytes":12*1024**3,"host_expert_planned_bytes":8*1024**3}
    assert projected["placement_observed"] is False and projected["vram_bytes"] is None and projected["cpu_bytes"] is None
    assert "secret" not in str(projected) and "private" not in str(projected) and "native_plan" not in projected
    row["native_plan"]["memory"]["context"] = 4096
    projected=HTTPAdminMixin._resident_model_snapshot(runtime)["loaded_model_details"][0]
    assert "native_plan_settings" not in projected


def _resident_general_fixture(*, model="basalt:fixture", tasks=True, digest="a" * 64, inventory=None):
    rows = [{"name": "basalt:fixture", "model": "basalt:fixture", "backend": "basalt-cuda",
             "status": "loaded", "context_length": 32768, "served_model": "native-fixture",
             "identity_verified": digest is not None, "digest": digest}]
    router = SimpleNamespace(supports=Mock(return_value=True), model_digest=Mock(return_value=digest),
                             execution_identity=Mock(side_effect=AssertionError("do not re-probe identity")),
                             inventory=Mock(side_effect=AssertionError("use selected role snapshot")),
                             resident_role_inventory=Mock(return_value=inventory if inventory is not None else {"complete": True, "models": rows}),
                             prepare=Mock(side_effect=AssertionError("read-only projection must not load")))
    cfg = {"models": {"general": model}, "features": {"tasks": tasks, "local_models": True},
           "ollama": {"enabled": False}, "llama_cpp": {"mode": "off"},
           "_hardware": {"basalt": {"compatible": True, "candidate": {"pack": "fixture"}}},
           "basalt": {"enabled": True, "models": {model: {"pack": "fixture.basalt", "alias": "fixture-native",
                                                           "executable": "fixture.exe", "python": "fixture-python.exe"}}}}
    runtime = SimpleNamespace(basalt=router, loaded_model_inventory=Mock(side_effect=AssertionError("do not query broad inventory")))
    return SimpleNamespace(config=cfg, runtime=runtime, scheduler=SimpleNamespace(
        submit_resident_basalt=Mock(side_effect=AssertionError("read-only projection must not dispatch")))), router


def test_general_resident_projection_requires_exact_owned_warm_identity() -> None:
    from local_ai_hub.resident_model_projection import resident_general_route
    app, router = _resident_general_fixture()
    result = resident_general_route(app)
    route = result["role_projection"]
    assert route["version"] == 1 and route["role"] == "general"
    assert route["configured_model"] == "basalt:fixture" and route["text_model_tasks"] is True
    assert route["eligible"] is True and route["reason"] == "resident_available"
    assert route["resident_only_dispatch"] is True
    assert route["model"] == {"id": "basalt:fixture", "backend": "basalt-cuda",
                              "context_length": 32768, "installed": True, "owned_by": "basalt",
                              "status": "loaded", "identity_verified": True, "digest": "a" * 64}
    router.resident_role_inventory.assert_called_once_with("basalt:fixture")
    router.inventory.assert_not_called()
    router.model_digest.assert_not_called()
    router.execution_identity.assert_not_called()
    router.prepare.assert_not_called()
    app.runtime.loaded_model_inventory.assert_not_called()


def test_general_resident_projection_refuses_cold_mismatch_and_unverified_identity() -> None:
    from local_ai_hub.resident_model_projection import resident_general_route
    cases = [
      (dict(inventory={"complete": True, "models": []}), "resident_not_loaded"),
      (dict(inventory={"complete": False, "models": []}), "resident_inventory_incomplete"),
      (dict(inventory={"complete": True, "models": [{"name": "basalt:other", "model": "basalt:other",
             "backend": "basalt-cuda", "status": "loaded", "context_length": 32768}]}), "resident_mismatch"),
      (dict(digest=None), "identity_unverified"),
      (dict(tasks=False), "text_model_tasks_disabled"),
    ]
    for kwargs, reason in cases:
        app, router = _resident_general_fixture(**kwargs)
        route = resident_general_route(app)["role_projection"]
        assert route["eligible"] is False and route["reason"] == reason
        assert route["model"] is None
        router.prepare.assert_not_called()
        app.runtime.loaded_model_inventory.assert_not_called()


def test_optional_general_role_http_keeps_ordinary_inventory_contract(monkeypatch):
    from local_ai_hub import http_server
    app, _ = _resident_general_fixture()
    monkeypatch.setattr(http_server, "APP", app)
    ordinary = {"success": True, "loaded_models_available": True, "loaded_model_details": []}
    handler = SimpleNamespace(_send=Mock(), _resident_model_snapshot=Mock(return_value=ordinary))
    assert HTTPAdminMixin._handle_admin_get(handler, "/api/models/resident", {})
    handler._send.assert_called_once_with(200, ordinary)
    handler._send.reset_mock()
    assert HTTPAdminMixin._handle_admin_get(handler, "/api/models/resident", {"role": ["general"]})
    status, body = handler._send.call_args.args
    assert status == 200 and body["role_projection"]["eligible"] is True
    assert handler._resident_model_snapshot.call_count == 1


def test_general_projection_does_not_advertise_missing_resident_dispatcher():
    from local_ai_hub.resident_model_projection import resident_general_route
    app, router = _resident_general_fixture()
    app.scheduler = None
    route = resident_general_route(app)["role_projection"]
    assert route["resident_only_dispatch"] is False
    assert route["eligible"] is False and route["reason"] == "resident_dispatch_unavailable"
    router.inventory.assert_not_called()
    router.resident_role_inventory.assert_not_called()


def test_native_resident_status_separates_artifact_identity_from_observed_occupancy():
    row = {"name": "basalt:fixture", "backend": "basalt-cuda", "status": "loaded",
           "context_length": 32768, "placement_observed": False}
    for incoming, expected in (
        ({"identity_verified": True, "digest": "a" * 64}, True),
        ({"identity_verified": False, "digest": None}, False),
        ({}, None),
        ({"identity_verified": "true", "digest": "a" * 64}, None),
        ({"identity_verified": True, "digest": "not-a-verified-digest"}, None),
        ({"identity_verified": True, "digest": None}, None),
    ):
        runtime = SimpleNamespace(loaded_model_inventory=Mock(return_value={
            "backend_available": True, "complete": True, "models": [{**row, **incoming}],
        }))
        snapshot = HTTPAdminMixin._resident_model_snapshot(runtime)
        runtime.loaded_model_inventory.assert_called_once()
        assert snapshot["loaded_models_available"] is True
        assert snapshot["loaded_model_inventory_partial"] is False
        item = snapshot["loaded_model_details"][0]
        assert item["status"] == "loaded" and item["identity_verified"] is expected
        assert item["placement_observed"] is False and item["vram_bytes"] is None
        assert "digest" not in item and "not-a-verified-digest" not in str(item)
    runtime = SimpleNamespace(loaded_model_inventory=Mock(return_value={
        "backend_available": True, "complete": True,
        "models": [{**row, "backend": "llama.cpp-cuda", "identity_verified": True, "digest": "a" * 64}],
    }))
    ordinary = HTTPAdminMixin._resident_model_snapshot(runtime)["loaded_model_details"][0]
    assert "identity_verified" not in ordinary
    runtime.loaded_model_inventory.assert_called_once()
