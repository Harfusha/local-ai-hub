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
    assert loader.call_args.kwargs == {"map_location": "cpu", "weights_only": True}

    weights.write_bytes(b"changed fixture")
    loader.reset_mock()
    with pytest.raises(ValueError, match="immutable hash"):
        load_verified_checkpoint(located.cached_model, digest, time.monotonic() + 5, loader)
    loader.assert_not_called()


class _ObservedWeights:
    def __init__(self, stream, observer):
        self.stream = stream
        self.observer = observer

    def __enter__(self):
        self.stream.__enter__()
        return self

    def __exit__(self, *args):
        return self.stream.__exit__(*args)

    def fileno(self):
        return self.stream.fileno()

    def seek(self, offset):
        return self.stream.seek(offset)

    def read(self, length=-1):
        data = self.stream.read(length)
        self.observer(data)
        return data


def _observe_checkpoint_reads(monkeypatch, observer):
    # Observe the existing buffered reader as well as direct descriptor reads;
    # the latter proves the physical hash read bound after the correction.
    fdopen, read = os.fdopen, os.read
    monkeypatch.setattr(os, "fdopen", lambda *args, **kwargs: _ObservedWeights(fdopen(*args, **kwargs), observer))
    def observed_read(fd, length):
        data = read(fd, length)
        observer(data)
        return data
    monkeypatch.setattr(os, "read", observed_read)


def test_worker_rejects_checkpoint_change_at_hash_eof_before_loader(tmp_path, monkeypatch):
    weights = tmp_path / "weights.pt"
    original = b"verified fixture"
    weights.write_bytes(original)
    changed = False
    def observe(data):
        nonlocal changed
        if not data and not changed:
            changed = True
            weights.write_bytes(b"changed!fixture")
    _observe_checkpoint_reads(monkeypatch, observe)
    loader = Mock(side_effect=lambda stream, **_: stream.read())
    with pytest.raises(ValueError, match="changed"):
        load_verified_checkpoint(str(weights), hashlib.sha256(original).hexdigest(), time.monotonic()+5, loader)
    assert changed
    loader.assert_not_called()


def test_worker_checkpoint_growth_is_bounded_to_expected_bytes_plus_eof(tmp_path, monkeypatch):
    weights = tmp_path / "weights.pt"
    original = b"small fixture"
    weights.write_bytes(original)
    read_sizes = []
    def observe(data):
        read_sizes.append(len(data))
        if len(read_sizes) == 1:
            with weights.open("ab") as stream:
                stream.write(b"x" * (3 * 1024 * 1024))
    _observe_checkpoint_reads(monkeypatch, observe)
    loader = Mock()
    with pytest.raises(ValueError):
        load_verified_checkpoint(str(weights), hashlib.sha256(original).hexdigest(), time.monotonic()+5, loader)
    assert sum(read_sizes) == len(original)+1, read_sizes
    loader.assert_not_called()


def test_worker_checkpoint_deadline_after_eof_does_not_start_loader(tmp_path, monkeypatch):
    from local_ai_hub import whisper_worker
    weights = tmp_path / "weights.pt"
    original = b"verified fixture"
    weights.write_bytes(original)
    clock = [1.0]
    monkeypatch.setattr(whisper_worker.time, "monotonic", lambda: clock[0])
    def observe(data):
        if not data:
            clock[0] = 3.0
    _observe_checkpoint_reads(monkeypatch, observe)
    loader = Mock()
    with pytest.raises(TimeoutError):
        load_verified_checkpoint(str(weights), hashlib.sha256(original).hexdigest(), 2.0, loader)
    loader.assert_not_called()


def test_worker_rejects_replaced_checkpoint_path_before_loader(tmp_path, monkeypatch):
    weights = tmp_path / "weights.pt"
    replacement = tmp_path / "replacement.pt"
    original = b"verified fixture"
    weights.write_bytes(original)
    replacement.write_bytes(original)
    changed = False
    def observe(data):
        nonlocal changed
        if not data and not changed:
            changed = True
            try:
                os.replace(replacement, weights)
            except PermissionError:
                pytest.skip("host denies replacement of open checkpoint")
    _observe_checkpoint_reads(monkeypatch, observe)
    loader = Mock()
    with pytest.raises(ValueError, match="changed"):
        load_verified_checkpoint(str(weights), hashlib.sha256(original).hexdigest(), time.monotonic()+5, loader)
    assert changed
    loader.assert_not_called()
