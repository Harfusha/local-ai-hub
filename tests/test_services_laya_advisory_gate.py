from __future__ import annotations

import tomllib
from pathlib import Path

from local_ai_hub.services import LocalAIServices


def test_laya_advisory_accepts_the_default_pinned_huggingface_checkpoint(tmp_path):
    services = LocalAIServices.__new__(LocalAIServices)
    defaults = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "defaults.toml").read_text(encoding="utf-8")
    )
    services.config = defaults
    calls = []
    services.laya_decision_evaluator = lambda operation, **kwargs: (
        calls.append((operation, kwargs))
        or {
            "success": True,
            "decision": {
                "mode": "advisory",
                "status": "success",
                "suggestion": "smart",
            },
        }
    )
    operation = {"decision": {"options": ["fast", "smart"]}}
    baseline = {
        "method": "model_router_classify",
        "suggestion": "fast",
        "evidence_id": "ev-route",
    }

    choice = services.evaluate_laya_advisory(operation, root=str(tmp_path), baseline=baseline)

    assert choice == "smart"
    assert calls == [(operation, {"root": str(tmp_path), "_server_baseline": baseline})]


def test_unavailable_model_is_not_reported_as_an_invalid_advisory(tmp_path):
    from types import SimpleNamespace

    services = LocalAIServices.__new__(LocalAIServices)
    services.config = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "defaults.toml").read_text(encoding="utf-8")
    )
    events = []
    services.telemetry = SimpleNamespace(record_snapshot=lambda key, row: events.append((key, row)))
    operation = {"decision": {"category": "model_route", "options": ["fast", "smart"]}}
    for result, expected in [
        ({"success": False, "decision": {"mode": "advisory", "status": "error",
          "suggestion": None, "reason_codes": ["MODEL_UNAVAILABLE"]}}, "runtime_unavailable"),
        ({"success": True, "decision": {"mode": "advisory", "status": "success",
          "suggestion": "unknown"}}, "invalid_suggestion"),
    ]:
        services.set_laya_decision_evaluator(lambda *args, response=result, **kwargs: response)
        observation = {"decision_id": "previous"}
        assert services.evaluate_laya_advisory(
            operation, root=str(tmp_path), baseline={"suggestion": "fast"}, observation=observation,
        ) is None
        assert not observation
        assert events == [("laya_advisory_usage", {
            "category": "model_route", "outcome": "unavailable", "reason": expected,
        })]
        events.clear()


def test_laya_advisory_rejects_unallowlisted_huggingface_repository(tmp_path):
    services = LocalAIServices.__new__(LocalAIServices)
    defaults = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "defaults.toml").read_text(encoding="utf-8")
    )
    defaults["laya"]["runtime"]["hf_repo_id"] = "untrusted/laya"
    services.config = defaults
    calls = []
    services.laya_decision_evaluator = lambda *args, **kwargs: calls.append((args, kwargs))

    choice = services.evaluate_laya_advisory(
        {"decision": {"options": ["fast", "smart"]}},
        root=str(tmp_path),
        baseline={
            "method": "model_router_classify",
            "suggestion": "fast",
            "evidence_id": "ev-route",
        },
    )

    assert choice is None
    assert calls == []
