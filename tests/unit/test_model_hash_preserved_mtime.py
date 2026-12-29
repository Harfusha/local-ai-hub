"""Atomic replacement between role switches must invalidate only the replaced asset."""

import hashlib
import os

from local_ai_hub import model_file_identity
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


def test_atomic_replace_same_size_and_mtime_rechecks_only_changed_role(tmp_path, monkeypatch):
    runtime = object.__new__(LlamaCppManagedRuntime)
    runtime.model_dir = tmp_path
    monkeypatch.setattr(model_file_identity, "MODEL_VERIFICATION_CACHE",
                        model_file_identity.ProcessModelVerificationCache())
    fast = tmp_path / "fast.gguf"
    reasoning = tmp_path / "reasoning.gguf"
    incoming = tmp_path / "incoming.tmp"
    fast.write_bytes(b"fixture-A")
    incoming.write_bytes(b"fixture-B")
    reasoning.write_bytes(b"fixture-C")
    old, new, other = (hashlib.sha256(path.read_bytes()).hexdigest() for path in (fast, incoming, reasoning))
    hashed = []
    real_hash = LlamaCppManagedRuntime._sha256

    def counted(path):
        hashed.append(path)
        return real_hash(path)

    monkeypatch.setattr(runtime, "_sha256", counted)
    verify = runtime._verify_model_asset_once
    assert verify(fast, old) and verify(reasoning, other) and verify(fast, old)
    assert hashed == [fast, reasoning]

    original = fast.stat()
    os.utime(incoming, ns=(original.st_atime_ns, original.st_mtime_ns))
    assert not incoming.samefile(fast)
    os.replace(incoming, fast)
    replaced = fast.stat()
    assert (replaced.st_size, replaced.st_mtime_ns) == (original.st_size, original.st_mtime_ns)

    assert verify(reasoning, other)
    assert not verify(fast, old)
    assert hashed == [fast, reasoning, fast]
    assert verify(fast, new) and verify(reasoning, other) and verify(fast, new)
    assert hashed == [fast, reasoning, fast, fast]
