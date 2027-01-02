from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
import threading
import time

import pytest

from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256
from local_ai_hub.nomic_managed_retrieval import (
    configured_nomic_retrieval_route,
    production_embedding_result,
    qualified_nomic_retrieval_route,
)
from local_ai_hub.nomic_managed_owner import (
    NOMIC_CUDA_BUILD,
    NOMIC_CUDA_ENGINE_SHA256,
    NOMIC_OWNED_EXECUTION_PROTOCOL,
)


def _config(tmp_path):
    url = "http://127.0.0.1:12440"
    managed_url = "http://127.0.0.1:12439"
    managed_entry = {
        "embedding": True,
        "model_filename": NOMIC_Q5_FILENAME,
        "model_sha256": NOMIC_Q5_SHA256,
        "served_model": NOMIC_V2_MOE_MODEL,
        "url": managed_url,
        "context_length": 512,
        "batch_size": 512,
        "ubatch_size": 512,
        "parallel": 1,
        "fit": "off",
        "cache_type_k": "f16",
        "cache_type_v": "f16",
    }
    return {
        "server": {"state_dir": str(tmp_path / "state"), "port": 11435},
        "mcp_http": {"enabled": True, "port": 11436},
        "features": {"rag": True, "local_models": True},
        "models": {
            "embedding": NOMIC_V2_MOE_MODEL,
            "embedding_backend": "llama_cpp",
            "embedding_device": "cuda:0",
            "embedding_digest": NOMIC_Q5_SHA256,
            "embedding_url": url,
            "embedding_normalized": True,
            "embedding_dimension": 256,
            "embedding_input_protocol": nomic_input_protocol_id(256),
            "allow_hf_downloads": False,
            "embedding_precision_contract": "",
        },
        "cpu_retrieval": {
            "embedding_dimension": 256,
            "embedding_max_seq_length": 512,
            "embedding_batch_size": 64,
        },
        "llama_cpp": {
            "mode": "on",
            "backend": "cuda",
            "lazy_load_models": True,
            "managed_with_ollama": False,
            "fallback_to_ollama": False,
            "allow_cpu_fallback": False,
            "managed_model_logicals": [NOMIC_V2_MOE_MODEL],
            "models": {NOMIC_V2_MOE_MODEL: managed_entry},
        },
        "nomic_retrieval": {
            "enabled": True,
            "model_dir": str(tmp_path / "models"),
            "url": url,
        },
        # Deliberately empty: production route resolution must not require
        # candidate evaluation receipts or host qualification evidence.
        "embedding_retrieval_qualifications": [],
        "embedding_retrieval_host_results": [],
    }


def test_configured_route_uses_exact_declared_model_without_qualification_receipts(tmp_path):
    route = configured_nomic_retrieval_route(_config(tmp_path), operation="query", language=" EN ")

    assert route is not None
    assert route["model"] == NOMIC_V2_MOE_MODEL
    assert route["backend"] == "llama_cpp"
    assert route["device"] == "cuda:0"
    assert route["model_digest"] == NOMIC_Q5_SHA256
    assert route["embedding_space_id"]
    assert route["language"] == "en"
    assert route["operation"] == "query"
    assert len(route["runtime_fingerprint"]) == 64
    assert "qualification_id" not in route
    assert "paired_qualification_id" not in route


def test_real_owned_executor_rechecks_configured_route_before_admission(tmp_path, monkeypatch):
    from local_ai_hub import auxiliary_execution, request_budget
    from local_ai_hub.nomic_candidate_execution import _run_owned_nomic

    class ReachedAdmission(Exception):
        pass

    config = _config(tmp_path)
    route = configured_nomic_retrieval_route(config, operation="query", language="en")
    assert route is not None
    embedder = SimpleNamespace(
        config=config,
        model_name=NOMIC_V2_MOE_MODEL,
        backend="llama_cpp",
        device="cuda:0",
    )
    budget = SimpleNamespace(deadline=SimpleNamespace(deadline=time.monotonic() + 10.0))
    monkeypatch.setattr(request_budget, "current_execution_budget", lambda: budget)
    monkeypatch.setattr(auxiliary_execution, "check_auxiliary_budget", lambda *_args, **_kwargs: None)

    def stop_before_gpu(*_args, **_kwargs):
        raise ReachedAdmission

    monkeypatch.setattr(auxiliary_execution, "auxiliary_preflight", stop_before_gpu)
    with pytest.raises(ReachedAdmission):
        _run_owned_nomic(
            embedder,
            ["synthetic query"],
            expected_model_digest=NOMIC_Q5_SHA256,
            expected_backend="llama_cpp",
            expected_device="cuda:0",
            query=True,
            priority=3,
            wait_timeout_seconds=10.0,
            cancel_event=threading.Event(),
            language="en",
            retrieval_route=route,
        )


@pytest.mark.parametrize("field,value", [
    ("model", "Harfusha/local-ai-hub-bge-small-en-v1-5-code"),
    ("backend", "ollama"),
    ("device", "cuda:1"),
    ("model_digest", "0" * 64),
    ("embedding_space_id", "0" * 64),
    ("runtime_fingerprint", "0" * 64),
])
def test_real_owned_executor_rejects_mutated_configured_route(tmp_path, field, value):
    from local_ai_hub.nomic_candidate_execution import _run_owned_nomic

    config = _config(tmp_path)
    route = configured_nomic_retrieval_route(config, operation="query", language="en")
    assert route is not None
    route[field] = value
    embedder = SimpleNamespace(
        config=config,
        model_name=NOMIC_V2_MOE_MODEL,
        backend="llama_cpp",
        device="cuda:0",
    )

    result = _run_owned_nomic(
        embedder,
        ["synthetic query"],
        expected_model_digest=NOMIC_Q5_SHA256,
        expected_backend="llama_cpp",
        expected_device="cuda:0",
        query=True,
        priority=3,
        wait_timeout_seconds=10.0,
        cancel_event=threading.Event(),
        language="en",
        retrieval_route=route,
    )

    assert result["error_code"] == "nomic_embedding_route_unavailable"


def test_configured_route_projects_actual_cuda_runtime_identity_without_fake_quality_ids(tmp_path):
    route = configured_nomic_retrieval_route(_config(tmp_path), operation="document", language="en")
    assert route is not None
    receipt = {
        "model": NOMIC_V2_MOE_MODEL,
        "model_digest": NOMIC_Q5_SHA256,
        "engine_sha256": NOMIC_CUDA_ENGINE_SHA256,
        "device": "CUDA0",
        "build_info": NOMIC_CUDA_BUILD,
        "embedding_execution_protocol": NOMIC_OWNED_EXECUTION_PROTOCOL,
        "embedding_input_protocol": nomic_input_protocol_id(256),
        "embedding_dimension": 256,
        "embedding_normalized": True,
    }
    vectors = [[1.0] + [0.0] * 255]

    result = production_embedding_result(route, receipt, vectors)

    assert result["success"] is True
    assert result["model"] == NOMIC_V2_MOE_MODEL
    assert result["backend"] == "llama_cpp"
    assert result["device"] == "cuda:0"
    assert result["model_digest"] == NOMIC_Q5_SHA256
    assert result["embedding_space_id"] == route["embedding_space_id"]
    assert result["runtime_fingerprint"] == route["runtime_fingerprint"]
    assert result["embeddings"] == vectors
    assert "qualification_id" not in result
    assert "paired_qualification_id" not in result


@pytest.mark.parametrize("mutation", [
    "missing_declaration",
    "invalid_declaration",
    "wrong_model",
    "conflicting_endpoint",
    "downloads_enabled",
])
def test_configured_route_fails_closed_for_invalid_contract(tmp_path, mutation):
    config = deepcopy(_config(tmp_path))
    if mutation == "missing_declaration":
        config.pop("nomic_retrieval")
    elif mutation == "invalid_declaration":
        config["nomic_retrieval"]["unexpected"] = True
    elif mutation == "wrong_model":
        config["models"]["embedding"] = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
    elif mutation == "conflicting_endpoint":
        config["nomic_retrieval"]["url"] = "http://127.0.0.1:11435"
    elif mutation == "downloads_enabled":
        config["models"]["allow_hf_downloads"] = True

    assert configured_nomic_retrieval_route(config, operation="document") is None


def test_qualified_candidate_helper_still_requires_reviewed_evidence(tmp_path, monkeypatch):
    from local_ai_hub import model_capability_matrix

    monkeypatch.setattr(model_capability_matrix, "load_capability_evidence", lambda _config: {})

    assert qualified_nomic_retrieval_route(_config(tmp_path), operation="query") is None


def test_configured_production_runner_does_not_consult_candidate_qualification(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import nomic_candidate_execution, nomic_managed_retrieval

    seen = {}

    def run_owned(embedder, texts, **kwargs):
        seen["embedder"] = embedder
        seen["texts"] = texts
        seen.update(kwargs)
        return {"success": True, "embeddings": [[0.0] * 256 for _ in texts]}

    monkeypatch.setattr(nomic_candidate_execution, "_run_owned_nomic", run_owned)
    monkeypatch.setattr(
        nomic_managed_retrieval,
        "qualified_nomic_retrieval_route",
        lambda *_args, **_kwargs: pytest.fail("production route must not require candidate receipts"),
    )
    embedder = SimpleNamespace(config=_config(tmp_path))

    result = nomic_managed_retrieval.run_nomic_managed_retrieval(
        embedder, ["bounded test input"], query=True, priority=1,
        wait_timeout_seconds=10.0, cancel_event=None, language="en",
    )

    assert result["success"] is True
    assert seen["embedder"] is embedder
    assert seen["expected_model_digest"] == NOMIC_Q5_SHA256
    assert seen["retrieval_route"]["model"] == NOMIC_V2_MOE_MODEL
    assert "qualification_id" not in seen["retrieval_route"]


def test_configured_provider_accepts_owned_cuda_result_without_quality_ids(tmp_path, monkeypatch):
    from local_ai_hub import nomic_candidate_execution

    vector = [1.0] + [0.0] * 255

    def run_owned(embedder, texts, **kwargs):
        route = kwargs["retrieval_route"]
        return {
            "success": True,
            "model": route["model"],
            "backend": route["backend"],
            "device": route["device"],
            "model_digest": route["model_digest"],
            "runtime_fingerprint": route["runtime_fingerprint"],
            "embedding_space_id": route["embedding_space_id"],
            "cleanup_confirmed": True,
            "embeddings": [vector for _ in texts],
        }

    monkeypatch.setattr(nomic_candidate_execution, "_run_owned_nomic", run_owned)
    embedder = SimpleNamespace(config=_config(tmp_path))

    result = nomic_candidate_execution.run_nomic_embedding_provider(
        embedder, ["bounded test input"], query=True, priority=1,
        wait_timeout_seconds=10.0, language="en",
    )

    assert result["success"] is True
    assert result["production_authorized"] is True
    assert result["model"] == NOMIC_V2_MOE_MODEL
    assert result["model_digest"] == NOMIC_Q5_SHA256
    assert result["backend"] == "llama_cpp"
    assert result["device"] == "cuda:0"
    assert result["embedding_space_id"]
    assert "qualification_id" not in result
    assert "paired_qualification_id" not in result


@pytest.mark.parametrize("field,value", [
    ("model", "Harfusha/local-ai-hub-bge-small-en-v1-5-code"),
    ("model_digest", "0" * 64),
    ("backend", "ollama"),
    ("device", "cuda:1"),
    ("embedding_space_id", "0" * 64),
    ("runtime_fingerprint", "0" * 64),
])
def test_configured_provider_rejects_mismatched_owned_result(tmp_path, monkeypatch, field, value):
    from local_ai_hub import nomic_candidate_execution

    vector = [1.0] + [0.0] * 255

    def run_owned(_embedder, texts, **kwargs):
        route = kwargs["retrieval_route"]
        result = {
            "success": True,
            "model": route["model"],
            "backend": route["backend"],
            "device": route["device"],
            "model_digest": route["model_digest"],
            "runtime_fingerprint": route["runtime_fingerprint"],
            "embedding_space_id": route["embedding_space_id"],
            "cleanup_confirmed": True,
            "embeddings": [vector for _ in texts],
        }
        result[field] = value
        return result

    monkeypatch.setattr(nomic_candidate_execution, "_run_owned_nomic", run_owned)
    embedder = SimpleNamespace(config=_config(tmp_path))

    result = nomic_candidate_execution.run_nomic_embedding_provider(
        embedder, ["bounded test input"], query=True, priority=1,
        wait_timeout_seconds=10.0, language="en",
    )

    assert result["success"] is False
    assert result["error_code"] == "nomic_provider_receipt_mismatch"
    assert result["production_authorized"] is False


@pytest.mark.parametrize("measured,error_code", [
    (False, "nomic_candidate_runtime_failed"),
    (True, "nomic_candidate_measurement_unconfirmed"),
])
def test_candidate_runtime_failure_preserves_bounded_pre_dispatch_diagnostics(measured, error_code):
    from local_ai_hub.nomic_candidate_execution import _runtime_failure

    result = _runtime_failure(RuntimeError("private path and payload must not escape"),
                              "reservation_keepalive", measured=measured)

    assert result["error_code"] == error_code
    assert result["failure_stage"] == "reservation_keepalive"
    assert result["failure_type"] == "RuntimeError"
    assert result["operation_not_started"] is True
    assert result["request_not_sent"] is True
    assert result["terminal"] is True
    assert "private path and payload" not in repr(result)


def test_candidate_runtime_failure_exposes_only_approved_owner_code():
    from local_ai_hub.nomic_candidate_execution import _runtime_failure
    from local_ai_hub.nomic_managed_owner import NomicOwnerError

    error = NomicOwnerError("private path and payload", failure_code="capacity_or_host_memory_unavailable")
    result = _runtime_failure(error, "owned_session_entry", measured=False)

    assert result["failure_code"] == "capacity_or_host_memory_unavailable"
    assert "private path and payload" not in repr(result)


def test_candidate_runtime_failure_drops_unapproved_owner_code():
    from local_ai_hub.nomic_candidate_execution import _runtime_failure
    from local_ai_hub.nomic_managed_owner import NomicOwnerError

    error = NomicOwnerError("private path", failure_code="C:\\Users\\Adam\\secret")
    result = _runtime_failure(error, "owned_session_entry", measured=False)

    assert "failure_code" not in result
    assert "private path" not in repr(result)


def test_candidate_runtime_failure_rejects_unrecognized_stage():
    from local_ai_hub.nomic_candidate_execution import _runtime_failure

    result = _runtime_failure(OSError("private detail"), "C:\\private\\path", measured=False)

    assert result["failure_stage"] == "candidate_execution"
    assert result["failure_type"] == "OSError"
    assert "private detail" not in repr(result)


def test_rag_index_uses_configured_nomic_route_without_qualification_receipts(tmp_path, monkeypatch):
    from local_ai_hub import model_capability_matrix, nomic_managed_retrieval
    from local_ai_hub.rag_index import RAGIndexMixin

    monkeypatch.setattr(
        model_capability_matrix,
        "load_capability_evidence",
        lambda _config: pytest.fail("configured Nomic route must not request qualification evidence"),
    )
    config = _config(tmp_path)
    probe = type("Probe", (RAGIndexMixin,), {"config": config})()

    route = probe._embedding_retrieval_route("document", language="und")

    assert route == nomic_managed_retrieval.configured_nomic_retrieval_route(
        config, operation="document", language="und",
    )
    assert route is not None
    assert route["embedding_space_id"]
