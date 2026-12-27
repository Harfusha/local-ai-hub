"""Explicit experimental Fast text preference never replaces ordinary model roles."""
from __future__ import annotations

from types import SimpleNamespace
import pytest

from local_ai_hub.basalt_profiles import MINICPM_MODEL, MINICPM_PROFILE
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.router import ModelRouter
from test_generation_execution_policy import MODEL, _service
from test_minicpm_predispatch import _configure_mini


HEAVY = "fixture-heavy"
ARGS = {"task": "Fix the parser function", "task_type": "code", "complexity": "fast", "max_tokens": 64}


def _routed_service(tmp_path, *, opted_in=True, context=32768, mapped=True):
    service, runtime, scheduler = _service(tmp_path)
    _configure_mini(service, runtime, context=context)
    route = runtime.basalt.route_for_model(MINICPM_MODEL)
    route.allow_tools = route.allow_images = False
    service.config["models"].update(fast_code=MODEL, heavy_code=HEAVY, general=HEAVY, reasoning=HEAVY)
    service.config["routing"] = {"fast_plain_text_model": MINICPM_MODEL} if opted_in else {}
    if mapped:
        service.config["resilience"].update(model_fallbacks={MINICPM_MODEL: [MODEL]}, max_model_fallbacks=1)
    service.router = ModelRouter(service.config)
    service.model_policy = ModelExecutionPolicy(service.config)
    return service, runtime, scheduler


def test_opted_in_fast_plain_delegate_selects_one_exact_model_before_cache(tmp_path):
    service, runtime, scheduler = _routed_service(tmp_path)
    result = service.delegate(dict(ARGS))
    assert result["success"], result
    assert result["model"] == MINICPM_MODEL and result["requested_model"] == MINICPM_MODEL
    assert result["route"]["original_model"] == MODEL
    assert result["route"]["fast_plain_text_model"] == MINICPM_MODEL
    assert service.config["models"]["fast_code"] == MODEL
    assert service.config["models"]["heavy_code"] == HEAVY
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert runtime.calls[0]["payload"]["model"] == MINICPM_MODEL
    assert runtime.calls[0]["payload"]["think"] is False
    # Second identical request is a normal exact-cache lookup, not a second model call.
    repeated = service.delegate(dict(ARGS))
    assert repeated["model"] == MINICPM_MODEL and repeated["cache_hit"] is True
    assert len(runtime.calls) == 1


@pytest.mark.parametrize("changes,expected", [
    ({"format": "json"}, MODEL),
    ({"json_schema": {"type": "object"}}, MODEL),
    ({"complexity": "heavy"}, MODEL),  # preserve current direct-role identity; never experimental
    ({"task_type": "review"}, HEAVY),
    ({"model": MODEL}, MODEL),
    ({"operation": "review"}, MODEL),
    ({"max_tokens": None}, MODEL),
])
def test_fast_preference_does_not_change_structured_complex_explicit_or_unbounded_requests(tmp_path, changes, expected):
    service, runtime, scheduler = _routed_service(tmp_path)
    runtime.behavior = lambda **_: {**runtime.completed(), "response": '{"ok":true}'}
    args = {**ARGS, **changes}
    if changes.get("max_tokens", 64) is None:
        args.pop("max_tokens")
    result = service.delegate(args)
    assert result["success"], result
    assert result["model"] == expected
    assert "fast_plain_text_model" not in result["route"]
    assert len(runtime.calls) == len(scheduler.calls) == 1
    assert runtime.calls[0]["payload"]["model"] == expected


@pytest.mark.parametrize("opted_in,mapped,context", [(False, True, 32768), (True, False, 32768), (True, True, 131072)])
def test_fast_preference_needs_explicit_option_exact_mapping_and_qualified_context(tmp_path, opted_in, mapped, context):
    service, runtime, _ = _routed_service(tmp_path, opted_in=opted_in, mapped=mapped, context=context)
    result = service.delegate(dict(ARGS))
    assert result["success"] and result["model"] == MODEL
    assert runtime.calls[0]["payload"]["model"] == MODEL


def test_fast_preference_preserves_actual_laya_unchanged_decision(tmp_path):
    service, runtime, _ = _routed_service(tmp_path)
    def unchanged(*args, decision_receipt=None, **kwargs):
        assert decision_receipt is not None
        decision_receipt["observed"] = True
        return None
    service._request_laya_model_route = unchanged
    result = service.delegate(dict(ARGS))
    assert result["success"] and result["model"] == MODEL
    assert runtime.calls[0]["payload"]["model"] == MODEL


def test_fast_preference_preserves_project_override_or_unresolved_project(tmp_path):
    service, runtime, _ = _routed_service(tmp_path)
    from local_ai_hub.project_config import ProjectSettings
    project = SimpleNamespace(settings=ProjectSettings(model_profile="high"),
                              resolution=SimpleNamespace(active_sources=("defaults", "project"), error_codes=()))
    service._resolve_local_task_project = lambda root: (project, "digest", "ns", "revision")
    result = service.delegate({**ARGS, "root": str(tmp_path)})
    assert result["success"] and result["model"] == MODEL
    assert runtime.calls[0]["payload"]["model"] == MODEL
    service._resolve_local_task_project = lambda root: (None, "", "", "")
    result = service.delegate({**ARGS, "root": str(tmp_path)})
    assert result["success"] and result["model"] == MODEL


def test_fast_preference_accepts_defaults_only_project_without_extra_reads(tmp_path):
    service, runtime, _ = _routed_service(tmp_path)
    from local_ai_hub.project_config import ProjectSettings
    project = SimpleNamespace(settings=ProjectSettings(),
                              resolution=SimpleNamespace(active_sources=("defaults",), error_codes=()))
    service._resolve_local_task_project = lambda root: (project, "digest", "ns", "revision")
    result = service.delegate({**ARGS, "root": str(tmp_path)})
    assert result["success"] and result["model"] == MINICPM_MODEL
    assert runtime.calls[0]["payload"]["model"] == MINICPM_MODEL


def test_fast_preference_declines_unknown_route_and_full_prompt_unfit(tmp_path):
    service, runtime, _ = _routed_service(tmp_path)
    saved_lookup = runtime.basalt.route_for_model
    runtime.basalt.route_for_model = lambda model: None
    result = service.delegate(dict(ARGS))
    assert result["success"] and result["model"] == MODEL
    runtime.basalt.route_for_model = saved_lookup
    service.config["model_execution"]["fast"] = {
        "context_tokens": 32768, "large_context_tokens": 32768, "max_context_tokens": 32768,
        "max_prompt_tokens": 30000,
    }
    service.model_policy = ModelExecutionPolicy(service.config)
    service.vram_balancer = SimpleNamespace(status=lambda **_: {"available": True, "vram_available_mb": 15000})
    # Explicit model selection precheck does not claim cold 32K fitness from
    # unknown headroom. The real ordinary route may still fit with fresh telemetry.
    context = "evidence " * 7000
    result = service.delegate({**ARGS, "context": context})
    assert result["success"], result
    assert result["model"] == MODEL
    assert runtime.calls[-1]["payload"]["model"] == MODEL
    assert context in runtime.calls[-1]["payload"]["prompt"]


def test_optional_config_accepts_only_exact_native_candidate_or_empty():
    from local_ai_hub.config import validate_config, ConfigError
    base = {"local_ai_hub": {"config_schema_version": 1}}
    for candidate in ("", MINICPM_MODEL):
        validate_config({**base, "routing": {"fast_plain_text_model": candidate}})
    for candidate in (False, "some-model", " " + MINICPM_MODEL):
        with pytest.raises(ConfigError, match="routing.fast_plain_text_model"):
            validate_config({**base, "routing": {"fast_plain_text_model": candidate}})


@pytest.mark.parametrize("suggestion,expected_model,returned", [
    ("fast", "fast-model", None), ("smart", "smart-model", "smart"),
])
def test_actual_laya_receipt_records_accepted_unchanged_or_changed_identity(tmp_path, suggestion, expected_model, returned):
    from test_laya_request_scope_entrypoints import _direct_delegate_service
    service = _direct_delegate_service(tmp_path)
    service.router.model_for_role = lambda role: {
        "fast_code": "fast-model", "heavy_code": "smart-model", "general": "general-model",
    }[role]
    service._available_laya_model_route_options = lambda *a, **kw: {"fast", "smart"}
    service.evaluate_laya_advisory = lambda *a, **kw: suggestion
    route = {"task_type": "code", "complexity": "fast", "model": "fast-model"}
    receipt = {}
    actual = service._request_laya_model_route(
        {"root": str(tmp_path), "evidence_ids": ["ev-direct"]}, route, "task", "context",
        decision_receipt=receipt,
    )
    assert actual == returned and route["model"] == expected_model
    assert receipt == {"observed": True}


def test_fast_preference_respects_resident_first_without_another_status_probe(tmp_path):
    service, runtime, scheduler = _routed_service(tmp_path)
    service.config["routing"]["prefer_resident_model"] = True
    statuses = []
    scheduler.status = lambda: statuses.append(True) or {"active_model": MODEL}
    result = service.delegate(dict(ARGS))
    assert result["success"] and result["model"] == MODEL
    assert runtime.calls[0]["payload"]["model"] == MODEL
    assert len(statuses) == 1
