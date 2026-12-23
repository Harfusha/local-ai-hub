import hashlib
import json
import os
import tempfile
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.embeddings import EmbeddingModel, _pin_windows_snapshot


def _bare_model(backend: str) -> EmbeddingModel:
    model = object.__new__(EmbeddingModel)
    model.backend = backend
    model._model = None
    model._snapshot_pin = None
    model._encoder_lock = threading.RLock()
    model._execution_local = threading.local()
    return model


def test_qualified_embedding_rejects_missing_digest_without_loading():
    result = _bare_model("sentence-transformers").encode_qualified([], expected_model_digest="")

    assert result["success"] is False
    assert result["error_code"] == "qualified_embedding_model_unavailable"


def test_qualified_cpu_cold_load_uses_cpu_priority_gate(monkeypatch):
    from local_ai_hub.priority_gate import CooperativePriorityGate

    model = _bare_model("sentence-transformers")
    digest = "a" * 64
    model._cpu_gate = CooperativePriorityGate()
    model._snapshot_pin = SimpleNamespace(digest=digest)
    model.active_backend, model.active_device = "sentence-transformers", "cpu"
    monkeypatch.setattr(model, "_candidate_specs", lambda: [("sentence-transformers", "cpu")])

    def load():
        assert model._cpu_gate.is_active
        model._model = object()
        return True

    monkeypatch.setattr(model, "_ensure_st_model", load)
    monkeypatch.setattr(model, "encode", lambda *_args, **_kwargs: {"success": True})

    result = model.encode_qualified(
        ["text"], expected_model_digest=digest, expected_backend="sentence-transformers",
        expected_device="cpu",
    )

    assert result["success"] is True
    assert model._cpu_gate.is_active is False


def test_qualified_embedding_rejects_unqualified_backend_without_loading():
    result = _bare_model("auto").encode_qualified([], expected_model_digest="a" * 64)

    assert result["success"] is False
    assert result["error_code"] == "qualified_embedding_backend_unavailable"


def test_qualified_auto_embedding_accepts_matching_cpu_candidate(monkeypatch):
    model = _bare_model("auto")
    digest = "a" * 64
    model._model = object()
    model._snapshot_pin = SimpleNamespace(digest=digest)
    model.active_backend, model.active_device = "sentence-transformers", "cpu"
    monkeypatch.setattr(model, "_candidate_specs", lambda: [("sentence-transformers", "cpu")])
    monkeypatch.setattr(model, "encode", lambda *_args, **_kwargs: {"success": True})

    assert model.encode_qualified(
        ["text"], expected_model_digest=digest,
        expected_backend="sentence-transformers", expected_device="cpu",
    )["success"] is True


@pytest.mark.parametrize("cleanup_confirmed", [True, False])
def test_qualified_embedding_load_timeout_only_retries_after_cleanup(monkeypatch, cleanup_confirmed):
    from local_ai_hub import embeddings as embeddings_module

    model = _bare_model("sentence-transformers")
    clock = [0.0]
    monkeypatch.setattr(embeddings_module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(model, "_candidate_specs", lambda: [("sentence-transformers", "cpu")])

    def finish_loading_after_deadline():
        clock[0] = 31.0
        return True

    monkeypatch.setattr(model, "_ensure_st_model", finish_loading_after_deadline)
    monkeypatch.setattr(model, "release", lambda: cleanup_confirmed)
    monkeypatch.setattr(model, "encode", lambda *_args, **_kwargs: pytest.fail("encoding must not start"))

    result = model.encode_qualified(
        ["text"], expected_model_digest="a" * 64, wait_timeout_seconds=30,
        expected_backend="sentence-transformers", expected_device="cpu",
    )

    assert result["success"] is False
    assert result["error_code"] == "qualified_embedding_load_timed_out"
    assert result["operation_not_started"] is True
    assert result["cleanup_confirmed"] is cleanup_confirmed
    assert result["retryable"] is cleanup_confirmed


def test_qualified_embedding_does_not_load_cuda_when_admission_is_denied(monkeypatch):
    model = _bare_model("auto")
    monkeypatch.setattr(model, "_candidate_specs", lambda: [("sentence-transformers", "cuda")])
    monkeypatch.setattr(model, "_claim_embedding_gpu", lambda: False)
    monkeypatch.setattr(model, "_ensure_st_model", lambda: pytest.fail("model loaded without GPU admission"))

    result = model.encode_qualified(
        ["text"], expected_model_digest="a" * 64,
        expected_backend="sentence-transformers", expected_device="cuda",
    )
    assert result["error_code"] == "gpu_reserved"
    assert result["operation_not_started"] is True


def test_qualified_loading_does_not_try_fallback_candidates(monkeypatch):
    model = _bare_model("openvino")
    model._load_lock = threading.Lock()
    model._st_candidates = None
    model._st_candidate_index = -1
    model._execution_local.qualified_pin_digest = "a" * 64
    attempts = []
    monkeypatch.setattr(model, "_candidate_specs", lambda **_kwargs: [
        ("openvino", "GPU"), ("sentence-transformers", "cpu"),
    ])
    monkeypatch.setattr(model, "_load_candidate", lambda index, **_kwargs: attempts.append(index) or False)

    assert model._ensure_st_model() is False
    assert attempts == [0]


@pytest.mark.skipif(os.name != "nt", reason="Windows file-sharing enforcement")
def test_qualified_snapshot_rejects_write_and_rename_until_released(tmp_path):
    from tools.qualify_embedding_retrieval import _snapshot_digest

    (tmp_path / "modules.json").write_text("[]", encoding="utf-8")
    (tmp_path / "model.bin").write_bytes(b"qualified snapshot fixture")
    expected = _snapshot_digest(tmp_path)
    pin = _pin_windows_snapshot(tmp_path, expected)
    try:
        path = pin.path / "model.bin"
        assert pin.digest == expected
        with pytest.raises(PermissionError):
            path.write_bytes(b"different bytes")
        with pytest.raises(PermissionError):
            path.rename(pin.path / "renamed.bin")
        assert path.read_bytes() == b"qualified snapshot fixture"
    finally:
        pin.close()
    assert not pin.root.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows file-sharing enforcement")
def test_qualified_trained_snapshot_checks_weight_separately_and_cleans_up(tmp_path, monkeypatch):
    from tools.qualify_embedding_retrieval import _snapshot_digest

    source = tmp_path / "source"
    pins = tmp_path / "pins"
    source.mkdir()
    pins.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(pins))
    (source / "modules.json").write_text("[]", encoding="utf-8")
    (source / "tokenizer.json").write_text("{}", encoding="utf-8")
    weight = source / "model.safetensors"
    weight.write_bytes(b"synthetic weight fixture")
    weight_digest = hashlib.sha256(weight.read_bytes()).hexdigest()
    tree_digest = _snapshot_digest(source)

    pin = _pin_windows_snapshot(source, tree_digest, expected_weight_sha256=weight_digest)
    try:
        assert pin.digest == tree_digest
    finally:
        pin.close()
    with pytest.raises(RuntimeError, match="weight SHA-256 mismatch"):
        _pin_windows_snapshot(source, tree_digest, expected_weight_sha256=tree_digest)
    weight.unlink()
    with pytest.raises(RuntimeError, match="no model.safetensors"):
        _pin_windows_snapshot(source, _snapshot_digest(source), expected_weight_sha256=weight_digest)
    assert not list(pins.iterdir())


@pytest.mark.skipif(os.name != "nt", reason="Windows file-sharing enforcement")
@pytest.mark.parametrize("module_type", [
    "sentence_transformers.sentence_transformer.modules.normalize.Normalize",
    "sentence_transformers.models.Normalize",
])
def test_qualified_snapshot_can_pin_missing_empty_normalize_directory(tmp_path, module_type):
    from tools.qualify_embedding_retrieval import _snapshot_digest

    (tmp_path / "modules.json").write_text(json.dumps([{
        "type": module_type,
        "path": "2_Normalize",
    }]), encoding="utf-8")
    digest = _snapshot_digest(tmp_path)
    pin = _pin_windows_snapshot(tmp_path, digest)
    try:
        assert pin.digest == digest
        assert (pin.path / "2_Normalize").is_dir()
        assert not list((pin.path / "2_Normalize").iterdir())
    finally:
        pin.close()
    assert not (tmp_path / "2_Normalize").exists()
