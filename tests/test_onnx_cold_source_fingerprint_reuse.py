from __future__ import annotations

import os
from pathlib import Path

import pytest

from local_ai_hub import model_file_identity, onnx_export_cache as module


def _fixture(tmp_path, monkeypatch):
    source = tmp_path / "model"
    source.mkdir()
    (source / "weights.bin").write_bytes(b"synthetic local weights" * 65536)
    (source / "config.json").write_text('{"layers":2}')
    state = tmp_path / "state"
    cache = module.OnnxExportCache(state)
    monkeypatch.setattr(model_file_identity, "MODEL_VERIFICATION_CACHE",
                        model_file_identity.ProcessModelVerificationCache())
    raw = module._tree_fingerprint
    scans = []

    def counted(path, **kwargs):
        scans.append(path)
        return raw(path, **kwargs)

    monkeypatch.setattr(module, "_tree_fingerprint", counted)
    return source, state, cache, scans


def _exporter(_snapshot: Path, output: Path):
    (output / "model.onnx").write_bytes(b"synthetic export")


def _export(cache, source, exporter=_exporter):
    return cache.export(source, provider="synthetic", runtime="test", purpose="identity-fixture",
                        exporter=exporter, validator=lambda out: (out / "model.onnx").is_file())


def _assert_no_publication(state):
    exports = state / "onnx-exports"
    assert not [path for path in exports.iterdir() if path.name not in {".staging", ".locks"}]
    assert not list((exports / ".staging").iterdir())
    assert not list((exports / ".locks").iterdir())


def _same_size_rewrite(source):
    weight = source / "weights.bin"
    old = weight.stat()
    weight.write_bytes(b"X" * old.st_size)
    os.utime(weight, ns=(old.st_atime_ns, old.st_mtime_ns))
    after = weight.stat()
    assert after.st_size == old.st_size and after.st_mtime_ns == old.st_mtime_ns


def test_cold_export_reuses_source_verification_but_hashes_both_snapshot_boundaries(tmp_path, monkeypatch):
    source, state, cache, scans = _fixture(tmp_path, monkeypatch)
    size = sum(path.stat().st_size for path in source.iterdir())
    result = _export(cache, source)
    assert result.cache_hit is False and result.path.is_dir()
    assert scans.count(source) == 1
    assert scans.count(source) * size == 1507340
    snapshots = [path for path in scans if path.name == "model" and path != source]
    assert len(snapshots) == 2 and snapshots[0] == snapshots[1]
    assert len([path for path in scans if path.name == "artifact"]) == 1
    assert len(scans) == 4


def test_cold_source_change_after_snapshot_copy_is_rehashed_before_export(tmp_path, monkeypatch):
    source, state, cache, scans = _fixture(tmp_path, monkeypatch)
    original_copy = module._copy_model_tree

    def changed(*args, **kwargs):
        original_copy(*args, **kwargs)
        _same_size_rewrite(source)

    monkeypatch.setattr(module, "_copy_model_tree", changed)
    calls = []

    def exporter(snapshot, output):
        calls.append(snapshot)
        _exporter(snapshot, output)

    with pytest.raises(module.ModelChangedError):
        _export(cache, source, exporter=exporter)
    assert calls == [] and scans.count(source) == 2
    assert len([path for path in scans if path.name == "model" and path != source]) == 1
    _assert_no_publication(state)


def test_same_size_source_change_during_export_still_rehashes_and_refuses_publish(tmp_path, monkeypatch):
    source, state, cache, scans = _fixture(tmp_path, monkeypatch)

    def exporter(snapshot, output):
        _exporter(snapshot, output)
        _same_size_rewrite(source)

    with pytest.raises(module.ModelChangedError):
        _export(cache, source, exporter=exporter)
    assert scans.count(source) == 2
    assert len([path for path in scans if path.name == "model" and path != source]) == 2
    _assert_no_publication(state)


def test_unavailable_native_change_time_retains_every_full_source_hash(tmp_path, monkeypatch):
    source, state, cache, scans = _fixture(tmp_path, monkeypatch)

    def unknown(_path):
        raise model_file_identity.ModelFileChangeTimeUnavailable("synthetic unavailable")

    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", unknown)
    result = _export(cache, source)
    assert result.cache_hit is False and result.path.is_dir()
    assert scans.count(source) == 3
    assert len([path for path in scans if path.name == "model" and path != source]) == 2


def test_exporter_snapshot_mutation_is_still_full_hash_checked(tmp_path, monkeypatch):
    source, state, cache, scans = _fixture(tmp_path, monkeypatch)

    def exporter(snapshot, output):
        _exporter(snapshot, output)
        _same_size_rewrite(snapshot)

    with pytest.raises(module.ModelChangedError):
        _export(cache, source, exporter=exporter)
    assert len([path for path in scans if path.name == "model" and path != source]) == 2
    _assert_no_publication(state)
