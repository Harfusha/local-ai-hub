from __future__ import annotations

import hashlib
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from local_ai_hub import model_file_identity
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


def _runtime(directory: Path, calls, monkeypatch):
    item = object.__new__(LlamaCppManagedRuntime)
    item.model_dir = directory
    real = LlamaCppManagedRuntime._sha256

    def counted(path):
        calls.append((path, path.stat().st_size))
        return real(path)

    monkeypatch.setattr(item, "_sha256", counted)
    return item


def _aliases(tmp_path, monkeypatch, *, contents=b"synthetic GGUF" * 131072):
    first_dir, second_dir = tmp_path / "first", tmp_path / "second"
    first_dir.mkdir()
    second_dir.mkdir()
    first, second = first_dir / "model.gguf", second_dir / "alias.gguf"
    first.write_bytes(contents)
    try:
        os.link(first, second)
    except OSError as exc:
        pytest.skip(f"local hardlinks unavailable: {type(exc).__name__}")
    head, alias = first.stat(), second.stat()
    if not (head.st_dev > 0 and head.st_ino > 0 and head.st_nlink > 1
            and (head.st_dev, head.st_ino) == (alias.st_dev, alias.st_ino)):
        pytest.skip("positive physical hardlink identity unavailable")
    calls = []
    monkeypatch.setattr(model_file_identity, "MODEL_VERIFICATION_CACHE",
                        model_file_identity.ProcessModelVerificationCache())
    return (first, second, _runtime(first_dir, calls, monkeypatch),
            _runtime(second_dir, calls, monkeypatch), hashlib.sha256(contents).hexdigest(), calls)


def test_same_physical_managed_gguf_aliases_share_one_hash(tmp_path, monkeypatch):
    first, second, one, two, digest, calls = _aliases(tmp_path, monkeypatch)
    assert one._verify_model_asset_once(first, digest)
    assert two._verify_model_asset_once(second, digest)
    assert one._verify_model_asset_once(first, digest)
    assert calls == [(first, first.stat().st_size)]
    # A fresh Hub process cache remains a cold, independently verified start.
    monkeypatch.setattr(model_file_identity, "MODEL_VERIFICATION_CACHE",
                        model_file_identity.ProcessModelVerificationCache())
    assert two._verify_model_asset_once(second, digest)
    assert calls == [(first, first.stat().st_size), (second, second.stat().st_size)]


def test_equal_bytes_different_inode_still_hash_each_and_wrong_digest_rejects(tmp_path, monkeypatch):
    first, second, one, two, digest, calls = _aliases(tmp_path, monkeypatch)
    independent = second.parent / "independent.gguf"
    independent.write_bytes(first.read_bytes())
    assert independent.stat().st_ino != first.stat().st_ino
    assert one._verify_model_asset_once(first, digest)
    assert two._verify_model_asset_once(independent, digest)
    assert not two._verify_model_asset_once(second, "0" * 64)
    assert two._verify_model_asset_once(second, digest)
    assert [path for path, _ in calls] == [first, independent, second]


def test_containment_and_symlink_not_bypassed_by_shared_digest(tmp_path, monkeypatch):
    first, second, one, two, digest, calls = _aliases(tmp_path, monkeypatch)
    assert one._verify_model_asset_once(first, digest)
    assert not one._verify_model_asset_once(second, digest)
    alias = first.parent / "symlink.gguf"
    try:
        alias.symlink_to(first)
    except OSError:
        pass
    else:
        assert not one._verify_model_asset_once(alias, digest)
    assert two._verify_model_asset_once(second, digest)
    assert [path for path, _ in calls] == [first]


def test_same_size_rewrite_with_restored_mtime_invalidates_both_aliases(tmp_path, monkeypatch):
    first, second, one, two, digest, calls = _aliases(tmp_path, monkeypatch, contents=b"old synthetic")
    assert one._verify_model_asset_once(first, digest)
    old = first.stat()
    first.write_bytes(b"new synthetic")
    os.utime(first, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert first.stat().st_size == old.st_size
    assert first.stat().st_mtime_ns == old.st_mtime_ns
    new_digest = hashlib.sha256(b"new synthetic").hexdigest()
    assert not two._verify_model_asset_once(second, digest)
    assert one._verify_model_asset_once(first, new_digest)
    assert two._verify_model_asset_once(second, new_digest)
    assert [path for path, _ in calls] == [first, second, first]


def test_alias_replaced_during_hash_never_authorizes_new_file(tmp_path, monkeypatch):
    first, second, one, two, digest, calls = _aliases(tmp_path, monkeypatch, contents=b"old synthetic")
    replacement = second.parent / "replacement.gguf"
    replacement.write_bytes(b"new synthetic")
    original_hash = two._sha256

    def replaced(path):
        result = original_hash(path)
        os.replace(replacement, second)
        return result

    monkeypatch.setattr(two, "_sha256", replaced)
    assert not two._verify_model_asset_once(second, digest)
    monkeypatch.setattr(two, "_sha256", original_hash)
    assert one._verify_model_asset_once(first, digest)
    assert not two._verify_model_asset_once(second, digest)
    assert two._verify_model_asset_once(second, hashlib.sha256(b"new synthetic").hexdigest())


def test_unavailable_native_change_identity_never_shares_cached_hash(tmp_path, monkeypatch):
    first, second, one, two, digest, calls = _aliases(tmp_path, monkeypatch)

    def unknown(_path):
        raise model_file_identity.ModelFileChangeTimeUnavailable("synthetic unavailable")

    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", unknown)
    assert one._verify_model_asset_once(first, digest)
    assert two._verify_model_asset_once(second, digest)
    assert one._verify_model_asset_once(first, digest)
    assert [path for path, _ in calls] == [first, second, first]


def test_concurrent_hardlink_aliases_share_actual_hash(tmp_path, monkeypatch):
    first, second, one, two, digest, calls = _aliases(tmp_path, monkeypatch)
    entered, release = threading.Event(), threading.Event()
    real_one, real_two = one._sha256, two._sha256

    def waiting(hash_call):
        def counted(path):
            entered.set()
            assert release.wait(5)
            return hash_call(path)
        return counted

    monkeypatch.setattr(one, "_sha256", waiting(real_one))
    monkeypatch.setattr(two, "_sha256", waiting(real_two))
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(one._verify_model_asset_once, first, digest)
        assert entered.wait(5)
        b = pool.submit(two._verify_model_asset_once, second, digest)
        release.set()
        assert a.result(timeout=5) and b.result(timeout=5)
    assert len(calls) == 1


def test_loss_of_previously_positive_hardlink_change_time_fails_closed(tmp_path, monkeypatch):
    first, second, one, two, digest, calls = _aliases(tmp_path, monkeypatch)
    assert one._verify_model_asset_once(first, digest)
    real_observe = model_file_identity.model_file_stat_identity
    observations = []

    def lost(path):
        observations.append(path)
        if len(observations) == 1:
            return real_observe(path)
        raise model_file_identity.ModelFileChangeTimeUnavailable("synthetic observation lost")

    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", lost)
    assert not two._verify_model_asset_once(second, digest)
    assert [path for path, _ in calls] == [first]
    assert len(observations) == 2
