from __future__ import annotations

import threading

from local_ai_hub import reranker as reranker_module
from local_ai_hub.reranker import Reranker


def _qualification(**overrides):
    value = {
        "generation_id": "generation-1",
        "model": "cross-encoder:test",
        "model_digest": "a" * 64,
        "receipt_id": "receipt-1",
        "host_fingerprint": "b" * 64,
        "runtime_fingerprint": "c" * 64,
        "backend": "onnx-directml",
        "device": "DmlExecutionProvider",
        "onnx_artifact_sha256": "d" * 64,
        "onnx_export_contract_id": "contract-1",
        "onnx_export_contract_sha256": "e" * 64,
        "onnx_export_contract": {"contract_id": "contract-1", "parameters": {"opset": 17}},
    }
    value.update(overrides)
    return value


def test_onnx_attestation_changes_qualification_identity():
    first = _qualification()
    different_artifact = _qualification(onnx_artifact_sha256="f" * 64)
    different_contract = _qualification(onnx_export_contract={
        "contract_id": "contract-1", "parameters": {"opset": 18},
    })

    assert not Reranker._same_qualification(first, different_artifact)
    assert not Reranker._same_qualification(first, different_contract)


def test_loaded_onnx_model_requires_runtime_bound_artifact_digest():
    instance = Reranker.__new__(Reranker)
    instance._model = object()
    instance._release_state_lock = threading.Lock()
    instance._release_pending = False
    instance._snapshot_digest_value = "a" * 64
    instance._runtime_fingerprint_value = "c" * 64
    instance.active_backend = "onnx-directml"
    instance.active_device = "DmlExecutionProvider"
    instance._loaded_onnx_artifact_sha256 = None

    assert not instance._active_route_matches(_qualification())
    instance._loaded_onnx_artifact_sha256 = "d" * 64
    assert instance._active_route_matches(_qualification())


def test_qualified_onnx_load_fails_closed_before_cross_encoder(monkeypatch):
    instance = Reranker.__new__(Reranker)
    instance.backend = "auto"
    instance.device = "DmlExecutionProvider"
    instance.model_name = "cross-encoder:test"
    instance.max_length = 512
    instance.config = {}
    instance._load_error = None
    instance._load_error_time = 0.0
    instance._snapshot_path = None
    instance._snapshot_digest_value = None
    instance._runtime_fingerprint_value = None
    instance._loaded_onnx_artifact_sha256 = None
    instance.active_backend = None
    instance.active_device = None
    instance._candidate_specs = lambda: [("onnx-directml", "DmlExecutionProvider")]
    loaded = []
    monkeypatch.setattr(reranker_module, "load_model", lambda *args, **kwargs: loaded.append(True))

    assert not instance._load_candidate(0, qualification=_qualification())
    assert loaded == []
    assert "loaded artifact bytes are not bound" in instance._load_error
