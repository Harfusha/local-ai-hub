import hashlib
import json
import time

import pytest

from local_ai_hub.magnitude_candidate import inspect_magnitude_candidate


@pytest.fixture
def candidate(tmp_path):
    model = tmp_path / "model.gguf"
    model.write_bytes(b"GGUFtest-model")
    root = tmp_path / "runtime"
    (root / "bin").mkdir(parents=True)
    executable = root / "bin" / "magnitude-inference.exe"
    executable.write_bytes(b"test-runtime")
    manifest = root / "installation.json"
    manifest.write_text(json.dumps({"schemaVersion": 1, "nativeBuild": "test-build"}), encoding="utf-8")
    options = {"revision": "a" * 40, "expected_sha256": hashlib.sha256(model.read_bytes()).hexdigest()}
    return model, executable, manifest, options


def test_candidate_inspection_stops_during_hashing(candidate):
    model, executable, manifest, options = candidate
    checks = 0

    def cancelled():
        nonlocal checks
        checks += 1
        return checks >= 3

    with pytest.raises(InterruptedError, match="cancelled or expired"):
        inspect_magnitude_candidate(model, executable, manifest, should_stop=cancelled, **options)
    assert checks == 3
    with pytest.raises(InterruptedError, match="cancelled or expired"):
        inspect_magnitude_candidate(model, executable, manifest, deadline=time.monotonic() - 1, **options)


def test_candidate_binds_bytes_without_claiming_runtime_verification(candidate):
    model, executable, manifest, options = candidate
    result = inspect_magnitude_candidate(model, executable, manifest, **options)
    assert result["model_sha256"] == options["expected_sha256"]
    assert result["executable_sha256"] == hashlib.sha256(executable.read_bytes()).hexdigest()
    assert result["native_build"] == "test-build"
    assert result["runtime_verified"] is False


def test_rejects_changed_model_and_invalid_revision(candidate):
    model, executable, manifest, options = candidate
    model.write_bytes(b"GGUFchanged")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        inspect_magnitude_candidate(model, executable, manifest, **options)
    with pytest.raises(ValueError, match="revision"):
        inspect_magnitude_candidate(model, executable, manifest, **{**options, "revision": "main"})


def test_rejects_wrong_installation_and_invalid_gguf(candidate, tmp_path):
    model, executable, manifest, options = candidate
    other = tmp_path / "other.exe"
    other.write_bytes(b"other")
    with pytest.raises(ValueError, match="installation"):
        inspect_magnitude_candidate(model, other, manifest, **options)
    model.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="GGUF"):
        inspect_magnitude_candidate(model, executable, manifest, **options)


def test_rejects_unknown_manifest(candidate):
    model, executable, manifest, options = candidate
    manifest.write_text('{"schemaVersion": 2}', encoding="utf-8")
    with pytest.raises(ValueError, match="manifest"):
        inspect_magnitude_candidate(model, executable, manifest, **options)


def test_rejects_candidate_changed_during_inspection(candidate, monkeypatch):
    from local_ai_hub import magnitude_candidate

    model, executable, manifest, options = candidate
    digest = magnitude_candidate._digest

    def changing_digest(path, **kwargs):
        result = digest(path, **kwargs)
        if path == model:
            model.write_bytes(b"GGUFchanged-after-hashing")
        return result

    monkeypatch.setattr(magnitude_candidate, "_digest", changing_digest)
    with pytest.raises(ValueError, match="changed during inspection"):
        inspect_magnitude_candidate(model, executable, manifest, **options)
