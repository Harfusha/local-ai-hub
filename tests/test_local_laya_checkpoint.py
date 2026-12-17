import hashlib
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub import trained_models
from local_ai_hub.app import LocalAIApp


def make_local_checkpoint(tmp_path):
    checkpoint = tmp_path / "local-snapshot"
    (checkpoint / "tokenizer").mkdir(parents=True)
    for name in ("rl_agent_config.json", "model.safetensors", "tokenizer/tokenizer.json"):
        (checkpoint / name).write_bytes(name.encode())
    return checkpoint


def test_local_checkpoint_needs_no_manual_hash_or_revision(tmp_path):
    checkpoint = make_local_checkpoint(tmp_path)
    config = {"checkpoint_path": str(checkpoint)}
    assert trained_models.laya_checkpoint_configuration(config) == ("local", ())
    path, revision, hashes = trained_models.resolve_laya_checkpoint(config, {})
    assert (path, revision) == (str(checkpoint), checkpoint.name)
    assert hashes["model.safetensors"] == hashlib.sha256(b"model.safetensors").hexdigest()
    (checkpoint / "model.safetensors").write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        trained_models.verify_hash_manifest(checkpoint, hashes)


def test_local_checkpoint_rejects_missing_files_and_invalid_explicit_identity(tmp_path):
    checkpoint = tmp_path / "local-snapshot"
    checkpoint.mkdir()
    config = {"checkpoint_path": str(checkpoint)}
    with pytest.raises(FileNotFoundError, match="incomplete"):
        trained_models.resolve_laya_checkpoint(config, {})
    source, missing = trained_models.laya_checkpoint_configuration({
        **config, "revision": "different", "expected_sha256": {"model.safetensors": "0" * 64},
    })
    assert source == "local"
    assert set(missing) == {"revision", "expected_sha256"}


def test_local_checkpoint_identity_is_reused_and_mutation_detected(tmp_path, monkeypatch):
    checkpoint = make_local_checkpoint(tmp_path)
    calls = []
    original = trained_models.resolve_laya_checkpoint

    def resolve(*args):
        calls.append(True)
        return original(*args)

    monkeypatch.setattr(trained_models, "resolve_laya_checkpoint", resolve)
    host = SimpleNamespace(config={}, _laya_runtime_adapter_lock=threading.Lock())
    config = {"checkpoint_path": str(checkpoint)}
    first = LocalAIApp._resolve_laya_request_checkpoint(host, config)
    first[2].clear()
    _, _, hashes = LocalAIApp._resolve_laya_request_checkpoint(host, config)
    assert len(calls) == 1
    assert "model.safetensors" in hashes
    (checkpoint / "model.safetensors").write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        trained_models.verify_hash_manifest(checkpoint, hashes)
