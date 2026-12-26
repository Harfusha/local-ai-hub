import hashlib
import os

from local_ai_hub import model_file_identity
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


def test_managed_model_hashes_once_per_process_and_rechecks_replacement(tmp_path, monkeypatch):
    runtime = object.__new__(LlamaCppManagedRuntime)
    runtime.model_dir = tmp_path
    paths = [tmp_path / "fast.gguf", tmp_path / "reasoning.gguf"]
    contents = [b"fast weights", b"reasoning weights"]
    for path, content in zip(paths, contents, strict=True):
        path.write_bytes(content)
    digests = [hashlib.sha256(content).hexdigest() for content in contents]
    calls = []
    real_hash = LlamaCppManagedRuntime._sha256

    def counted_hash(path):
        calls.append(path)
        return real_hash(path)

    monkeypatch.setattr(runtime, "_sha256", counted_hash)
    monkeypatch.setattr(model_file_identity, "MODEL_VERIFICATION_CACHE", model_file_identity.ProcessModelVerificationCache())
    for index in (0, 1, 0, 1, 0):
        assert runtime._verify_model_asset_once(paths[index], digests[index])
    assert calls == [paths[0], paths[1]]

    # A fresh process cache must establish its own proof.
    monkeypatch.setattr(model_file_identity, "MODEL_VERIFICATION_CACHE", model_file_identity.ProcessModelVerificationCache())
    assert runtime._verify_model_asset_once(paths[0], digests[0])
    assert calls == [paths[0], paths[1], paths[0]]

    before = paths[0].stat()
    replacement = b"new weights!"
    assert len(replacement) == len(contents[0])
    paths[0].write_bytes(replacement)
    os.utime(paths[0], ns=(before.st_atime_ns, before.st_mtime_ns))
    new_digest = hashlib.sha256(replacement).hexdigest()
    assert not runtime._verify_model_asset_once(paths[0], digests[0])
    assert runtime._verify_model_asset_once(paths[0], new_digest)
    assert runtime._verify_model_asset_once(paths[0], new_digest)
    assert calls == [paths[0], paths[1], paths[0], paths[0], paths[0]]
