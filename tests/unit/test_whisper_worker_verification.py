import hashlib
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub import whisper_policy
from local_ai_hub.whisper_worker import load_verified_checkpoint


def test_tokenizer_identity_reuses_unchanged_bytes_across_chunk_checks(tmp_path, monkeypatch):
    from local_ai_hub import whisper_execution as execution

    assets = tmp_path / "assets"
    assets.mkdir()
    tokenizer = assets / "multilingual.tiktoken"
    tokenizer.write_bytes(b"first vocabulary")
    english = assets / "gpt2.tiktoken"
    english.write_bytes(b"english vocabulary")
    origin = SimpleNamespace(origin=str(tmp_path / "__init__.py"))
    monkeypatch.setattr(execution.importlib.util, "find_spec", lambda _: origin)
    monkeypatch.setattr(execution.importlib.metadata, "version", lambda _: "fixture")
    monkeypatch.setattr(execution, "check_auxiliary_budget", lambda _: None)
    reads = []
    read_bytes = Path.read_bytes

    def counted_read(path):
        reads.append(path)
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", counted_read)
    payload = execution.whisper_payload("cs", 224)
    expected = hashlib.sha256(b"first vocabulary").hexdigest()
    for _ in range(12):  # Handoff, load check and ten 30-second chunks.
        assert execution.whisper_identity("base", payload)["tokenizer_digest"] == expected
    assert reads == [tokenizer]
    assert execution.whisper_identity("base.en", payload)["tokenizer_digest"] != expected
    other_options = execution.whisper_identity("small", execution.whisper_payload("en", 64))
    assert other_options["tokenizer_digest"] == expected
    assert other_options["execution_settings_hash"] != execution.whisper_identity("base", payload)["execution_settings_hash"]
    assert reads == [tokenizer, english]

    original = tokenizer.stat()
    tokenizer.write_bytes(b"other vocabulary")  # Equal size and restored mtime.
    os.utime(tokenizer, ns=(original.st_atime_ns, original.st_mtime_ns))
    assert execution.whisper_identity("base", payload)["tokenizer_digest"] == hashlib.sha256(b"other vocabulary").hexdigest()
    assert reads == [tokenizer, english, tokenizer]


def test_worker_verifies_local_weights_once_before_loading(tmp_path, monkeypatch):
    weights = tmp_path / whisper_policy.MODEL_FILENAMES["base"]
    weights.write_bytes(b"valid fixture")
    digest = hashlib.sha256(weights.read_bytes()).hexdigest()
    monkeypatch.setitem(whisper_policy.MODEL_SHA256, "base", digest)
    monkeypatch.setattr(whisper_policy, "_sha256_file", Mock(side_effect=AssertionError("duplicate hash")))

    located = whisper_policy.locate_whisper_model_for_worker("base", cache_dir=tmp_path)
    assert located.ok and located.verification_deferred
    loader = Mock(side_effect=lambda stream, **_: stream.read())
    assert load_verified_checkpoint(located.cached_model, digest, time.monotonic() + 5, loader) == b"valid fixture"
    loader.assert_called_once()

    weights.write_bytes(b"changed fixture")
    loader.reset_mock()
    with pytest.raises(ValueError, match="immutable hash"):
        load_verified_checkpoint(located.cached_model, digest, time.monotonic() + 5, loader)
    loader.assert_not_called()
