from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from types import ModuleType
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.model_capability_matrix import (
    RERANKER_EVALUATION_ID, RERANKER_PURPOSE, host_fingerprint, load_assist_manifest,
)
from local_ai_hub.reranker import Reranker, _snapshot_digest
from local_ai_hub.reranker_evaluation import OfflineEvaluationReranker


HOST = {
    "platform": "Windows", "os": "windows", "arch": "amd64",
    "cpu": {"name": "Gate Test CPU", "logical_cores": 8},
    "ram": {"total_gb": 16}, "gpus": [], "npus": [],
}
MODEL = "cross-encoder:test"
DIGEST = "c" * 64


def _reranker_receipt() -> dict:
    return {
        "model": MODEL, "model_digest": DIGEST,
        "receipt_id": "reranker-test-receipt", "suite_version": "source-anchored-v1",
        "dataset_hash": "d" * 64, "run_id": "reranker-test-run", "evaluator_id": "reviewed-evaluator",
        "task_kind": "rerank", "purpose": RERANKER_PURPOSE, "evaluation_id": RERANKER_EVALUATION_ID,
        "runtime_fingerprint": "f" * 64,
        "language": "*", "language_coverage": ["cs", "en", "symbol"],
        "operator_reviewed": True, "reviewer_id": "reviewer-1",
        "passed": True, "critical_failures": 0, "case_count": 24,
        "max_candidates": 16, "max_length": 512,
        "retrieval_metrics": {
            "status": "measured", "k": 8,
            "baseline": {"ndcg_at_k": .5, "reciprocal_rank": .4, "recall_at_k": .7},
            "candidate": {"ndcg_at_k": .6, "reciprocal_rank": .5, "recall_at_k": .7},
        },
        "valid_until": "2099-01-01T00:00:00Z",
    }


def _write_green_evidence(path, config) -> None:
    receipt = _reranker_receipt()
    path.write_text(json.dumps({
        "schema_version": 2,
        "installed": [{"model": MODEL, "model_digest": DIGEST, "installed": True, "backend_ready": True}],
        "qualifications": [], "host_results": [],
        "reranker_qualifications": [receipt],
        "reranker_host_results": [{
            "model": MODEL, "model_digest": DIGEST,
            "qualification_receipt_id": receipt["receipt_id"],
            "task_kind": "rerank", "purpose": RERANKER_PURPOSE,
            "evaluation_id": RERANKER_EVALUATION_ID, "dataset_hash": receipt["dataset_hash"],
            "runtime_fingerprint": receipt["runtime_fingerprint"],
            "max_candidates": 16, "max_length": 512,
            "host_fingerprint": host_fingerprint(config["_hardware"]),
            "measured": True, "backend": "torch", "device": "cpu",
            "p95_total_ms": 600, "latency_budget_ms": 600,
            "peak_memory_bytes": 100, "memory_budget_bytes": 1000,
            "valid_until": "2099-01-01T00:00:00Z",
        }],
    }), encoding="utf-8")


def test_reranker_requires_latency_budget_and_rejects_over_budget_alternatives(tmp_path):
    config = {
        "server": {"state_dir": str(tmp_path)},
        "features": {"tasks": True, "local_models": True, "rag": True, "local_reranking": True},
        "models": {"reranker": MODEL}, "cpu_retrieval": {"reranker_max_length": 512},
        "rag": {"rerank_candidates": 16}, "_hardware": {**HOST, "profile": "cpu"},
    }
    evidence_path = tmp_path / "model-capability-evidence.json"
    _write_green_evidence(evidence_path, config)
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    host = evidence["reranker_host_results"][0]
    assert load_assist_manifest(config)["capabilities"]["reranking"]["routes"][0]["latency_budget_ms"] == 600

    host.pop("latency_budget_ms")
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    missing = load_assist_manifest(config)["capabilities"]["reranking"]
    assert missing["state"] == "grey"

    for invalid_budget in (None, True, float("nan"), float("inf")):
        host["latency_budget_ms"] = invalid_budget
        evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
        malformed = load_assist_manifest(config)["capabilities"]["reranking"]
        assert malformed["state"] == "grey"

    host["latency_budget_ms"] = 600
    host["p95_total_ms"] = 601
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    over = load_assist_manifest(config)["capabilities"]["reranking"]
    assert over["state"] == "red"
    assert over["reason"] == "latency_budget_exceeded"

    alternative_host = {**host, "qualification_receipt_id": None, "p95_total_ms": 550}
    evidence["reranker_qualifications"] = []
    evidence["reranker_host_results"].append(alternative_host)
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    accepted = load_assist_manifest(config)["capabilities"]["reranking"]
    assert accepted["state"] == "green"
    assert [route["p95_total_ms"] for route in accepted["routes"]] == [550]
    assert "receipt_id" not in accepted["routes"][0]


def test_stale_mcp_search_client_uses_configured_reranker_without_evidence(tmp_path, monkeypatch):
    from contextlib import contextmanager

    admissions = []

    @contextmanager
    def auxiliary_foreground(deadline):
        admissions.append(deadline)
        yield True

    evidence_path = tmp_path / "model-capability-evidence.json"
    config = {
        "server": {"state_dir": str(tmp_path)},
        "features": {"tasks": True, "local_models": True, "rag": True, "local_reranking": True},
        "models": {"reranker": MODEL},
        "cpu_retrieval": {"reranker_max_length": 512},
        "rag": {"rerank_candidates": 16},
        "_hardware": {**HOST, "profile": "cpu"},
    }
    calls = []

    class Rag:
        reranker = SimpleNamespace(
            is_enabled=lambda: True,
            active_model_digest=lambda: DIGEST,
            active_runtime_fingerprint=lambda: "f" * 64,
            active_backend="torch", active_device="cpu",
        )

        def require_workspace_root(self, **_kwargs):
            return None

        def search(self, query, **kwargs):
            calls.append((query, kwargs))
            return {"success": True, "results": [], "reranked": kwargs["use_reranker"]}

    app = SimpleNamespace(
        config=config, recovery=None, rag=Rag(), telemetry=None,
        services=SimpleNamespace(
            _touch_project=lambda _root: None,
            scheduler=SimpleNamespace(auxiliary_foreground=auxiliary_foreground),
        ),
    )
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/rag/search"
    handler.headers = {"Content-Type": "application/json"}
    handler._handler_execution_started = 0.0
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda _path: None
    handler._read_json = lambda: {"root": str(tmp_path), "workspace": "w", "query": "topic", "top_k": 8,
                                  "use_reranker": True}
    handler._validate_payload = lambda *_args: None
    handler._send = lambda status, body: responses.append((status, body))
    handler.responses = []
    responses = handler.responses

    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    monkeypatch.setattr(http_server, "repository_search_timeout", lambda _config: 2.0)

    # Old evaluation evidence is diagnostic only; it cannot switch off RAG ranking.
    evidence_path.write_text(json.dumps({"schema_version": 2, "installed": [], "qualifications": [], "host_results": []}))
    handler.do_POST()
    assert calls[-1][1]["use_reranker"] is True
    assert "reranker_qualification" not in calls[-1][1]

    _write_green_evidence(evidence_path, config)
    handler.do_POST()
    assert calls[-1][1]["use_reranker"] is True
    assert "reranker_qualification" not in calls[-1][1]

    evidence_path.write_text(json.dumps({"schema_version": 2, "installed": [], "qualifications": [], "host_results": []}))
    handler.do_POST()
    assert calls[-1][1]["use_reranker"] is True
    assert "reranker_qualification" not in calls[-1][1]
    assert len(admissions) == len(calls) == len(responses) == 3
    assert all(status == 200 and result["success"] for status, result in responses)


def test_direct_rerank_endpoint_does_not_require_live_evaluation_evidence(tmp_path, monkeypatch):
    evidence_path = tmp_path / "model-capability-evidence.json"
    config = {
        "server": {"state_dir": str(tmp_path)},
        "features": {"tasks": True, "local_models": True, "rag": True, "local_reranking": True},
        "models": {"reranker": MODEL}, "cpu_retrieval": {"reranker_max_length": 512},
        "rag": {"rerank_candidates": 16}, "_hardware": {**HOST, "profile": "cpu"},
    }
    calls = []

    class Reranker:
        active_model_digest = staticmethod(lambda: DIGEST)
        active_runtime_fingerprint = staticmethod(lambda: "f" * 64)
        active_backend = "torch"
        active_device = "cpu"

        def rerank(self, query, documents, top_k, *, qualification=None):
            calls.append((query, documents, top_k, qualification))
            return {"success": True, "results": []}

    reranker = Reranker()
    app = SimpleNamespace(config=config, recovery=None, reranker=reranker,
                          rag=SimpleNamespace(reranker=reranker),
                          services=SimpleNamespace())
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/rerank"
    handler.headers = {"Content-Type": "application/json"}
    handler._handler_execution_started = 0.0
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda _path: None
    handler._read_json = lambda: {"query": "topic", "documents": ["doc"]}
    handler._validate_payload = lambda *_args: None
    handler.responses = []
    handler._send = lambda status, body: handler.responses.append((status, body))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)

    handler.do_POST()
    assert calls[-1] == ("topic", ["doc"], None, None)

    _write_green_evidence(evidence_path, config)
    handler.do_POST()
    assert calls[-1] == ("topic", ["doc"], None, None)


def test_reranker_snapshot_digest_hashes_all_bytes_and_rejects_changes(tmp_path):
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "config.json").write_text('{"dim":2}', encoding="utf-8")
    (snapshot / "tokenizer.json").write_text('{"tokens":["a"]}', encoding="utf-8")
    (snapshot / "weights.safetensors").write_bytes(b"weights")
    before = _snapshot_digest(snapshot)
    assert before and len(before) == 64
    (snapshot / "tokenizer.json").write_text('{"tokens":["b"]}', encoding="utf-8")
    assert _snapshot_digest(snapshot) != before


def test_reranker_runtime_ignores_qualification_and_legacy_rollout_flags(tmp_path, monkeypatch):
    for index, flags in enumerate(({}, {"local_reranking": False}, {"local_reranking": True})):
        reranker = Reranker({
            "server": {"state_dir": str(tmp_path / str(index))},
            "features": {"reranker": True, **flags},
            "models": {"reranker": MODEL, "reranker_device": "cpu", "reranker_backend": "torch"},
        })
        calls = []
        monkeypatch.setattr(reranker, "_rerank_owned", lambda *args: calls.append(args) or {"success": True, "results": []})
        result = reranker.rerank("query", ["doc"], qualification={"generation_id": "expired"})
        assert result == {"success": True, "results": []}
        assert calls and calls[-1][5] is None


def test_toml_style_flag_cannot_bypass_and_offline_type_forces_local_only(tmp_path, monkeypatch):
    from local_ai_hub.config import load_config

    config_path = tmp_path / "operator.toml"
    config_path.write_text(
        '_reranker_evaluation_only = true\n'
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nstate_dir = "{tmp_path.as_posix()}"\n'
        '[features]\nreranker = true\nlocal_reranking = true\n'
        '[models]\n'
        f'reranker = "{MODEL}"\nreranker_device = "cpu"\nreranker_backend = "torch"\n'
        'allow_hf_downloads = true\n', encoding="utf-8",
    )
    config = load_config(config_path, probe_hardware=False)
    assert config["_reranker_evaluation_only"] is True
    server_reranker = Reranker(config)
    monkeypatch.setattr(server_reranker, "_ensure_model", lambda **_kwargs: False)
    assert server_reranker.prewarm() is False
    result = server_reranker.rerank("query", ["doc"], qualification=None)
    assert result["success"] is False
    assert result.get("error_code") != "reranker_unqualified"

    reranker = OfflineEvaluationReranker(config)
    assert reranker.config["models"]["allow_hf_downloads"] is False
    seen = []
    monkeypatch.setattr(reranker, "_ensure_model", lambda **kwargs: seen.append(kwargs.get("qualification")) or True)
    assert reranker.prewarm() is True
    assert seen == [None]


def test_stale_qualification_does_not_block_cached_reranker_result(tmp_path, monkeypatch):
    reranker = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "features": {"reranker": True, "local_reranking": False},
        "models": {"reranker": MODEL, "reranker_device": "cpu", "reranker_backend": "torch"},
    })
    reranker._model = object()
    reranker._snapshot_digest_value = "a" * 64
    reranker._runtime_fingerprint_value = "b" * 64
    calls = []
    monkeypatch.setattr(reranker, "_rerank_owned", lambda *args: calls.append(args) or {"success": True, "results": [{"index": 0}]})
    result = reranker.rerank("query", ["doc"], qualification={"generation_id": "expired"})
    assert result == {"success": True, "results": [{"index": 0}]}
    assert calls and calls[-1][5] is None


def test_release_defers_until_active_inference_releases_predict_lock(tmp_path):
    reranker = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "features": {"reranker": True},
        "models": {"reranker": MODEL, "reranker_backend": "torch", "reranker_device": "cpu"},
    })
    resident_model = object()
    reranker._model = resident_model
    reranker._snapshot_digest_value = "a" * 64
    reranker._runtime_fingerprint_value = "b" * 64
    reranker.active_backend = "torch"
    reranker.active_device = "cpu"
    inference_started = threading.Event()
    finish_inference = threading.Event()
    inference_finished = threading.Event()

    def active_inference():
        with reranker._predict_lock:
            inference_started.set()
            assert finish_inference.wait(timeout=3)
            inference_finished.set()

    inference = threading.Thread(target=active_inference)
    inference.start()
    assert inference_started.wait(timeout=1)

    assert reranker.release(timeout_seconds=0.01) is False
    cleanup_thread = reranker._deferred_cleanup_thread
    assert cleanup_thread is not None
    assert reranker.deferred_cleanup_status() == "pending"
    assert reranker.is_loaded() is False
    assert reranker._model is resident_model
    assert inference_finished.is_set() is False

    assert reranker.release(timeout_seconds=0.01) is False
    assert reranker._deferred_cleanup_thread is cleanup_thread
    assert reranker._model is resident_model
    finish_inference.set()
    inference.join(timeout=2)
    cleanup_thread.join(timeout=2)

    assert not inference.is_alive()
    assert not cleanup_thread.is_alive()
    assert inference_finished.is_set() is True
    assert reranker._model is None
    assert reranker.deferred_cleanup_status() == "released"


@pytest.mark.parametrize("lock_name", ["_predict_lock", "_load_lock"])
def test_deferred_cleanup_timeout_reports_unverified_and_blocks_reuse(tmp_path, monkeypatch, lock_name):
    import local_ai_hub.reranker as reranker_module

    monkeypatch.setattr(reranker_module, "_DEFERRED_RELEASE_ATTEMPTS", 2)
    monkeypatch.setattr(reranker_module, "_DEFERRED_RELEASE_WAIT_SECONDS", 0.01)
    reranker = Reranker({
        "server": {"state_dir": str(tmp_path / lock_name)},
        "features": {"reranker": True},
        "models": {"reranker": MODEL, "reranker_backend": "torch", "reranker_device": "cpu"},
    })
    resident_model = object()
    reranker._model = resident_model
    held_lock = getattr(reranker, lock_name)
    started = threading.Event()
    finish = threading.Event()

    def hold_physical_work():
        with held_lock:
            started.set()
            assert finish.wait(timeout=3)

    work = threading.Thread(target=hold_physical_work)
    work.start()
    assert started.wait(timeout=1)

    assert reranker.release(timeout_seconds=0.01) is False
    cleanup = reranker._deferred_cleanup_thread
    assert cleanup is not None
    assert reranker.release(timeout_seconds=0.01) is False
    assert reranker._deferred_cleanup_thread is cleanup
    cleanup.join(timeout=2)

    assert not cleanup.is_alive()
    assert reranker.deferred_cleanup_status() == "pending_timeout"
    assert reranker.is_loaded() is False
    assert reranker.active_model_digest() is None
    assert reranker._model is resident_model
    assert reranker._ensure_model(qualification=None) is False

    finish.set()
    work.join(timeout=2)
    assert not work.is_alive()
    assert reranker.release(timeout_seconds=0.2) is True
    assert reranker._model is None
    assert reranker.deferred_cleanup_status() == "released"


@pytest.mark.parametrize("flags,expected", [
    ({"rag": False}, False),
    ({"local_models": False}, False),
    ({"reranker": False}, False),
    ({}, True),
    ({"rag": True, "local_models": True, "reranker": True}, True),
])
def test_reranker_runtime_prewarm_matches_effective_retrieval_features(tmp_path, monkeypatch, flags, expected):
    from local_ai_hub.features import FeatureSet

    cfg = {"server": {"state_dir": str(tmp_path)}, "features": flags,
           "models": {"reranker": MODEL, "reranker_device": "cpu", "reranker_backend": "torch"}}
    assert FeatureSet(cfg).reranking_enabled is expected
    reranker = Reranker(cfg)
    loads, gpu_admission_checks = [], []
    monkeypatch.setattr(reranker, "_needs_gpu_admission", lambda: gpu_admission_checks.append(True) or False)
    monkeypatch.setattr(reranker, "_ensure_model", lambda **kw: loads.append(kw) or True)
    assert reranker.prewarm() is expected
    assert len(gpu_admission_checks) == int(expected)
    assert reranker.is_enabled() is expected
    assert len(loads) == int(expected), "Disabled reranker must not dispatch its model loader."
    if not expected:
        monkeypatch.setattr(reranker, "_rerank_owned", lambda *a, **k: pytest.fail("disabled reranker dispatched"))
        result = reranker.rerank("synthetic query", ["synthetic document"])
        assert result["success"] is False and result["results"] == []
