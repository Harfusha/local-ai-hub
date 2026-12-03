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
from local_ai_hub.http_routes_post import _verified_reranker_qualification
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

    alternative_receipt = {**evidence["reranker_qualifications"][0],
                           "receipt_id": "eligible-alternative", "run_id": "alternative-run"}
    alternative_host = {**host, "qualification_receipt_id": "eligible-alternative", "p95_total_ms": 550}
    evidence["reranker_qualifications"].append(alternative_receipt)
    evidence["reranker_host_results"].append(alternative_host)
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    accepted = load_assist_manifest(config)["capabilities"]["reranking"]
    assert accepted["state"] == "green"
    assert [route["receipt_id"] for route in accepted["routes"]] == ["eligible-alternative"]


def test_stale_mcp_search_client_is_revoked_by_live_evidence_without_restart(tmp_path, monkeypatch):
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
        config=config, recovery=None, rag=Rag(),
        services=SimpleNamespace(_touch_project=lambda _root: None),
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

    # Old clients keep requesting reranking, while the Hub requires live evidence.
    evidence_path.write_text(json.dumps({"schema_version": 2, "installed": [], "qualifications": [], "host_results": []}))
    handler.do_POST()
    assert calls[-1][1]["use_reranker"] is False
    assert "reranker_qualification" not in calls[-1][1]

    _write_green_evidence(evidence_path, config)
    handler.do_POST()
    assert calls[-1][1]["use_reranker"] is True
    assert calls[-1][1]["reranker_qualification"]["model_digest"] == DIGEST

    evidence_path.write_text(json.dumps({"schema_version": 2, "installed": [], "qualifications": [], "host_results": []}))
    handler.do_POST()
    assert calls[-1][1]["use_reranker"] is False
    assert "reranker_qualification" not in calls[-1][1]
    assert len(responses) == 3


def test_direct_rerank_endpoint_requires_live_evidence_for_old_client(tmp_path, monkeypatch):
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

    evidence_path.write_text(json.dumps({"schema_version": 2, "installed": [], "qualifications": [], "host_results": []}))
    handler.do_POST()
    assert calls == []
    assert handler.responses[-1][1]["error_code"] == "reranker_unqualified"

    _write_green_evidence(evidence_path, config)
    handler.do_POST()
    assert calls[-1][3]["model_digest"] == DIGEST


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


def test_reranker_runtime_does_not_load_or_hash_on_unqualified_search(tmp_path, monkeypatch):
    for index, flags in enumerate(({}, {"local_reranking": False}, {"local_reranking": True})):
        reranker = Reranker({
            "server": {"state_dir": str(tmp_path / str(index))},
            "features": {"reranker": True, **flags},
            "models": {"reranker": MODEL, "reranker_device": "cpu", "reranker_backend": "torch"},
        })
        monkeypatch.setattr(reranker, "_ensure_model", lambda **_kwargs: (_ for _ in ()).throw(AssertionError("must not load")))
        assert reranker.prewarm() is False
        result = reranker.rerank("query", ["doc"], qualification=None)
        assert result["success"] is False
        assert result["error_code"] == "reranker_unqualified"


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
    assert server_reranker.prewarm() is False
    assert server_reranker.rerank("query", ["doc"], qualification=None)["error_code"] == "reranker_unqualified"

    reranker = OfflineEvaluationReranker(config)
    assert reranker.config["models"]["allow_hf_downloads"] is False
    seen = []
    monkeypatch.setattr(reranker, "_ensure_model", lambda **kwargs: seen.append(kwargs.get("qualification")) or True)
    assert reranker.prewarm() is True
    assert seen == [None]


def test_unqualified_call_does_not_consult_cache_even_with_resident_model(tmp_path, monkeypatch):
    reranker = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "features": {"reranker": True, "local_reranking": False},
        "models": {"reranker": MODEL, "reranker_device": "cpu", "reranker_backend": "torch"},
    })
    reranker._model = object()
    reranker._snapshot_digest_value = "a" * 64
    reranker._runtime_fingerprint_value = "b" * 64
    monkeypatch.setattr(reranker.cache, "get_many", lambda *_args: (_ for _ in ()).throw(
        AssertionError("cache lookup must follow qualification and readiness checks")
    ))

    result = reranker.rerank("query", ["doc"], qualification=None)
    assert result["error_code"] == "reranker_unqualified"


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


def test_new_generation_resumes_once_after_old_model_release_during_inference(tmp_path, monkeypatch):
    import local_ai_hub.reranker as reranker_module

    monkeypatch.setattr(reranker_module, "_DEFERRED_RELEASE_ATTEMPTS", 1)
    monkeypatch.setattr(reranker_module, "_DEFERRED_RELEASE_WAIT_SECONDS", 0.01)
    reranker = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "features": {"reranker": True},
        "models": {"reranker": MODEL, "reranker_backend": "torch", "reranker_device": "cpu"},
    })
    route_b = {
        "generation_id": "generation-b", "model": MODEL, "model_digest": "b" * 64,
        "receipt_id": "receipt-b", "host_fingerprint": "c" * 64,
        "runtime_fingerprint": "d" * 64, "backend": "torch", "device": "cpu",
        "max_candidates": 32, "max_length": 512,
    }
    monkeypatch.setattr(reranker, "_configured_qualification", lambda: dict(route_b))
    model_a = object()
    reranker._model = model_a
    reranker._snapshot_digest_value = "a" * 64
    reranker._runtime_fingerprint_value = "d" * 64
    reranker.active_backend = "torch"
    reranker.active_device = "cpu"

    inference_started = threading.Event()
    finish_inference = threading.Event()
    parked = threading.Event()
    load_b = threading.Event()
    load_calls = []
    original_park = reranker._park_qualified_prewarm_for_release

    def observe_park(qualification, key):
        original_park(qualification, key)
        parked.set()

    monkeypatch.setattr(reranker, "_park_qualified_prewarm_for_release", observe_park)

    def load_qualified_b(*, qualification, **_kwargs):
        load_calls.append(qualification["generation_id"])
        reranker._model = object()
        reranker._snapshot_digest_value = qualification["model_digest"]
        reranker._runtime_fingerprint_value = qualification["runtime_fingerprint"]
        reranker.active_backend = qualification["backend"]
        reranker.active_device = qualification["device"]
        load_b.set()
        return True

    monkeypatch.setattr(reranker, "_ensure_model", load_qualified_b)

    def active_inference():
        with reranker._predict_lock:
            inference_started.set()
            assert finish_inference.wait(timeout=8)

    inference = threading.Thread(target=active_inference)
    inference.start()
    assert inference_started.wait(timeout=1)

    assert reranker.request_qualified_prewarm(route_b) == "queued"
    assert parked.wait(timeout=2)
    key_b = reranker._qualification_key(route_b)
    assert key_b not in reranker._prewarm_attempted_generations
    assert reranker.qualified_prewarm_status()["state"] == "waiting_release"
    assert load_calls == []
    assert reranker.request_qualified_prewarm(route_b) == "waiting_release"
    cleanup = reranker._deferred_cleanup_thread
    assert cleanup is not None
    cleanup.join(timeout=2)
    assert not cleanup.is_alive()
    assert reranker.deferred_cleanup_status() == "pending_timeout"

    finish_inference.set()
    inference.join(timeout=2)
    assert not inference.is_alive()
    assert reranker.release(timeout_seconds=0.2) is True
    assert load_b.wait(timeout=5)
    cleanup = reranker._deferred_cleanup_thread
    if cleanup is not None:
        cleanup.join(timeout=5)
        assert not cleanup.is_alive()
    deadline = time.monotonic() + 2
    while reranker.qualified_prewarm_status()["state"] != "ready" and time.monotonic() < deadline:
        threading.Event().wait(0.01)
    assert reranker.qualified_prewarm_status()["state"] == "ready"
    assert load_calls == ["generation-b"]
    assert reranker._active_route_matches(route_b)


def test_live_qualification_activates_once_revokes_during_load_and_never_downloads(tmp_path, monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "a" * 64)
    snapshot = tmp_path / "local-reranker"
    snapshot.mkdir()
    (snapshot / "config.json").write_text('{"model_type":"test"}', encoding="utf-8")
    (snapshot / "tokenizer.json").write_text('{"tokens":["test"]}', encoding="utf-8")
    (snapshot / "weights.safetensors").write_bytes(b"bounded-test-weights")
    model_digest = _snapshot_digest(snapshot)
    assert model_digest is not None
    evidence_path = tmp_path / "model-capability-evidence.json"
    config = {
        "server": {"state_dir": str(tmp_path)},
        "features": {"tasks": False, "rag": True, "local_models": True, "local_reranking": True,
                     "reranker": True},
        "models": {"reranker": str(snapshot.resolve()), "reranker_backend": "torch",
                   "reranker_device": "cpu", "allow_hf_downloads": False},
        "cpu_retrieval": {"reranker_max_length": 512, "reranker_batch_size": 4},
        "rag": {"rerank_candidates": 16},
        "_hardware": {**HOST, "profile": "high"},
    }
    reranker = Reranker(config)
    assert reranker._configured_qualification() is None
    assert reranker.prewarm() is False

    runtime_fingerprint = reranker._runtime_fingerprint("torch", "cpu")
    host_fp = matrix.host_fingerprint(config["_hardware"])

    def write_evidence(receipt_id: str) -> None:
        receipt = {
            "model": config["models"]["reranker"], "model_digest": model_digest,
            "receipt_id": receipt_id, "suite_version": "source-anchored.v1",
            "dataset_hash": "d" * 64, "run_id": f"run-{receipt_id}", "evaluator_id": "test-evaluator",
            "task_kind": "rerank", "purpose": RERANKER_PURPOSE,
            "evaluation_id": RERANKER_EVALUATION_ID, "runtime_fingerprint": runtime_fingerprint,
            "language": "*", "language_coverage": ["en"], "operator_reviewed": True,
            "reviewer_id": "test-reviewer", "passed": True, "critical_failures": 0,
            "case_count": 24, "max_candidates": 16, "max_length": 512,
            "retrieval_metrics": {"status": "measured", "k": 8,
                "baseline": {"ndcg_at_k": .5, "reciprocal_rank": .4, "recall_at_k": .7},
                "candidate": {"ndcg_at_k": .6, "reciprocal_rank": .5, "recall_at_k": .7}},
            "valid_until": "2099-01-01T00:00:00Z",
        }
        evidence_path.write_text(json.dumps({
            "schema_version": 2,
            "installed": [{"model": receipt["model"], "model_digest": model_digest,
                           "installed": True, "backend_ready": True}],
            "qualifications": [], "host_results": [],
            "reranker_qualifications": [receipt],
            "reranker_host_results": [{
                "model": receipt["model"], "model_digest": model_digest,
                "qualification_receipt_id": receipt_id, "task_kind": "rerank",
                "purpose": RERANKER_PURPOSE, "evaluation_id": RERANKER_EVALUATION_ID,
                "dataset_hash": receipt["dataset_hash"], "runtime_fingerprint": runtime_fingerprint,
                "max_candidates": 16, "max_length": 512, "host_fingerprint": host_fp,
                "measured": True, "backend": "torch", "device": "cpu",
                "p95_total_ms": 600, "latency_budget_ms": 600,
                "peak_memory_bytes": 100, "memory_budget_bytes": 1000,
                "valid_until": "2099-01-01T00:00:00Z",
            }],
        }), encoding="utf-8")

    load_entered = threading.Event()
    allow_load = threading.Event()
    load_paths = []
    predict_calls = []

    class FakeCrossEncoder:
        def __init__(self, path, *, local_files_only, **_kwargs):
            assert local_files_only is True
            assert Path(path).resolve() == snapshot.resolve()
            assert config["models"]["allow_hf_downloads"] is False
            load_paths.append(Path(path).resolve())
            load_entered.set()
            if len(load_paths) == 1:
                    assert allow_load.wait(timeout=10)
            self.model = SimpleNamespace(config=SimpleNamespace(_commit_hash="a" * 40))

        def predict(self, pairs, **_kwargs):
            predict_calls.append(len(pairs))
            return [0.5 for _ in pairs]

    fake_module = ModuleType("sentence_transformers")
    fake_module.CrossEncoder = FakeCrossEncoder
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_module)

    write_evidence("receipt-one")
    app = SimpleNamespace(config=config, rag=SimpleNamespace(reranker=reranker),
                          external_tools=SimpleNamespace(status=lambda: {}))
    route_one = _verified_reranker_qualification(app)
    assert route_one is not None
    with ThreadPoolExecutor(max_workers=8) as pool:
        routes = list(pool.map(lambda _index: _verified_reranker_qualification(app), range(8)))
    assert all(route is not None for route in routes)
    assert load_entered.wait(timeout=10), reranker.qualified_prewarm_status()

    from local_ai_hub.app import AppRuntimeMixin
    warming = AppRuntimeMixin.capabilities(app)["model_capabilities"]["capabilities"]["reranking"]
    assert warming["available"] is False
    assert warming["state"] == "green"
    assert warming["operational_state"] == "runtime_not_ready"
    assert warming["provider_readiness"] == "warming"

    evidence_path.write_text(json.dumps({"schema_version": 2, "installed": [],
                                         "qualifications": [], "host_results": []}), encoding="utf-8")
    allow_load.set()
    first_worker = reranker._prewarm_request_thread
    assert first_worker is not None
    first_worker.join(timeout=5)
    assert not first_worker.is_alive()
    assert reranker.qualified_prewarm_status()["state"] == "revoked"
    assert reranker.active_model_digest() is None
    assert len(load_paths) == 1

    write_evidence("receipt-two")
    route_two = _verified_reranker_qualification(app)
    assert route_two is not None and route_two["generation_id"] != route_one["generation_id"]
    second_worker = reranker._prewarm_request_thread
    assert second_worker is not None
    second_worker.join(timeout=5)
    assert not second_worker.is_alive()
    assert reranker.qualified_prewarm_status()["state"] == "ready"
    assert reranker._active_route_matches(route_two)
    assert len(load_paths) == 2
    ready = AppRuntimeMixin.capabilities(app)["model_capabilities"]["capabilities"]["reranking"]
    assert ready["available"] is True
    assert ready["state"] == "green"

    original_snapshot_lookup = reranker._qualified_snapshot
    monkeypatch.setattr(reranker, "_qualified_snapshot", lambda *_args: (_ for _ in ()).throw(
        AssertionError("search must not rehash snapshot bytes after activation")
    ))
    ranked = reranker.rerank("query", ["doc"], qualification=route_two)
    assert ranked["success"] is True
    assert reranker.rerank("query", ["doc"], qualification=route_two)["success"] is True
    assert len(predict_calls) == 1
    monkeypatch.setattr(reranker, "_qualified_snapshot", original_snapshot_lookup)

    gate_waiting = threading.Event()
    original_slot = reranker._cpu_gate.slot
    monkeypatch.setattr(reranker._cpu_gate, "slot", lambda priority, timeout=120: (
        gate_waiting.set() or original_slot(priority, timeout)
    ))
    cache_writes = []
    original_set_many = reranker.cache.set_many
    monkeypatch.setattr(reranker.cache, "set_many", lambda values: (
        cache_writes.append(dict(values)) or original_set_many(values)
    ))
    queued_results = []
    with original_slot(3):
        queued = threading.Thread(target=lambda: queued_results.append(
            reranker.rerank("queued revocation query", ["uncached queued document"], qualification=route_two)
        ))
        queued.start()
        assert gate_waiting.wait(timeout=3)
        evidence_path.write_text(json.dumps({"schema_version": 2, "installed": [],
                                             "qualifications": [], "host_results": []}), encoding="utf-8")
    queued.join(timeout=3)
    assert not queued.is_alive()
    assert queued_results[0]["error_code"] == "reranker_unqualified"
    assert len(predict_calls) == 1
    assert cache_writes == []

    denied = reranker.rerank("query", ["doc"], qualification=route_two)
    assert denied["error_code"] == "reranker_unqualified"
    assert len(predict_calls) == 1
    revoked = AppRuntimeMixin.capabilities(app)["model_capabilities"]["capabilities"]["reranking"]
    assert revoked["available"] is False
    assert revoked["state"] == "grey"
