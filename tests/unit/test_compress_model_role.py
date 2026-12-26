from __future__ import annotations

from typing import Any

from local_ai_hub.services import LocalAIServices


class _Artifacts:
    @staticmethod
    def compact(result: dict[str, Any], *, kind: str) -> dict[str, Any]:
        assert kind == "compress"
        return result


def _service() -> LocalAIServices:
    service = object.__new__(LocalAIServices)
    service.config = {
        "models": {
            "general": "qwen3.5:9b-nvfp4",
            "fast_code": "qwen3.5:4b-nvfp4",
        },
        "deterministic": {"compression": False},
        "token_saving": {"compression_chunk_tokens": 4096},
    }
    service.deterministic = None
    service.artifacts = _Artifacts()
    service.generated_models = []

    def generate(model: str, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        service.generated_models.append(model)
        return {"success": True, "text": "summary"}

    service._generate = generate
    return service


def test_compress_fast_code_role_uses_configured_fast_model() -> None:
    service = _service()

    result = service.compress({"text": "repository search findings", "model_role": "fast_code"})

    assert result["success"] is True
    assert result["model"] == "qwen3.5:4b-nvfp4"
    assert service.generated_models == ["qwen3.5:4b-nvfp4"]


def test_compress_uses_primary_with_distinct_legacy_roles() -> None:
    service = _service()
    service.config["models"]["primary"] = "primary"
    result = service.compress({"text": "repository search findings"})
    assert result["success"] is True
    assert service.generated_models == ["primary"]


def test_compress_explicit_general_preserves_override() -> None:
    service = _service()
    service.config["models"]["primary"] = "primary"
    result = service.compress({"text": "repository search findings", "model_role": "general"})
    assert result["success"] is True
    assert service.generated_models == ["qwen3.5:9b-nvfp4"]


def test_compress_integrated_profile_uses_configured_general_model_by_default() -> None:
    service = _service()
    service.config["models"]["background_code"] = "qwen2.5-coder:0.5b"
    service.config["_hardware"] = {"profile": "integrated"}

    result = service.compress({"text": "repository search findings"})

    assert result["success"] is True
    assert service.generated_models == ["qwen3.5:9b-nvfp4"]


def test_compress_falls_back_once_on_resource_pressure() -> None:
    service = _service()
    service.config["models"]["compression_fallback"] = "qwen2.5-coder:1.5b"
    service.config["_hardware"] = {"profile": "integrated"}

    def generate(model: str, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        service.generated_models.append(model)
        if model == "qwen3.5:9b-nvfp4":
            return {
                "success": False,
                "error_code": "model_empty_response",
                "last_admission_reason": "resource_pressure",
            }
        return {"success": True, "model": model, "text": "summary"}

    service._generate = generate

    result = service.compress({"text": "repository status"})

    assert result["success"] is True
    assert result["model"] == "qwen2.5-coder:1.5b"
    assert result["model_fallback"] == {
        "from": "qwen3.5:9b-nvfp4",
        "to": "qwen2.5-coder:1.5b",
        "reason": "resource_pressure",
    }
    assert service.generated_models == ["qwen3.5:9b-nvfp4", "qwen2.5-coder:1.5b"]


def test_compress_does_not_fallback_for_explicit_model() -> None:
    service = _service()
    service.config["models"]["compression_fallback"] = "qwen2.5-coder:1.5b"
    calls: list[str] = []

    def generate(model: str, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        calls.append(model)
        return {
            "success": False,
            "error_code": "model_empty_response",
            "last_admission_reason": "resource_pressure",
        }

    service._generate = generate

    result = service.compress({
        "text": "repository status",
        "model": "qwen3.5:4b-nvfp4",
    })

    assert result["success"] is False
    assert calls == ["qwen3.5:4b-nvfp4"]


def test_compress_rejects_unknown_model_role_before_generation() -> None:
    service = _service()

    result = service.compress({"text": "repository search findings", "model_role": "unconfigured"})

    assert result["success"] is False
    assert result["terminal"] is True
    assert service.generated_models == []


def test_compress_explicit_model_must_match_configured_route() -> None:
    service = _service()

    result = service.compress({"text": "repository search findings", "model": "qwen3.5:4b-nvfp4"})

    assert result["success"] is True
    assert result["model"] == "qwen3.5:4b-nvfp4"
    assert service.generated_models == ["qwen3.5:4b-nvfp4"]


def test_compress_rejects_unconfigured_model_before_generation() -> None:
    service = _service()

    result = service.compress({"text": "repository search findings", "model": "unconfigured-model"})

    assert result["success"] is False
    assert result["terminal"] is True
    assert service.generated_models == []


def test_compress_supplied_text_does_not_fetch_repository_context(tmp_path) -> None:
    service = _service()
    calls = []
    service._hybrid_context = lambda *args, **kwargs: calls.append(1) or {}
    result = service.compress({"text": "supplied text " * 3000, "root": str(tmp_path)})
    assert result["success"] is True
    assert calls == []


def test_long_compression_completes_all_map_reduce_stages_with_budget():
    from local_ai_hub.request_budget import current_execution_budget
    service = _service()
    service.config["_capability_evidence_path"] = ""
    service.config["token_saving"]["compression_chunk_tokens"] = 512
    sources = []
    def generate(model, prompt, system, max_tokens, *_args, **kwargs):
        budget = current_execution_budget()
        assert budget is not None
        ticket = budget.reserve(model, 10, max_tokens)
        ticket.complete(input_tokens=10, output_tokens=2, confirmed=True)
        sources.append(kwargs["source"])
        return {"success": True, "model": model, "text": "summary"}
    service._generate = generate
    result = service.compress({"text": "word " * 15000})
    assert result["success"] is True
    assert sources.count("compress:map") == result["compression"]["chunks"] > 32
    assert sources.count("compress:reduce") == 1


def test_large_map_outputs_are_reduced_in_bounded_stages():
    from local_ai_hub.request_budget import current_execution_budget
    service = _service()
    service.config["_capability_evidence_path"] = ""
    service.config["token_saving"]["compression_chunk_tokens"] = 512
    sources = []
    def generate(model, prompt, system, max_tokens, *_args, **kwargs):
        budget = current_execution_budget()
        ticket = budget.reserve(model, 10, max_tokens)
        ticket.complete(input_tokens=10, output_tokens=80, confirmed=True)
        sources.append(kwargs["source"])
        return {"success": True, "model": model, "text": "word " * 80}
    service._generate = generate
    result = service.compress({"text": "word " * 15000})
    assert result["success"] is True
    assert "compress:merge" in sources
    assert sources[-1] == "compress:reduce"


def test_compression_never_falls_back_after_unknown_outcome():
    service = _service()
    service.config["models"]["compression_fallback"] = "fallback"
    calls = []
    def generate(model, *_args, **_kwargs):
        calls.append(model)
        return {"success": False, "last_admission_reason": "resource_pressure", "outcome_unknown": True}
    service._generate = generate
    result = service.compress({"text": "repository status"})
    assert result["outcome_unknown"] is True
    assert len(calls) == 1
