import hashlib
import json
from dataclasses import replace

import pytest

from tools.nomic_vocab_runtime_identity import Pins, verify_runtime_identity


def sha(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def fixture_identity(tmp_path):
    root = tmp_path / "runtime"
    root.mkdir()
    contents = {"llama-server.exe": b"engine", "llama.dll": b"core", "ggml.dll": b"other"}
    for name, data in contents.items():
        (root / name).write_bytes(data)
    model = tmp_path / "model.gguf"
    model.write_bytes(b"model")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"root": str(root), "files": [
        {"name": name, "bytes": len(data), "sha256": sha(data), "stable": True}
        for name, data in contents.items()
    ]}), encoding="utf-8")
    pins = Pins(model.name, 5, sha(b"model"), sha(manifest.read_bytes()), sha(b"engine"),
                {"llama.dll": [4, sha(b"core")]}, 3, 15)
    return dict(model_path=model, manifest_path=manifest, runtime_root=root, pins=pins)


def test_verifies_explicit_pins(fixture_identity):
    result = verify_runtime_identity(**fixture_identity)
    assert result["runtime_files_verified"] == 3
    assert result["core_files_verified"] == 1
    assert result["snapshot_only"] is True


@pytest.mark.parametrize("target", ["model", "core", "engine", "manifest", "extra"])
def test_rejects_drift(fixture_identity, target):
    root = fixture_identity["runtime_root"]
    path = {"model": fixture_identity["model_path"], "core": root / "llama.dll",
            "engine": root / "llama-server.exe", "manifest": fixture_identity["manifest_path"],
            "extra": root / "unexpected"}[target]
    path.write_bytes(b"x" * (path.stat().st_size if path.exists() else 1))
    with pytest.raises(ValueError):
        verify_runtime_identity(**fixture_identity)


def test_pinned_manifest_checks_authenticated_core_bytes(fixture_identity, monkeypatch):
    from tools import nomic_vocab_runtime_identity as identity

    monkeypatch.setattr(identity, "CUDA_MANIFEST_SHA", fixture_identity["pins"].manifest_sha256)
    seen = []
    imports = []
    monkeypatch.setattr(identity, "verify_core_imports", lambda name, data: imports.append((name, data)))
    monkeypatch.setattr(identity, "verify_core_exports", seen.append)
    result = verify_runtime_identity(**fixture_identity)
    assert seen == [b"core"]
    assert result["direct_exports_verified"] == 14
    assert result["static_import_images_verified"] == 1
    assert imports == [("llama.dll", b"core")]
    (fixture_identity["runtime_root"] / "llama.dll").write_bytes(b"fake")
    with pytest.raises(ValueError, match="digest mismatch"):
        verify_runtime_identity(**fixture_identity)
    assert seen == [b"core"]
    assert imports == [("llama.dll", b"core")]


def test_rejects_duplicate_json_even_with_matching_pin(fixture_identity):
    path = fixture_identity["manifest_path"]
    raw = path.read_bytes().replace(b'{"root":', b'{"root":null,"root":', 1)
    path.write_bytes(raw)
    fixture_identity["pins"] = replace(fixture_identity["pins"], manifest_sha256=sha(raw))
    with pytest.raises(ValueError, match="duplicate manifest key"):
        verify_runtime_identity(**fixture_identity)


def test_rejects_wrong_core_pin(fixture_identity):
    fixture_identity["pins"] = replace(fixture_identity["pins"], core={"llama.dll": [4, "0" * 64]})
    with pytest.raises(ValueError, match="core pin"):
        verify_runtime_identity(**fixture_identity)


def test_rejects_relative_paths(fixture_identity):
    fixture_identity["model_path"] = "model.gguf"
    with pytest.raises(ValueError, match="absolute"):
        verify_runtime_identity(**fixture_identity)
