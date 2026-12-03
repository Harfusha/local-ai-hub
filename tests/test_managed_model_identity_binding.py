import os
import hashlib
import json
import subprocess
import sys
import ctypes
import time
import io
import socketserver
import threading
import http.server
import zipfile
from collections import deque
from types import SimpleNamespace

import pytest

import local_ai_hub.llama_cpp_runtime as llama_runtime
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime, _WindowsImmutableLock
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.services import generation_cache_key


@pytest.mark.skipif(os.name != "nt", reason="Windows share-mode lock contract")
def test_managed_model_lock_blocks_file_replacement_until_closed(tmp_path):
    model = tmp_path / "candidate.gguf"
    model.write_bytes(b"pinned model bytes")

    lock = LlamaCppManagedRuntime._open_immutable_lock(model)
    try:
        with pytest.raises(PermissionError):
            model.write_bytes(b"replacement")
        with pytest.raises(PermissionError):
            model.unlink()
    finally:
        lock.close()

    model.write_bytes(b"replacement")
    assert model.read_bytes() == b"replacement"


def test_unexpected_runtime_file_invalidates_verified_release_tree(tmp_path):
    runtime_root = tmp_path / "bin"
    runtime_root.mkdir()
    server = runtime_root / "llama-server.exe"
    server.write_bytes(b"archive-pinned server")
    expected = {"llama-server.exe": hashlib.sha256(server.read_bytes()).hexdigest()}

    assert LlamaCppManagedRuntime._runtime_tree_digests(runtime_root) == expected
    (runtime_root / "unverified.dll").write_bytes(b"not in archive")
    assert LlamaCppManagedRuntime._runtime_tree_digests(runtime_root) != expected


def test_managed_model_identity_requires_owned_locked_session_and_loaded_alias(tmp_path):
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {
            "mode": "on",
            "managed_model_filename": "candidate.gguf",
            "managed_model_sha256": "a" * 64,
            "managed_model_logical": "candidate",
            "models": {"candidate": {"served_model": "candidate"}},
        },
    })

    assert runtime.qualified_model_identity("candidate") is None


def test_generation_rejects_runtime_session_change_after_inference():
    admitted = {"model": "candidate", "provider": "llama.cpp", "model_digest": "a" * 64, "session_id": "one"}
    changed = {**admitted, "session_id": "two"}
    identities = deque((admitted, changed))
    runtime = object.__new__(OllamaRuntime)
    runtime.llama_cpp_managed = SimpleNamespace(
        qualified_model_identity=lambda _model, **_kwargs: identities.popleft(),
    )
    runtime._request_stream_tracked = lambda *_args, **_kwargs: {"success": True, "response": "untrusted"}

    result = runtime.request_stream(
        "/api/generate", {"model": "candidate"}, lambda _chunk: None,
        expected_model_identity=admitted,
    )

    assert result["success"] is False
    assert result["error_code"] == "managed_model_identity_changed"
    assert result["_cacheable"] is False
    assert result["outcome_unknown"] is True


def test_interruptible_generation_bounds_both_identity_probes_by_request_deadline():
    admitted = {"model": "candidate", "provider": "llama.cpp", "model_digest": "a" * 64, "session_id": "one"}
    deadlines = []
    runtime = object.__new__(OllamaRuntime)

    def identity(_model, *, deadline):
        deadlines.append(deadline)
        return admitted

    runtime.llama_cpp_managed = SimpleNamespace(qualified_model_identity=identity)
    runtime._request_stream_tracked = lambda *_args, **_kwargs: {"success": True, "response": "ok"}
    request_deadline = time.monotonic() + 1

    result = runtime.request_interruptible(
        "/api/generate", {"model": "candidate"}, lambda: False,
        deadline=request_deadline, expected_model_identity=admitted,
    )

    assert deadlines == [request_deadline, request_deadline]
    assert result["_lah_managed_model_identity"] == admitted


@pytest.mark.skipif(os.name != "nt", reason="Windows share-mode lock contract")
def test_locked_preset_maps_only_selected_alias_to_digest_pinned_gguf(tmp_path):
    model_dir = tmp_path / "models" / "llama.cpp"
    runtime_dir = tmp_path / "runtime" / "llama.cpp-b10964"
    model_dir.mkdir(parents=True)
    runtime_dir.mkdir(parents=True)
    binary = runtime_dir / "bin" / "llama-server.exe"
    binary.parent.mkdir()
    server_bytes = b"archive-pinned server executable"
    dependency_bytes = b"archive-pinned runtime dependency"
    binary.write_bytes(server_bytes)
    (binary.parent / "ggml.dll").write_bytes(dependency_bytes)
    release_archive = runtime_dir / "verified-release.zip"
    with zipfile.ZipFile(release_archive, "w") as archive:
        archive.writestr("llama-server.exe", server_bytes)
        archive.writestr("ggml.dll", dependency_bytes)
    archive_digest = hashlib.sha256(release_archive.read_bytes()).hexdigest()
    model = model_dir / "candidate.gguf"
    model.write_bytes(b"pinned model bytes")
    digest = hashlib.sha256(model.read_bytes()).hexdigest()
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {
            "mode": "on",
            "managed_model_filename": "candidate.gguf",
            "managed_model_sha256": digest,
            "managed_model_logical": "candidate",
            "models": {"candidate": {
                "served_model": "candidate", "model_filename": "candidate.gguf",
                "model_sha256": digest,
            }},
        },
    })
    runtime._verified_runtime_root = binary.parent.resolve()
    runtime._verified_runtime_files = LlamaCppManagedRuntime._verified_archive_file_digests(
        release_archive, archive_digest, "zip",
    )

    preset_digest = runtime._write_preset(device="none")
    locked = runtime._acquire_managed_asset_locks(preset_digest, device="none", binary_path=binary)
    assert locked is not None, getattr(runtime, "_managed_asset_lock_error", "no detail")
    locks, identity = locked
    try:
        assert identity["model"] == "candidate"
        assert identity["model_digest"] == digest
        assert identity["preset_sha256"] == preset_digest
        assert identity["server_sha256"] == hashlib.sha256(binary.read_bytes()).hexdigest()
        assert len(identity["runtime_fingerprint"]) == 64
        with pytest.raises(PermissionError):
            model.write_bytes(b"replacement")
        with pytest.raises(PermissionError):
            (runtime_dir / "hub.models.ini").write_text("[candidate]\nmodel = other.gguf\n")
        with pytest.raises(PermissionError):
            binary.write_bytes(b"replacement executable")
        with pytest.raises(OSError):
            model_dir.rename(model_dir.with_name("replacement-directory"))
        with pytest.raises(OSError):
            (tmp_path / "models").rename(tmp_path / "replacement-models")
    finally:
        for lock in reversed(locks):
            lock.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows reparse-point contract")
def test_directory_reparse_point_is_rejected_before_path_locking(tmp_path):
    target = tmp_path / "actual"
    target.mkdir()
    link = tmp_path / "runtime-junction"
    result = subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        pytest.skip(f"Windows junction creation unavailable: {result.stderr or result.stdout}")
    runtime = object.__new__(LlamaCppManagedRuntime)

    try:
        with pytest.raises(OSError, match="reparse point"):
            runtime._lock_directory_chain(link / "child", set())
    finally:
        os.rmdir(link)


def test_slow_http_models_body_cannot_extend_absolute_deadline():
    class SlowHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            try:
                for _ in range(100):
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.02)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_args):
            return None

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        import urllib.request

        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/models", timeout=1) as response:
            deadline = time.monotonic() + 0.12
            started = time.monotonic()
            with pytest.raises(TimeoutError, match="deadline"):
                LlamaCppManagedRuntime._read_deadline_limited(response, deadline)
            assert time.monotonic() - started < 0.5
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_verified_release_archive_pins_executable_and_all_runtime_files(tmp_path):
    archive_path = tmp_path / "release.zip"
    server_bytes = b"archive-pinned-server"
    dependency_bytes = b"archive-pinned-dependency"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("bin/llama-server.exe", server_bytes)
        archive.writestr("bin/ggml.dll", dependency_bytes)
    archive_digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()

    pins = LlamaCppManagedRuntime._verified_archive_file_digests(
        archive_path, archive_digest, "zip",
    )

    assert pins == {
        "bin/llama-server.exe": hashlib.sha256(server_bytes).hexdigest(),
        "bin/ggml.dll": hashlib.sha256(dependency_bytes).hexdigest(),
    }
    with pytest.raises(RuntimeError, match="archive digest mismatch"):
        LlamaCppManagedRuntime._verified_archive_file_digests(archive_path, "0" * 64, "zip")
    traversal_path = tmp_path / "traversal.zip"
    with zipfile.ZipFile(traversal_path, "w") as archive:
        archive.writestr("../outside.dll", b"outside")
    with pytest.raises(RuntimeError, match="Unsafe path"):
        LlamaCppManagedRuntime._verified_archive_file_digests(
            traversal_path, hashlib.sha256(traversal_path.read_bytes()).hexdigest(), "zip",
        )


def test_loaded_runtime_modules_reject_non_vendor_non_os_paths(tmp_path, monkeypatch):
    runtime_root = tmp_path / "bin"
    runtime_root.mkdir()
    server = runtime_root / "llama-server.exe"
    dependency = runtime_root / "ggml.dll"
    server.write_bytes(b"server")
    dependency.write_bytes(b"dependency")
    external = tmp_path / "attacker" / "ggml.dll"
    external.parent.mkdir()
    external.write_bytes(b"other dependency")
    runtime = object.__new__(LlamaCppManagedRuntime)
    runtime._verified_runtime_root = runtime_root
    runtime._verified_runtime_files = {
        "llama-server.exe": hashlib.sha256(b"server").hexdigest(),
        "ggml.dll": hashlib.sha256(b"dependency").hexdigest(),
    }
    identity = {"server_path": str(server)}
    monkeypatch.setattr(runtime, "_loaded_module_paths", lambda _pid: [server, dependency])
    assert runtime._loaded_runtime_modules_match(1234, identity)
    monkeypatch.setattr(runtime, "_loaded_module_paths", lambda _pid: [server, external])
    assert not runtime._loaded_runtime_modules_match(1234, identity)


def test_unproven_dependency_closure_skips_archive_and_runtime_tree_hashes(tmp_path, monkeypatch):
    monkeypatch.setattr(
        LlamaCppManagedRuntime, "_host_platform",
        classmethod(lambda _cls: ("linux", "x86_64")),
    )
    monkeypatch.setattr(llama_runtime.platform, "freedesktop_os_release", lambda: {"ID": "ubuntu"})
    monkeypatch.setattr(llama_runtime, "_windows_avx512f_available", lambda: True)
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {
            "managed_model_filename": "candidate.gguf",
            "managed_model_sha256": hashlib.sha256(b"pinned model").hexdigest(),
        },
    })
    runtime.runtime_dir.mkdir(parents=True)
    runtime.model_dir.mkdir(parents=True)
    asset = LlamaCppManagedRuntime.runtime_asset("linux", "x86_64")
    (runtime.runtime_dir / "llama-server").write_bytes(b"server")
    (runtime.runtime_dir / ".runtime-sha256").write_text(asset[1], encoding="utf-8")
    runtime.model_path.write_bytes(b"pinned model")
    monkeypatch.setattr(
        runtime, "_verified_archive_file_digests",
        lambda *_args, **_kwargs: pytest.fail("ordinary startup hashed a release archive"),
    )
    monkeypatch.setattr(
        runtime, "_runtime_tree_digests",
        lambda *_args, **_kwargs: pytest.fail("ordinary startup hashed the runtime tree"),
    )

    assert runtime.provision().name == "llama-server"
    assert runtime._verified_runtime_files is None


@pytest.mark.skipif(os.name != "nt", reason="Windows managed startup contract")
def test_unproven_dependency_closure_skips_managed_asset_locks_on_startup(tmp_path, monkeypatch):
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {"mode": "on"},
    })
    binary = runtime.runtime_dir / "bin" / "llama-server.exe"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"server")
    process = SimpleNamespace(pid=4321, poll=lambda: None)
    monkeypatch.setattr(runtime, "is_online", lambda: False)
    monkeypatch.setattr(runtime, "provision", lambda: binary)
    monkeypatch.setattr(runtime, "_find_server", lambda _root: binary)
    monkeypatch.setattr(runtime, "device_attempts", lambda: [("none", 0.1)])
    monkeypatch.setattr(runtime, "_write_preset", lambda **_kwargs: "a" * 64)
    monkeypatch.setattr(runtime, "_ready", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(
        runtime, "_acquire_managed_asset_locks",
        lambda *_args, **_kwargs: pytest.fail("ordinary startup acquired managed asset locks"),
    )
    monkeypatch.setattr(llama_runtime, "popen_managed", lambda *_args, **_kwargs: process)
    monkeypatch.setattr(
        llama_runtime, "read_process_identity",
        lambda _pid: {"creation_identity": 7, "executable": str(binary)},
    )
    monkeypatch.setattr(llama_runtime, "find_listening_pid", lambda _port: process.pid)

    assert runtime.ensure_running()
    assert runtime._managed_asset_locks == []


@pytest.mark.skipif(os.name != "nt", reason="Windows inherited share-mode lock contract")
def test_surviving_child_keeps_model_bytes_locked_after_parent_closes_handles(tmp_path):
    model = tmp_path / "candidate.gguf"
    model.write_bytes(b"pinned model bytes")
    runtime = object.__new__(LlamaCppManagedRuntime)
    runtime._managed_asset_locks = [LlamaCppManagedRuntime._open_immutable_lock(model)]
    child = None
    try:
        with runtime._inherit_managed_asset_locks() as startupinfo:
            child = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(0.5)"],
                startupinfo=startupinfo, close_fds=True,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        runtime._managed_asset_locks[0].close()
        with pytest.raises(PermissionError):
            model.write_bytes(b"replacement")
        assert child.wait(timeout=5) == 0
        model.write_bytes(b"replacement")
    finally:
        if child is not None and child.poll() is None:
            child.kill()
            child.wait(timeout=5)


@pytest.mark.skipif(os.name != "nt", reason="Windows managed process identity contract")
def test_live_process_timeout_keeps_model_lock_until_listener_is_gone(monkeypatch, tmp_path):
    model = tmp_path / "candidate.gguf"
    model.write_bytes(b"pinned model bytes")
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {"mode": "on", "models": {"candidate": {"served_model": "candidate"}}},
    })
    lock = LlamaCppManagedRuntime._open_immutable_lock(model)
    runtime._managed_asset_locks = [lock]

    class Process:
        def __init__(self):
            self.exit_code = None

        def poll(self):
            return self.exit_code

    process = Process()
    runtime._managed_process = process
    assert runtime._release_managed_asset_locks(process) is False
    with pytest.raises(PermissionError):
        model.write_bytes(b"replacement")

    process.exit_code = 0
    monkeypatch.setattr(llama_runtime, "find_listening_pid", lambda _port: None)
    assert runtime._release_managed_asset_locks(process) is True
    model.write_bytes(b"replacement")


@pytest.mark.skipif(os.name != "nt", reason="Windows managed process identity contract")
def test_identity_requires_owned_listener_and_server_reported_loaded_alias(monkeypatch, tmp_path):
    model_dir = tmp_path / "models" / "llama.cpp"
    runtime_dir = tmp_path / "runtime" / "llama.cpp-b10964"
    model_dir.mkdir(parents=True)
    runtime_dir.mkdir(parents=True)
    binary = runtime_dir / "bin" / "llama-server.exe"
    binary.parent.mkdir()
    server_bytes = b"archive-pinned server executable"
    dependency_bytes = b"archive-pinned runtime dependency"
    binary.write_bytes(server_bytes)
    (binary.parent / "ggml.dll").write_bytes(dependency_bytes)
    release_archive = runtime_dir / "verified-release.zip"
    with zipfile.ZipFile(release_archive, "w") as archive:
        archive.writestr("llama-server.exe", server_bytes)
        archive.writestr("ggml.dll", dependency_bytes)
    archive_digest = hashlib.sha256(release_archive.read_bytes()).hexdigest()
    model = model_dir / "candidate.gguf"
    model.write_bytes(b"pinned model bytes")
    digest = hashlib.sha256(model.read_bytes()).hexdigest()
    runtime = LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {
            "mode": "on", "managed_model_filename": model.name,
            "managed_model_sha256": digest, "managed_model_logical": "candidate",
            "models": {"candidate": {"served_model": "candidate", "model_filename": model.name,
                                       "model_sha256": digest}},
        },
    })
    runtime._verified_runtime_root = binary.parent.resolve()
    runtime._verified_runtime_files = LlamaCppManagedRuntime._verified_archive_file_digests(
        release_archive, archive_digest, "zip",
    )
    preset_digest = runtime._write_preset(device="none")
    binary.write_bytes(b"pre-modified executable")
    assert runtime._acquire_managed_asset_locks(
        preset_digest, device="none", binary_path=binary,
    ) is None
    binary.write_bytes(server_bytes)
    (binary.parent / "ggml.dll").write_bytes(b"pre-modified dependency")
    assert runtime._acquire_managed_asset_locks(
        preset_digest, device="none", binary_path=binary,
    ) is None
    (binary.parent / "ggml.dll").write_bytes(dependency_bytes)
    locked = runtime._acquire_managed_asset_locks(preset_digest, device="none", binary_path=binary)
    assert locked is not None
    runtime._managed_asset_locks, runtime._managed_asset_identity = locked
    process = SimpleNamespace(pid=1234, poll=lambda: None)
    runtime._managed_process = process
    process_identity = {"creation_identity": 7, "executable": runtime._managed_asset_identity["server_path"]}
    runtime._managed_process_identity = process_identity
    monkeypatch.setattr(llama_runtime, "read_process_identity", lambda _pid: process_identity)
    monkeypatch.setattr(llama_runtime, "find_listening_pid", lambda _port: 1234)
    monkeypatch.setattr(runtime, "_loaded_module_paths", lambda _pid: [binary, binary.parent / "ggml.dll"])

    class Response:
        def __init__(self, value):
            self.value = value

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, size=-1):
            if not hasattr(self, "body"):
                self.body = json.dumps(self.value).encode()
            if size < 0:
                size = len(self.body)
            chunk, self.body = self.body[:size], self.body[size:]
            return chunk

    monkeypatch.setattr(llama_runtime, "urlopen", lambda *_args, **_kwargs: Response({
        "data": [{"id": "other", "status": {"value": "loaded"}}],
    }))
    assert runtime.qualified_model_identity("candidate") is None
    monkeypatch.setattr(llama_runtime, "urlopen", lambda *_args, **_kwargs: Response({
        "data": [{"id": "candidate", "status": {"value": "unloaded"}}],
    }))
    assert runtime.qualified_model_identity("candidate") is None
    monkeypatch.setattr(llama_runtime, "urlopen", lambda *_args, **_kwargs: Response({
        "data": [{"id": "candidate", "status": {"value": "loaded"}}],
    }))
    identity = runtime.qualified_model_identity("candidate")
    assert identity is None  # Snapshot module enumeration cannot prove continuous dependency closure.
    for lock in reversed(runtime._managed_asset_locks):
        lock.close()


@pytest.mark.skipif(os.name != "nt", reason="Windows HANDLE ABI contract")
def test_lock_close_declares_pointer_sized_handle_signature(monkeypatch, tmp_path):
    seen = {}

    def close_handle(handle):
        seen["handle"] = handle.value
        return 1

    kernel32 = SimpleNamespace(CloseHandle=close_handle)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: kernel32)
    lock = _WindowsImmutableLock.__new__(_WindowsImmutableLock)
    lock._handle = 0x1_0000_0001
    lock.path = tmp_path / "candidate.gguf"

    lock.close()

    assert close_handle.argtypes == [ctypes.c_void_p]
    assert close_handle.restype == ctypes.c_int
    assert seen["handle"] == 0x1_0000_0001
    assert lock.handle is None


def test_generation_cache_key_is_bound_to_exact_model_digest_and_session():
    common = {
        "model": "candidate", "prompt": "same prompt", "system": "same system",
        "options": {}, "think": None, "execution": {}, "format": None,
        "repository_revision": "same revision", "project_namespace": "same project",
    }

    def key(digest, session):
        identity_scope = json.dumps({
            "model": "candidate", "model_digest": digest,
            "session_id": session, "preset_sha256": "c" * 64,
        }, sort_keys=True).encode()
        project_digest = hashlib.sha256(identity_scope).hexdigest()
        return generation_cache_key(**common, project_config_digest=project_digest)

    original = key("a" * 64, "session-one")
    assert key("b" * 64, "session-one") != original
    assert key("a" * 64, "session-two") != original


def test_generate_exact_cache_isolated_between_managed_sessions(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    from local_ai_hub.repo_tools import RepositoryTools
    from local_ai_hub.services import LocalAIServices

    identities = deque()

    class Runtime:
        def qualified_model_identity(self, _model, *, deadline=None):
            return identities[0]

        def is_online(self):
            return True

        def request_stream(self, _endpoint, _payload, _on_delta, **kwargs):
            identity = kwargs["expected_model_identity"]
            return {
                "success": True, "response": f"answer for {identity['session_id']}",
                "done": True, "final_response_produced": True,
                "_lah_managed_model_identity": identity,
            }

    class Scheduler:
        def status(self):
            return {}

        def submit(self, _model, *, execute, **_kwargs):
            return execute()

    class Cache:
        def __init__(self):
            self.values = {}
            self.keys = []

        def get_or_compute(self, key, compute):
            self.keys.append(key)
            if key not in self.values:
                self.values[key] = compute()
                return self.values[key], False, False
            return self.values[key], True, False

    config = {
        "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 10},
        "models": {"general": "candidate", "fast_code": "candidate", "heavy_code": "candidate"},
        "hardware": {"profile": "balanced"},
        "_hardware": {"profile": "balanced", "ram": {"total_gb": 32}, "gpus": []},
        "cache": {"generation": False, "embeddings": False},
        "resilience": {"model_fallback_enabled": False, "serve_stale_on_error": False},
        "token_saving": {"compact_responses": False},
    }
    runtime = Runtime()
    service = LocalAIServices(
        config=config, runtime=runtime, scheduler=Scheduler(), embeddings=MagicMock(),
        artifacts=MagicMock(), telemetry=MagicMock(), repo_tools=RepositoryTools(config),
    )
    service.generation_cache = Cache()
    service.semantic_cache = SimpleNamespace(get=lambda *_: (None, 0.0), set=lambda *_: None)
    service.stale_generation_cache = SimpleNamespace(get=lambda *_: None, set=lambda *_: None)
    service.breakers.allow = lambda _key: SimpleNamespace(probe_generation=None)
    service.breakers.success = lambda *_args, **_kwargs: None

    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_code_generation_route",
        lambda *_args, **_kwargs: {"model_digest": identities[0]["model_digest"], "generation_id": "g", "receipt_id": "r", "host_fingerprint": "h"},
    )
    outputs = []
    for session in ("session-one", "session-two"):
        identity = {
            "model": "candidate", "provider": "llama.cpp", "served_model": "candidate",
            "model_digest": "a" * 64, "session_id": session,
            "preset_sha256": "b" * 64, "server_sha256": "c" * 64,
            "runtime_fingerprint": "d" * 64, "device": "CUDA0",
        }
        identities.append(identity)
        outputs.append(service._generate(
            "candidate", "same code task prompt", "same system", 128, 0.0,
            source="complete_code:fast_code", priority=5, use_cache=True,
            code_generation_prompt_contract_id="contract",
        ))
        identities.popleft()

    assert len(service.generation_cache.keys) == 2
    assert service.generation_cache.keys[0] != service.generation_cache.keys[1]
    assert outputs[0].get("text") == "answer for session-one", outputs[0]
    assert outputs[1].get("text") == "answer for session-two", outputs[1]
