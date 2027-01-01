from __future__ import annotations

import hashlib
import pytest
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub import whisper_policy
from local_ai_hub.services import LocalAIServices


def _cache_with_model(root: Path, model: str = "base", payload: bytes = b"verified model") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{model}.pt"
    path.write_bytes(payload)
    return path


def test_missing_model_fails_closed_unless_downloads_are_strictly_enabled(tmp_path: Path) -> None:
    denied = whisper_policy.prepare_whisper_model("base", cache_dir=tmp_path)
    assert not denied.ok
    assert denied.reason == "model_missing"

    truthy_but_not_boolean = whisper_policy.prepare_whisper_model(
        "base", cache_dir=tmp_path, allow_downloads=1
    )
    assert not truthy_but_not_boolean.ok

    allowed = whisper_policy.prepare_whisper_model(
        "base", cache_dir=tmp_path, allow_downloads=True
    )
    assert allowed.ok
    assert allowed.cached_model is None
    assert allowed.model_dir == str(tmp_path.resolve())


def test_windows_opt_in_downloads_use_canonical_store_and_legacy_cache_remains_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    canonical = tmp_path / "central" / "openai-whisper"
    legacy = tmp_path / "xdg" / "whisper"
    monkeypatch.setattr(whisper_policy.sys, "platform", "win32")
    monkeypatch.setattr(whisper_policy, "_canonical_cache_dir", lambda: canonical)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))

    missing = whisper_policy.prepare_whisper_model("base", allow_downloads=True)
    assert missing.ok
    assert missing.model_dir == str(canonical.resolve())
    assert not canonical.exists()

    payload = b"legacy verified model"
    path = _cache_with_model(legacy, payload=payload)
    with patch.dict(whisper_policy.MODEL_SHA256, {"base": hashlib.sha256(payload).hexdigest()}):
        cached = whisper_policy.prepare_whisper_model("base")
    assert cached.ok and cached.cached_model == str(path.resolve())

    path.write_bytes(b"corrupt")
    replacement = whisper_policy.prepare_whisper_model("base", allow_downloads=True)
    assert replacement.ok
    assert replacement.model_dir == str(canonical.resolve())


def test_cache_entry_must_match_official_digest_and_cpu_is_explicit(tmp_path: Path) -> None:
    payload = b"verified model bytes"
    path = _cache_with_model(tmp_path, payload=payload)
    with patch.dict(whisper_policy.MODEL_SHA256, {"base": hashlib.sha256(payload).hexdigest()}):
        accepted = whisper_policy.prepare_whisper_model("base", cache_dir=tmp_path)
    assert accepted.ok
    assert accepted.cached_model == str(path.resolve())
    assert accepted.device == "cpu"

    path.write_bytes(b"corrupt")
    rejected = whisper_policy.prepare_whisper_model("base", cache_dir=tmp_path)
    assert not rejected.ok
    assert rejected.reason == "model_corrupt"


def test_gpu_unknown_models_and_cancelled_verification_are_rejected(tmp_path: Path) -> None:
    unsupported_gpu = whisper_policy.prepare_whisper_model(
        "base", cache_dir=tmp_path, device="cuda"
    )
    assert unsupported_gpu.reason == "unsupported_device"

    unknown = whisper_policy.prepare_whisper_model("../base.pt", cache_dir=tmp_path)
    assert unknown.reason == "unsupported_model"

    _cache_with_model(tmp_path)
    cancelled = threading.Event()
    cancelled.set()
    with patch.dict(whisper_policy.MODEL_SHA256, {"base": "0" * 64}):
        result = whisper_policy.prepare_whisper_model(
            "base", cache_dir=tmp_path, cancel_event=cancelled
        )
    assert result.reason == "cancelled"


def test_oversized_cache_entries_are_rejected_before_hashing(tmp_path: Path) -> None:
    _cache_with_model(tmp_path, payload=b"too large")
    with patch.object(whisper_policy, "_MAX_MODEL_FILE_BYTES", 4):
        result = whisper_policy.prepare_whisper_model("base", cache_dir=tmp_path)
    assert result.reason == "model_too_large"


def test_aliases_use_the_official_canonical_cache_filenames(tmp_path: Path) -> None:
    payload = b"canonical model"
    cases = (("large", "large-v3.pt"), ("turbo", "large-v3-turbo.pt"))
    for alias, filename in cases:
        model_path = tmp_path / filename
        model_path.write_bytes(payload)
        with patch.dict(whisper_policy.MODEL_SHA256, {alias: hashlib.sha256(payload).hexdigest()}):
            result = whisper_policy.prepare_whisper_model(alias, cache_dir=tmp_path)
        assert result.ok
        assert result.cached_model == str(model_path.resolve())


def test_default_cache_honors_xdg_cache_home(tmp_path: Path) -> None:
    with patch.dict("os.environ", {"XDG_CACHE_HOME": str(tmp_path)}):
        assert whisper_policy.default_cache_dir() == tmp_path / "whisper"


def test_invalid_cache_dir_type_fails_closed() -> None:
    result = whisper_policy.prepare_whisper_model("base", cache_dir=42)  # type: ignore[arg-type]
    assert result.reason == "cache_unavailable"


def test_prepared_whisper_model_uses_verified_cache_and_cpu(tmp_path: Path) -> None:
    payload = b"verified model bytes"
    cache = tmp_path / "cache"
    model_path = _cache_with_model(cache, payload=payload)
    with patch.dict(whisper_policy.MODEL_SHA256, {"base": hashlib.sha256(payload).hexdigest()}):
        result = whisper_policy.prepare_whisper_model("base", cache_dir=cache, device="cpu")
    assert result.ok
    assert result.cached_model == str(model_path.resolve())
    assert result.model_dir == str(cache.resolve())
    assert result.device == "cpu"


def test_missing_whisper_model_is_not_downloaded_without_opt_in(tmp_path: Path) -> None:
    result = whisper_policy.prepare_whisper_model("base", cache_dir=tmp_path / "cache", allow_downloads=False)
    assert not result.ok
    assert result.reason == "model_missing"


def test_transcribe_disabled_by_config_never_checks_cli_or_audio(tmp_path: Path) -> None:
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"transcription": {"enabled": False}}
    with (
        patch("local_ai_hub.services.shutil.which") as which,
        patch("local_ai_hub.process_utils.run_hidden") as run_hidden,
    ):
        result = service.transcribe({"audio": str(tmp_path / "missing.wav")})
    assert result["success"] is False
    assert result["reason"] == "transcription_disabled"
    assert result["request_not_sent"] is True
    which.assert_not_called()
    run_hidden.assert_not_called()

@pytest.mark.parametrize("reason,retryable,cancelled", [
    ("model_verify_timeout", True, False),
    ("cancelled", False, True),
    ("model_corrupt", False, False),
])
def test_bounded_whisper_reports_preparation_outcome(tmp_path, monkeypatch, reason, retryable, cancelled):
    from types import SimpleNamespace
    from local_ai_hub import whisper_execution
    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope

    monkeypatch.setattr(whisper_execution, "locate_whisper_model_for_worker",
                        lambda *a, **k: SimpleNamespace(ok=False, cached_model=None, reason=reason, error="fixture"))
    with execution_budget_scope(ExecutionBudget.from_request({})):
        result = whisper_execution.transcribe_bounded(SimpleNamespace(config={}), {}, tmp_path / "audio.wav", "base", "auto")
    assert result["request_not_sent"] is True
    assert result["retryable"] is retryable
    assert bool(result.get("cancelled")) is cancelled
    assert result["reason"] == reason
