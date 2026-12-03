import os
import threading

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


def test_qualified_embedding_rejects_unqualified_backend_without_loading():
    result = _bare_model("auto").encode_qualified([], expected_model_digest="a" * 64)

    assert result["success"] is False
    assert result["error_code"] == "qualified_embedding_backend_unavailable"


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
