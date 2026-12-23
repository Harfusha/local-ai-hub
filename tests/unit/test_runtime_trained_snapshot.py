import hashlib
import sys
from types import SimpleNamespace

import pytest

from local_ai_hub.trained_models import resolve_runtime_trained_model


REPO = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"


def test_local_runtime_snapshot_needs_no_manual_pins(tmp_path, monkeypatch):
    (tmp_path / "model.safetensors").write_bytes(b"fixture weights")
    calls = []

    def snapshot_download(**kwargs):
        calls.append(kwargs)
        return str(tmp_path)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot_download))
    assert resolve_runtime_trained_model(REPO, "", "", allow_download=True) == tmp_path
    assert calls[0]["local_files_only"] is True
    assert calls[0]["revision"] is None
    digest = hashlib.sha256(b"fixture weights").hexdigest()
    assert resolve_runtime_trained_model(REPO, "", digest) == tmp_path
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        resolve_runtime_trained_model(REPO, "", "a" * 64)


def test_invalid_explicit_revision_is_rejected_before_resolution(monkeypatch):
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(
        snapshot_download=lambda **_kwargs: pytest.fail("must not resolve invalid revision"),
    ))
    with pytest.raises(ValueError, match="pinned Hugging Face commit"):
        resolve_runtime_trained_model(REPO, "main", "")
