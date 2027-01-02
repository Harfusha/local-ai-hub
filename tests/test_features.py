"""tests/test_features.py - unit tests for FeatureSet and config-aware builders."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from local_ai_hub.features import FeatureSet as _FeatureSet
from local_ai_hub.generator import generate_global_policy


class FeatureSet(_FeatureSet):
    def __init__(self, config):
        # Policy fixtures assume a configured synthetic workstation unless
        # explicitly exercising another hardware/profile/provider declaration.
        super().__init__({"hardware": {"profile": "high"},
                          "models": {"fast_code": "fixture-fast",
                                     "heavy_code": "fixture-heavy",
                                     "reasoning": "fixture-heavy",
                                     "background_code": "fixture-background",
                                     "vision": "fixture-vision"}, **config})


def test_legacy_profile_metadata_does_not_gate_repo_or_task_actions(monkeypatch):
    from local_ai_hub import operation_contracts

    registry = operation_contracts.CAPABILITY_REGISTRY
    assert all("minimum_profile" not in capability for capability in registry.values())
    low = _FeatureSet({"hardware": {"profile": "low"}, "features": {"search_summaries": True}})
    high = _FeatureSet({"hardware": {"profile": "high"}, "features": {"search_summaries": True}})
    assert operation_contracts.capability_minimum_profile("local_ai_repo", "search_summaries") == "cpu"
    assert operation_contracts.capability_minimum_profile("local_ai_task", "review_diff") == "cpu"
    assert low.operation_enabled("local_ai_repo", "search_summaries") == high.operation_enabled(
        "local_ai_repo", "search_summaries"
    )
    assert low.operation_enabled("local_ai_repo", "search")
    assert operation_contracts.capability_minimum_profile("local_ai_task", "future_unknown") == "cpu"
    assert operation_contracts.capability_minimum_profile("local_ai_work", "submit") == "cpu"
    assert operation_contracts.capability_profile_available("low", "cpu")
    assert not low.operation_enabled("local_ai_work", "submit")


def test_project_model_profile_does_not_replace_configured_role_model(monkeypatch):
    from local_ai_hub import hardware
    from local_ai_hub.model_policy import ModelExecutionPolicy

    calls = []
    def overrides(name, _detected):
        calls.append(name)
        return {"models": {"fast_code": "configured-fast" if name == "low" else "profile-selected"}}

    monkeypatch.setattr(hardware, "profile_overrides", overrides)
    policy = ModelExecutionPolicy({
        "hardware": {"profile": "low"},
        "_hardware": {"profile": "low"},
        "models": {"fast_code": "configured-fast"},
    })
    model, payload = policy.apply_project_settings(
        "configured-fast", {"model": "configured-fast"},
        settings={"model_profile": "max"}, role="fast",
    )
    assert model == "configured-fast" and payload["model"] == "configured-fast"
    assert calls == []


class TestFeatureSetDefaults:
    def test_explicitly_disabled_model_backend_is_off(self):
        fs = FeatureSet({"ollama": {"enabled": False}})
        assert fs.serena is True
        assert not hasattr(fs, "codegraph")
        assert fs.rag is True
        assert fs.ollama is False
        assert fs.subagents is False

    def test_default_model_names(self):
        fs = _FeatureSet({})
        assert fs.fast_model == ""

    def test_codegraph_is_not_a_feature_toggle(self):
        fs = FeatureSet({"code_intelligence": {"codegraph_enabled": True}})
        assert not hasattr(fs, "codegraph")
        assert not hasattr(fs, "graph")

    def test_has_semantic_true_when_serena_on(self):
        assert FeatureSet({}).has_semantic() is True

    def test_has_any_model_true_when_ollama_on(self):
        assert FeatureSet({"ollama": {"enabled": True}}).has_any_model() is True


@pytest.mark.parametrize(
    "profile",
    ["cpu", "integrated", "low", "balanced", "medium", "high", "max"],
)
def test_bounded_work_submit_uses_configured_route_and_explicit_optout(profile):
    fs = FeatureSet({"features": {"bounded_local_work": True}, "hardware": {"profile": profile}, "models": {"general": "fixture-text"}})

    assert "submit" in fs.supported_work_actions()
    assert {"status", "wait", "get", "cancel"} <= set(fs.supported_work_actions())


def test_bounded_work_defaults_to_orchestrator_setting_and_respects_opt_out():
    assert "submit" in FeatureSet({"hardware": {"profile": "high"}, "models": {"general": "fixture-text"}}).supported_work_actions()
    assert "submit" not in FeatureSet({"hardware": {"profile": "high"}, "features": {"bounded_local_work": False}}).supported_work_actions()
    assert "submit" not in FeatureSet({"hardware": {"profile": "high"}, "work_orchestrator": {"enabled": False}}).supported_work_actions()


def test_hardware_capabilities_use_detected_effective_profile():
    from capability_evidence_support import execution_manifest_for_operations

    fs = FeatureSet({
        "features": {"bounded_local_work": True}, "hardware": {"profile": "auto"},
        "_hardware": {"profile": "high"},
        "models": {"general": "fixture-text"},
        "_execution_manifest": execution_manifest_for_operations((("local_ai_work", "submit"),)),
    })

    assert not hasattr(fs, "hardware_profile")
    assert not hasattr(fs, "text_capability_profile")
    assert "submit" in fs.supported_work_actions()


def test_search_summary_needs_no_retired_global_gate_or_eval_receipt():
    from local_ai_hub.operation_contracts import HARDWARE_PROFILE_ORDER

    assert {profile for profile in HARDWARE_PROFILE_ORDER if FeatureSet({"hardware": {"profile": profile}}).search_summaries} == set(HARDWARE_PROFILE_ORDER)
    disabled_toggle = FeatureSet({
        "features": {"search_summaries": False}, "hardware": {"profile": "balanced"},
    })
    assert disabled_toggle.search_summaries is True
    assert disabled_toggle.capability_status()["search_summaries"]["available"] is True
    assert "quality_gate" not in disabled_toggle.capability_status()["search_summaries"]


def test_task_async_job_controls_require_known_job_id_and_use_status_for_readiness():
    fs = FeatureSet({"ollama": {"enabled": True}, "hardware": {"profile": "high"}})
    task_actions = set(fs.supported_task_actions())
    job_actions = [action for action in ("status", "wait", "result", "cancel", "continue") if action in task_actions]
    lines = fs.specialized_trigger_lines()

    assert job_actions
    assert "`local_ai_status`" in "\n".join(lines)
    assert any(
        "`local_ai_task` async jobs" in line
        and all(action in line for action in job_actions)
        and "known job ID" in line
        and "readiness" in line
        for line in lines
    )


def test_advisory_local_task_actions_use_configured_route_without_quality_tier_gate():
    low = FeatureSet({"hardware": {"profile": "low"}}).supported_task_actions()
    balanced = FeatureSet({"hardware": {"profile": "balanced"}}).supported_task_actions()
    high = FeatureSet({"automation": {"enabled": True}, "hardware": {"profile": "high"}}).supported_task_actions()
    unknown = FeatureSet({"hardware": {"profile": "mystery"}})

    assert "compress" in low
    actions = {"delegate", "explore", "reason", "review", "second_opinion", "continue", "batch"}
    assert actions.issubset(low) and actions.issubset(balanced)
    assert "assist" in low
    assert "vision" in low and "vision" in balanced and "vision" in high
    assert "automation" in high
    assert {"scaffold", "complete_code"}.issubset(balanced)
    assert {"scaffold", "complete_code"}.issubset(low)
    assert not hasattr(unknown, "hardware_profile")


def test_automation_uses_one_operator_enable_and_concrete_broker_policy_on_cpu():
    disabled = FeatureSet({"hardware": {"profile": "cpu"}})
    enabled = FeatureSet({"automation": {"enabled": True}, "hardware": {"profile": "cpu"}})

    assert "automation" not in disabled.supported_task_actions()
    assert "automation" in enabled.supported_task_actions()
    status = enabled.capability_status()["automation"]
    assert status["available"] is True
    assert "minimum_profile" not in status
    assert status["feature_gate"] is None
    assert "quality_gate" not in status


def test_stale_model_qualification_does_not_disable_laya_or_semantic_actions():
    features = FeatureSet({
        "laya": {"enabled": True},
        "hardware": {"profile": "high"},
        "_execution_manifest": {"tasks": {
            "laya_advice": {"state": "grey", "routes": []},
            "reasoning": {"state": "red", "routes": []},
        }},
    })

    assert features.laya is True
    assert features.model_task_available("laya_advice") is True
    assert features.operation_enabled("local_ai_repo", "delegate") is True


def test_capability_status_reports_profile_ceiling_and_non_quality_gates():
    from local_ai_hub.model_capability_matrix import (
        ASSIST_PROMPT_CONTRACT_ID, ASSIST_OUTPUT_SCHEMAS, REPOSITORY_SEARCH_PURPOSE,
    )

    low = FeatureSet({"features": {"search_summaries": True}, "hardware": {"profile": "low"}}).capability_status()
    balanced_features = FeatureSet({"features": {"search_summaries": True}, "hardware": {"profile": "medium"}})
    balanced = balanced_features.capability_status()
    qualified = FeatureSet({
        "features": {"search_summaries": True},
        "hardware": {"profile": "balanced"},
        "_assist_manifest": {"tasks": {"summarize": {"state": "green", "routes": [{
            "purpose": REPOSITORY_SEARCH_PURPOSE, "language": "*",
            "output_schema_id": ASSIST_OUTPUT_SCHEMAS["summarize"],
            "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
        }]}}},
    }).capability_status()
    bounded_work = FeatureSet({
        "features": {"bounded_local_work": True},
        "work_orchestrator": {"enabled": True},
        "hardware": {"profile": "balanced"},
    }).capability_status()["bounded_local_work"]

    assert low["search_summaries"]["available"] is True
    assert "minimum_profile" not in low["search_summaries"]
    assert low["search_summaries"]["reason"] is None
    assert low["search_summaries"]["state"] == "grey"
    assert low["search_summaries"]["operational_state"] == "available"
    assert low["search_summaries"]["authority"] == "advisory"
    assert "quality_gate" not in low["search_summaries"]
    assert balanced["search_summaries"]["available"] is True
    assert balanced["search_summaries"]["reason"] is None
    assert qualified["search_summaries"]["available"] is True
    assert qualified["search_summaries"]["provider_readiness"] == "not_checked"
    # Advisory text is available without a qualification receipt.
    assert {"reason", "review", "second_opinion"}.issubset(balanced_features.supported_task_actions())
    assert balanced["advisory_text"]["available"] is True
    assert "minimum_profile" not in balanced["advisory_text"]
    assert "qualified" not in balanced["advisory_text"]
    assert "qualification_required" not in balanced["advisory_text"]
    assert "quality_gate" not in balanced["advisory_text"]
    assert balanced["semantic_analysis"]["available"] is True
    assert balanced["semantic_analysis"]["state"] == "grey"
    assert balanced["semantic_analysis"]["operational_state"] == "available"
    assert "qualified" not in balanced["semantic_analysis"]
    assert balanced["semantic_analysis"]["provider_readiness"] == "not_checked"
    assert balanced["semantic_analysis"]["feature_gate"] is None
    assert "minimum_profile" not in balanced["semantic_analysis"]
    assert "quality_gate" not in balanced["semantic_analysis"]
    assert balanced["repository_review"]["available"] is True
    assert "qualified" not in balanced["repository_review"]
    assert "quality_gate" not in balanced["repository_review"]
    assert bounded_work["available"] is True
    assert "minimum_profile" not in bounded_work
    assert bounded_work["reason"] is None
    assert "qualified" not in bounded_work


def test_configured_repository_model_actions_remain_available_on_low_profile():
    low_features = FeatureSet({"hardware": {"profile": "low"}})
    low = low_features.supported_repo_actions()
    balanced = FeatureSet({"hardware": {"profile": "balanced"}}).supported_repo_actions()
    high = FeatureSet({"hardware": {"profile": "high"}}).supported_repo_actions()

    assert {"investigate", "diagnose"}.issubset(low)
    assert {"delegate", "review_diff", "solve"}.issubset(low)
    assert {"delegate", "review_diff", "solve"}.issubset(balanced)
    assert {"delegate", "review_diff", "solve"}.issubset(high)
    assert "minimum_profile" not in low_features.capability_status()["semantic_analysis"]


def test_model_feature_optouts_and_missing_route_still_hide_model_actions():
    disabled = _FeatureSet({"hardware": {"profile": "cpu"}, "features": {"local_models": False}})
    missing_route = _FeatureSet({"hardware": {"profile": "cpu"}, "features": {"local_models": True}})

    assert not disabled.complex_text_enabled
    assert not {"delegate", "solve"}.intersection(disabled.supported_repo_actions())
    assert "review_diff" in disabled.supported_repo_actions()
    assert not {"complete_code", "scaffold"}.intersection(disabled.supported_task_actions())
    assert not {"delegate", "solve"}.intersection(missing_route.supported_repo_actions())


def test_legacy_profile_metadata_does_not_block_configured_runtime_actions(monkeypatch):
    from local_ai_hub import features, http_server, operation_contracts

    monkeypatch.setattr(operation_contracts, "capability_minimum_profile", lambda *_args: "high")
    monkeypatch.setattr(features, "capability_minimum_profile", lambda *_args: "high")
    config = {"hardware": {"profile": "low"}, "models": {"general": "fixture-text"}}
    snapshot = features.FeatureSet(config)
    assert {"delegate", "review_diff", "solve"} <= set(snapshot.supported_repo_actions())
    assert snapshot.capability_status()["repository_review"]["available"] is True
    assert http_server._http_hardware_capability_error("/api/review/diff", {}, config) is None
    assert "solve" not in features.FeatureSet({**config, "features": {"repo": False}}).supported_repo_actions()


def test_advisory_text_and_vision_are_available_without_quality_opt_in():
    fs = FeatureSet({"hardware": {"profile": "high"}})

    assert {"reason", "review", "second_opinion"}.issubset(fs.supported_task_actions())
    assert "vision" in fs.supported_task_actions()
    assert "automation" not in fs.supported_task_actions()
    assert {"complete_code", "scaffold"}.issubset(fs.supported_task_actions())
    assert {"review_diff", "solve"}.issubset(fs.supported_repo_actions())
    assert "submit" in fs.supported_work_actions()
    assert fs.capability_status()["semantic_analysis"]["state"] == "grey"
    assert fs.capability_status()["semantic_analysis"]["available"] is True
    assert fs.capability_status()["semantic_analysis"]["operational_state"] == "available"


def test_stale_red_execution_evaluation_does_not_block_semantic_repo_actions():
    features = FeatureSet({
        "hardware": {"profile": "medium"},
        "_execution_manifest": {"capabilities": {"semantic_analysis": {
            "state": "red", "reason": "semantic_evaluation_failed", "routes": [],
        }}},
    })

    status = features.capability_status()["semantic_analysis"]

    assert {"delegate", "review_diff", "solve"}.issubset(features.supported_repo_actions())
    assert status["state"] == "red"
    assert status["available"] is True
    assert status["operational_state"] == "available"


def test_capability_discovery_does_not_turn_missing_evaluation_into_a_gate():
    features = FeatureSet({
        "hardware": {"profile": "medium"},
        "_execution_manifest": {"capabilities": {
            "semantic_analysis": {"state": "grey", "routes": []},
        }},
    })
    capabilities = features.capability_status()

    assert capabilities["semantic_analysis"]["available"] is True
    assert capabilities["semantic_analysis"]["operational_state"] == "available"
    assert capabilities["advisory_text"]["available"] is True
    assert all(
        capability["operational_state"] != "unqualified"
        for capability in capabilities.values()
    )


def test_speculative_proposal_is_available_without_quality_gate_but_lint_keeps_opt_in():
    base = FeatureSet({"hardware": {"profile": "medium"}})
    lint_enabled = FeatureSet({
        "hardware": {"profile": "medium"}, "speculative_lint": {"enabled": True},
    })

    assert "speculative_draft" in base.supported_task_actions()
    assert "speculative_lint" not in base.supported_task_actions()
    assert "speculative_lint" not in lint_enabled.supported_task_actions()
    assert base.operation_enabled("local_ai_task", "speculative_lint") is False
    assert lint_enabled.operation_enabled("local_ai_task", "speculative_lint") is True


def test_bounded_work_submit_uses_work_tool_on_high_profile():
    features = FeatureSet({"hardware": {"profile": "high"}, "features": {"bounded_local_work": True}, "models": {"general": "fixture-text"}})

    # Task submit is the durable-job action; bounded work has its own tool.
    assert features.operation_enabled("local_ai_work", "submit")
    assert "submit" in features.supported_work_actions()


def test_code_generation_status_does_not_require_a_qualified_route():
    manifest = {
        "capabilities": {
            "code_generation": {
                "state": "green",
                "routes": [{"action": "complete_code"}, {"action": "scaffold"}],
            },
        },
        "tasks": {
            "code_generation": {
                "state": "green",
                "routes": [{"purpose": "local_ai_task.complete_code"}],
            },
        },
    }
    features = FeatureSet({"hardware": {"profile": "medium"}, "_execution_manifest": manifest})
    status = features.capability_status()["code_generation"]

    assert status["eligible_actions"] == ["complete_code", "scaffold", "speculative_draft"]
    assert "qualified" not in status
    assert "qualification_required" not in status
    assert status["available"] is True
    assert status["state"] == "grey"
    assert "quality_gate" not in status
    actions = features.supported_task_actions()
    assert "complete_code" in actions
    assert "scaffold" in actions


def test_code_generation_evaluation_failure_does_not_hide_proposal_actions():
    manifest = {
        "capabilities": {
            "code_generation": {
                "state": "red",
                "reason": "evaluation_failed",
                "routes": [],
            },
        },
        "tasks": {
            "code_generation": {
                "state": "red",
                "reason": "evaluation_failed",
                "routes": [],
            },
        },
    }
    features = FeatureSet({"hardware": {"profile": "medium"}, "_execution_manifest": manifest})
    status = features.capability_status()["code_generation"]

    assert status["available"] is True
    assert status["state"] == "grey"
    assert status["reason"] is None
    assert status["eligible_actions"] == ["complete_code", "scaffold", "speculative_draft"]
    assert {"complete_code", "scaffold", "speculative_draft"}.issubset(features.supported_task_actions())


def test_search_summary_status_preserves_retrieval_evaluation_failure():
    status = FeatureSet({
        "features": {"search_summaries": True},
        "hardware": {"profile": "balanced"},
        "_execution_manifest": {
            "tasks": {
                "summarize": {
                    "state": "red",
                    "reason": "retrieval_evaluation_failed",
                    "routes": [],
                },
            },
        },
    }).capability_status()["search_summaries"]

    assert status["available"] is True
    assert status["state"] == "red"
    assert status["reason"] is None
    assert status["evidence_reason"] == "retrieval_evaluation_failed"
    assert status["operational_state"] == "available"
    assert "quality_gate" not in status


def test_bounded_assistance_status_preserves_all_known_task_failures():
    status = FeatureSet({
        "_execution_manifest": {
            "tasks": {
                kind: {
                    "state": "red",
                    "reason": "evaluation_failed",
                    "routes": [],
                }
                for kind in ("classify", "extract", "summarize")
            },
        },
    }).capability_status()["bounded_assistance"]

    assert status["available"] is True
    assert status["state"] == "grey"
    assert status["reason"] is None
    assert status["eligible_kinds"] == ["classify", "extract", "summarize"]
    assert status["evaluation_failures"] == [
        {"task_kind": kind, "reason": "evaluation_failed"}
        for kind in ("classify", "extract", "summarize")
    ]


def test_bounded_assistance_status_explains_disabled_model_tasks():
    status = FeatureSet({
        "features": {"tasks": False},
        "_execution_manifest": {
            "tasks": {
                "summarize": {
                    "state": "green",
                    "routes": [{"purpose": "summary"}],
                },
            },
        },
    }).capability_status()["bounded_assistance"]

    assert status["available"] is False
    assert status["state"] == "grey"
    assert status["operational_state"] == "feature_disabled"
    assert status["reason"] == "model_tasks_disabled"
    assert status["eligible_kinds"] == []
    assert status["evaluation_failures"] == []


def test_embedding_retrieval_evaluation_does_not_gate_runtime_availability(monkeypatch):
    from local_ai_hub import model_capability_matrix

    # A configured route and an advisory evaluation are independent inputs.
    # An empty config alone cannot establish a qualified Nomic route.
    monkeypatch.setattr(model_capability_matrix, "current_embedding_retrieval_route",
                        lambda config, *, operation: {"operation": operation, "device": "cpu"})
    status = FeatureSet({
        "features": {"rag": True},
        "_execution_manifest": {
            "capabilities": {
                "embedding_retrieval": {
                    "state": "red",
                    "reason": "retrieval_evaluation_failed",
                    "routes": [],
                },
            },
        },
    }).capability_status()["embedding_retrieval"]

    assert status["available"] is True
    assert status["state"] == "red"
    assert status["evidence_reason"] == "retrieval_evaluation_failed"
    assert status["operational_state"] == "available"
    assert status["provider_readiness"] == "not_checked"
    assert "quality_gate" not in status


def test_capability_status_uses_evidence_states_and_exact_semantic_actions():
    fs = FeatureSet({
        "hardware": {"profile": "high"},
        "_assist_manifest": {"capabilities": {"semantic_analysis": {
            "state": "green", "routes": [{"action": "delegate"}],
        }}},
    })

    status = fs.capability_status()

    assert {item["state"] for item in status.values()} <= {"green", "amber", "red", "grey"}
    assert status["semantic_analysis"]["state"] == "green"
    assert status["repository_review"]["state"] == "grey"
    assert status["repository_review"]["available"] is True
    assert status["repository_review"]["operational_state"] == "available"
    assert "qualified" not in status["repository_review"]
    assert "quality_gate" not in status["repository_review"]
    assert status["cross_file_design"]["state"] == "grey"
    assert status["cross_file_design"]["available"] is True


@pytest.mark.parametrize(
    ("reason", "expected_state"),
    [("semantic_evaluation_failed", "red"), ("tasks_disabled", "grey")],
)
def test_capability_status_preserves_evaluation_failure_but_not_config_block(reason, expected_state):
    status = FeatureSet({
        "hardware": {"profile": "high"},
        "_assist_manifest": {"capabilities": {"semantic_analysis": {
            "state": "red", "reason": reason, "routes": [],
        }}},
    }).capability_status()

    assert status["semantic_analysis"]["state"] == expected_state


@pytest.mark.parametrize(
    ("capability_id", "config", "failure_reason"),
    [
        (
            "semantic_analysis",
            {
                "hardware": {"profile": "high"},
                "_assist_manifest": {"capabilities": {"semantic_analysis": {
                    "state": "red", "reason": "semantic_evaluation_failed", "routes": [],
                }}},
            },
            "semantic_evaluation_failed",
        ),
        (
            "vision",
            {
                "features": {"vision": True},
                "hardware": {"profile": "balanced"},
                "_assist_manifest": {"capabilities": {"vision": {
                    "state": "red", "reason": "vision_evaluation_failed", "routes": [],
                }}},
            },
            "vision_evaluation_failed",
        ),
        (
            "transcription",
            {
                "hardware": {"profile": "high"},
                "_assist_manifest": {"capabilities": {"transcription": {
                    "state": "red", "reason": "transcription_evaluation_failed", "routes": [],
                }}},
            },
            "transcription_evaluation_failed",
        ),
    ],
)
def test_capability_status_preserves_allowlisted_red_reasons(capability_id, config, failure_reason):
    status = FeatureSet(config).capability_status()[capability_id]

    assert status["state"] == "red"
    assert status["reason"] is None
    assert status["evidence_reason"] == failure_reason
    if capability_id in {"vision", "transcription"}:
        assert status["available"] is True
        assert "qualified" not in status
        assert status["provider_readiness"] == "not_checked"
        assert "quality_gate" not in status


def test_transcription_is_listed_without_an_evaluation_receipt_but_respects_disable_config():
    evaluated_failed = FeatureSet({
        "_execution_manifest": {"tasks": {"transcription": {"state": "red", "routes": []}}},
        "_assist_manifest": {"capabilities": {"transcription": {
            "state": "red", "reason": "transcription_evaluation_failed", "routes": [],
        }}},
    })
    disabled = FeatureSet({"transcription": {"enabled": False}})

    assert "transcribe" in evaluated_failed.supported_task_actions()
    assert "transcribe" not in disabled.supported_task_actions()


def test_default_transcription_is_available_without_enabling_weight_downloads():
    import tomllib
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    for path in (root / "defaults.toml", root / "src/local_ai_hub/defaults.toml"):
        transcription = tomllib.loads(path.read_text(encoding="utf-8"))["transcription"]
        assert transcription["enabled"] is True
        assert transcription["allow_model_downloads"] is False


def test_high_and_max_tiers_have_parity_without_qualifying_capabilities():
    from local_ai_hub.operation_contracts import CAPABILITY_REGISTRY

    high = FeatureSet({"hardware": {"profile": "high"}})
    maximum = FeatureSet({"hardware": {"profile": "max"}})

    assert high.supported_repo_actions() == maximum.supported_repo_actions()
    assert high.supported_task_actions() == maximum.supported_task_actions()
    assert high.supported_rag_actions() == maximum.supported_rag_actions()
    assert high.supported_work_actions() == maximum.supported_work_actions()
    assert high.capability_status() == maximum.capability_status()
    assert all("minimum_profile" not in capability for capability in CAPABILITY_REGISTRY.values())
    available = {name for name, capability in high.capability_status().items() if capability["available"]}
    assert available == {
        "advisory_text", "code_generation", "semantic_analysis",
        "repository_review", "cross_file_design", "bounded_assistance", "search_summaries",
        "vision", "transcription", "bounded_local_work",
    }


def test_vision_remains_explicitly_configurable_but_not_evaluation_gated():
    default = FeatureSet({"hardware": {"profile": "balanced"}})
    disabled = FeatureSet({"features": {"vision": False}, "hardware": {"profile": "balanced"}})

    assert "vision" in default.supported_task_actions()
    assert "vision" not in disabled.supported_task_actions()


class TestVisionConfig:
    @pytest.mark.parametrize("vision_model", [None, 17, ["qwen3-vl:4b"], {"name": "qwen3-vl:4b"}, " qwen3-vl:4b", "qwen3-vl:4b\x00"])
    def test_malformed_vision_model_fails_closed(self, vision_model):
        fs = FeatureSet({"models": {"vision": vision_model}})

        assert fs.vision is False
        assert fs.vision_model == ""

    def test_valid_vision_model_enables_vision(self):
        fs = FeatureSet({"ollama": {"enabled": True}, "models": {"vision": "qwen3-vl:8b"}})

        assert fs.vision is True
        assert fs.vision_model == "qwen3-vl:8b"


class TestSerenaDisabled:
    def test_serena_disabled(self):
        cfg = {"code_intelligence": {"serena_enabled": False}}
        fs = FeatureSet(cfg)
        assert fs.serena is False
        assert not hasattr(fs, "codegraph")
        assert fs.has_semantic() is False

    def test_stale_codegraph_flag_does_not_enable_semantics(self):
        cfg = {"code_intelligence": {"serena_enabled": False, "codegraph_enabled": True}}
        fs = FeatureSet(cfg)
        assert fs.has_semantic() is False
        assert fs.semantic_hint() == ""

    def test_code_intelligence_master_off(self):
        cfg = {"code_intelligence": {"enabled": False}}
        fs = FeatureSet(cfg)
        assert fs.serena is False
        assert not hasattr(fs, "codegraph")

    def test_semantic_hint_reports_serena_when_stale_flag_is_set(self):
        cfg = {"code_intelligence": {"codegraph_enabled": True}}
        fs = FeatureSet(cfg)
        assert fs.semantic_hint() == "semantic"

    def test_semantic_hint_reports_only_serena(self):
        assert FeatureSet({}).semantic_hint() == "semantic"


class TestRagDisabled:
    def test_rag_off(self):
        cfg = {"features": {"rag": False}}
        fs = FeatureSet(cfg)
        assert fs.rag is False

    def test_trigger_map_no_rag(self):
        cfg = {"features": {"rag": False}}
        fs = FeatureSet(cfg)
        lines = fs.trigger_map_lines()
        assert not any("local_ai_rag" in line for line in lines)

    def test_trigger_map_has_rag_when_enabled(self):
        lines = FeatureSet({}).trigger_map_lines()
        assert any("local_ai_rag" in line for line in lines)

    def test_cheapest_path_no_rag(self):
        fs = FeatureSet({"features": {"rag": False}})
        assert "RAG" not in fs.cheapest_path_hint()

    def test_cheapest_path_with_rag(self):
        assert "RAG" in FeatureSet({}).cheapest_path_hint()


class TestOllamaDisabled:
    def test_ollama_off(self):
        cfg = {"ollama": {"enabled": False}}
        fs = FeatureSet(cfg)
        assert fs.ollama is False
        assert fs.has_any_model() is False
        assert fs.subagents is False

    def test_trigger_map_no_task_when_ollama_off(self):
        cfg = {"ollama": {"enabled": False}, "llama_cpp": {"mode": "off"}}
        features = FeatureSet(cfg)
        assert not features.has_any_model()
        actions = set(features.supported_task_actions())
        assert not {"delegate", "reason", "review"}.intersection(actions)
        assert {"compress", "route"} <= actions

    def test_cheapest_path_no_model_when_ollama_off(self):
        cfg = {"ollama": {"enabled": False}}
        fs = FeatureSet(cfg)
        assert fs.fast_model not in fs.cheapest_path_hint()

    def test_llama_cpp_backend_keeps_local_tasks_available_when_ollama_is_off(self):
        cfg = {
            "ollama": {"enabled": False},
            "llama_cpp": {
                "mode": "on",
                "models": {"fixture-fast": {"url": "http://127.0.0.1:12438"}},
            },
        }

        fs = FeatureSet(cfg)

        assert fs.ollama is False
        assert fs.llama_cpp is True
        assert fs.tasks is True
        assert fs.has_any_model() is True


class TestCustomModelNames:
    def test_custom_fast_model(self):
        cfg = {"models": {"fast_code": "my-model:latest"}}
        assert FeatureSet(cfg).fast_model == "my-model:latest"

    def test_custom_model_in_cheapest_path(self):
        cfg = {"ollama": {"enabled": True}, "models": {"fast_code": "custom-coder:7b"}}
        assert "custom-coder:7b" in FeatureSet(cfg).cheapest_path_hint()


class TestBuildGlobalPolicy:
    def test_policy_has_markers(self):
        policy = generate_global_policy({})
        assert "<!-- BEGIN LOCAL AI HUB TOOL POLICY -->" in policy
        assert "<!-- END LOCAL AI HUB TOOL POLICY -->" in policy

    def test_rag_absent_when_disabled(self):
        assert "local_ai_rag" not in generate_global_policy({"features": {"rag": False}})

    def test_rag_present_when_enabled(self):
        assert "local_ai_rag" in generate_global_policy({})

    def test_semantic_absent_when_no_backend(self):
        cfg = {"code_intelligence": {"serena_enabled": False, "codegraph_enabled": True}}
        assert "semantic/graph" not in generate_global_policy(cfg)
    def test_semantic_route_absent_without_serena(self):
        cfg = {"code_intelligence": {"serena_enabled": False}}
        assert "-> semantic" not in generate_global_policy(cfg)

    def test_model_name_custom(self):
        policy = generate_global_policy({"ollama": {"enabled": True}, "models": {"fast_code": "awesome-coder:7b"}})
        assert "active hardware profile and user overrides" in policy
        assert "reuse known availability and check the backend when availability is uncertain" in policy

    def test_task_absent_when_ollama_off(self):
        cfg = {"ollama": {"enabled": False}, "server": {"auto_start_ollama": False}}
        assert "Semantic delegation is on-demand and optional" not in generate_global_policy(cfg)

    def test_work_submission_guidance_respects_operator_opt_out(self):
        base = {
            "ollama": {"enabled": True},
            "models": {"fast_code": "fixture"},
            "commands": {"enabled": True},
            "coord": {"enabled": True},
            "work_orchestrator": {"enabled": True},
        }
        disabled = generate_global_policy({**base, "features": {"bounded_local_work": False}, "hardware": {"profile": "low"}})
        default = generate_global_policy({**base, "hardware": {"profile": "balanced"}})
        low = generate_global_policy({**base, "hardware": {"profile": "low"}})
        enabled = [
            generate_global_policy({
                **base, "features": {"bounded_local_work": True}, "hardware": {"profile": profile},
            })
            for profile in ("balanced", "medium", "high", "max")
        ]

        assert 'local_ai_work(action="submit"' not in disabled
        assert 'local_ai_work(action="submit"' in low
        assert 'local_ai_work(action="submit"' in default
        assert all('local_ai_work(action="submit"' in policy for policy in enabled)
        assert all("current qualified bounded-work route" not in policy for policy in enabled)

    def test_search_summary_guidance_is_profile_aware(self):
        from local_ai_hub.model_capability_matrix import (
            ASSIST_PROMPT_CONTRACT_ID, ASSIST_OUTPUT_SCHEMAS, REPOSITORY_SEARCH_PURPOSE,
        )

        low = generate_global_policy({"hardware": {"profile": "low"}, "models": {"fast_code": "fixture"}})
        balanced = generate_global_policy({
            "models": {"fast_code": "fixture"},
            "features": {"search_summaries": True}, "hardware": {"profile": "balanced"},
            "_assist_manifest": {"tasks": {"summarize": {"state": "green", "routes": [{
                "purpose": REPOSITORY_SEARCH_PURPOSE, "language": "*",
                "output_schema_id": ASSIST_OUTPUT_SCHEMAS["summarize"],
                "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
            }]}}},
        })

        assert "summarize_results" in low
        assert "summarize_results" in balanced


class TestRoutingEngineConfigModel:
    def test_app_passes_config_and_agent_state_to_router(self, tmp_path: Path):
        from local_ai_hub.app import LocalAIApp
        from local_ai_hub.agent_routing import RouteRequest

        cfg_path = tmp_path / "config.toml"
        cfg_path.write_text(
            f'''[server]
state_dir = "{(tmp_path / "state").as_posix()}"

[local_ai_hub]
config_schema_version = 1

[models]
fast_code = "configured-router:7b"

[agent_state]
enabled = true
''',
            encoding="utf-8",
        )
        app = LocalAIApp(str(cfg_path))
        try:
            assert app.agent_routing.state_store is app.agent_state
            assert app.agent_routing.select(RouteRequest(needs_model=True)).target == "configured-router:7b"
        finally:
            app.close()

    def test_default_model(self):
        from local_ai_hub.agent_routing import RoutingEngine, RouteRequest
        engine = RoutingEngine()
        dec = engine.select(RouteRequest(needs_model=True))
        assert dec.target == ""
        assert dec.reason == "local model route not configured"

    def test_custom_model_from_cfg(self):
        from local_ai_hub.agent_routing import RoutingEngine, RouteRequest
        engine = RoutingEngine(cfg={"models": {"fast_code": "custom:3b"}})
        dec = engine.select(RouteRequest(needs_model=True))
        assert dec.target == "custom:3b"

    def test_cfg_does_not_affect_cache_decision(self):
        from local_ai_hub.agent_routing import RoutingEngine, RouteRequest
        engine = RoutingEngine(cfg={"models": {"fast_code": "custom:3b"}})
        dec = engine.select(RouteRequest(has_fresh_cache=True, needs_model=True))
        assert dec.kind == "cache"

    def test_retired_dashboard_settings_have_no_runtime_effect(self):
        features = FeatureSet({"features": {"dashboard": False}, "monitoring": {"dashboard_enabled": False}})
        assert not hasattr(features, "dashboard")

    def test_config_update_allows_feature_toggles(self, tmp_path):
        from local_ai_hub.http_server import Handler
        from local_ai_hub import http_server
        from local_ai_hub.resilience import RecoveryJournal

        cfg_file = tmp_path / "config.toml"
        cfg_file.write_text(('[local_ai_hub]\nconfig_schema_version = 1\n\n' + ("[features]\ncommands = true\n")), encoding="utf-8")
        journal = RecoveryJournal(tmp_path)
        old_app = http_server.APP

        class DummyApp:
            config = {
                "_config_path": str(cfg_file),
                "local_ai_hub": {"config_schema_version": 1},
                "features": {"commands": True},
            }
            recovery = journal

        try:
            http_server.APP = DummyApp()
            handler = Handler.__new__(Handler)
            handler.client_address = ("127.0.0.1", 12345)
            handler.path = "/api/config/update"
            handler.headers = {}
            handler._read_json = lambda limit=None: {"action": "update", "settings": {"features.commands": False}}
            handler._require_authorized = lambda: True
            handler._begin_trace = lambda path: setattr(handler, "_trace_request_id", "config-toggle-test")
            handler._agent = lambda: "test-agent"
            sent = []

            def send(status, body):
                if getattr(handler, "_journal_request_id", None) and not getattr(handler, "_journal_finished", False):
                    journal.finish(handler._journal_request_id, status < 400, status_code=status, response=body)
                    handler._journal_finished = True
                sent.append((status, body))

            handler._send = send

            handler.do_POST()
            assert len(sent) == 1
            assert sent[0][0] == 200
            assert sent[0][1]["success"] is True
            assert sent[0][1]["restart_required"] is True
        finally:
            http_server.APP = old_app


def test_nvidia_hardware_metrics_include_total_and_free_vram(monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import hardware

    monkeypatch.setattr(hardware.shutil, "which", lambda _: "nvidia-smi")
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(
            returncode=0,
            stdout="NVIDIA RTX 5070 Ti, 16376, 12000, 560.00\n",
        )

    monkeypatch.setattr(hardware, "_run", run)

    assert hardware._nvidia() == [
        {
            "vendor": "nvidia",
            "name": "NVIDIA RTX 5070 Ti",
            "vram_mb": 16376,
            "vram_free_mb": 12000,
            "driver": "560.00",
            "backend": "cuda",
            "compute_cap": None,
            "has_fp4": False,
        }
    ]
    assert calls[0][1] == "--query-gpu=name,memory.total,memory.free,driver_version,compute_cap,uuid"


def test_nvidia_hardware_metrics_keep_total_when_free_vram_query_fails(monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import hardware

    monkeypatch.setattr(hardware.shutil, "which", lambda _: "nvidia-smi")
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            return SimpleNamespace(returncode=1, stdout="")
        return SimpleNamespace(
            returncode=0,
            stdout="NVIDIA RTX 5070 Ti, 16376, 560.00\n",
        )

    monkeypatch.setattr(hardware, "_run", run)

    assert hardware._nvidia() == [
        {
            "vendor": "nvidia",
            "name": "NVIDIA RTX 5070 Ti",
            "vram_mb": 16376,
            "vram_free_mb": None,
            "driver": "560.00",
            "backend": "cuda",
            "compute_cap": None,
            "has_fp4": False,
        }
    ]
    assert calls[0][1] == "--query-gpu=name,memory.total,memory.free,driver_version,compute_cap,uuid"
    assert calls[1][1] == "--query-gpu=name,memory.total,driver_version,compute_cap,uuid"


def test_nvidia_hardware_rejects_drivers_without_compute_cap_query(monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import hardware

    monkeypatch.setattr(hardware.shutil, "which", lambda _: "nvidia-smi")
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=1, stdout="")

    monkeypatch.setattr(hardware, "_run", run)

    assert hardware._nvidia() == []
    assert [call[1] for call in calls] == [
        "--query-gpu=name,memory.total,memory.free,driver_version,compute_cap,uuid",
        "--query-gpu=name,memory.total,driver_version,compute_cap,uuid",
    ]


def test_feature_status_reuses_supplied_execution_manifest(monkeypatch):
    from local_ai_hub import model_capability_matrix

    def unexpected_load(_config):
        raise AssertionError("fresh manifest must be reused")

    monkeypatch.setattr(model_capability_matrix, "load_execution_manifest", unexpected_load)
    monkeypatch.setattr(model_capability_matrix, "load_assist_manifest", unexpected_load)
    manifest = {"generation_id": "test", "tasks": {}, "capabilities": {}}
    features = FeatureSet.from_config(
        {"_assist_evidence_path": "unused", "_assist_manifest": manifest}, execution_manifest=manifest
    )
    assert features.execution_manifest == manifest
    assert features.assist_manifest == manifest


@pytest.mark.parametrize("profile,vram", [("cpu",0),("integrated",0),("low",3072)])
def test_auxiliary_only_default_does_not_promote_text_model_tools(profile,vram):
    from local_ai_hub.hardware import profile_overrides
    cfg=profile_overrides(profile,{"ram":{"total_gb":32},"gpus":[{"vendor":"nvidia","vram_mb":vram}]})
    fs=FeatureSet({**cfg,"hardware":{"profile":profile}})
    assert not fs.tasks and not fs.has_any_model()
    assert fs.preprocessing and not fs.embedding_retrieval_enabled and fs.laya_enabled
    assert fs.embedding_disabled_reason == "nomic_embedding_route_unavailable"
    assert cfg["models"]["embedding"] == "nomic-ai/nomic-embed-text-v2-moe"
    assert "assist" not in fs.supported_task_actions()
    assert {"transcribe","browser","status","wait","cancel"}.issubset(fs.supported_task_actions())


def test_explicit_basalt_only_backend_requires_registered_role_and_compatible_inventory():
    cfg={"ollama":{"enabled":False},"llama_cpp":{"mode":"off"},"hardware":{"profile":"high"},
         "models":{"fast_code":"basalt-fast","reasoning":"basalt-max"},
         "basalt":{"enabled":True,"alias":"fixture","executable":"engine.exe","python":"python.exe","models":{"basalt-fast":{"pack":"C:/models/fast.basalt"},"basalt-max":{"pack":"C:/models/max.basalt"}}},
         "_hardware":{"profile":"high","basalt":{"compatible":True,"candidate":{"pack":"theoretical"},"physically_qualified":False}}}
    fs=FeatureSet(cfg)
    assert fs.basalt and fs.tasks and fs.has_any_model()
    python = cfg["basalt"].pop("python")
    assert not FeatureSet(cfg).basalt and not FeatureSet(cfg).tasks
    cfg["basalt"]["python"] = python
    explicit = cfg["basalt"].pop("models")
    cfg["basalt"]["model"] = "basalt-fast"
    cfg["basalt"]["pack"] = "C:/models/fast.basalt"
    assert not FeatureSet(cfg).basalt
    del cfg["basalt"]["model"]
    del cfg["basalt"]["pack"]
    cfg["basalt"]["models"] = explicit
    cfg["basalt"]["enabled"]=False
    assert not FeatureSet(cfg).tasks
    cfg["basalt"]["enabled"]=True
    cfg["_hardware"]["basalt"]["compatible"]=False
    assert not FeatureSet(cfg).tasks
    cfg["_hardware"]["basalt"]["compatible"]=True
    cfg["models"]={"fast_code":"unregistered"}
    assert not FeatureSet(cfg).has_any_model()


@pytest.mark.parametrize("profile", ["balanced", "high", "max"])
@pytest.mark.parametrize("integrated", [False, True])
def test_forced_workstation_profile_cannot_enable_text_defaults_on_aux_only_hardware(profile, integrated):
    import tomllib
    from local_ai_hub.config import deep_merge
    from local_ai_hub.hardware import profile_overrides

    with (SRC.parent / "defaults.toml").open("rb") as f:
        defaults = tomllib.load(f)
    hardware = {
        "profile": profile, "platform": "win32", "arch": "AMD64",
        "ram": {"total_gb": 32},
        "gpus": [{"vendor": "intel", "name": "Intel Arc", "integrated": True, "vram_mb": 0}] if integrated else [],
        "npus": [{"vendor": "intel", "name": "Intel AI Boost"}] if integrated else [],
    }
    # Provider opt-in alone is not a per-role model override.
    cfg = deep_merge(deep_merge(defaults, profile_overrides(profile, hardware)), {"ollama": {"enabled": True}})
    cfg["_hardware"] = hardware
    fs = FeatureSet(cfg)
    assert not any(cfg["models"][key] for key in ("general", "fast_code", "background_code", "heavy_code",
                                                 "reasoning", "draft_code", "vision", "opencode"))
    assert not fs.tasks and not fs.subagents and not fs.vision
    assert not {"reason", "assist", "complete_code"}.intersection(fs.supported_task_actions())
    assert not {"delegate", "solve"}.intersection(fs.supported_repo_actions())
    assert "review_diff" in fs.supported_repo_actions()  # AST mode needs no text model.
    assert fs.preprocessing and not fs.embedding_retrieval_enabled and fs.laya_enabled
    assert fs.embedding_disabled_reason == "nomic_embedding_route_unavailable"
    assert cfg["preprocessing"]["model"] == "gemma4:e2b-it-qat-q4_0"
    assert cfg["background_gpu"]["enabled"] is False and cfg["background_gpu"]["cpu_fallback_enabled"] is True
    assert cfg["models"]["embedding"] == "nomic-ai/nomic-embed-text-v2-moe"
    assert cfg["models"]["embedding_backend"] == "llama_cpp"
    assert cfg["models"]["embedding_device"] == "cpu"


@pytest.mark.parametrize("profile", ["cpu", "integrated", "low", "balanced", "medium"])
def test_legacy_profile_labels_do_not_change_exact_nomic_device_route(profile):
    from local_ai_hub.hardware import profile_overrides

    hardware = {"platform": "win32", "arch": "AMD64", "ram": {"total_gb": 32},
                "gpus": [{"vendor": "nvidia", "name": "RTX 5070 Ti",
                          "integrated": False, "vram_mb": 16384}]}
    models = profile_overrides(profile, hardware)["models"]
    assert models["embedding"] == "nomic-ai/nomic-embed-text-v2-moe"
    assert models["embedding_backend"] == "llama_cpp"
    assert models["embedding_device"] == "cuda:0"
    assert models["embedding_digest"] == "a6546bdf4e46288c93d79e6292bbdd8efa7ca87c242a8e60afa9cbacdc641471"


@pytest.mark.parametrize("profile", ["high", "max"])
def test_high_nvidia_embedding_profile_selects_only_cuda0(profile):
    from local_ai_hub.hardware import profile_overrides

    hardware = {"platform": "win32", "arch": "AMD64", "ram": {"total_gb": 32},
                "gpus": [{"vendor": "nvidia", "name": "RTX 5070 Ti",
                          "integrated": False, "vram_mb": 16384}]}
    models = profile_overrides(profile, hardware)["models"]
    assert models["embedding"] == "nomic-ai/nomic-embed-text-v2-moe"
    assert models["embedding_backend"] == "llama_cpp"
    assert models["embedding_device"] == "cuda:0"


def test_high_integrated_or_missing_inventory_never_selects_nomic_auto_accelerator():
    from local_ai_hub.hardware import profile_overrides

    for hardware in (
        {"platform": "win32", "arch": "AMD64", "ram": {"total_gb": 32},
         "gpus": [{"vendor": "intel", "name": "Intel Arc", "integrated": True, "vram_mb": 0}],
         "npus": [{"vendor": "intel", "name": "Intel AI Boost"}]},
        {"ram": {"total_gb": 32}},
    ):
        models = profile_overrides("high", hardware)["models"]
        assert models["embedding_backend"] == "llama_cpp"
        assert models["embedding_device"] == "cpu"


@pytest.mark.parametrize("hardware,expected", [
    ({"platform": "win32", "arch": "AMD64", "ram": {"total_gb": 32},
      "gpus": [{"vendor": "nvidia", "name": "RTX 5070 Ti", "integrated": False, "vram_mb": 16384}]},
     "gemma4:12b-it-q4_K_M"),
    ({"platform": "darwin", "arch": "arm64", "ram": {"total_gb": 32},
      "gpus": [{"vendor": "apple", "name": "Apple GPU", "integrated": True, "unified_memory_mb": 32768}]},
     "gemma4:12b-it-q4_K_M"),
])
def test_forced_upper_profile_preserves_supported_discrete_or_apple_unified_defaults(hardware, expected):
    from local_ai_hub.hardware import profile_overrides

    overrides = profile_overrides("high", hardware)
    assert overrides["models"]["general"] == expected
    assert overrides["ollama"]["enable_vulkan"] is False


def test_deferred_inventory_does_not_claim_known_aux_only_topology():
    from local_ai_hub.hardware import profile_overrides

    # Missing inventory cannot qualify a hardware-specific default route.
    assert profile_overrides("high", {"ram": {"total_gb": 32}})["models"]["general"] == ""
