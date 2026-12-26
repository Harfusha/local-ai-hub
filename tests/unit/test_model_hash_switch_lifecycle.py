import hashlib
import json
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from local_ai_hub import model_file_identity
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


def test_concurrent_managed_model_verification_shares_one_hash(tmp_path, monkeypatch):
    runtime = object.__new__(LlamaCppManagedRuntime)
    runtime.model_dir = tmp_path
    path = tmp_path / "model.gguf"
    path.write_bytes(b"small test weights")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    entered, release = threading.Event(), threading.Event()
    start = threading.Barrier(4)
    calls = []
    real_hash = LlamaCppManagedRuntime._sha256

    def counted_hash(asset):
        calls.append(asset)
        entered.set()
        assert release.wait(5)
        return real_hash(asset)

    def verify():
        start.wait(timeout=5)
        return runtime._verify_model_asset_once(path, digest)

    monkeypatch.setattr(runtime, "_sha256", counted_hash)
    monkeypatch.setattr(model_file_identity, "MODEL_VERIFICATION_CACHE",
                        model_file_identity.ProcessModelVerificationCache())
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(verify) for _ in range(4)]
        try:
            assert entered.wait(5)
        finally:
            release.set()
        assert all(future.result(timeout=5) for future in futures)
    assert calls == [path]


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


def test_managed_hash_proof_is_reestablished_in_each_real_process(tmp_path):
    paths = [tmp_path / "fast.gguf", tmp_path / "reasoning.gguf"]
    for path in paths:
        path.write_bytes(path.name.encode())
    program = """
import hashlib, json, sys
from pathlib import Path
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
runtime = object.__new__(LlamaCppManagedRuntime)
runtime.model_dir = Path(sys.argv[1])
calls = []
real_hash = LlamaCppManagedRuntime._sha256
def counted(path):
    calls.append(path.name)
    return real_hash(path)
runtime._sha256 = counted
for name in ('fast.gguf', 'reasoning.gguf', 'fast.gguf', 'reasoning.gguf'):
    path = runtime.model_dir / name
    digest = hashlib.sha256(name.encode()).hexdigest()
    assert runtime._verify_model_asset_once(path, digest)
print(json.dumps(calls))
"""
    env = os.environ.copy()
    source = str(Path(__file__).resolve().parents[2] / "src")
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (source, env.get("PYTHONPATH"))))
    for _ in range(2):
        result = subprocess.run([sys.executable, "-B", "-c", program, str(tmp_path)],
                                env=env, capture_output=True, text=True, check=True, timeout=30)
        assert json.loads(result.stdout) == ["fast.gguf", "reasoning.gguf"]
