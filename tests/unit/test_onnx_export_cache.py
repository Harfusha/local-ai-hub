from __future__ import annotations

import threading
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.onnx_export_cache import (
    CacheBusyError,
    ExportCacheError,
    ExistingCacheError,
    IncompleteExportError,
    ModelChangedError,
    OnnxExportCache,
)


def _model(tmp_path: Path, name: str = "model") -> Path:
    path = tmp_path / name
    path.mkdir()
    (path / "weights.bin").write_bytes(b"local weights")
    (path / "config.json").write_text('{"layers": 2}', encoding="utf-8")
    return path


def _hf_snapshot(tmp_path: Path):
    cache_root = tmp_path / "models--owner--repo"
    snapshot = cache_root / "snapshots" / "revision-a"
    blobs = cache_root / "blobs"
    snapshot.mkdir(parents=True)
    blobs.mkdir()
    blob = blobs / "blob-a"
    blob.write_bytes(b"first local blob")
    link = snapshot / "weights.safetensors"
    try:
        link.symlink_to(os.path.relpath(blob, link.parent))
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symbolic links unavailable: {exc}")
    return cache_root, snapshot, blobs, blob, link


def _exporter(_model: Path, output: Path) -> None:
    (output / "model.onnx").write_bytes(b"complete onnx")


def _valid(path: Path) -> bool:
    return (path / "model.onnx").is_file() and (path / "model.onnx").stat().st_size > 0


def _export(cache: OnnxExportCache, model: Path, **overrides):
    args = {
        "provider": "OpenVINO-NPU",
        "runtime": "openvino=2026.1",
        "purpose": "embedding",
        "exporter": _exporter,
        "validator": _valid,
    }
    args.update(overrides)
    return cache.export(model, **args)


def test_post_export_fingerprint_uses_new_scan_deadline(tmp_path, monkeypatch):
    import local_ai_hub.onnx_export_cache as module

    clock = [0.0]
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state", scan_timeout_seconds=100, export_timeout_seconds=900)

    def exporter(snapshot, output):
        clock[0] = 200.0
        _exporter(snapshot, output)

    result = _export(cache, model, exporter=exporter)
    assert result.cache_hit is False


def test_slow_validator_does_not_publish_export(tmp_path, monkeypatch):
    import local_ai_hub.onnx_export_cache as module

    clock = [0.0]
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state", export_timeout_seconds=10)

    def validator(path):
        clock[0] = 11.0
        return _valid(path)

    with pytest.raises(IncompleteExportError, match="validation exceeded"):
        _export(cache, model, validator=validator)


def test_cache_publishes_atomically_and_reuses_exact_identity(tmp_path: Path) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")
    calls = []

    def exporter(snapshot: Path, output: Path) -> None:
        calls.append(snapshot)
        assert (snapshot / "weights.bin").read_bytes() == b"local weights"
        _exporter(snapshot, output)

    first = _export(cache, model, exporter=exporter)
    second = _export(cache, model, exporter=exporter)

    assert first.path.is_dir()
    assert first.cache_hit is False
    assert second.cache_hit is True
    assert first.cache_key == second.cache_key
    assert len(calls) == 1
    assert {path.name for path in first.path.parent.iterdir()} == {"artifact", "manifest.json"}
    assert not list((tmp_path / "state" / "onnx-exports" / ".staging").iterdir())
    assert not list((tmp_path / "state" / "onnx-exports" / ".locks").iterdir())


def test_cache_hit_reuses_verified_source_and_artifact_tree_hashes(tmp_path, monkeypatch):
    import local_ai_hub.onnx_export_cache as module
    from local_ai_hub import model_file_identity
    source = _model(tmp_path)
    state = tmp_path / "state"
    first = _export(OnnxExportCache(state), source)
    # A fresh Hub process has no cached verification of the on-disk export.
    monkeypatch.setattr(model_file_identity, "MODEL_VERIFICATION_CACHE", model_file_identity.ProcessModelVerificationCache())
    raw = module._tree_fingerprint
    calls = []
    def counted(path, **kwargs):
        calls.append(path)
        return raw(path, **kwargs)
    monkeypatch.setattr(module, "_tree_fingerprint", counted)
    validators = []
    def validator(path):
        validators.append(path)
        return _valid(path)
    for _ in range(2):
        hit = _export(OnnxExportCache(state), source, validator=validator)
        assert hit.cache_hit is True and hit.path == first.path
    assert calls == [source.resolve(), first.path]  # once each, including source recheck after validation
    assert validators == [first.path, first.path]  # validation contract remains unchanged

    artifact = first.path / "model.onnx"
    before = artifact.stat()
    artifact.write_bytes(b"corrupt onnx!")
    os.utime(artifact, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert artifact.stat().st_size == before.st_size and artifact.stat().st_mtime_ns == before.st_mtime_ns
    with pytest.raises(ExistingCacheError):
        _export(OnnxExportCache(state), source)
    assert calls[-1] == first.path and artifact.read_bytes() == b"corrupt onnx!"


def test_cache_hit_detects_source_change_during_validator_with_restored_mtime(tmp_path):
    source = _model(tmp_path)
    state = tmp_path / "state"
    first = _export(OnnxExportCache(state), source)
    assert _export(OnnxExportCache(state), source).cache_hit
    weight = source / "weights.bin"
    before = weight.stat()
    def validator(path):
        weight.write_bytes(b"other weights")
        os.utime(weight, ns=(before.st_atime_ns, before.st_mtime_ns))
        return _valid(path)
    with pytest.raises(ModelChangedError):
        _export(OnnxExportCache(state), source, validator=validator)
    assert first.path.is_dir() and weight.stat().st_size == before.st_size
    second = _export(OnnxExportCache(state), source)
    assert second.cache_hit is False and second.cache_key != first.cache_key


def test_cache_refuses_modified_artifact_without_overwriting(tmp_path: Path) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")
    first = _export(cache, model)
    artifact = first.path / "model.onnx"
    artifact.write_bytes(b"corrupt onnx!")
    with pytest.raises(ExistingCacheError):
        _export(cache, model)
    assert artifact.read_bytes() == b"corrupt onnx!"


def test_cache_refuses_oversized_manifest_without_overwriting(tmp_path: Path) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")
    first = _export(cache, model)
    manifest = first.path.parent / "manifest.json"
    oversized = b"x" * (64 * 1024 + 1)
    manifest.write_bytes(oversized)
    with pytest.raises(ExistingCacheError):
        _export(cache, model)
    assert manifest.stat().st_size == len(oversized)


def test_snapshot_copy_rejects_replaced_file_before_open(tmp_path: Path) -> None:
    import local_ai_hub.onnx_export_cache as module

    source = tmp_path / "weights"
    source.write_bytes(b"first")
    expected = source.lstat()
    source.rename(tmp_path / "original")
    source.write_bytes(b"other")
    target = tmp_path / "snapshot"
    with pytest.raises(ModelChangedError):
        module._copy_file_bounded(source, target, float("inf"), expected=expected)
    assert not target.exists()


def test_atomic_publish_preserves_competing_empty_directory(tmp_path, monkeypatch):
    import local_ai_hub.onnx_export_cache as module

    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")
    original = module._rename_directory_noreplace
    target = []

    def competing_publish(source, destination):
        destination.mkdir()
        target.append(destination)
        original(source, destination)

    monkeypatch.setattr(module, "_rename_directory_noreplace", competing_publish)
    with pytest.raises(FileExistsError):
        _export(cache, model)
    assert target and target[0].is_dir()
    assert list(target[0].iterdir()) == []



@pytest.mark.parametrize(
    ("field", "value"),
    [("provider", "CUDA"), ("runtime", "onnxruntime=2"), ("purpose", "reranker")],
)
def test_cache_key_separates_provider_runtime_and_purpose(
    tmp_path: Path, field: str, value: str
) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")
    first = _export(cache, model)
    second = _export(cache, model, **{field: value})
    assert first.cache_key != second.cache_key


def test_cache_key_tracks_local_model_contents_and_path(tmp_path: Path) -> None:
    first_model = _model(tmp_path, "model-a")
    second_model = _model(tmp_path, "model-b")
    cache = OnnxExportCache(tmp_path / "state")
    first = _export(cache, first_model)
    same_bytes_other_path = _export(cache, second_model)
    (first_model / "weights.bin").write_bytes(b"different local weights")
    changed_weights = _export(cache, first_model)
    assert first.cache_key != same_bytes_other_path.cache_key
    assert first.cache_key != changed_weights.cache_key


def test_incomplete_export_is_not_published(tmp_path: Path) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")

    with pytest.raises(IncompleteExportError):
        _export(cache, model, validator=lambda _path: False)

    exports = tmp_path / "state" / "onnx-exports"
    assert not [path for path in exports.iterdir() if path.name not in {".staging", ".locks"}]
    assert not list((exports / ".staging").iterdir())


def test_source_model_change_during_export_prevents_publication(tmp_path: Path) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")

    def mutating_exporter(snapshot: Path, output: Path) -> None:
        _exporter(snapshot, output)
        (model / "weights.bin").write_bytes(b"changed during export")

    with pytest.raises(ModelChangedError):
        _export(cache, model, exporter=mutating_exporter)

    exports = tmp_path / "state" / "onnx-exports"
    assert not [path for path in exports.iterdir() if path.name not in {".staging", ".locks"}]


def test_snapshot_mutation_during_export_prevents_publication(tmp_path: Path) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")

    def mutating_exporter(snapshot: Path, output: Path) -> None:
        _exporter(snapshot, output)
        (snapshot / "weights.bin").write_bytes(b"mutated snapshot")

    with pytest.raises(ModelChangedError):
        _export(cache, model, exporter=mutating_exporter)


def test_concurrent_same_identity_fails_closed_without_second_writer(tmp_path: Path) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")
    started = threading.Event()
    finish = threading.Event()
    results = []

    def slow_exporter(snapshot: Path, output: Path) -> None:
        started.set()
        assert finish.wait(timeout=5)
        _exporter(snapshot, output)

    def first_writer() -> None:
        results.append(_export(cache, model, exporter=slow_exporter))

    thread = threading.Thread(target=first_writer)
    thread.start()
    assert started.wait(timeout=5)
    try:
        with pytest.raises(CacheBusyError):
            _export(cache, model)
    finally:
        finish.set()
        thread.join(timeout=5)

    assert not thread.is_alive()
    assert len(results) == 1 and results[0].cache_hit is False


def test_malformed_existing_cache_is_preserved_and_never_replaced(tmp_path: Path) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")
    first = _export(cache, model)
    marker = first.path / "foreign-marker.txt"
    marker.write_text("preserve", encoding="utf-8")
    (first.path.parent / "manifest.json").write_text("{}", encoding="utf-8")

    with pytest.raises(ExistingCacheError):
        _export(cache, model)

    assert marker.read_text(encoding="utf-8") == "preserve"
    assert (first.path.parent / "manifest.json").read_text(encoding="utf-8") == "{}"


def test_identity_labels_must_be_explicit(tmp_path: Path) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")
    with pytest.raises(ValueError, match="provider"):
        _export(cache, model, provider=" ")


def test_cache_hit_skips_model_snapshot_copy(tmp_path: Path, monkeypatch) -> None:
    from local_ai_hub import onnx_export_cache

    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")
    _export(cache, model)

    def forbidden_copy(*_args, **_kwargs):
        raise AssertionError("cache hit must not copy model weights")

    monkeypatch.setattr(onnx_export_cache, "_copy_model_tree", forbidden_copy)
    assert _export(cache, model).cache_hit is True


def test_model_file_count_limit_fails_before_export(tmp_path: Path) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state", max_model_files=1)
    with pytest.raises(ExportCacheError, match="file limit"):
        _export(cache, model)


def test_export_size_limit_prevents_publication(tmp_path: Path) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state", max_export_bytes=4)
    with pytest.raises(ExportCacheError, match="size limit"):
        _export(cache, model)


def test_model_scan_time_limit_fails_closed(tmp_path: Path) -> None:
    model = _model(tmp_path)
    cache = OnnxExportCache(tmp_path / "state", scan_timeout_seconds=1e-12)
    with pytest.raises(ExportCacheError, match="time limit"):
        _export(cache, model)


def test_windows_reparse_attribute_is_rejected_platform_independently() -> None:
    from local_ai_hub.onnx_export_cache import _is_reparse_point

    fake_windows_junction = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
    assert _is_reparse_point(fake_windows_junction)


def test_hf_snapshot_symlink_uses_own_blob_and_copies_regular_bytes(tmp_path: Path) -> None:
    _cache_root, snapshot, _blobs, blob, link = _hf_snapshot(tmp_path)
    cache = OnnxExportCache(tmp_path / "state")
    observed = []
    copied_bytes = []

    def exporter(model_snapshot: Path, output: Path) -> None:
        observed.append((model_snapshot / link.name).is_symlink())
        copied_bytes.append((model_snapshot / link.name).read_bytes())
        _exporter(model_snapshot, output)

    first = _export(cache, snapshot, exporter=exporter)
    assert first.cache_hit is False
    assert observed == [False]
    assert copied_bytes == [b"first local blob"]
    blob.write_bytes(b"different local blob content")
    changed = _export(cache, snapshot, exporter=exporter)
    assert changed.cache_key != first.cache_key
    assert observed == [False, False]
    assert copied_bytes == [b"first local blob", b"different local blob content"]


def test_hf_snapshot_symlink_cannot_escape_its_own_blobs(tmp_path: Path) -> None:
    _cache_root, snapshot, _blobs, _blob, link = _hf_snapshot(tmp_path)
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"outside")
    link.unlink()
    try:
        link.symlink_to(os.path.relpath(outside, link.parent))
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symbolic links unavailable: {exc}")

    cache = OnnxExportCache(tmp_path / "state")
    with pytest.raises(ValueError, match="escapes"):
        _export(cache, snapshot)


def test_hf_blob_directory_cannot_redirect_through_another_symlink(tmp_path: Path) -> None:
    _cache_root, snapshot, _blobs, blob, _link = _hf_snapshot(tmp_path)
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"outside")
    blob.unlink()
    try:
        blob.symlink_to(outside)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symbolic links unavailable: {exc}")

    cache = OnnxExportCache(tmp_path / "state")
    with pytest.raises(ValueError, match="reparse|symlink"):
        _export(cache, snapshot)


def test_hf_snapshot_link_replacement_during_export_prevents_publication(tmp_path: Path) -> None:
    _cache_root, snapshot, blobs, blob, link = _hf_snapshot(tmp_path)
    replacement = blobs / "blob-b"
    replacement.write_bytes(b"replacement local blob")
    cache = OnnxExportCache(tmp_path / "state")

    def swapping_exporter(model_snapshot: Path, output: Path) -> None:
        _exporter(model_snapshot, output)
        link.unlink()
        link.symlink_to(os.path.relpath(replacement, link.parent))

    with pytest.raises(ModelChangedError):
        _export(cache, snapshot, exporter=swapping_exporter)

    exports = tmp_path / "state" / "onnx-exports"
    assert not [path for path in exports.iterdir() if path.name not in {".staging", ".locks"}]
