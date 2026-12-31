from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from local_ai_hub import http_server, mcp_server, mcp_tools_recipe_candidates, state_paths
from local_ai_hub.http_routes_post import build_recipe_discovery_response, build_recipe_experiment_response
from local_ai_hub.operation_contracts import operation_actions
from local_ai_hub.recipe_candidate_store import RecipeCandidateStore


_ROOT = Path(__file__).resolve().parents[1]
_CLI = _ROOT / "tools" / "recipe_discovery.py"


def _experiment(*, baseline: bool = True, threads: int = 4) -> dict:
    candidate = {
        "id": f"candidate-{threads}",
        "qualification_status": "candidate",
        "role": "embedding",
        "model_identity": {"id": "model", "revision": "r1", "sha256": "a" * 64},
        "runtime_identity": {"id": "runtime", "version": "v1", "closure_sha256": "b" * 64},
        "capability_predicates": {"requires": ["avx2"]},
        "recipe": {"threads": threads},
    }
    spec = {
        "workload": {"suite_id": "suite-v1", "data_sha256": "c" * 64},
        "seed": 7,
        "methodology": {"id": "quality-latency-v1"},
    }
    return {"candidate": candidate, "spec": spec, "baseline": baseline}


def test_http_experiment_plan_is_read_only_and_returns_missing_evidence(monkeypatch, tmp_path):
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_args, **_kwargs: tmp_path)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={"server": {}}), raising=False)
    first, second = _experiment(), _experiment(baseline=False, threads=8)

    result = build_recipe_experiment_response({
        "action": "experiment_plan", "experiments": [first, second], "max_experiments": 1,
    })

    assert result["success"] is True
    schedule = result["schedule"]
    assert schedule["execution"]["performed"] is False
    assert [row["status"] for row in schedule["results"]] == [
        "awaiting_explicit_authorization", "budget_exhausted",
    ]
    assert schedule["results"][0]["recipe"] == {"threads": 4}
    assert "runtime_closure_receipt_missing" in schedule["execution_blockers"]
    assert "task_run_origin_authentication_missing" in schedule["execution_blockers"]
    assert RecipeCandidateStore(tmp_path).list_versions() == []


def test_mcp_experiment_plan_is_registered_and_read_only(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server, "operation_enabled", lambda _features, _tool: True)
    monkeypatch.setattr(mcp_server, "validate_operation_arguments", lambda _tool, _action, _args: None)
    monkeypatch.setattr(mcp_server, "CFG", {"server": {"state_dir": str(tmp_path)}})
    monkeypatch.setattr(mcp_server, "_compact", lambda result, _projection: result)
    request = {"experiments": [_experiment()], "max_experiments": 1}

    result = mcp_tools_recipe_candidates.local_ai_recipe_candidates(
        action="experiment_plan", request=request,
    )

    assert "experiment_plan" in operation_actions("local_ai_recipe_candidates")
    assert result["success"] is True
    assert result["schedule"]["execution"]["performed"] is False
    assert result["schedule"]["results"][0]["status"] == "awaiting_explicit_authorization"


def test_mcp_discovery_plan_uses_mcp_config_without_http_app(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server, "operation_enabled", lambda _features, _tool: True)
    monkeypatch.setattr(mcp_server, "validate_operation_arguments", lambda _tool, _action, _args: None)
    monkeypatch.setattr(mcp_server, "CFG", {"server": {"state_dir": str(tmp_path)}})
    monkeypatch.setattr(mcp_server, "_compact", lambda result, _projection: result)
    monkeypatch.setattr(http_server, "APP", None, raising=False)
    request = {
        "role": "embedding",
        "candidate_catalog": "selected_stock_models",
        "hardware": {"capabilities": {"cuda": True}, "available_resources": {"ram_gib": 32},
                     "static_capabilities": {"os": "windows", "architecture": "amd64"}},
        "benchmark_suite": {
            "suite_id": "embed-v1", "data_sha256": "c" * 64, "seed": 7,
            "methodology": {"id": "quality-latency-v1"}, "max_experiments": 2,
        },
    }

    result = mcp_tools_recipe_candidates.local_ai_recipe_candidates(action="plan", request=request)

    planned = result["experiment_schedule_plan"]
    assert planned["execution"]["performed"] is False
    assert planned["results"]
    assert all(row["status"] == "awaiting_explicit_authorization" for row in planned["results"])
    assert "candidate_store_unavailable" not in planned["execution_blockers"]


def test_discovery_plan_auto_binds_baseline_and_options_to_store_schedule(monkeypatch, tmp_path):
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *_args, **_kwargs: tmp_path)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={"server": {}}), raising=False)
    candidate = {
        "id": "recipe-candidate",
        "model_id": "approved/model@rev1",
        "backend_id": "native-cpu@build1",
        "qualification_status": "candidate",
        "roles": ["embedding"],
        "requires": ["avx2"],
        "capability_predicates": {"requires": ["avx2"]},
        "model_identity": {"id": "approved/model", "revision": "rev1", "sha256": "a" * 64},
        "runtime_identity": {"id": "native-cpu", "version": "build1", "closure_sha256": "b" * 64},
        "runtime_supported_parameters": ["threads"],
        "recipe": {"threads": 4},
        "experiment_options": [
            {"id": "threads-8", "parameters": {"threads": 8}, "expected_gain": 0.1},
        ],
    }
    request = {
        "role": "embedding",
        "hardware": {"capabilities": {"avx2": True}, "available_resources": {"ram_gib": 16}},
        "candidates": [candidate],
        "benchmark_suite": {
            "suite_id": "embed-heldout-v1",
            "data_sha256": "c" * 64,
            "seed": 7,
            "methodology": {"id": "embedding-quality-v1"},
            "max_experiments": 2,
        },
    }

    result = build_recipe_discovery_response(request)

    planned = result["experiment_schedule_plan"]
    assert planned["execution"]["performed"] is False
    assert [row["baseline"] for row in planned["results"]] == [True, False]
    assert [row["status"] for row in planned["results"]] == [
        "awaiting_explicit_authorization", "awaiting_explicit_authorization",
    ]
    assert [row["parameters"] for row in planned["results"]] == [
        {"threads": 4}, {"threads": 8},
    ]
    assert all(len(row["experiment_id"]) == 64 for row in planned["results"])


def test_cli_experiment_plan_reads_stdin_and_never_executes(tmp_path):
    request = {"experiments": [_experiment()], "max_experiments": 1}
    result = subprocess.run(
        [sys.executable, str(_CLI), "--plan-experiments", "-", "--state-dir", str(tmp_path.resolve())],
        input=json.dumps(request), capture_output=True, text=True, cwd=_ROOT, check=False,
    )

    assert result.returncode == 0, result.stderr
    schedule = json.loads(result.stdout)["schedule"]
    assert schedule["execution"]["performed"] is False
    assert schedule["results"][0]["status"] == "awaiting_explicit_authorization"
