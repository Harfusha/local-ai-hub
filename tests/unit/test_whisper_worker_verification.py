import hashlib
import time
from unittest.mock import Mock

import pytest

from local_ai_hub import whisper_policy
from local_ai_hub.whisper_worker import load_verified_checkpoint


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
