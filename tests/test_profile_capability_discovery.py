"""Static profile discovery must agree with effective configured capability.

No provider, model loading, real host inventory or operator config is needed.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_tool_schemas
from local_ai_hub.hardware import choose_profile
from local_ai_hub.operation_contracts import HARDWARE_PROFILE_ORDER

COMPLEX_TASKS = {
    "complete_code", "scaffold", "speculative_draft",
    "eval_suite", "eval_drift",
}
ADVISORY_TASKS = {"delegate", "explore", "reason", "review", "second_opinion", "batch", "continue"}
CHEAP_TASKS = {
    "compress", "route", "prompt_eval", "status", "wait", "result", "cancel",
    "submit", "retry", "transcribe", "browser", "evaluation_record",
    "evaluation_report", "candidate_create", "candidate_advance", "candidate_promote",
}
CHEAP_REPO = {"search", "code_index", "context", "review_diff", "generate_tests", "preprocess_status"}
WORK_LIFECYCLE = {"status", "wait", "get", "cancel"}
VRAM = {"cpu": 0, "integrated": 0, "low": 4096,
        "balanced": 8192, "medium": 12288, "high": 16384, "max": 24576}


def synthetic_inventory(profile: str, *, actual: str | None = None) -> dict:
    physical = actual or profile
    gpus = [] if physical == "cpu" else (
        [{"vendor": "intel", "name": "Intel Arc", "integrated": True, "vram_mb": 0}]
        if physical == "integrated"
        else [{"vendor": "nvidia", "name": "Synthetic CUDA GPU", "integrated": False,
               "vram_mb": VRAM[physical], "has_fp4": physical in {"high", "max"}}]
    )
    return {"profile": profile, "platform": "win32", "os": "windows", "arch": "AMD64",
            "ram": {"total_gb": 32, "available_gb": 16}, "gpus": gpus,
            "npus": [{"vendor": "intel", "name": "Intel AI Boost"}] if physical == "integrated" else [],
            "openvino_devices": [], "has_fp4": physical in {"high", "max"},
            "basalt": {"compatible": False}}


def effective_config(profile: str, *, deferred: bool, actual: str | None = None,
                     overrides: str = "") -> dict:
    with tempfile.TemporaryDirectory(prefix="hub-profile-test-") as directory:
        path = Path(directory) / "config.toml"
        path.write_text(
            '[local_ai_hub]\nconfig_schema_version = 1\n'
            f'[hardware]\nprofile = "{profile}"\nauto_tune = true\n'
            + overrides, encoding="utf-8",
        )
        with patch("local_ai_hub.hardware.detect_hardware",
                   return_value=synthetic_inventory(profile, actual=actual)) as detect:
            result = load_config(path, probe_hardware=not deferred,
                                 include_capability_evidence=False)
            if deferred:
                detect.assert_not_called()
            else:
                detect.assert_called_once_with(profile)
        return result


class ProfileCapabilityDiscoveryTests(unittest.TestCase):
    def assert_discovery(self, cfg, *, simple: bool, complex: bool, explicit_vision=False):
        fs = FeatureSet(cfg)
        task = set(fs.supported_task_actions())
        repo = set(fs.supported_repo_actions())
        work = set(fs.supported_work_actions())
        self.assertEqual(fs.tasks, simple)
        self.assertEqual(fs.has_any_model(), simple)
        self.assertEqual(fs.search_summaries, simple)
        self.assertEqual("assist" in task, simple)
        self.assertEqual(ADVISORY_TASKS & task, ADVISORY_TASKS if simple else set())
        self.assertEqual(COMPLEX_TASKS & task, COMPLEX_TASKS if complex else set())
        self.assertEqual({"delegate", "solve"} & repo, {"delegate", "solve"} if complex else set())
        expected_work = {"submit", "continue"} if fs.bounded_work_enabled else set()
        self.assertEqual({"submit", "continue"} & work, expected_work)
        self.assertTrue(CHEAP_TASKS <= task, CHEAP_TASKS - task)
        self.assertTrue(CHEAP_REPO <= repo, CHEAP_REPO - repo)
        self.assertTrue(WORK_LIFECYCLE <= work)
        self.assertTrue(fs.preprocessing and fs.laya_enabled)
        # These synthetic configurations carry no qualified Nomic retrieval space.
        self.assertFalse(fs.embedding_retrieval_enabled)
        self.assertEqual(fs.async_job_action_enabled("review_diff"), complex)
        self.assertTrue(fs.async_job_action_enabled("rag_index"))
        # Actual generated MCP selectors, metadata, nested async job schema.
        schemas = generate_mcp_tool_schemas(cfg)
        for tool, actions in (("local_ai_task", task), ("local_ai_repo", repo), ("local_ai_work", work)):
            properties = schemas[tool]["parameters"]["properties"]
            self.assertEqual(set(properties["action"]["enum"]), actions)
            self.assertEqual(set(schemas[tool]["x-operation-contract"]["actions"]), actions)
        job_actions = schemas["local_ai_task"]["parameters"]["properties"]["job_action"]["enum"]
        self.assertIn("rag_index", job_actions)
        self.assertEqual("review_diff" in job_actions, complex)
        self.assertEqual("summarize_results" in schemas["local_ai_repo"]["parameters"]["properties"], simple)
        status = fs.capability_status()
        self.assertEqual(status["bounded_assistance"]["available"], simple)
        self.assertEqual(status["advisory_text"]["available"], simple)
        self.assertEqual(status["semantic_analysis"]["available"], complex)
        self.assertEqual(status["repository_review"]["available"], complex)
        self.assertEqual(status["code_generation"]["available"], complex)
        self.assertEqual(status["bounded_local_work"]["available"], fs.bounded_work_enabled)
        self.assertEqual(status["advisory_text"]["provider_readiness"], "not_checked")
        self.assertEqual(status["advisory_text"]["minimum_profile"], "cpu")
        if not complex:
            self.assertFalse(fs.subagents)
            self.assertEqual(fs.vision, explicit_vision)
            self.assertEqual("vision" in task, explicit_vision)
            self.assertEqual(fs.vision_model, "")
        if not simple:
            self.assertFalse(any("matching local advisory text first" in line for line in fs.specialized_trigger_lines()))
        return fs

    def test_all_seven_empty_deferred_profiles(self):
        for profile in HARDWARE_PROFILE_ORDER:
            with self.subTest(profile=profile):
                cfg = effective_config(profile, deferred=True)
                fs = self.assert_discovery(cfg, simple=False, complex=False)
                self.assertEqual(fs.fast_model, "")
                self.assertEqual(fs.capability_status()["bounded_assistance"]["reason"], "no_configured_local_model")

    def test_all_seven_effective_topologies(self):
        for profile in HARDWARE_PROFILE_ORDER:
            with self.subTest(profile=profile):
                # Shipped defaults deliberately do not enable a text provider.
                defaults = effective_config(profile, deferred=False)
                self.assert_discovery(defaults, simple=False, complex=False)
                # A configured backend is independent of historical evidence.
                cfg = effective_config(profile, deferred=False, overrides='[ollama]\nenabled = true\n')
                simple = profile not in {"cpu", "integrated"}
                fs = self.assert_discovery(cfg, simple=simple, complex=simple)
                self.assertEqual(choose_profile(cfg["_hardware"]["gpus"], 32), profile)
                if profile == "low":
                    self.assertEqual(fs.fast_model, "qwen3.5:2b-q4_K_M")

    def test_explicit_configured_roles_in_deferred_profiles(self):
        for profile in HARDWARE_PROFILE_ORDER:
            with self.subTest(profile=profile):
                cfg = effective_config(profile, deferred=True, overrides='[ollama]\nenabled = true\n[models]\nprimary = "fixture-explicit"\n')
                self.assert_discovery(cfg, simple=True, complex=True)

    def test_forced_workstation_profile_cannot_inflate_physical_ceiling(self):
        for actual in ("cpu", "integrated", "low"):
            with self.subTest(actual=actual):
                cfg = effective_config("high", deferred=False, actual=actual,
                    overrides='[ollama]\nenabled = true\n[models]\nprimary = "fixture-explicit"\n')
                fs = self.assert_discovery(cfg, simple=True, complex=True)
                self.assertEqual(fs.hardware_profile, "high")
                self.assertEqual(fs.text_capability_profile, actual)
                self.assertEqual(fs.capability_status()["advisory_text"]["reason"], None)

    def test_no_role_or_retired_evaluation_receipt_cannot_promote_actions(self):
        base = {"hardware": {"profile": "max"}, "ollama": {"enabled": True},
                "_execution_manifest": {"capabilities": {"semantic_analysis": {"state": "green", "routes": [{"action": "delegate"}]}}}}
        for models in ({}, {"background_code": "only-background"}, {"draft_code": "only-draft"},
                       {"embedding": "only-embedding"}, {"fast_code": " bad "}, {"general": None}):
            with self.subTest(models=models):
                # Ollama can accept a caller-supplied vision model. The retired
                # text receipt must not invent a default or authorize text jobs.
                self.assert_discovery({**base, "models": models}, simple=False, complex=False,
                                      explicit_vision=True)

    def test_provider_route_static_validation_and_exact_mapping(self):
        base = {"hardware": {"profile": "high"}, "models": {"primary": "selected"},
                "ollama": {"enabled": False}}
        for mode, routes, enabled in (
            ("off", {"selected": {"url": "http://127.0.0.1:8080"}}, False),
            ("on", {"unrelated": {"url": "http://127.0.0.1:8080"}}, False),
            ("auto", {"selected": {}}, False),
            ("on", {"selected": {"url": "https://foreign.invalid"}}, False),
            ("on", {"selected": {"url": "http://[bad"}}, False),
            ("on", {"selected": {"url": "http://127.0.0.1:8080"}}, True),
            ("auto", {"selected": {"url": "http://localhost:12438"}}, True),
        ):
            with self.subTest(mode=mode, routes=routes):
                # The only permitted call is a pure static URL validator.
                cfg = {**base, "llama_cpp": {"mode": mode, "models": routes}}
                self.assert_discovery(cfg, simple=enabled, complex=enabled)

    def test_static_basalt_route_does_not_claim_residency(self):
        cfg = {"hardware": {"profile": "high"}, "models": {"primary": "selected", "general": "selected"},
               "ollama": {"enabled": True}, "basalt": {"enabled": True, "model": "selected", "pack": "fixture.basalt"},
               "_hardware": {"profile": "high", "basalt": {"compatible": True, "candidate": {"pack": "fixture"}, "physically_qualified": False}}}
        self.assert_discovery(cfg, simple=True, complex=True)
        invalid = deepcopy(cfg)
        invalid["ollama"]["enabled"] = False
        invalid["_hardware"]["basalt"]["compatible"] = False
        self.assert_discovery(invalid, simple=False, complex=False)

    def test_explicit_named_vision_independent_of_text_route(self):
        for profile in ("low", "high"):
            for vision in ("", "fixture-vision", " malformed "):
                with self.subTest(profile=profile, vision=vision):
                    fs = FeatureSet({"hardware": {"profile": profile}, "models": {"vision": vision}})
                    expected = vision in ("", "fixture-vision")
                    self.assertEqual(fs.vision_model, vision if expected else "")
                    self.assertEqual(fs.vision, expected)
                    self.assertEqual("vision" in fs.supported_task_actions(), expected)
                    self.assertFalse(fs.tasks)

    def test_operating_mode_and_free_resources_do_not_change_catalog(self):
        cfg = effective_config("high", deferred=False, overrides='[ollama]\nenabled = true\n')
        before = FeatureSet(cfg)
        before_schemas = generate_mcp_tool_schemas(cfg)
        after = deepcopy(cfg)
        after["operational_mode"] = {"mode": "gaming"}
        after["_hardware"]["ram"]["available_gb"] = 0.1
        after["_hardware"]["gpus"][0]["free_vram_mb"] = 0
        self.assertEqual(before.enabled_tools, FeatureSet(after).enabled_tools)
        self.assertEqual(before.capability_status(), FeatureSet(after).capability_status())
        self.assertEqual(before_schemas, generate_mcp_tool_schemas(after))

    def test_explicit_task_optout_preserves_independent_cheap_actions(self):
        cfg = {"hardware": {"profile": "high"}, "models": {"primary": "fixture"},
               "features": {"local_models": False}}
        fs = FeatureSet(cfg)
        self.assertFalse(fs.tasks)
        self.assertFalse(fs.complex_text_enabled)
        self.assertTrue({"route", "compress", "status", "wait", "result", "cancel"}
                        <= set(fs.supported_task_actions()))
        self.assertTrue(CHEAP_REPO <= set(fs.supported_repo_actions()))
        self.assertTrue(fs.work_orchestrator and fs.bounded_work_profile_available)
        self.assertFalse(fs.bounded_work_enabled)
        self.assertEqual(set(fs.supported_work_actions()), WORK_LIFECYCLE)
        for action in ("submit", "continue"):
            self.assertEqual(fs.bounded_work_admission_error(action)["error_code"], "bounded_work_disabled")
        self.assertEqual(fs.capability_status()["bounded_assistance"]["reason"], "model_tasks_disabled")


if __name__ == "__main__":
    unittest.main()
