from __future__ import annotations

import json
import io
import importlib.util
import subprocess
import sys
from pathlib import Path

from local_ai_hub.recipe_candidate_store import RecipeCandidateStore, TrustedRecipeEvidence


_ROOT = Path(__file__).resolve().parents[1]
_CLI = _ROOT / "tools" / "recipe_discovery.py"


def _run(*args: str, input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(_CLI), *args],
        cwd=_ROOT,
        input=input_text,
        capture_output=True,
        text=True,
        check=False,
    )


def _publish_one_version(state_dir: Path) -> dict:
    candidate = {
        "id": "nomic-portable-test",
        "qualification_status": "qualified",
        "role": "embedding",
        "model_identity": {"id": "approved/nomic-embed", "revision": "rev-1", "sha256": "a" * 64},
        "runtime_identity": {"id": "cpu-runtime", "version": "1.0", "closure_sha256": "b" * 64},
        "capability_predicates": {"requires": ["avx2"], "min_ram_gib": 8},
        "recipe": {"threads": 4, "batch_size": 16},
    }
    model = candidate["model_identity"]
    runtime = candidate["runtime_identity"]
    measurement = {
        "measurement_id": "measurement-1",
        "experiment_id": "experiment-baseline-1",
        "candidate_id": candidate["id"],
        "model_id": model["id"],
        "model_revision": model["revision"],
        "model_sha256": model["sha256"],
        "runtime_id": runtime["id"],
        "runtime_version": runtime["version"],
        "runtime_sha256": runtime["closure_sha256"],
        "completed": True,
        "truncated": False,
        "fallback_used": False,
        "synthetic": False,
        "native_execution": True,
        "physical_device_placement": True,
        "cleanup_confirmed": True,
        "receipt_sha256": "c" * 64,
        "quality_score": 0.95,
        "duration_ms": 450,
    }
    return RecipeCandidateStore(state_dir).publish(
        candidate,
        TrustedRecipeEvidence._from_trusted_caller([measurement]),
    )


def test_cli_keeps_json_stdin_discovery_behavior():
    request = {
        "hardware": {"capabilities": {}, "available_resources": {"ram_gib": 4}},
        "candidates": [],
        "role": "embedding",
    }
    result = _run("--input", "-", input_text=json.dumps(request))

    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert output["baseline"] is None
    assert output["execution"]["performed"] is False


def test_cli_auto_detects_hardware_when_json_omits_it(monkeypatch):
    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_under_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({
        "candidates": [], "role": "embedding"
    })))
    snapshot = {
        "capabilities": {"cpu": True}, "available_resources": {"ram_mib": 2048},
        "static_inventory": {}, "sample_provenance": {}, "unknowns": [],
    }

    result = cli._read_input("-", hardware_detector=lambda: snapshot)

    assert result["hardware_evidence"]["source"] == "local_detection"
    assert result["hardware_evidence"]["snapshot"] == snapshot
    assert result["execution"]["performed"] is False


def test_cli_forwards_attempt_ids_as_unverified_suppression_hints(monkeypatch):
    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_attempt_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    request = {
        "hardware": {"capabilities": {}, "available_resources": {"ram_mib": 8192}},
        "candidates": [{
            "id": "recipe-cpu", "model_id": "approved/model", "backend_id": "cpu",
            "roles": ["embedding"], "qualification_status": "qualified",
            "requires": [],
            "model_identity": {"id": "approved/model", "revision": "r1", "sha256": "a" * 64},
            "runtime_identity": {"id": "cpu-runtime", "version": "1", "closure_sha256": "b" * 64},
            "recipe": {"threads": 4}, "experiment_options": [{
                "id": "threads-8", "parameters": {"threads": 8}, "expected_gain": 0.1
            }],
        }],
        "role": "embedding",
    }
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(request)))
    initial = cli._read_input("-")
    experiment_id = initial["benchmark"]["schedule"][0]["experiment_id"]
    request["attempted_experiment_ids"] = [experiment_id]
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(request)))

    result = cli._read_input("-")

    assert result["attempt_history"] == {
        "source": "caller_supplied", "verified_receipts": False, "persistent": False,
        "store_read_succeeded": False, "stored_id_count": 0,
    }
    assert result["benchmark"]["schedule"][0]["status"] == "attempted_unqualified"


def test_cli_lists_empty_store_without_activation(tmp_path: Path):
    result = _run("--list-candidates", "--state-dir", str(tmp_path))

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "candidate_versions": [],
        "execution": {"activation_performed": False, "performed": False},
    }


def test_cli_lists_persisted_versions_unchanged(tmp_path: Path):
    expected = _publish_one_version(tmp_path)
    assert RecipeCandidateStore(tmp_path).list_persisted_experiment_ids() == ["experiment-baseline-1"]
    result = _run("--list-candidates", "--state-dir", str(tmp_path))

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["candidate_versions"] == [expected]


def test_cli_planning_reads_persisted_attempt_suppression_ids(tmp_path: Path, monkeypatch):
    _publish_one_version(tmp_path)
    spec = importlib.util.spec_from_file_location("recipe_discovery_cli_store_test", _CLI)
    assert spec and spec.loader
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({
        "candidates": [], "role": "embedding"
    })))

    result = cli._read_input("-", state_dir=str(tmp_path))

    assert result["attempt_history"] == {
        "source": "local_store", "verified_receipts": False, "persistent": True,
        "store_read_succeeded": True, "stored_id_count": 1,
    }


def test_cli_requires_explicit_state_directory_for_listing():
    result = _run("--list-candidates")

    assert result.returncode == 2
    assert "--state-dir is required with --list-candidates" in result.stderr


def test_cli_rejects_relative_state_directory():
    result = _run("--list-candidates", "--state-dir", "relative-state")

    assert result.returncode == 2
    assert "--state-dir must be an absolute path" in result.stderr
