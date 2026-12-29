from __future__ import annotations

import hashlib
import shutil
import threading
from pathlib import Path
import sys
import types
import pytest

from local_ai_hub import accelerators, reranker as reranker_module
from local_ai_hub.reranker import Reranker


@pytest.mark.parametrize(
    ("backend", "device", "expected"),
    [
        ("onnx-cpu", "auto", [("onnx-cpu", "CPUExecutionProvider")]),
        ("onnx-directml", "DmlExecutionProvider", [("onnx-directml", "DmlExecutionProvider")]),
        ("onnx-vitisai", "auto", [("onnx-vitisai", "VitisAIExecutionProvider")]),
        ("onnx", "CPUExecutionProvider", [("onnx-cpu", "CPUExecutionProvider")]),
        ("onnx", "DmlExecutionProvider:2", [("onnx-directml", "DmlExecutionProvider:2")]),
        ("onnx-directml", "cpu", []),
        ("onnx-unknown", "auto", []),
    ],
)
def test_explicit_onnx_backend_builds_matching_candidate_specs(backend, device, expected):
    instance = Reranker.__new__(Reranker)
    instance.backend = backend
    instance.device = device
    instance.config = {"models": {}}

    assert instance._candidate_specs() == expected
    assert accelerators._configured_candidates(
        instance.config, backend, device, cpu_backend="torch",
    ) == expected


def test_explicit_onnx_backend_rejects_conflicting_or_unknown_provider():
    instance = Reranker.__new__(Reranker)
    instance.backend = "onnx-directml"
    instance.device = "CPUExecutionProvider"
    instance.config = {"models": {}}
    assert instance._candidate_specs() == []

    instance.backend = "onnx-unknown"
    instance.device = "auto"
    assert instance._candidate_specs() == []


def test_generic_onnx_auto_uses_detected_onnx_providers_then_cpu(monkeypatch):
    monkeypatch.setattr(
        accelerators,
        "automatic_embedding_candidates",
        lambda _config: [
            ("openvino", "GPU.0"),
            ("onnx-directml", "DmlExecutionProvider"),
            ("onnx-directml", "DmlExecutionProvider"),
        ],
    )
    instance = Reranker.__new__(Reranker)
    instance.backend = "onnx"
    instance.device = "auto"
    instance.config = {"models": {}}

    assert instance._candidate_specs() == [
        ("onnx-directml", "DmlExecutionProvider"),
        ("onnx-cpu", "CPUExecutionProvider"),
    ]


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


def test_onnx_candidate_reports_the_optional_runtime_extra_before_export(tmp_path, monkeypatch):
    model_path = tmp_path / "model"
    model_path.mkdir()
    (model_path / "config.json").write_text('{"model_type":"bert"}', encoding="utf-8")
    instance = Reranker.__new__(Reranker)
    instance.backend = "auto"
    instance.device = "DmlExecutionProvider"
    instance.model_name = str(model_path)
    instance.max_length = 512
    instance.config = {"models": {}}
    instance._candidate_specs = lambda: [("onnx-directml", "DmlExecutionProvider")]
    instance._local_snapshot_for_model = lambda: model_path
    instance._load_error = None
    instance._load_error_time = 0.0
    instance._snapshot_path = None
    instance._snapshot_digest_value = None
    instance._runtime_fingerprint_value = None
    instance._loaded_onnx_artifact_sha256 = None
    instance.active_backend = None
    instance.active_device = None
    instance._model = None
    instance._execution_local = threading.local()
    monkeypatch.setitem(sys.modules, "optimum.onnxruntime", None)

    assert not instance._load_candidate(0)
    assert "local-nlp-onnx" in instance._load_error
    assert instance._model is None
    assert instance._execution_local.load_failure_code == "reranker_load_failed"


@pytest.mark.parametrize("device", ["DmlExecutionProvider", "DmlExecutionProvider:1"])
def test_onnx_load_uses_verified_export_cache_and_explicit_artifact(tmp_path, monkeypatch, device):
    model_path = tmp_path / "model"
    model_path.mkdir()
    (model_path / "config.json").write_text('{"model_type":"bert"}', encoding="utf-8")
    (model_path / "tokenizer.json").write_text('{"version":"1.0"}', encoding="utf-8")
    cache_calls = []

    class FakeCrossEncoder:
        def __init__(self, path, **kwargs):
            self.path = Path(path)
            self.kwargs = kwargs
            cache_calls.append((self.path, kwargs))
            self.transformers_model = types.SimpleNamespace(session=types.SimpleNamespace(
                get_providers=lambda: ["DmlExecutionProvider", "CPUExecutionProvider"],
                get_provider_options=lambda: {"DmlExecutionProvider": {"device_id": "1"}},
            ))

        def save_pretrained(self, output):
            output_path = Path(output)
            for name in ("config.json", "tokenizer.json"):
                shutil.copy2(self.path / name, output_path / name)
            onnx_file = output_path / "onnx" / "model.onnx"
            onnx_file.parent.mkdir(parents=True, exist_ok=True)
            onnx_file.write_bytes(b"synthetic-onnx-model")

        def predict(self, pairs, **_kwargs):
            return [0.95 if document == "relevant" else 0.1 for _query, document in pairs]

    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(CrossEncoder=FakeCrossEncoder))
    monkeypatch.setitem(sys.modules, "onnxruntime", types.SimpleNamespace(
        SessionOptions=type("SessionOptions", (), {}),
        ExecutionMode=types.SimpleNamespace(ORT_SEQUENTIAL="sequential"),
    ))
    optimum = types.ModuleType("optimum")
    optimum.__path__ = []
    monkeypatch.setitem(sys.modules, "optimum", optimum)
    monkeypatch.setitem(sys.modules, "optimum.onnxruntime", types.ModuleType("optimum.onnxruntime"))
    monkeypatch.setattr(reranker_module, "load_model", lambda _owner, *, uses_cuda, factory: factory())

    def make_reranker():
        instance = Reranker.__new__(Reranker)
        instance.backend = "auto"
        instance.device = device
        instance.model_name = str(model_path)
        instance.max_length = 512
        instance.batch_size = 4
        instance.config = {"server": {"state_dir": str(tmp_path / "state")}, "models": {}}
        instance._load_error = None
        instance._load_error_time = 0.0
        instance._snapshot_path = None
        instance._snapshot_digest_value = None
        instance._runtime_fingerprint_value = None
        instance._loaded_onnx_artifact_sha256 = None
        instance.active_backend = None
        instance.active_device = None
        instance._candidate_specs = lambda: [("onnx-directml", device)]
        instance._local_snapshot_for_model = lambda: model_path
        instance._runtime_fingerprint = lambda *_args: "f" * 64
        return instance

    first = make_reranker()
    assert first._load_candidate(0)
    expected_digest = hashlib.sha256(b"synthetic-onnx-model").hexdigest()
    assert first._loaded_onnx_artifact_sha256 == expected_digest
    assert cache_calls[0][1]["backend"] == "onnx"
    assert cache_calls[0][1]["model_kwargs"]["export"] is True
    assert cache_calls[1][1]["model_kwargs"]["provider"] == "DmlExecutionProvider"
    assert cache_calls[1][1]["model_kwargs"]["file_name"] == "onnx/model.onnx"
    assert cache_calls[1][1]["model_kwargs"]["export"] is False
    if ":" in device:
        for _, call in cache_calls[:2]:
            assert call["model_kwargs"]["provider_options"] == {"device_id": "1"}
    else:
        assert cache_calls[1][1]["model_kwargs"] == {
            "provider": "DmlExecutionProvider",
            "file_name": "onnx/model.onnx",
            "export": False,
        }
    assert cache_calls[1][0].name == "artifact"
    scores = first._model.predict([("question", "irrelevant"), ("question", "relevant")])
    assert scores == [0.1, 0.95]

    second = make_reranker()
    assert second._load_candidate(0)
    assert second._loaded_onnx_artifact_sha256 == expected_digest
    assert sum(call[1].get("model_kwargs", {}).get("export") is True for call in cache_calls) == 1
