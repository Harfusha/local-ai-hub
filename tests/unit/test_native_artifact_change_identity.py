import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from local_ai_hub import backend_execution_identity as identity
from local_ai_hub.backend_execution_identity import _file_identity
from local_ai_hub.monotonic_deadline import MonotonicDeadline


def test_native_artifact_rehashes_same_size_with_restored_mtime(tmp_path):
    path = tmp_path / "runtime.bin"
    path.write_bytes(b"first-data")
    before = path.stat()
    first = _file_identity(path, MonotonicDeadline(5), gguf=False)
    assert _file_identity(path, MonotonicDeadline(5), gguf=False)["digest"] == first["digest"]
    time.sleep(0.03)
    path.write_bytes(b"other-data")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert path.stat().st_size == before.st_size
    assert path.stat().st_mtime_ns == before.st_mtime_ns
    second = _file_identity(path, MonotonicDeadline(5), gguf=False)
    assert second["digest"] == hashlib.sha256(b"other-data").hexdigest()
    assert second["change_identity"] != first["change_identity"]


def test_switching_between_unchanged_native_artifacts_reuses_each_digest(tmp_path, monkeypatch):
    first_path = tmp_path / "first.bin"
    second_path = tmp_path / "second.bin"
    first_path.write_bytes(b"first synthetic model")
    second_path.write_bytes(b"second synthetic model")
    original_open = identity.os.open
    opened = []

    def count_opens(path, flags, *args, **kwargs):
        opened.append(path)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(identity.os, "open", count_opens)
    first_digest = _file_identity(first_path, MonotonicDeadline(5), gguf=False)["digest"]
    second_digest = _file_identity(second_path, MonotonicDeadline(5), gguf=False)["digest"]
    assert _file_identity(first_path, MonotonicDeadline(5), gguf=False)["digest"] == first_digest
    assert _file_identity(second_path, MonotonicDeadline(5), gguf=False)["digest"] == second_digest
    assert len(opened) == 2

def test_concurrent_native_artifact_observations_share_hash(tmp_path, monkeypatch):
    path = tmp_path / "runtime.bin"
    path.write_bytes(b"synthetic executable")
    entered, release = Event(), Event()
    original = identity._read_file_identity
    calls = []

    def blocked(*args, **kwargs):
        calls.append(1)
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(identity, "_read_file_identity", blocked)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_file_identity, path, MonotonicDeadline(5), gguf=False) for _ in range(4)]
        try:
            assert entered.wait(5)
            time.sleep(0.1)
        finally:
            release.set()
        results = [future.result() for future in futures]
    assert len(calls) == 1
    assert len({result["digest"] for result in results}) == 1
