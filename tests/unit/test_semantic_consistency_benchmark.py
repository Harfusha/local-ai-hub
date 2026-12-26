from __future__ import annotations

import importlib.util
import hashlib
import json
from pathlib import Path

import pytest


def test_quality_metrics_leave_undefined_denominators_unknown():
    from tools.benchmark_semantic_consistency import _metric

    assert _metric(0, 0, 0)["precision_ppm"] is None
    assert _metric(0, 0, 0)["recall_ppm"] is None
    assert _metric(0, 0, 2)["precision_ppm"] is None
    assert _metric(0, 0, 2)["recall_ppm"] == 0
    assert _metric(0, 2, 0)["precision_ppm"] == 0
    assert _metric(0, 2, 0)["recall_ppm"] is None


def test_semantic_consistency_benchmark_is_reproducible_and_marks_unmeasured_metrics():
    spec = importlib.util.find_spec("tools.benchmark_semantic_consistency")
    assert spec is not None, "seeded semantic consistency benchmark is missing"
    from tools.benchmark_semantic_consistency import run_benchmark

    first = run_benchmark(root=".", seed=17)
    second = run_benchmark(root=".", seed=17)
    another_seed = run_benchmark(root=".", seed=18)

    assert first["benchmark"] == "seeded_contract_detector_v1"
    assert first["dataset"] == second["dataset"]
    assert first["seed"] == second["seed"] == 17
    assert first["metadata"]["case_count"] == len(first["raw_cases"]) == 64
    assert first["raw_cases"] == second["raw_cases"]
    assert first["raw_cases"] != another_seed["raw_cases"]
    assert first["metrics"]["detector"]["recall_ppm"] == 1_000_000
    assert first["metrics"]["detector"]["precision_ppm"] == 1_000_000
    assert first["metrics"]["required_scope_coverage"] == {
        "covered_cases": 32,
        "total_cases": 32,
    }
    assert first["metrics"]["ordinary_workflow_comparison"]["value"] is None
    assert first["metrics"]["cloud_tokens"]["value"] is None
    assert first["metadata"]["repository_revision"]
    assert first["metadata"]["runtime_version"]
    assert Path(first["metadata"]["implementation_path"]).resolve() == (
        Path.cwd() / "src/local_ai_hub/agent_consistency.py"
    ).resolve()
    assert len(first["metadata"]["dataset_sha256"]) == 64
    assert all(len(value) == 64 for value in first["metadata"]["source_sha256"].values())


def test_semantic_consistency_benchmark_writes_raw_result_artifact(tmp_path):
    import tools.benchmark_semantic_consistency as benchmark

    writer = getattr(benchmark, "write_benchmark", None)
    assert callable(writer), "benchmark result artifact writer is missing"
    output = tmp_path / "semantic-evaluation.json"

    result = writer(output, root=".", seed=17)

    saved = json.loads(output.read_text(encoding="utf-8"))
    assert saved["metadata"] == result["metadata"]
    assert len(saved["raw_cases"]) == 64
    assert saved["raw_cases"][0]["backend_source"]


def test_semantic_critic_seeded_cases_cover_required_defect_families():
    from tools.benchmark_semantic_consistency import _seeded_critic_cases

    first = _seeded_critic_cases(17)
    assert first == _seeded_critic_cases(17)
    assert first != _seeded_critic_cases(18)
    assert len(first) == 32
    assert {case["category"] for case in first} == {
        "missing_validation",
        "api_contract_mismatch",
        "documentation_mismatch",
        "dependent_module_unupdated",
        "missing_test",
        "invalid_evidence",
        "omitted_inventory",
        "false_completion",
        "stale_knowledge",
        "indirect_dependency",
        "interrupted_migration",
        "incorrectly_rejected_finding",
        "refund_boundary",
        "currency_rounding",
        "reservation_release",
        "discount_tax_order",
    }
    assert all(len(case["sources"]) >= 2 for case in first)
    assert all(case["task"].strip() and case["focus"].strip() for case in first)
    assert {case["expected"] for case in first} == {False, True}


def test_critic_benchmark_measures_service_generation_with_stub_postprocessor(tmp_path):
    from types import SimpleNamespace

    from local_ai_hub.services import LocalAIServices
    from tools.benchmark_semantic_consistency import run_critic_benchmark

    class Guard:
        def structured_evidence(self, evidence, *, limit):
            return [
                {"evidence_id": item["evidence_id"], "path": item["path"]}
                for item in evidence[:limit]
            ]

        @staticmethod
        def _contract_association(backend, frontend, backend_raw, frontend_raw):
            from local_ai_hub.agent_consistency import AgentConsistencyGuard
            return AgentConsistencyGuard._contract_association(
                backend, frontend, backend_raw, frontend_raw,
            )

        def postprocess_model_claims(self, evidence, claims, request):
            for item in evidence:
                source = Path(request.root, item["path"])
                assert source.is_file()
                assert hashlib.sha256(source.read_bytes()).hexdigest() == item["file_sha256"]
            warnings = [
                SimpleNamespace(
                    code="semantic_critic_finding",
                    message=claim["claim"],
                    evidence_ids=tuple(claim["evidence_ids"]),
                )
                for claim in claims
            ]
            return {
                "claims": tuple(claims),
                "warnings": tuple(warnings),
                "authoritative_evidence_ids": tuple(item["evidence_id"] for item in evidence),
            }

    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"models": {"semantic_critic_model": "qwen3.5:9b-nvfp4"}}
    service.consistency_guard = Guard()
    service.scheduler = SimpleNamespace(pending_count=lambda: 0)
    digest_reads = []

    def model_digest(model, *, force_refresh=False):
        digest_reads.append((model, force_refresh))
        return "a" * 64

    service.runtime = SimpleNamespace(model_digest=model_digest)
    service._repo_cached = lambda _op, _root, _params, compute: compute()
    calls = []
    semantic_prompts = []
    semantic_formats = []

    def generate(_model, prompt, *_args, **kwargs):
        source = kwargs["source"]
        calls.append(source)
        if source == "semantic-critic":
            semantic_prompts.append(_args[0])
            semantic_formats.append(kwargs["format"])
            response = (
                '{"findings":[{"verdict":"defect","claim":"frontend omits backend field","criterion":"",'
                    '"evidence_ids":["positive-source-0","positive-source-1"]}]}'
                if "positive-source-0" in prompt
                else (
                    '{"findings":[{"verdict":"defect","claim":"backend and frontend endpoints differ","criterion":"",'
                    '"evidence_ids":["unlinked-source-0","unlinked-source-1"]}]}'
                    if "unlinked-source-0" in prompt else '{"findings":[]}'
                )
            )
        else:
            response = '{"defect":true}' if "positive-source-0" in prompt else '{"defect":false}'
        return {
            "success": True,
            "text": response,
            "model": _model,
            "_lah_provider": "ollama" if "negative-source-0" not in prompt else "unverified",
            "prompt_eval_count": 11,
            "eval_count": 4,
            "total_duration_ns": 100_000_000,
        }

    service._generate = generate
    cases = [
        {
            "id": "negative", "category": "api_contract_mismatch", "expected": True,
            "task": "Review the checkout response contract.", "focus": "Checkout client and server response fields agree.",
            "sources": [
                {"path": "server.py", "text": "GET /checkout returns field x."},
                {"path": "client.ts", "text": "GET /checkout expects field y."},
            ],
        },
        {
            "id": "positive", "category": "api_contract_mismatch", "expected": True,
            "task": "Review the checkout response contract.", "focus": "Checkout client and server response fields agree.",
            "sources": [
                {"path": "server.py", "text": "GET /checkout returns field x."},
                {"path": "client.ts", "text": "GET /checkout expects field missing."},
            ],
        },
        {
            "id": "unlinked", "category": "api_contract_mismatch", "expected": False,
            "task": "Review whether these endpoint examples are connected.",
            "focus": "Report a cross-file mismatch only when a source link is proven.",
            "sources": [
                {"path": "backend/users.py", "text": "GET /resource_00/{id} -> Resource00 {id: string}; error RESOURCE_ERROR_547339"},
                {"path": "frontend/users.ts", "text": "GET /teams/00/{id} -> Team00 {id: string}; handles TEAM_ERROR_547339"},
            ],
        },
    ]

    result = run_critic_benchmark(
        service=service,
        root=str(Path(__file__).resolve().parents[2]),
        cases=cases,
        revision="revision-1",
        seed=17,
    )

    assert calls == ["review", "semantic-critic"] * 3
    assert 'at most four concise findings' in semantic_prompts[0]
    assert semantic_formats[0]["properties"]["findings"]["maxItems"] == 4
    assert result["metrics"]["semantic_critic"] == {
        "true_positive": 1,
        "false_positive": 0,
        "false_negative": 0,
        "precision_ppm": 1_000_000,
        "recall_ppm": 1_000_000,
    }
    assert result["metrics"]["critic_quality_coverage"] == {
        "verified_cases": 2, "unverified_cases": 1, "unverified_positive_cases": 1,
    }
    comparison = result["metrics"]["ordinary_workflow_comparison"]
    paired = result["metrics"]["paired_quality"]
    assert paired["measured_cases"] == 2 and paired["total_cases"] == 3
    assert paired["baseline"]["true_positive"] == 1
    assert paired["critic"]["true_positive"] == 1
    assert comparison["critic_generation_cases"] == 3
    assert comparison["critic_cases"] == 2
    assert comparison["baseline_tokens"] == 45
    assert comparison["with_critic_tokens"] == 90
    assert comparison["net_tokens_saved"] == -45
    assert comparison["paired_token_measurement"] == {
        "measured_cases": 3,
        "total_cases": 3,
        "baseline_tokens": 45,
        "critic_tokens": 45,
        "with_critic_tokens": 90,
        "net_tokens_saved": -45,
    }
    assert result["raw_cases"][0]["critic_model_output"]
    assert result["raw_cases"][0]["critic_identity_verified"] is False
    assert result["raw_cases"][0]["critic_findings"] == []
    assert result["raw_cases"][0]["observed_defect"] is None
    assert result["raw_cases"][1]["critic_identity_verified"] is True
    assert result["raw_cases"][1]["critic_findings"]
    assert result["raw_cases"][2]["critic_findings"] == []
    assert result["raw_cases"][2]["observed_defect"] is False
    assert result["benchmark"] == "production_semantic_critic_v3"
    assert result["metrics"]["by_category"]["api_contract_mismatch"] == {
        "true_positive": 1,
        "false_positive": 0,
        "false_negative": 0,
        "precision_ppm": 1_000_000,
        "recall_ppm": 1_000_000,
    }
    assert result["metadata"]["model_digest"] == "a" * 64
    assert [call for call in digest_reads if call[1]] == [("qwen3.5:9b-nvfp4", True)] * 2
    assert result["metadata"]["review_independence"] == "same_model_refinement"
    assert result["metadata"]["critic_identity_policy"].startswith("Only successful reviews")
    assert "Paired scope or frontend/backend paths do not prove a relationship" in semantic_prompts[0]
    assert "cross-file findings require a shared route, operation ID, DTO/type reference, or import proven by source" in semantic_prompts[0]

    import pytest

    refreshed = iter(["a" * 64, "b" * 64])
    original_digest = service.runtime.model_digest

    def changed_digest(model, *, force_refresh=False):
        return next(refreshed) if force_refresh else original_digest(model)

    service.runtime.model_digest = changed_digest
    with pytest.raises(RuntimeError, match="model digest changed"):
        run_critic_benchmark(service=service, root=str(Path(__file__).resolve().parents[2]), cases=cases, revision="revision-1", seed=17)
    service.runtime.model_digest = original_digest

    def unverified_generate(*args, **kwargs):
        return {**generate(*args, **kwargs), "_lah_provider": "unverified"}

    service._generate = unverified_generate
    unverified = run_critic_benchmark(
        service=service, root=str(Path(__file__).resolve().parents[2]),
        cases=cases, revision="revision-1", seed=17,
    )
    assert unverified["metrics"]["semantic_critic"] is None
    assert unverified["metrics"]["by_category"]["api_contract_mismatch"] is None
    assert unverified["metrics"]["paired_quality"]["measured_cases"] == 0
    assert unverified["metrics"]["critic_quality_coverage"]["unverified_cases"] == 3

    import shutil
    import pytest

    root = Path(__file__).resolve().parents[2]
    paths = ("src/local_ai_hub/agent_consistency.py", "src/local_ai_hub/service_context.py",
             "tools/benchmark_semantic_consistency.py")
    for relative in paths:
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / relative, destination)

    def drifting_generate(*args, **kwargs):
        (tmp_path / paths[0]).write_text("changed", encoding="utf-8")
        return unverified_generate(*args, **kwargs)

    service._generate = drifting_generate
    with pytest.raises(RuntimeError, match="benchmark source changed"):
        run_critic_benchmark(service=service, root=str(tmp_path), cases=cases, revision="revision-1")


def test_baseline_verdict_requires_verified_provider_and_boolean_json():
    from tools.benchmark_semantic_consistency import _baseline_defect

    call = {"success": True, "provider_verified": True, "response": '{"defect":false}'}
    assert _baseline_defect(call) is False
    assert _baseline_defect({**call, "response": '{"defect":true}'}) is True
    assert _baseline_defect({**call, "provider_verified": False}) is None
    assert _baseline_defect({**call, "response": '{"defect":"false"}'}) is None
    assert _baseline_defect({**call, "response": "unstructured"}) is None


def test_critic_benchmark_rejects_unverifiable_model_digest():
    from types import SimpleNamespace

    from tools.benchmark_semantic_consistency import run_critic_benchmark

    service = SimpleNamespace(
        config={"models": {"semantic_critic_model": "critic-model"}},
        consistency_guard=object(),
        runtime=SimpleNamespace(model_digest=lambda _model, **_kwargs: "unknown"),
        _semantic_critic=lambda *_args: {},
    )

    with pytest.raises(RuntimeError, match="verified installed digest"):
        run_critic_benchmark(service=service, root=".", revision="revision-1")


def test_live_critic_benchmark_uses_isolated_app_and_closes_it(monkeypatch):
    import tools.benchmark_semantic_consistency as benchmark
    from local_ai_hub import app_runtime

    captured = {}
    config = {
        "server": {"state_dir": "user-state"},
        "models": {},
        "prewarm": {"enabled": True},
        "resilience": {"watchdog_enabled": True},
        "background_gpu": {"enabled": True},
        "ollama": {"url": "http://configured-provider"},
    }

    class FakeApp:
        def __init__(self):
            captured["config"] = app_runtime.load_config()
            captured["state_dir"] = captured["config"]["server"]["state_dir"]
            self.services = object()
            self.consistency_guard = object()
            self.repo_tools = object()

        def close(self, *, timeout):
            captured["close_timeout"] = timeout
            return True

    def run_critic_benchmark(**kwargs):
        captured["service"] = kwargs["service"]
        captured["root"] = kwargs["root"]
        captured["revision"] = kwargs["revision"]
        return {"benchmark": "production_semantic_critic_v1"}

    monkeypatch.setattr(benchmark, "load_config", lambda: config)
    monkeypatch.setattr(benchmark, "LocalAIApp", FakeApp)
    monkeypatch.setattr(benchmark, "run_critic_benchmark", run_critic_benchmark)
    monkeypatch.setattr(benchmark, "_repository_revision", lambda _guard, _root: "revision-1")

    result = benchmark.run_live_critic_benchmark(
        root=str(Path(__file__).resolve().parents[2]),
        model="qwen3.5:9b-nvfp4",
        cases=[],
        seed=17,
    )

    assert result["benchmark"] == "production_semantic_critic_v1"
    assert captured["config"]["models"]["semantic_critic_model"] == "qwen3.5:9b-nvfp4"
    assert captured["config"]["server"]["state_dir"] != "user-state"
    assert captured["config"]["ollama"]["url"] == "http://configured-provider"
    assert captured["config"]["prewarm"]["enabled"] is False
    assert captured["config"]["resilience"]["watchdog_enabled"] is False
    assert captured["revision"] == "revision-1"
    assert captured["close_timeout"] > 0
    assert config["server"]["state_dir"] == "user-state"
    assert not Path(captured["state_dir"]).exists()
