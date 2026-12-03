from __future__ import annotations

import ctypes
import hashlib
import multiprocessing
import os
from pathlib import Path
import re
import sys
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.embeddings import _pin_windows_snapshot
from local_ai_hub import embeddings as embeddings_module
from local_ai_hub.services import ServiceRepositoryMixin


def test_snapshot_copy_enforces_actual_byte_limit(tmp_path: Path):
    source, target = tmp_path / "source.bin", tmp_path / "target.bin"
    source.write_bytes(b"012345")
    with pytest.raises(RuntimeError, match="byte limit"):
        embeddings_module._copy_qualified_file(source, target, 4, time.monotonic() + 2)
    assert target.stat().st_size == 0


def _digest_tree(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        data = path.read_bytes()
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def _hold_write_handle(path: str, ready, release) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.restype = ctypes.c_void_p
    create_file.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    handle = create_file(path, 0x40000000, 0x7, None, 3, 0x80, None)
    invalid = ctypes.c_void_p(-1).value
    ready.put(handle != invalid)
    if handle != invalid:
        release.wait(10)
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle(handle)


def test_qualified_service_route_uses_bounded_worker_without_timeout_override(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    route = {
        "model": "embed", "model_digest": "a" * 64,
        "backend": "sentence-transformers", "device": "cpu",
    }
    calls = []

    def bounded(self, texts, **kwargs):
        calls.append((texts, kwargs))
        return {"success": True, **route, "embeddings": [[1.0]]}

    service = object.__new__(ServiceRepositoryMixin)
    service.config = {"models": {key: route[key] for key in ("model", "backend", "device")}}
    service.config["models"]["embedding"] = service.config["models"].pop("model")
    service.config["models"]["embedding_backend"] = service.config["models"].pop("backend")
    service.config["models"]["embedding_device"] = service.config["models"].pop("device")
    service.embeddings = SimpleNamespace(encode_qualified=lambda *_args, **_kwargs: None)
    monkeypatch.setattr(matrix, "current_embedding_retrieval_route", lambda *_args, **_kwargs: route)
    monkeypatch.setattr(ServiceRepositoryMixin, "_encode_qualified_embedding_bounded", bounded)

    result = service.embed(["text"], query=False, _embedding_operation="document")
    assert result["success"] is True
    assert len(calls) == 1
    call_texts, call_options = calls[0]
    assert call_texts == ["text"]
    wait_deadline = call_options.pop("wait_deadline")
    assert wait_deadline == pytest.approx(time.monotonic() + 8, abs=1)
    cancel_event = call_options.pop("cancel_event")
    assert cancel_event is not None and cancel_event.is_set() is False
    assert call_options == {"model": "embed", "query": False, "priority": 3,
                            "wait_timeout": 8.0, "expected_model_digest": "a" * 64}


def test_openvino_timeout_uses_private_cancel_and_retains_worker_lease():
    started, release, completed = threading.Event(), threading.Event(), threading.Event()
    parent_cancel = threading.Event()
    worker_events = []

    def encode_qualified(_texts, *, cancel_event, **_kwargs):
        worker_events.append(cancel_event)
        started.set()
        release.wait(5)
        completed.set()
        return {"success": True}

    service = object.__new__(ServiceRepositoryMixin)
    service.embeddings = SimpleNamespace(encode_qualified=encode_qualified)
    result = service._encode_qualified_embedding_bounded(
        ["text"], model="embed", query=False, priority=3, wait_timeout=0.05,
        expected_model_digest="a" * 64, cancel_event=parent_cancel,
    )
    try:
        assert result["outcome_unknown"] is True
        assert started.wait(2)
        assert worker_events[0].is_set()
        assert parent_cancel.is_set() is False
        blocked = service._encode_qualified_embedding_bounded(
            ["different"], model="embed", query=False, priority=3, wait_timeout=0.05,
            expected_model_digest="b" * 64,
        )
        assert blocked["error_code"] == "embedding_busy"
    finally:
        release.set()
        assert completed.wait(2)


def test_blocking_sentence_transformer_returns_unknown_but_keeps_pin_and_worker_lease(
    tmp_path: Path, monkeypatch,
):
    import local_ai_hub.model_capability_matrix as matrix

    digest, model_name = "a" * 64, "local/model"
    inference_started, release_inference, inference_completed = (
        threading.Event(), threading.Event(), threading.Event(),
    )

    class BlockingModel:
        prompts = {}

        def encode(self, texts, **_kwargs):
            inference_started.set()
            if not release_inference.wait(3):
                raise TimeoutError("test inference was not released")
            inference_completed.set()
            return [[1.0, 0.0] for _ in texts]

    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {"embedding": model_name, "embedding_backend": "sentence-transformers",
                   "embedding_device": "cpu"},
        "cache": {"embeddings": False},
    }
    embedder = embeddings_module.EmbeddingModel(config)
    pin = SimpleNamespace(digest=digest)
    embedder._model = BlockingModel()
    embedder._snapshot_pin = pin
    embedder.active_backend = "sentence-transformers"
    embedder.active_device = "cpu"
    embedder._loaded_model_name = model_name
    identity = f"sentence-transformers:cpu:{model_name}"
    embedder._active_cache_identity = identity
    embedder._record_model_provenance(identity, model=embedder._model, digest=digest)
    route = {"model": model_name, "model_digest": digest,
             "backend": "sentence-transformers", "device": "cpu"}
    monkeypatch.setattr(matrix, "current_embedding_retrieval_route", lambda *_args, **_kwargs: route)
    service = object.__new__(ServiceRepositoryMixin)
    service.config = config
    service.embeddings = embedder
    parent_cancel = threading.Event()
    responses = []
    caller = threading.Thread(target=lambda: responses.append(service.embed(
        ["text"], query=False, wait_timeout=0.4, cancel_event=parent_cancel,
        _embedding_operation="document",
    )))
    caller.start()
    try:
        assert inference_started.wait(2)
        caller.join(2)
        assert not caller.is_alive()
        assert responses[0]["outcome_unknown"] is True
        assert embedder._model is not None
        assert embedder._snapshot_pin is pin
        assert parent_cancel.is_set() is False
        busy = service._encode_qualified_embedding_bounded(
            ["another"], model=model_name, query=False, priority=3, wait_timeout=0.05,
            expected_model_digest="b" * 64,
        )
        assert busy["error_code"] == "embedding_busy"
    finally:
        release_inference.set()
        assert inference_completed.wait(2)
        caller.join(2)


def test_qualified_and_legacy_flights_do_not_invert_the_encoder_lock(tmp_path: Path, monkeypatch):
    digest = "a" * 64
    model = embeddings_module.EmbeddingModel({
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {"embedding": "local/model", "embedding_backend": "sentence-transformers",
                   "embedding_device": "cpu"},
        "cache": {"embeddings": False},
    })
    model._model = object()
    model._snapshot_pin = SimpleNamespace(digest=digest)
    legacy_started, allow_legacy = threading.Event(), threading.Event()
    qualified_done = [threading.Event(), threading.Event()]
    errors = []

    def fake_uncached(texts, **_kwargs):
        if getattr(model._execution_local, "qualified_pin_digest", None) is None:
            legacy_started.set()
            if not allow_legacy.wait(5):
                raise TimeoutError("test legacy flight was not released")
            with model._encoder_lock:
                pass
        return {"success": True, "model": model.model_name,
                "backend": "sentence-transformers", "device": "cpu",
                "model_digest": digest, "embeddings": [[1.0]]}

    monkeypatch.setattr(model, "_encode_uncached", fake_uncached)

    def legacy_call():
        try:
            model.encode(["same input"])
        except Exception as exc:
            errors.append(exc)

    def qualified_call(index):
        try:
            result = model.encode_qualified(["same input"], expected_model_digest=digest,
                                            wait_timeout_seconds=8)
            if result.get("success") is not True:
                errors.append(AssertionError(f"qualified call failed: {result}"))
        except Exception as exc:
            errors.append(exc)
        finally:
            qualified_done[index].set()

    ordinary = threading.Thread(target=legacy_call)
    qualified = [threading.Thread(target=qualified_call, args=(index,)) for index in range(2)]
    ordinary.start()
    try:
        assert legacy_started.wait(3)
        for thread in qualified:
            thread.start()
        assert all(event.wait(4) for event in qualified_done)
    finally:
        allow_legacy.set()
        ordinary.join(5)
        for thread in qualified:
            if thread.ident is not None:
                thread.join(5)
    assert not ordinary.is_alive()
    assert all(not thread.is_alive() for thread in qualified)
    assert errors == []


def test_parent_cancellation_returns_promptly_without_releasing_worker_lease():
    started, release, completed = threading.Event(), threading.Event(), threading.Event()
    parent_cancel = threading.Event()
    worker_events, responses = [], []

    def encode_qualified(_texts, *, cancel_event, **_kwargs):
        worker_events.append(cancel_event)
        started.set()
        release.wait(5)
        completed.set()
        return {"success": True}

    service = object.__new__(ServiceRepositoryMixin)
    service.embeddings = SimpleNamespace(encode_qualified=encode_qualified)
    caller = threading.Thread(target=lambda: responses.append(service._encode_qualified_embedding_bounded(
        ["text"], model="embed", query=False, priority=3, wait_timeout=8,
        expected_model_digest="a" * 64, cancel_event=parent_cancel,
    )))
    caller.start()
    try:
        assert started.wait(2)
        parent_cancel.set()
        caller.join(1)
        assert not caller.is_alive()
        assert responses[0]["cancelled"] is True
        assert responses[0]["outcome_unknown"] is True
        assert responses[0]["error_code"] == "embedding_cancelled"
        assert worker_events[0].is_set()
        assert completed.is_set() is False
        busy = service._encode_qualified_embedding_bounded(
            ["another"], model="embed", query=False, priority=3, wait_timeout=0.05,
            expected_model_digest="b" * 64,
        )
        assert busy["error_code"] == "embedding_busy"
    finally:
        release.set()
        assert completed.wait(2)
        caller.join(2)


def test_future_completed_after_wait_deadline_is_not_returned_as_success():
    started, completed = threading.Event(), threading.Event()

    def encode_qualified(_texts, **_kwargs):
        started.set()
        time.sleep(0.12)
        completed.set()
        return {"success": True, "embeddings": [[1.0]]}

    service = object.__new__(ServiceRepositoryMixin)
    service.embeddings = SimpleNamespace(encode_qualified=encode_qualified)
    result = service._encode_qualified_embedding_bounded(
        ["text"], model="embed", query=False, priority=3, wait_timeout=0.05,
        expected_model_digest="a" * 64,
    )

    assert started.is_set()
    assert result["success"] is False
    assert result["error_code"] == "embedding_warming"
    assert result["timed_out"] is True
    assert result["outcome_unknown"] is True
    assert result["retryable"] is True
    assert completed.wait(2)


def test_embed_uses_one_budget_for_route_lookup_worker_and_final_identity(tmp_path: Path, monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    digest = "a" * 64
    route = {"model": "local/model", "model_digest": digest,
             "backend": "sentence-transformers", "device": "cpu"}
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {"embedding": "local/model", "embedding_backend": "sentence-transformers",
                   "embedding_device": "cpu"},
    }
    service = object.__new__(ServiceRepositoryMixin)
    service.config = config
    service.embeddings = SimpleNamespace(encode_qualified=lambda *_args, **_kwargs: pytest.fail(
        "expired request must not start model work"
    ))

    def delayed_route(*_args, **_kwargs):
        time.sleep(0.08)
        return route

    monkeypatch.setattr(matrix, "current_embedding_retrieval_route", delayed_route)
    result = service.embed(["text"], query=False, wait_timeout=0.05, _embedding_operation="document")
    assert result["success"] is False
    assert result["error_code"] == "embedding_warming"
    assert result["request_not_sent"] is True
    assert result["operation_not_started"] is True

    monkeypatch.setattr(matrix, "current_embedding_retrieval_route", lambda *_args, **_kwargs: route)

    def slow_bounded_result(_texts, **kwargs):
        assert kwargs["wait_deadline"] is not None
        time.sleep(0.08)
        return {"success": True, **route, "embeddings": [[1.0]]}

    service._encode_qualified_embedding_bounded = slow_bounded_result
    result = service.embed(["text"], query=False, wait_timeout=0.05, _embedding_operation="document")
    assert result["success"] is False
    assert result["error_code"] == "embedding_warming"
    assert result["outcome_unknown"] is True
    assert "embeddings" not in result


def test_qualified_openvino_uses_snapshot_digest_and_release_lifecycle(tmp_path: Path, monkeypatch):
    digest = "a" * 64
    source, staged = tmp_path / "source", tmp_path / "staged"
    source.mkdir()
    staged.mkdir()
    pin_state = {"closed": False}
    loaded_paths = []

    class Pin:
        def __init__(self):
            self.path = staged
            self.root = tmp_path
            self.digest = digest

        def close(self):
            pin_state["closed"] = True

    class FakeSentenceTransformer:
        max_seq_length = 128
        prompts = {}

        def __init__(self, path, **_kwargs):
            loaded_paths.append(path)

        def encode(self, texts, **_kwargs):
            return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr(embeddings_module, "_limit_embedding_cpu_threads", lambda *_args: None)
    monkeypatch.setattr(embeddings_module, "_pin_windows_snapshot", lambda *_args, **_kwargs: Pin())
    monkeypatch.setattr(
        embeddings_module, "_openvino_export_cache_path",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("qualified load used export cache")),
    )
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=FakeSentenceTransformer))
    model = embeddings_module.EmbeddingModel({
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {"embedding": str(source), "embedding_backend": "openvino", "embedding_device": "CPU"},
        "cache": {"embeddings": False},
    })
    monkeypatch.setattr(model, "_candidate_specs", lambda **_kwargs: [("openvino", "CPU")])

    result = model.encode_qualified(["text"], expected_model_digest=digest)
    assert result["success"] is True, (result, model._load_error)
    assert result["model_digest"] == digest
    assert loaded_paths == [str(staged)]
    assert pin_state["closed"] is False
    assert model.release() is True
    assert pin_state["closed"] is True


def test_qualified_call_does_not_release_a_shared_unpinned_model(tmp_path: Path):
    model = embeddings_module.EmbeddingModel({
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {"embedding": "local/model", "embedding_backend": "sentence-transformers",
                   "embedding_device": "cpu"},
    })
    shared_model = object()
    model._model = shared_model

    result = model.encode_qualified(["text"], expected_model_digest="a" * 64)
    assert result["success"] is False
    assert model._model is shared_model
    assert model._snapshot_pin is None


def test_post_load_deadline_does_not_release_a_preexisting_qualified_model(tmp_path: Path, monkeypatch):
    model = embeddings_module.EmbeddingModel({
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {"embedding": "local/model", "embedding_backend": "sentence-transformers",
                   "embedding_device": "cpu"},
    })
    digest = "a" * 64
    resident_model = object()
    resident_pin = SimpleNamespace(digest=digest)
    release_calls = []
    model._model = resident_model
    model._snapshot_pin = resident_pin
    monkeypatch.setattr(model, "release", lambda: release_calls.append(True) or True)

    result = model.encode_qualified(["text"], expected_model_digest=digest, wait_timeout_seconds=0)
    assert result["timed_out"] is True
    assert model._model is resident_model
    assert model._snapshot_pin is resident_pin
    assert release_calls == []


@pytest.mark.skipif(os.name != "nt", reason="requires Windows share-mode enforcement")
def test_qualified_snapshot_blocks_write_and_delete_until_release(tmp_path: Path, request):
    source = tmp_path / "source"
    source.mkdir()
    (source / "config.json").write_text("{}", encoding="utf-8")
    (source / "modules.json").write_text("[]", encoding="utf-8")
    (source / "weights.bin").write_bytes(b"model bytes")

    pin = _pin_windows_snapshot(source, _digest_tree(source))
    request.addfinalizer(pin.close)
    pinned_file = pin.path / "weights.bin"
    assert pinned_file.read_bytes() == b"model bytes"
    acl = subprocess.run(["icacls.exe", str(pin.root)], capture_output=True, text=True, check=True).stdout
    owner_listing = subprocess.run(
        ["cmd.exe", "/c", "dir", "/q", "/a:d", str(pin.root)],
        capture_output=True, text=True, check=True,
    ).stdout
    owner = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}"
    assert owner.casefold() in owner_listing.casefold()
    assert re.search(r"\(I\)", acl) is None
    assert "codexsandboxusers" not in acl.casefold()
    root = pin.root
    try:
        with pytest.raises(OSError):
            pinned_file.write_bytes(b"changed")
        with pytest.raises(OSError):
            os.replace(pinned_file, pinned_file.with_name("replaced.bin"))
    finally:
        pin.close()
    assert not root.exists()


@pytest.mark.skipif(os.name != "nt", reason="requires Windows share-mode enforcement")
def test_qualified_snapshot_fails_when_external_writer_was_already_open(tmp_path: Path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / "modules.json").write_text("[]", encoding="utf-8")
    (source / "weights.bin").write_bytes(b"model bytes")
    context = multiprocessing.get_context("spawn")
    ready, release = context.Queue(), context.Event()
    worker = None
    original_copy = embeddings_module._copy_qualified_file

    def copy_and_open_writer(src, dst, *args, **kwargs):
        nonlocal worker
        result = original_copy(src, dst, *args, **kwargs)
        if worker is None:
            worker = context.Process(target=_hold_write_handle, args=(str(dst), ready, release))
            worker.start()
            assert ready.get(timeout=10) is True
        return result

    monkeypatch.setattr(embeddings_module, "_copy_qualified_file", copy_and_open_writer)
    try:
        with pytest.raises(OSError):
            _pin_windows_snapshot(source, _digest_tree(source))
    finally:
        release.set()
        if worker is not None:
            worker.join(timeout=10)
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=5)
        ready.close()


def test_qualified_cache_result_after_deadline_is_not_returned(tmp_path: Path, monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    digest = "a" * 64
    route = {"model": "local/model", "model_digest": digest,
             "backend": "sentence-transformers", "device": "cpu"}
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {"embedding": "local/model", "embedding_backend": "sentence-transformers",
                   "embedding_device": "cpu"},
    }
    started, release, completed = threading.Event(), threading.Event(), threading.Event()
    service = object.__new__(ServiceRepositoryMixin)
    service.config = config

    def cached_embedding(_texts, **_kwargs):
        started.set()
        assert release.wait(2)
        completed.set()
        return {"success": True, **route, "cache_hits": 1, "embeddings": [[1.0]]}

    service.embeddings = SimpleNamespace(encode_qualified=cached_embedding)
    monkeypatch.setattr(matrix, "current_embedding_retrieval_route", lambda *_args, **_kwargs: route)
    try:
        result = service.embed(["cached"], query=False, wait_timeout=0.05, _embedding_operation="document")
        assert started.is_set()
        assert result["success"] is False
        assert result["error_code"] == "embedding_warming"
        assert result["outcome_unknown"] is True
        assert "embeddings" not in result
    finally:
        release.set()
        assert completed.wait(2)


def test_zero_embedding_wait_timeout_does_not_start_qualified_model(tmp_path: Path, monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    route = {"model": "local/model", "model_digest": "a" * 64,
             "backend": "sentence-transformers", "device": "cpu"}
    service = object.__new__(ServiceRepositoryMixin)
    service.config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {"embedding": "local/model", "embedding_backend": "sentence-transformers",
                   "embedding_device": "cpu"},
    }
    service.embeddings = SimpleNamespace(encode_qualified=lambda *_args, **_kwargs: pytest.fail(
        "zero-deadline request must not start model work"
    ))
    monkeypatch.setattr(matrix, "current_embedding_retrieval_route", lambda *_args, **_kwargs: route)

    result = service.embed(["text"], query=False, wait_timeout=0.0, _embedding_operation="document")

    assert result["success"] is False
    assert result["error_code"] == "embedding_warming"
    assert result["request_not_sent"] is True
    assert result["operation_not_started"] is True
