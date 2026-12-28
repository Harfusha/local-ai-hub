"""One bounded source observation supplies both capability cache identity and parsing."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from local_ai_hub import app_status, model_capability_matrix as matrix, model_file_identity


def _config(path):
    return {"server": {"state_dir": str(path)}}


def _path(tmp_path):
    return tmp_path / "model-capability-evidence.json"


def _data(value):
    return json.dumps({"schema_version": matrix.SCHEMA_VERSION, "value": value}, separators=(",", ":")).encode()


def _project_value(config, *, evidence):
    return {"value": evidence.get("value")}, {"value": evidence.get("value")}


def test_status_uses_one_read_per_observation_but_parses_only_cache_misses(tmp_path, monkeypatch):
    path = _path(tmp_path)
    path.write_bytes(_data("first"))
    owner = SimpleNamespace(config=_config(tmp_path))
    reads = []
    original_path_open, original_os_open = Path.open, os.open
    def path_open(self, mode="r", *args, **kwargs):
        if self == path and mode.startswith("r"):
            reads.append("path")
        return original_path_open(self, mode, *args, **kwargs)
    def os_open(name, flags, *args, **kwargs):
        if Path(name) == path and flags & os.O_ACCMODE == os.O_RDONLY:
            reads.append("fd")
        return original_os_open(name, flags, *args, **kwargs)
    monkeypatch.setattr(Path, "open", path_open)
    monkeypatch.setattr(os, "open", os_open)
    parsed = []
    original_load = matrix.load_capability_evidence
    def load(config, **kwargs):
        result = original_load(config, **kwargs)
        parsed.append(result.get("value"))
        return result
    monkeypatch.setattr(matrix, "load_capability_evidence", load)
    monkeypatch.setattr(matrix, "load_capability_projections", _project_value)
    first = app_status._status_capability_projections(owner, light=False)
    second = app_status._status_capability_projections(owner, light=True)
    assert first[:2] == second[:2] == ({"value": "first"}, {"value": "first"})
    assert first[2] == "refreshed" and second[2] == "loaded_snapshot"
    path.write_bytes(_data("other"))
    third = app_status._status_capability_projections(owner, light=False)
    assert third == ({"value": "other"}, {"value": "other"}, "refreshed")
    assert parsed == ["first", "other"]
    assert len(reads) == 3  # cache misses never reopen the file to parse


def test_status_hash_and_parser_bind_identical_bytes_across_aba(tmp_path, monkeypatch):
    path = _path(tmp_path)
    first, other = _data("first"), _data("other")
    assert len(first) == len(other)
    path.write_bytes(first)
    stat_before = path.stat()
    stamp = model_file_identity.model_file_stat_identity(path)
    # Model rapid same-size writes whose Windows ChangeTime observation is
    # unchanged. Content hashing must still detect a real later rewrite.
    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", lambda _path: stamp)
    original_load = matrix.load_capability_evidence
    switched = []
    def interleaved_load(config, **kwargs):
        if not switched:
            switched.append(True)
            path.write_bytes(other)
            try:
                return original_load(config, **kwargs)
            finally:
                path.write_bytes(first)
                os.utime(path, ns=(stat_before.st_atime_ns, stat_before.st_mtime_ns))
        return original_load(config, **kwargs)
    monkeypatch.setattr(matrix, "load_capability_evidence", interleaved_load)
    monkeypatch.setattr(matrix, "load_capability_projections", _project_value)
    owner = SimpleNamespace(config=_config(tmp_path))
    assert app_status._status_capability_projections(owner, light=False) == ({"value": "first"}, {"value": "first"}, "refreshed")
    assert path.read_bytes() == first
    assert app_status._status_capability_projections(owner, light=True) == ({"value": "first"}, {"value": "first"}, "loaded_snapshot")
    path.write_bytes(other)
    os.utime(path, ns=(stat_before.st_atime_ns, stat_before.st_mtime_ns))
    assert app_status._status_capability_projections(owner, light=False) == ({"value": "other"}, {"value": "other"}, "refreshed")


def test_missing_observation_cannot_cache_later_evidence_under_missing_key(tmp_path, monkeypatch):
    path = _path(tmp_path)
    original_load = matrix.load_capability_evidence
    created = []
    def create_during_parse(config, **kwargs):
        if not created:
            created.append(True)
            path.write_bytes(_data("new"))
        return original_load(config, **kwargs)
    monkeypatch.setattr(matrix, "load_capability_evidence", create_during_parse)
    monkeypatch.setattr(matrix, "load_capability_projections", _project_value)
    owner = SimpleNamespace(config=_config(tmp_path))
    assert app_status._status_capability_projections(owner, light=False)[0] == {"value": None}
    assert app_status._status_capability_projections(owner, light=False)[0] == {"value": "new"}


@pytest.mark.parametrize("action", ["grow", "replace"])
def test_loader_refuses_observed_file_drift_during_one_bounded_read(tmp_path, monkeypatch, action):
    path = _path(tmp_path)
    raw = _data("first")
    path.write_bytes(raw)
    next_path = tmp_path / "replacement.json"
    next_path.write_bytes(_data("other"))
    original_path_open, original_fdopen = Path.open, os.fdopen
    read_sizes = []
    modified = []
    class DuringRead:
        def __init__(self, stream):
            self.stream = stream
        def __enter__(self):
            self.stream.__enter__()
            return self
        def __exit__(self, *args):
            return self.stream.__exit__(*args)
        def __getattr__(self, name):
            return getattr(self.stream, name)
        def read(self, size=-1):
            read_sizes.append(size)
            if not modified:
                modified.append(True)
                if action == "grow":
                    # Valid JSON followed by whitespace, now over the actual 4 MiB cap.
                    with original_path_open(path, "ab") as grow:
                        grow.write(b" " * (4 * 1024 * 1024 + 1 - len(raw)))
                else:
                    os.replace(next_path, path)
            return self.stream.read(size)
    def path_open(self, mode="r", *args, **kwargs):
        stream = original_path_open(self, mode, *args, **kwargs)
        return DuringRead(stream) if self == path and mode.startswith("r") else stream
    def fdopen(fd, mode="r", *args, **kwargs):
        stream = original_fdopen(fd, mode, *args, **kwargs)
        # Only the direct loader opens a descriptor inside this test.
        return DuringRead(stream) if mode == "rb" else stream
    monkeypatch.setattr(Path, "open", path_open)
    monkeypatch.setattr(os, "fdopen", fdopen)
    assert matrix.load_capability_evidence(_config(tmp_path)) == {}
    assert modified == [True] and read_sizes == [len(raw) + 1]


def test_status_noncacheable_growth_does_not_keep_stale_projection(tmp_path, monkeypatch):
    path = _path(tmp_path)
    path.write_bytes(_data("first"))
    owner = SimpleNamespace(config=_config(tmp_path))
    monkeypatch.setattr(matrix, "load_capability_projections", _project_value)
    assert app_status._status_capability_projections(owner, light=False)[0] == {"value": "first"}
    raw = _data("other")
    path.write_bytes(raw)
    original_fdopen, original_path_open = os.fdopen, Path.open
    modified = []
    class Growing:
        def __init__(self, stream): self.stream = stream
        def __getattr__(self, name): return getattr(self.stream, name)
        def __enter__(self): self.stream.__enter__(); return self
        def __exit__(self, *args): return self.stream.__exit__(*args)
        def read(self, size=-1):
            if not modified:
                modified.append(True)
                with original_path_open(path, "ab") as grow:
                    grow.write(b" " * (4 * 1024 * 1024 + 1 - len(raw)))
            return self.stream.read(size)
    def path_open(self, mode="r", *a, **k):
        stream = original_path_open(self, mode, *a, **k)
        return Growing(stream) if self == path and mode.startswith("r") else stream
    monkeypatch.setattr(Path, "open", path_open)
    monkeypatch.setattr(os, "fdopen", lambda fd, mode, *a, **k: Growing(original_fdopen(fd, mode, *a, **k)))
    assert app_status._status_capability_projections(owner, light=False)[0] == {"value": None}
    assert modified == [True]
    monkeypatch.setattr(os, "fdopen", original_fdopen)
    monkeypatch.setattr(Path, "open", original_path_open)
    path.write_bytes(raw)
    assert app_status._status_capability_projections(owner, light=False)[0] == {"value": "other"}


@pytest.mark.parametrize("raw", [b'\xff', b'{"schema_version":1}', b'{"schema_version":2,"x":NaN}',
                                  b'{"schema_version":2,"x":Infinity}', b'{"schema_version":2,"x":1e309}',
                                  b'{"schema_version":2,"x":-1e309}', b'[]'])
def test_loader_keeps_strict_utf8_schema_and_finite_values(tmp_path, raw):
    path = _path(tmp_path)
    path.write_bytes(raw)
    assert matrix.load_capability_evidence(_config(tmp_path)) == {}


def test_exact_byte_cap_and_projection_parity(tmp_path):
    path = _path(tmp_path)
    raw = json.dumps({"schema_version": matrix.SCHEMA_VERSION, "installed": [], "qualifications": [],
                      "x": 1.125, "unicode": "Příliš žluťoučký kůň"}, ensure_ascii=False).encode()
    raw += b" " * (4 * 1024 * 1024 - len(raw))
    path.write_bytes(raw)
    config = _config(tmp_path)
    parsed = matrix.load_capability_evidence(config)
    assert parsed == json.loads(raw.decode("utf-8"))
    # Both original deterministic projection contracts stay the same.
    assert matrix.load_capability_projections(config) == matrix.load_capability_projections(config, evidence=parsed)
    path.write_bytes(raw + b" ")
    assert matrix.load_capability_evidence(config) == {}
