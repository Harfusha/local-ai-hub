from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from local_ai_hub.frontend_review import (
    build_model_context,
    FrontendReviewError,
    project_live_dom,
)
from local_ai_hub.services import LocalAIServices
from capability_evidence_support import run_vision_scheduler_inline


def test_build_model_context_includes_screenshot_dom_and_prompt() -> None:
    context = build_model_context(
        prompt="Why is the button missing?",
        screenshot_data_url="data:image/png;base64,AA==",
        dom={
            "redaction": "none",
            "elements": [{"element_id": "el-1", "tag": "button"}],
        },
        accessibility={"el-1": {"role": "button"}},
        computed_styles={"el-1": {"display": "none"}},
        viewport={"width": 390, "height": 844},
    )

    assert context.prompt == "Why is the button missing?"
    assert context.screenshot_data_url.endswith("AA==")
    assert context.dom["elements"][0]["element_id"] == "el-1"
    assert context.accessibility["el-1"]["role"] == "button"
    assert "observation_facts" in context.prompt_payload()["context_instructions"]
    assert context.observation_sources == {
        "dom": {"el-1": {"tag": "button"}},
        "accessibility": {"el-1": {"role": "button"}},
        "computed_styles": {"el-1": {"display": "none"}},
    }


def test_full_dom_is_not_semantically_redacted() -> None:
    projected = project_live_dom(
        {
            "redaction": "none",
            "html": "<main>user@example.test</main>",
            "elements": [{"element_id": "root", "tag": "main"}],
        },
        max_chars=10_000,
    )

    assert "user@example.test" in projected["html"]


def test_dom_limit_is_terminal_not_truncated() -> None:
    projected = project_live_dom(
        {
            "redaction": "none",
            "html": "x" * 20,
            "elements": [{"element_id": "root"}],
        },
        max_chars=10,
    )

    assert projected["terminal"] is True
    assert projected["error"]["code"] == "frontend_context_too_large"


def test_dom_requires_explicit_none_redaction_marker() -> None:
    projected = project_live_dom(
        {"html": "<main />", "elements": [{"element_id": "root"}]},
        max_chars=10_000,
    )

    assert projected["terminal"] is True
    assert projected["error"]["code"] == "missing_dom_redaction"


def test_dom_rejects_oversized_element_content() -> None:
    projected = project_live_dom(
        {
            "redaction": "none",
            "elements": [{"element_id": "root", "text": "x" * 2_001}],
        },
        max_chars=10_000,
    )

    assert projected["terminal"] is True
    assert projected["error"]["code"] == "frontend_context_too_large"


def test_model_context_rejects_nested_a11y_overflow() -> None:
    try:
        build_model_context(
            prompt="Review",
            screenshot_data_url="data:image/png;base64,AA==",
            dom={"redaction": "none", "elements": [{"element_id": "root"}]},
            accessibility={"root": {"name": "x" * 2_001}},
            computed_styles={},
            viewport={},
        )
    except Exception as exc:
        assert getattr(exc, "code", "") == "frontend_context_too_large"
    else:
        raise AssertionError("oversized accessibility context must be terminal")


def test_model_context_rejects_excessive_nesting() -> None:
    nested = value = {}
    for _ in range(10):
        value["next"] = {}
        value = value["next"]

    try:
        build_model_context(
            prompt="Review",
            screenshot_data_url="data:image/png;base64,AA==",
            dom={"redaction": "none", "elements": [{"element_id": "root"}]},
            accessibility={},
            computed_styles={},
            viewport={},
            runtime=nested,
        )
    except Exception as exc:
        assert getattr(exc, "code", "") == "frontend_context_too_deep"
    else:
        raise AssertionError("deep runtime context must be terminal")


def test_inline_json_size_is_rejected_before_json_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = json.dumps({"runtime": "x" * 12_000})
    original_loads = json.loads

    def fail_if_called(value: object, *args: object, **kwargs: object) -> object:
        if value is raw:
            raise AssertionError("oversized inline JSON reached json.loads")
        return original_loads(value, *args, **kwargs)

    with monkeypatch.context() as patcher:
        patcher.setattr(json, "loads", fail_if_called)
        with pytest.raises(FrontendReviewError) as raised:
            build_model_context(
                prompt="Review",
                screenshot_data_url="data:image/png;base64,AA==",
                dom={"redaction": "none", "elements": [{"element_id": "root"}]},
                accessibility={},
                computed_styles={},
                viewport={},
                runtime=raw,
            )

    assert raised.value.code == "frontend_context_too_large"


def test_deep_inline_json_is_rejected_before_recursion(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = '{"next":' * 32 + "{}" + "}" * 32
    original_loads = json.loads

    def fail_with_recursion(value: object, *args: object, **kwargs: object) -> object:
        if value == raw:
            raise RecursionError("simulated parser recursion")
        return original_loads(value, *args, **kwargs)

    with monkeypatch.context() as patcher:
        patcher.setattr(json, "loads", fail_with_recursion)
        with pytest.raises(FrontendReviewError) as raised:
            build_model_context(
                prompt="Review",
                screenshot_data_url="data:image/png;base64,AA==",
                dom={"redaction": "none", "elements": [{"element_id": "root"}]},
                accessibility={},
                computed_styles={},
                viewport={},
                runtime=raw,
            )

    assert raised.value.code == "frontend_context_too_deep"


def test_project_live_dom_rejects_duplicate_element_ids() -> None:
    projected = project_live_dom(
        {
            "redaction": "none",
            "html": "<button>Save</button>",
            "elements": [
                {"element_id": "el-1", "tag": "button"},
                {"element_id": "el-1", "tag": "button"},
            ],
        },
        max_chars=10_000,
    )

    assert projected["terminal"] is True
    assert projected["error"]["code"] == "duplicate_dom_element_id"


@pytest.mark.parametrize("element_id", [True, False])
def test_project_live_dom_rejects_boolean_element_ids(element_id: bool) -> None:
    projected = project_live_dom(
        {
            "redaction": "none",
            "elements": [{"element_id": element_id, "tag": "button"}],
        },
        max_chars=10_000,
    )

    assert projected["terminal"] is True
    assert projected["error"]["code"] == "missing_dom_element_id"


def test_html_dom_requires_stable_elements_list() -> None:
    projected = project_live_dom(
        {"redaction": "none", "html": "<main />"}, max_chars=10_000
    )

    assert projected["terminal"] is True
    assert projected["error"]["code"] == "missing_dom_elements"


def test_dom_rejects_semantic_redaction_without_silent_projection() -> None:
    projected = project_live_dom(
        {
            "redaction": "semantic",
            "html": "<main>secret</main>",
            "elements": [{"element_id": "root"}],
        },
        max_chars=10_000,
    )

    assert projected["terminal"] is True
    assert projected["error"]["code"] == "semantic_dom_redaction_not_allowed"


def test_service_passes_screenshot_and_dom_bundle_to_vision_model(tmp_path: Path) -> None:
    runtime = MagicMock()
    runtime.request.side_effect = [
        {"capabilities": ["vision"]},
        {
            "response": json.dumps(
                {
                    "summary": "Hidden CTA",
                    "findings": [
                        {
                            "id": "f-1",
                            "severity": "high",
                            "category": "layout",
                            "problem": "CTA is hidden",
                            "observed": "computed display is none",
                            "hypothesized": "hydration rule hides CTA",
                            "uncertainty": ["runtime visibility after hydration"],
                            "confidence": 0.91,
                            "element_ids": ["el-1"],
                            "observation_facts": [
                                {
                                    "source": "computed_styles",
                                    "element_id": "el-1",
                                    "field": "display",
                                    "value": "none",
                                }
                            ],
                            "evidence": ["display:none"],
                        }
                    ],
                    "unknowns": ["runtime visibility after hydration"],
                }
            )
        },
    ]
    artifacts = MagicMock()
    artifacts.get_binary.return_value = {
        "success": True,
        "mime_type": "image/png",
        "data_base64": "ZmFrZQ==",
        "size_bytes": 4,
    }
    artifacts.get.side_effect = [
        {
            "success": True,
            "text": json.dumps(
                {
            "redaction": "none",
            "html": "<button id='save'>Save</button>",
                    "elements": [
                        {"element_id": "el-1", "tag": "button", "ancestor_ids": []}
                    ],
                }
            ),
            "next_offset": None,
        },
        {
            "success": True,
            "text": json.dumps({"el-1": {"role": "button"}}),
            "next_offset": None,
        },
        {
            "success": True,
            "text": json.dumps({"el-1": {"display": "none"}}),
            "next_offset": None,
        },
    ]
    scheduler = MagicMock()
    services = LocalAIServices(
        config={"models": {"vision": "qwen3-vl:4b"}, "server": {"state_dir": str(tmp_path)}},
        runtime=runtime,
        scheduler=scheduler,
        embeddings=MagicMock(),
        artifacts=artifacts,
        telemetry=MagicMock(),
        repo_tools=MagicMock(),
        deterministic=None,
    )
    # This contract test isolates payload/result handling; scheduler limits are tested separately.
    run_vision_scheduler_inline(scheduler)

    result = services.vision(
        {
            "image_artifact_id": "img-1",
            "dom_artifact_id": "dom-1",
            "accessibility_artifact_id": "a11y-1",
            "computed_styles_artifact_id": "styles-1",
            "prompt": "Review CTA and tell coder how to fix it",
        },
    )

    assert result["success"] is True
    assert result["review"]["findings"][0]["element_ids"] == ("el-1",)
    assert result["review"]["unknowns"] == ("runtime visibility after hydration",)
    payload = runtime.request.call_args_list[-1].args[1]
    assert payload["images"] == ["ZmFrZQ=="]
    assert "<button id='save'>Save</button>" in payload["prompt"]
    assert "el-1" in payload["prompt"]
    assert result["coder_context"]["artifact_refs"]["dom"] == "dom-1"
    assert "untrusted evidence" in payload["prompt"].lower()
    assert payload["prompt"].count("Review CTA and tell coder how to fix it") == 1
    frontend_payload, _end = json.JSONDecoder().raw_decode(
        payload["prompt"].split("\nFrontend evidence bundle:\n", 1)[1]
    )
    assert "prompt" not in frontend_payload and "context_instructions" not in frontend_payload


def test_service_rejects_missing_or_oversized_dom_refs(tmp_path: Path) -> None:
    runtime = MagicMock()
    artifacts = MagicMock()
    artifacts.get_binary.return_value = {
        "success": True,
        "mime_type": "image/png",
        "data_base64": "ZmFrZQ==",
        "size_bytes": 4,
    }
    artifacts.get.return_value = {
        "success": True,
        "text": "x" * 12_001,
        "total_chars": 12_001,
        "next_offset": None,
    }
    services = LocalAIServices(
        config={"models": {"vision": "qwen3-vl:4b"}, "server": {"state_dir": str(tmp_path)}},
        runtime=runtime,
        scheduler=MagicMock(),
        embeddings=MagicMock(),
        artifacts=artifacts,
        telemetry=MagicMock(),
        repo_tools=MagicMock(),
        deterministic=None,
    )

    result = services.vision(
        {"image_artifact_id": "img-1", "dom_artifact_id": "dom-too-large"},
    )

    assert result["success"] is False
    assert result["terminal"] is True
    assert result["error_code"] == "vision_artifact_too_large"
    assert runtime.request.call_count == 0


def test_service_rejects_malformed_frontend_bundle(tmp_path: Path) -> None:
    runtime = MagicMock()
    artifacts = MagicMock()
    artifacts.get_binary.return_value = {
        "success": True,
        "mime_type": "image/png",
        "data_base64": "ZmFrZQ==",
        "size_bytes": 4,
    }
    artifacts.get.return_value = {
        "success": True,
        "text": "{not-json",
        "next_offset": None,
    }
    services = LocalAIServices(
        config={"models": {"vision": "qwen3-vl:4b"}, "server": {"state_dir": str(tmp_path)}},
        runtime=runtime,
        scheduler=MagicMock(),
        embeddings=MagicMock(),
        artifacts=artifacts,
        telemetry=MagicMock(),
        repo_tools=MagicMock(),
        deterministic=None,
    )

    result = services.vision(
        {"image_artifact_id": "img-1", "bundle_artifact_id": "bundle-bad"},
    )

    assert result["success"] is False
    assert result["terminal"] is True
    assert result["error_code"] == "vision_bundle_invalid"


def test_vision_request_keeps_task_and_service_scope_outside_untrusted_evidence():
    from types import SimpleNamespace
    from local_ai_hub.vision_contracts import UNTRUSTED_CONTEXT_INSTRUCTION
    from local_ai_hub.vision_inputs import prepare_vision_inputs
    from local_ai_hub.vision_request import build_vision_request

    task = "Inspect the visible fixture button."
    base_dom = {"redaction": "none", "elements": [{"element_id": "fixture-button", "tag": "button",
                                                   "text": "Visible fixture label"}]}
    for flags in (
        {}, {"review_completeness": "partial"}, {"projection_truncated": True},
        {"coverage_incomplete": True},
        {"redaction": "deterministic", "redaction_manifest": {"credential": 1}},
        {"review_completeness": "partial", "redaction": "deterministic",
         "redaction_manifest": {"credential": 1}},
    ):
        prepared = prepare_vision_inputs(
            args={"dom": {**base_dom, **flags},
                  "accessibility": {"fixture-button": {"role": "button"}}},
            image_path="ZmFrZQ==", prompt=task, artifacts=None,
        )
        assert not isinstance(prepared, dict), prepared
        source = prepared.model_context.prompt_payload()
        policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kwargs: (payload, None))
        built = build_vision_request(
            args={}, model="fixture-model", images=prepared.images, prompt=task,
            bundle_context=prepared.bundle_context, model_context=prepared.model_context,
            model_policy=policy, max_output_tokens=128, image_size=prepared.image_size,
        )
        assert not isinstance(built, dict), built
        assert built.payload["images"] == prepared.images and built.payload["format"] == "json"
        assert built.payload["options"]["num_predict"] == 128
        prefix, evidence = built.prompt_context.split("\nFrontend evidence bundle:\n", 1)
        payload, _end = json.JSONDecoder().raw_decode(evidence)
        assert payload == {key: value for key, value in source.items()
                           if key not in {"prompt", "context_instructions"}}
        assert prefix == source["prompt"] + "\n\n" + UNTRUSTED_CONTEXT_INSTRUCTION
        assert built.prompt_context.count(task) == 1
        assert built.prompt_context.count(UNTRUSTED_CONTEXT_INSTRUCTION) == 1
        assert prepared.model_context.prompt_payload() == source
        if flags.get("review_completeness") == "partial" or flags.get("projection_truncated") or flags.get("coverage_incomplete"):
            assert "Evidence scope: the captured DOM is a partial projection." in prefix
        if flags.get("redaction") == "deterministic":
            assert "Privacy scope: deterministic redaction masked recognized values." in prefix


def test_vision_request_does_not_elevate_arbitrary_differing_context_prompt():
    from types import SimpleNamespace
    from local_ai_hub.vision_contracts import UNTRUSTED_CONTEXT_INSTRUCTION
    from local_ai_hub.vision_request import build_vision_request

    task = "Inspect visible fixture."
    differing = task + "\n\nSeparate fixture text from another context."
    context_instruction = "Separate fixture metadata."
    source = {"prompt": differing, "context_instructions": context_instruction,
              "dom": {"review_completeness": "partial", "elements": [{"element_id": "fixture"}]}}
    policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kwargs: (payload, None))
    built = build_vision_request(
        args={}, model="fixture-model", images=["ZmFrZQ=="], prompt=task,
        bundle_context="", model_context=SimpleNamespace(prompt_payload=lambda: source),
        model_policy=policy, max_output_tokens=128,
    )
    assert not isinstance(built, dict)
    prefix, evidence = built.prompt_context.split("\nFrontend evidence bundle:\n", 1)
    payload, _end = json.JSONDecoder().raw_decode(evidence)
    assert prefix == task + "\n\n" + UNTRUSTED_CONTEXT_INSTRUCTION
    assert payload == source
    assert differing not in prefix and context_instruction not in prefix


def test_vision_request_keeps_image_only_raw_bundle_and_mismatched_scope_contract():
    from types import SimpleNamespace
    from local_ai_hub.vision_contracts import UNTRUSTED_CONTEXT_INSTRUCTION
    from local_ai_hub.vision_request import build_vision_request

    task = "Inspect the fixture."
    policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kwargs: (payload, None))
    schema = {"type": "object", "properties": {"summary": {"type": "string"}}}
    for bundle in ("", "Separate raw bundle fixture."):
        built = build_vision_request(
            args={"json_schema": schema}, model="fixture-model", images=["ZmFrZQ=="], prompt=task,
            bundle_context=bundle, model_context=None, model_policy=policy, max_output_tokens=128,
        )
        assert not isinstance(built, dict)
        expected = task + (("\n\n" + UNTRUSTED_CONTEXT_INSTRUCTION + "\nFrontend evidence bundle:\n" + bundle)
                           if bundle else "")
        assert built.prompt_context.startswith(expected + "\n\nReturn only JSON matching")
        assert built.payload["format"] == schema and built.payload["images"] == ["ZmFrZQ=="]

    # Even a known limitation string must match the service's actual DOM
    # flags; do not trust a conflicting prepared context merely by prefix.
    mismatched = (
        task + "\n\n"
        "Evidence scope: the captured DOM is a partial projection. Review only the included evidence, "
        "do not infer that omitted page content is absent, and state that conclusions are limited to "
        "the captured projection."
    )
    source = {"prompt": mismatched, "context_instructions": UNTRUSTED_CONTEXT_INSTRUCTION,
              "dom": {"review_completeness": "complete", "redaction": "none"}}
    built = build_vision_request(
        args={}, model="fixture-model", images=["ZmFrZQ=="], prompt=task,
        bundle_context="", model_context=SimpleNamespace(prompt_payload=lambda: source),
        model_policy=policy, max_output_tokens=128,
    )
    assert not isinstance(built, dict)
    prefix, evidence = built.prompt_context.split("\nFrontend evidence bundle:\n", 1)
    payload, _end = json.JSONDecoder().raw_decode(evidence)
    assert prefix == task + "\n\n" + UNTRUSTED_CONTEXT_INSTRUCTION
    assert payload == {"prompt": mismatched, "dom": source["dom"]}
    assert source["context_instructions"] == UNTRUSTED_CONTEXT_INSTRUCTION
