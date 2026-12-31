"""Synthetic GGUF/process fixtures exercise proof checks, never hardware quality."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import math
from pathlib import Path
import struct
import sys
import time
from types import SimpleNamespace

import pytest

from local_ai_hub import backend_execution_identity as module
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
from local_ai_hub.monotonic_deadline import MonotonicDeadline


def string(value):
    raw = value.encode()
    return struct.pack("<Q", len(raw)) + raw


def gguf_bytes(*, split=1, kv_dimensions=(), extra_metadata=()):
    entries = [
        ("general.architecture", 8, string("test")), ("general.file_type", 4, struct.pack("<I", 15)),
        ("test.context_length", 4, struct.pack("<I", 8192)),
        ("test.block_count", 4, struct.pack("<I", 4)),
        ("test.embedding_length", 4, struct.pack("<I", 64)),
        ("test.attention.head_count", 4, struct.pack("<I", 8)),
        ("test.attention.head_count_kv", 4, struct.pack("<I", 4)),
        ("tokenizer.ggml.model", 8, string("test-tokenizer")),
        ("tokenizer.ggml.tokens", 9, struct.pack("<IQ", 8, 2) + string("a") + string("b")),
        ("split.count", 4, struct.pack("<I", split)),
    ]
    entries.extend(("test.attention." + key, 4, struct.pack("<I", value)) for key, value in kv_dimensions)
    entries.extend(("test." + key, 4, struct.pack("<I", value)) for key, value in extra_metadata)
    return b"GGUF" + struct.pack("<IQQ", 3, 1, len(entries)) + b"".join(
        string(key) + struct.pack("<I", kind) + value for key, kind, value in entries) + b"test-only-tensor-bytes"


def test_cpu_memory_estimate_uses_exact_gguf_header_and_context(tmp_path):
    model = tmp_path / "model.gguf"
    model.write_bytes(gguf_bytes())

    estimate = module.inspect_gguf_cpu_memory(model, 4096, slots=2)

    assert estimate is not None
    assert estimate["size_bytes"] == model.stat().st_size
    assert estimate["context_tokens"] == 4096
    assert estimate["context_slots"] == 2
    expected_kv = 4096 * 2 * 4 * 64 * 4 * (4 / 8)
    assert estimate["kv_cache_bytes"] == expected_kv
    assert estimate["required_memory_bytes"] == math.ceil(model.stat().st_size * 1.25) + expected_kv
    assert module.inspect_gguf_cpu_memory(model, 8193) is None
    assert module.inspect_gguf_cpu_memory(model, 4096, slots=0) is None


def test_cpu_memory_estimate_reserves_explicit_wider_kv_and_swa_heads(tmp_path):
    model = tmp_path / "wide-kv.gguf"
    model.write_bytes(gguf_bytes(kv_dimensions=(("key_length", 16), ("value_length", 32),
                                                 ("key_length_swa", 64), ("value_length_swa", 16))))
    estimate = module.inspect_gguf_cpu_memory(model, 4096, slots=2)
    assert estimate is not None
    # Embedding width / attention heads is only 8, not the actual K/V dimension.
    expected_kv = 4096 * 2 * 4 * 4 * 2 * (64 + 32)
    assert estimate["kv_cache_bytes"] == expected_kv
    assert estimate["required_memory_bytes"] == math.ceil(model.stat().st_size * 1.25) + expected_kv
    invalid = tmp_path / "invalid-kv.gguf"
    invalid.write_bytes(gguf_bytes(kv_dimensions=(("key_length", 0),)))
    assert module.inspect_gguf_cpu_memory(invalid, 4096) is None


@pytest.mark.parametrize("feature", ["ssm.state_size", "attention.indexer.top_k",
                                     "hyper_connection.count", "recurrent.state_size"])
def test_cpu_memory_estimate_rejects_unbounded_hybrid_state(tmp_path, feature):
    model = tmp_path / "hybrid.gguf"
    model.write_bytes(gguf_bytes(extra_metadata=((feature, 128),)))
    assert module.inspect_gguf_cpu_memory(model, 4096) is None


def test_cpu_memory_estimate_bounds_qwen35_hybrid_state_and_attention(tmp_path):
    model = tmp_path / "qwen35.gguf"
    entries = [
        ("general.architecture", 8, string("qwen35")),
        ("general.file_type", 4, struct.pack("<I", 15)),
        ("qwen35.context_length", 4, struct.pack("<I", 262144)),
        ("qwen35.block_count", 4, struct.pack("<I", 32)),
        ("qwen35.embedding_length", 4, struct.pack("<I", 2560)),
        ("qwen35.attention.head_count", 4, struct.pack("<I", 16)),
        ("qwen35.attention.head_count_kv", 4, struct.pack("<I", 4)),
        ("qwen35.attention.key_length", 4, struct.pack("<I", 256)),
        ("qwen35.attention.value_length", 4, struct.pack("<I", 256)),
        ("qwen35.attention.recurrent_layers", 9,
         struct.pack("<IQ", 7, 32) + bytes([1] * 32)),
        ("qwen35.full_attention_interval", 4, struct.pack("<I", 4)),
        ("qwen35.ssm.conv_kernel", 4, struct.pack("<I", 4)),
        ("qwen35.ssm.state_size", 4, struct.pack("<I", 128)),
        ("qwen35.ssm.group_count", 4, struct.pack("<I", 16)),
        ("qwen35.ssm.inner_size", 4, struct.pack("<I", 4096)),
    ]
    model.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 1, len(entries)) + b"".join(
        string(key) + struct.pack("<I", kind) + value for key, kind, value in entries
    ) + b"test-only-tensor-bytes")

    estimate = module.inspect_gguf_cpu_memory(model, 65536, slots=1)

    assert estimate is not None
    assert estimate["kv_cache_bytes"] == 65536 * 8 * 4 * 2 * (256 + 256)
    state_bytes = 24 * 4 * (4096 * 128 + 3 * (4096 + 2 * 16 * 128 + 4 * 4096))
    assert estimate["recurrent_state_bytes"] == state_bytes
    assert estimate["required_memory_bytes"] == math.ceil(model.stat().st_size * 1.25) + estimate["kv_cache_bytes"] + state_bytes
    assert module.inspect_gguf_cpu_memory(model, 262145) is None


def test_cpu_memory_estimate_cold_header_budget_and_cache(tmp_path, monkeypatch):
    model = tmp_path / "cold-header.gguf"
    model.write_bytes(gguf_bytes())
    budgets = []
    def bounded(timeout_seconds=None, *, deadline=None):
        budgets.append((timeout_seconds, deadline))
        return MonotonicDeadline(timeout_seconds, deadline=deadline)
    monkeypatch.setattr(module, "MonotonicDeadline", bounded)
    first = module.inspect_gguf_cpu_memory(model, 4096)
    assert first is not None
    assert module.inspect_gguf_cpu_memory(model, 4096) == first
    assert budgets == [(5.0, None)]
    explicit = time.monotonic() + 2.0
    other_model = tmp_path / "other-cold-header.gguf"
    other_model.write_bytes(gguf_bytes())
    assert module.inspect_gguf_cpu_memory(other_model, 2048, deadline=explicit) is not None
    assert budgets[-1] == (None, explicit)


def test_cpu_memory_estimate_reuses_physical_header_across_contexts_and_slots(tmp_path, monkeypatch):
    model = tmp_path / "shared-header.gguf"
    model.write_bytes(gguf_bytes(kv_dimensions=(("key_length", 16), ("value_length", 32),
                                               ("key_length_swa", 64), ("value_length_swa", 16))))
    original_reader = module._GGUFReader
    scans = []

    class ObservedReader(original_reader):
        def __init__(self, *args, **kwargs):
            scans.append(1)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(module, "_GGUFReader", ObservedReader)
    size = model.stat().st_size
    for context, slots in ((2048, 1), (4096, 1), (4096, 2), (8192, 1), (2048, 1)):
        expected_kv = context * slots * 4 * 4 * 2 * (64 + 32)
        assert module.inspect_gguf_cpu_memory(model, context, slots=slots) == {
            "size_bytes": size, "context_tokens": context, "context_slots": slots,
            "kv_cache_bytes": expected_kv, "required_memory_bytes": math.ceil(size * 1.25) + expected_kv,
        }
    assert module.inspect_gguf_cpu_memory(model, 8193) is None
    assert len(scans) == 1
    assert module.inspect_gguf_cpu_memory(model, 4096, slots=2, deadline=time.monotonic() - 0.01) is None


@pytest.mark.parametrize("replacement", [False, True])
def test_cpu_memory_estimate_does_not_reuse_header_after_same_size_edit(tmp_path, replacement):
    import os

    model = tmp_path / "edited-header.gguf"
    model.write_bytes(gguf_bytes(kv_dimensions=(("key_length", 16),)))
    first = module.inspect_gguf_cpu_memory(model, 4096)
    assert first is not None
    before = model.stat()
    changed = gguf_bytes(kv_dimensions=(("key_length", 64),))
    assert len(changed) == before.st_size
    if replacement:
        new_file = tmp_path / "new-header.gguf"
        new_file.write_bytes(changed)
        new_file.replace(model)
        # A normal atomic replacement may preserve the original mtime.
        os.utime(model, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert model.stat().st_mtime_ns == before.st_mtime_ns
    else:
        model.write_bytes(changed)
        # Make the observed ordinary edit distinct regardless of the Windows
        # clock tick in which these small test files were written.
        os.utime(model, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
    updated = module.inspect_gguf_cpu_memory(model, 4096)
    assert updated is not None
    assert updated["kv_cache_bytes"] == 4096 * 4 * 4 * 2 * (64 + 8)
    assert updated["kv_cache_bytes"] > first["kv_cache_bytes"]


def test_cpu_memory_estimate_invalidates_when_native_change_identity_differs(tmp_path, monkeypatch):
    import os
    from local_ai_hub import model_file_identity

    model = tmp_path / "change-identity.gguf"
    model.write_bytes(gguf_bytes(kv_dimensions=(("key_length", 16),)))
    observe = model_file_identity.model_file_stat_identity
    change_time = [1]

    def observed_change(path):
        # Deterministic ChangeTime-only witness, independent of OS clock ticks.
        return (*observe(path)[:5], change_time[0])

    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", observed_change)
    first = module.inspect_gguf_cpu_memory(model, 4096)
    assert first is not None
    before = model.stat()
    model.write_bytes(gguf_bytes(kv_dimensions=(("key_length", 64),)))
    os.utime(model, ns=(before.st_atime_ns, before.st_mtime_ns))
    change_time[0] += 1
    updated = module.inspect_gguf_cpu_memory(model, 4096)
    assert updated is not None and updated["kv_cache_bytes"] > first["kv_cache_bytes"]


def test_cpu_memory_estimate_does_not_publish_header_changed_during_read(tmp_path, monkeypatch):
    import os

    model = tmp_path / "mid-read-edit.gguf"
    model.write_bytes(gguf_bytes(kv_dimensions=(("key_length", 16),)))
    before = model.stat()
    original = module._read_gguf_memory_metadata

    def edit_after_read(*args):
        result = original(*args)
        assert result is not None
        replacement = tmp_path / "mid-read-replacement.gguf"
        replacement.write_bytes(gguf_bytes(kv_dimensions=(("key_length", 64),)))
        replacement.replace(model)
        os.utime(model, ns=(before.st_atime_ns, before.st_mtime_ns))
        return result

    monkeypatch.setattr(module, "_read_gguf_memory_metadata", edit_after_read)
    assert module.inspect_gguf_cpu_memory(model, 4096) is None
    monkeypatch.setattr(module, "_read_gguf_memory_metadata", original)
    current = module.inspect_gguf_cpu_memory(model, 4096)
    assert current is not None
    assert current["kv_cache_bytes"] == 4096 * 4 * 4 * 2 * (64 + 8)


def test_cpu_memory_estimate_coalesces_cold_header_with_bounded_wait(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading

    model = tmp_path / "parallel-header.gguf"
    model.write_bytes(gguf_bytes())
    independent = tmp_path / "independent-header.gguf"
    independent.write_bytes(gguf_bytes())
    entered, release = threading.Event(), threading.Event()
    original = module._read_gguf_memory_metadata
    scans = []

    def delayed(*args):
        if args[0] == model:
            scans.append(1)
            entered.set()
            assert release.wait(2.0)
        return original(*args)

    monkeypatch.setattr(module, "_read_gguf_memory_metadata", delayed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(module.inspect_gguf_cpu_memory, model, 2048)
        assert entered.wait(1.0)
        try:
            separate = pool.submit(module.inspect_gguf_cpu_memory, independent, 4096)
            assert separate.result(timeout=1.0)["context_tokens"] == 4096
            timed_out = pool.submit(module.inspect_gguf_cpu_memory, model, 4096,
                                    deadline=time.monotonic() + 0.05)
            assert timed_out.result(timeout=1.0) is None
            other = pool.submit(module.inspect_gguf_cpu_memory, model, 8192, slots=2)
        finally:
            release.set()
        assert first.result(timeout=2.0)["context_tokens"] == 2048
        assert other.result(timeout=2.0)["context_slots"] == 2
    assert len(scans) == 1


def test_cpu_memory_estimate_change_time_unavailable_does_not_cache(tmp_path, monkeypatch):
    from local_ai_hub import model_file_identity

    model = tmp_path / "unobservable-header.gguf"
    model.write_bytes(gguf_bytes())
    original_reader = module._GGUFReader
    scans = []

    class ObservedReader(original_reader):
        def __init__(self, *args, **kwargs):
            scans.append(1)
            super().__init__(*args, **kwargs)

    def unavailable(_path):
        raise model_file_identity.ModelFileChangeTimeUnavailable("test filesystem")

    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", unavailable)
    monkeypatch.setattr(module, "_GGUFReader", ObservedReader)
    first = module.inspect_gguf_cpu_memory(model, 4096)
    assert first is not None and module.inspect_gguf_cpu_memory(model, 4096) == first
    assert len(scans) == 2


def test_managed_runtime_cpu_estimate_uses_configured_model_file(tmp_path):
    config = {
        "server": {"state_dir": str(tmp_path)},
        "llama_cpp": {
            "mode": "on", "managed_model_filename": "default.gguf", "parallel": 1,
            "models": {"logical": {
                "url": "http://127.0.0.1:12438/v1", "served_model": "alias",
                "model_filename": "selected.gguf", "context_length": 4096, "parallel": 2,
            }},
        },
    }
    runtime = LlamaCppManagedRuntime(config)
    runtime.model_dir.mkdir(parents=True)
    selected = runtime.model_dir / "selected.gguf"
    selected.write_bytes(gguf_bytes())
    (runtime.model_dir / "default.gguf").write_bytes(b"not-selected")

    estimate = runtime.cpu_memory_estimate("logical", 2048)

    assert estimate is not None
    assert estimate["size_bytes"] == selected.stat().st_size
    assert estimate["context_tokens"] == 4096
    assert estimate["context_slots"] == 2
    assert estimate["cpu_threads"] == 1


class Process:
    def __init__(self, pid, executable, command, started):
        self.pid, self.executable, self.command, self.started = pid, executable, command, started
        self.descendants = []
        self.running = True

    def create_time(self):
        return self.started

    def cmdline(self):
        return list(self.command)

    def exe(self):
        return str(self.executable)

    def cwd(self):
        return str(self.executable.parent)

    def is_running(self):
        return self.running

    def children(self, **kwargs):
        return list(self.descendants)


@pytest.fixture
def native(tmp_path, monkeypatch):
    runtime_dir, model_dir = tmp_path / "runtime", tmp_path / "models"
    runtime_dir.mkdir()
    model_dir.mkdir()
    model, executable = model_dir / "actual.gguf", runtime_dir / "llama-server"
    model.write_bytes(gguf_bytes())
    executable.write_bytes(b"test-only-native-server")
    preset = runtime_dir / "hub.models.ini"
    preset.write_text(f"version = 1\n[*]\ndevice = none\nn-gpu-layers = 0\nthreads = 1\nthreads-batch = 1\nparallel = 1\n[served]\nmodel = {model}\nctx-size = 4096\n")
    pid_path = tmp_path / "native.pid"
    pid_path.write_text("42")
    started = time.time() + 1
    owner = Process(42, executable, [str(executable), "--models-preset", str(preset), "--device", "none"], started)
    child = Process(43, executable, [str(executable), "--model", str(model), "--alias", "served", "--device", "none",
                                    "--n-gpu-layers", "0", "--threads", "1", "--threads-batch", "1", "--parallel", "1"], started)
    owner.descendants = [child]
    connection = SimpleNamespace(pid=42, status="LISTEN", laddr=SimpleNamespace(port=12438, ip="127.0.0.1"))
    psutil = SimpleNamespace(net_connections=lambda **_: [connection], Process=lambda pid: owner if pid == 42 else child)
    monkeypatch.setitem(sys.modules, "psutil", psutil)
    managed = SimpleNamespace(runtime_dir=runtime_dir, model_dir=model_dir, pid_path=pid_path)
    router = SimpleNamespace(_entry=lambda name: ({"served_model": "served"}, "http://127.0.0.1:12438") if name == "logical" else None,
                             managed_runtime=managed)
    runtime = SimpleNamespace(llama_cpp=router)
    props = {"model_path": str(model), "chat_template": "actual server template", "build_info": "test-build",
             "total_slots": 1, "default_generation_settings": {"n_ctx": 4096, "speculative": False,
                 "params": {"temperature": .8, "top_p": .95, "n_predict": -1, "repeat_last_n": 64}}}
    rows = [{"id": "served", "status": {"value": "loaded"}}]
    urls = []

    def read(url, deadline):
        deadline.check()
        urls.append(url)
        return {"data": deepcopy(rows)} if url.endswith("/models") else deepcopy(props)

    monkeypatch.setattr(module, "_json_get", read)
    return SimpleNamespace(runtime=runtime, props=props, rows=rows, owner=owner, child=child,
                           model=model, executable=executable, preset=preset, urls=urls, psutil=psutil)


def test_managed_identity_reuses_only_current_verified_asset(native):
    import hashlib
    from local_ai_hub.monotonic_deadline import MonotonicDeadline
    from local_ai_hub.model_file_identity import model_file_stat_identity

    digest = hashlib.sha256(native.model.read_bytes()).hexdigest()
    proof = {"path": native.model, "digest": digest, "stat": model_file_stat_identity(native.model)}
    managed = SimpleNamespace(_verified_preset_models={"logical": proof},
                              verified_preset_model_digest=lambda _: digest,
                              launched_model_digest=lambda _: digest)

    class HeaderDeadline(MonotonicDeadline):
        def check(self, operation=None):
            assert operation != "native artifact hashing"
            return super().check(operation)

    result = module._managed_model_identity(native.model, HeaderDeadline(5), managed, "logical", launched=True)
    assert result["digest"] == digest
    assert result["model_context_tokens"] > 0


def test_managed_identity_rejects_receipt_changed_during_read(native):
    import hashlib
    from local_ai_hub.monotonic_deadline import MonotonicDeadline
    from local_ai_hub.model_file_identity import model_file_stat_identity

    digest = hashlib.sha256(native.model.read_bytes()).hexdigest()
    calls = []

    def verify(_model):
        calls.append(True)
        return digest if len(calls) == 1 else None

    managed = SimpleNamespace(_verified_preset_models={"logical": {
        "path": native.model, "digest": digest, "stat": model_file_stat_identity(native.model),
    }}, verified_preset_model_digest=verify)
    with pytest.raises(ValueError, match="verified model identity changed"):
        module._managed_model_identity(native.model, MonotonicDeadline(5), managed, "logical", launched=False)


def test_managed_identity_without_matching_receipt_hashes_file(native):
    import hashlib
    from local_ai_hub.monotonic_deadline import MonotonicDeadline
    from local_ai_hub.model_file_identity import model_file_stat_identity

    managed = SimpleNamespace(_verified_preset_models={"logical": {
        "path": native.model, "digest": "a" * 64, "stat": (0,),
    }}, verified_preset_model_digest=lambda _: "a" * 64)
    operations = []

    class RecordingDeadline(MonotonicDeadline):
        def check(self, operation=None):
            operations.append(operation)
            return super().check(operation)

    assert model_file_stat_identity(native.model) != (0,)
    result = module._managed_model_identity(native.model, RecordingDeadline(5), managed, "logical", launched=False)
    assert result["digest"] == hashlib.sha256(native.model.read_bytes()).hexdigest()
    assert "native artifact hashing" in operations


@pytest.mark.parametrize("launched", [False, True])
def test_native_plan_and_observation_use_their_own_managed_proof(native, launched):
    import hashlib
    from local_ai_hub.model_file_identity import model_file_stat_identity

    digest = hashlib.sha256(native.model.read_bytes()).hexdigest()
    calls = []

    def verify(kind):
        def check(_model):
            calls.append(kind)
            return digest
        return check

    managed = native.runtime.llama_cpp.managed_runtime
    managed._verified_preset_models = {"logical": {
        "path": native.model, "digest": digest, "stat": model_file_stat_identity(native.model),
    }}
    managed.verified_preset_model_digest = verify("preset")
    managed.launched_model_digest = verify("launched")
    if launched:
        result = module.observe_llama_cpp_identity(native.runtime, "logical")
    else:
        native.rows[0]["status"]["value"] = "unloaded"
        result = module.verify_llama_cpp_cpu_load_plan(native.runtime, "logical", payload=None)
    assert result is not None and result["model_digest"] == digest
    assert calls == (["launched"] if launched else ["preset"]) * 2


def final_payload(observed, **options):
    return {"model": "logical", "prompt": "bounded", "options": {
        "num_gpu": 0, "num_thread": observed["cpu_threads"], "num_ctx": 4096,
        "native_backend_settings_hash": observed["provider_settings_hash"], **options}}


def test_owned_native_identity_uses_actual_bytes_template_process_and_settings(native):
    observed = module.observe_llama_cpp_identity(native.runtime, "logical")
    assert observed is not None
    assert observed["provider"] == "llama.cpp-cpu" and observed["device_kind"] == "cpu"
    assert observed["model_digest"] == hashlib.sha256(native.model.read_bytes()).hexdigest()
    assert observed["template_digest"] == hashlib.sha256(b"actual server template").hexdigest()
    assert observed["quantization"] == "GGUF:15"
    assert observed["allocated_context_tokens"] == observed["max_context_tokens"] == 4096
    assert observed["process_id"] == 43 and observed["cpu_threads"] == 1
    assert module.observe_llama_cpp_identity(native.runtime, "logical", payload=final_payload(observed)) == observed


@pytest.mark.parametrize("options", [{"num_gpu": 1}, {"num_gpu": False}, {"num_thread": 2},
                                     {"num_ctx": 8192}, {"native_backend_settings_hash": "configured-label"}])
def test_native_cpu_intent_requires_actual_matching_process_controls(native, options):
    observed = module.observe_llama_cpp_identity(native.runtime, "logical")
    assert module.observe_llama_cpp_identity(native.runtime, "logical", payload=final_payload(observed, **options)) is None


def test_default_sampler_change_invalidates_qualified_payload(native):
    observed = module.observe_llama_cpp_identity(native.runtime, "logical")
    native.props["default_generation_settings"]["params"]["top_p"] = .5
    current = module.observe_llama_cpp_identity(native.runtime, "logical")
    assert current["provider_settings_hash"] != observed["provider_settings_hash"]
    assert module.observe_llama_cpp_identity(native.runtime, "logical", payload=final_payload(observed)) is None


@pytest.mark.parametrize("state", ["unloaded", "loading", "failed", None])
def test_observation_does_not_query_props_for_an_unloaded_or_unknown_alias(native, state):
    native.rows[0]["status"]["value"] = state
    assert module.observe_llama_cpp_identity(native.runtime, "logical") is None
    assert native.urls == ["http://127.0.0.1:12438/models"]


def test_wrong_file_unowned_process_and_gpu_mode_never_become_cpu(native):
    native.props["model_path"] = str(native.model.parent / "other.gguf")
    assert module.observe_llama_cpp_identity(native.runtime, "logical") is None
    native.props["model_path"] = str(native.model)
    native.child.command[native.child.command.index("none")] = "CUDA0"
    native.child.command[native.child.command.index("--n-gpu-layers") + 1] = "99"
    assert module.observe_llama_cpp_identity(native.runtime, "logical") is None
    native.psutil.net_connections = lambda **_: []
    assert module.observe_llama_cpp_identity(native.runtime, "logical") is None


def test_dead_or_replaced_process_fails_identity(native):
    original = module.observe_llama_cpp_identity(native.runtime, "logical")
    assert original is not None
    native.child.running = False
    assert module.observe_llama_cpp_identity(native.runtime, "logical") is None


def test_actual_file_change_and_split_model_do_not_reuse_cached_identity(native):
    observed = module.observe_llama_cpp_identity(native.runtime, "logical")
    native.model.write_bytes(gguf_bytes(split=2))
    assert module.observe_llama_cpp_identity(native.runtime, "logical") is None
    assert observed["model_digest"] == hashlib.sha256(gguf_bytes()).hexdigest()


@pytest.mark.skipif(sys.platform != "win32" or sys.version_info < (3, 12),
                    reason="Windows path/fd change-time split requires st_birthtime_ns")
def test_windows_path_descriptor_change_time_difference_is_safe(tmp_path, monkeypatch):
    path = tmp_path / "actual.gguf"
    path.write_bytes(gguf_bytes())
    real_fstat = module.os.fstat

    def fake_fstat(fd):
        info = real_fstat(fd)
        return SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino, st_size=info.st_size,
                               st_mtime_ns=info.st_mtime_ns, st_ctime_ns=info.st_ctime_ns + 1,
                               st_birthtime_ns=info.st_birthtime_ns)

    monkeypatch.setattr(module.os, "fstat", fake_fstat)
    identity = module._file_identity(path, MonotonicDeadline(1), gguf=True)
    assert identity["digest"] == hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.skipif(sys.platform != "win32" or sys.version_info < (3, 12),
                    reason="Windows birthtime requirement applies to Python 3.12+")
def test_windows_missing_birthtime_or_replaced_descriptor_fails_closed(tmp_path, monkeypatch):
    stat_info = SimpleNamespace(st_dev=1, st_ino=2, st_size=3, st_mtime_ns=4, st_ctime_ns=5)
    with pytest.raises(ValueError, match="birth time"):
        module._path_descriptor_key(stat_info)

    path = tmp_path / "replacement.gguf"
    path.write_bytes(gguf_bytes())
    real_fstat = module.os.fstat

    def replaced_fstat(fd):
        info = real_fstat(fd)
        return SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino + 1, st_size=info.st_size,
                               st_mtime_ns=info.st_mtime_ns, st_ctime_ns=info.st_ctime_ns + 1,
                               st_birthtime_ns=info.st_birthtime_ns)

    monkeypatch.setattr(module.os, "fstat", replaced_fstat)
    with pytest.raises(ValueError, match="changed before reading"):
        module._file_identity(path, MonotonicDeadline(1), gguf=True)


@pytest.mark.skipif(sys.platform != "win32" or sys.version_info < (3, 12),
                    reason="Windows path/fd change-time split requires st_birthtime_ns")
@pytest.mark.parametrize("source", ["path", "descriptor"])
def test_windows_same_source_stat_change_still_fails_closed(tmp_path, monkeypatch, source):
    path = tmp_path / "changed.gguf"
    path.write_bytes(gguf_bytes())

    def changed(info):
        return SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino, st_size=info.st_size,
                               st_mtime_ns=info.st_mtime_ns, st_ctime_ns=info.st_ctime_ns + 1,
                               st_birthtime_ns=info.st_birthtime_ns)

    if source == "descriptor":
        real_fstat, calls = module.os.fstat, 0

        def fake_fstat(fd):
            nonlocal calls
            info = real_fstat(fd)
            calls += 1
            return changed(info) if calls == 2 else info

        monkeypatch.setattr(module.os, "fstat", fake_fstat)
    else:
        real_stat, real_fstat, descriptor_reads = module.Path.stat, module.os.fstat, 0

        def observed_fstat(fd):
            nonlocal descriptor_reads
            descriptor_reads += 1
            return real_fstat(fd)

        monkeypatch.setattr(module.os, "fstat", observed_fstat)

        def fake_stat(candidate, *args, **kwargs):
            info = real_stat(candidate, *args, **kwargs)
            if candidate == path and kwargs.get("follow_symlinks", True) and descriptor_reads >= 2:
                return changed(info)
            return info

        monkeypatch.setattr(module.Path, "stat", fake_stat)

    with pytest.raises(ValueError, match="changed while hashing"):
        module._file_identity(path, MonotonicDeadline(1), gguf=True)


def test_context_slots_bind_total_allocation_separately_from_per_call_context(native):
    native.props["total_slots"] = 2
    observed = module.observe_llama_cpp_identity(native.runtime, "logical")
    assert observed["max_context_tokens"] == 4096
    assert observed["allocated_context_tokens"] == 8192


def test_native_identity_cancellation_prevents_metadata_and_hashing(native):
    assert module.observe_llama_cpp_identity(native.runtime, "logical", should_stop=lambda: True) is None
    assert native.urls == []
    assert module.verify_llama_cpp_cpu_load_plan(native.runtime, "logical", payload={}, should_stop=lambda: True) is None


def test_cpu_load_plan_reads_owned_preset_and_never_loads_a_model(native):
    observed = module.observe_llama_cpp_identity(native.runtime, "logical")
    native.urls.clear()
    native.rows[0]["status"]["value"] = "unloaded"
    result = module.verify_llama_cpp_cpu_load_plan(native.runtime, "logical", payload=final_payload(observed))
    assert result["model_digest"] == observed["model_digest"]
    assert result["allocated_context_tokens"] == 4096
    assert result["runtime_version"] == observed["runtime_version"]
    assert result["provider_settings_hash"] == observed["provider_settings_hash"]
    assert result["semantic_qualified"] is False
    assert native.urls == ["http://127.0.0.1:12438/models", "http://127.0.0.1:12438/props?model=served"]
    native.rows.append({"id": "unrelated", "status": {"value": "loaded"}})
    assert module.verify_llama_cpp_cpu_load_plan(native.runtime, "logical", payload=final_payload(observed)) is None


def test_cpu_load_plan_binds_configured_moe_values_to_serving_child(native):
    native.preset.write_text(native.preset.read_text().replace(
        "[served]", "[served]\nn-cpu-moe = 11\nmoe-cache-mib = 1024\nload-mode = dio\n"
        "no-repack = true\ncache-type-k = q4_0\ncache-type-v = q4_0\nbatch-size = 128\nubatch-size = 32"
    ))
    native.child.command.extend([
        "--n-cpu-moe", "11", "--moe-cache-mib", "1024", "--load-mode", "dio", "--no-repack",
        "--cache-type-k", "q4_0", "--cache-type-v", "q4_0", "--batch-size", "128", "--ubatch-size", "32",
    ])

    observed = module.observe_llama_cpp_identity(native.runtime, "logical")
    plan = module.verify_llama_cpp_cpu_load_plan(native.runtime, "logical", payload=final_payload(observed))

    assert observed is not None and plan is not None
    assert plan["provider_settings_hash"] == observed["provider_settings_hash"]
    native.preset.write_text(native.preset.read_text().replace("n-cpu-moe = 11", "n-cpu-moe = 12"))
    assert module.verify_llama_cpp_cpu_load_plan(native.runtime, "logical", payload=final_payload(observed)) is None


def test_managed_cpu_resource_resolves_threads_before_dispatch(native):
    native.runtime.cpu_memory_estimate_for_model = lambda model, context, **kwargs: {"required_memory_bytes": 123456}
    payload = {"model": "logical", "options": {"num_gpu": 0, "num_ctx": 4096}}
    resource = module.managed_cpu_execution_resource(native.runtime, "logical", payload)
    assert resource is not None
    assert resource["payload"] is payload
    assert resource["required_memory_bytes"] == 123456
    assert payload["options"]["num_thread"] == 1
    assert payload["options"]["native_backend_settings_hash"] == resource["provider_settings_hash"]
    assert module.verify_llama_cpp_cpu_load_plan(native.runtime, "logical", payload=payload) is not None
    conflicting = {"model": "logical", "options": {"num_gpu": 0, "num_ctx": 4096, "num_thread": 2}}
    assert module.managed_cpu_execution_resource(native.runtime, "logical", conflicting) is None
    conflicting["options"]["num_thread"] = True
    assert module.managed_cpu_execution_resource(native.runtime, "logical", conflicting) is None


def test_cpu_load_plan_rejects_edited_preset_and_thread_mismatch(native):
    observed = module.observe_llama_cpp_identity(native.runtime, "logical")
    assert module.verify_llama_cpp_cpu_load_plan(native.runtime, "logical", payload=final_payload(observed, num_thread=2)) is None
    native.preset.write_text(native.preset.read_text().replace("device = none", "device = CUDA0"))
    assert module.verify_llama_cpp_cpu_load_plan(native.runtime, "logical", payload=final_payload(observed)) is None


def test_gguf_parser_rejects_excessive_array_before_allocating(tmp_path):
    path = tmp_path / "bad.gguf"
    path.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 1, 1) + string("tokenizer.ggml.tokens")
                     + struct.pack("<IIQ", 9, 8, 4_000_001))
    with pytest.raises(ValueError, match="array"):
        module._file_identity(path, MonotonicDeadline(1), gguf=True)


def test_managed_cpu_preset_defaults_are_explicit_and_operator_values_survive(tmp_path):
    managed = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}, "llama_cpp": {"models": {
        "logical": {"served_model": "served", "context_length": 4096}}}})
    managed._write_preset(device="none")
    preset = (managed.runtime_dir / "hub.models.ini").read_text()
    for expected in ("n-gpu-layers = 0", "device = none", "threads = 1", "threads-batch = 1", "parallel = 1"):
        assert expected in preset
    managed.llama_config.update(threads=3, threads_batch=2, parallel=2)
    managed._write_preset(device="none")
    preset = (managed.runtime_dir / "hub.models.ini").read_text()
    assert "threads = 3" in preset and "threads-batch = 2" in preset and "parallel = 2" in preset
