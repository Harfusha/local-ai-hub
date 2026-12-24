"""Synthetic sibling-process native vision authority, no actual model/network."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import Request

import pytest
from local_ai_hub import llama_cpp as transport, llama_cpp_runtime as native, process_utils
from local_ai_hub.ollama import OllamaRuntime


@pytest.fixture
def sibling(tmp_path, monkeypatch):
    model, alias, url = "fixture-vision", "native-image", "http://127.0.0.1:12438"
    weights, projector = b"GGUF-fixture-model", b"GGUF-fixture-projector"
    route = {"url": url, "served_model": alias, "model_filename": "model.gguf",
             "model_sha256": hashlib.sha256(weights).hexdigest(), "mmproj_filename": "projector.gguf",
             "mmproj_sha256": hashlib.sha256(projector).hexdigest()}
    config = {"server": {"state_dir": str(tmp_path)}, "models": {"vision": model}, "llama_cpp": {
        "mode": "on", "backend": "cuda", "managed_with_ollama": True,
        "managed_model_logicals": [model], "models": {model: route}, "fallback_to_ollama": False}}
    owner, client = native.LlamaCppManagedRuntime(config), native.LlamaCppManagedRuntime(config)
    owner.model_dir.mkdir(parents=True)
    (owner.model_dir / "model.gguf").write_bytes(weights)
    (owner.model_dir / "projector.gguf").write_bytes(projector)
    owner._write_preset(device="CUDA0")
    executable = owner.runtime_dir / ("llama-server.exe" if native.os.name == "nt" else "llama-server")
    executable.write_bytes(b"not an executable")
    def identity(pid, exe):
        return {"pid": pid, "creation_identity": pid * 10, "creation_identity_type": "synthetic", "executable": str(exe)}
    processes = {101: identity(101, tmp_path / "python.exe"), 102: identity(102, tmp_path / "python.exe"),
                 103: identity(103, executable), 104: identity(104, tmp_path / "python.exe")}
    parents = {102: 101, 103: 101, 104: 102}
    listener = [103]
    monkeypatch.setattr(native, "read_process_identity", lambda pid: processes.get(pid))
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: processes.get(pid))
    monkeypatch.setattr(native, "process_parent_pid", parents.get)
    monkeypatch.setattr(native, "find_listening_pid", lambda port: listener[0] if port == 12438 else None)
    owner._managed_process = SimpleNamespace(pid=103, poll=lambda: None, args=[str(executable)])
    owner._managed_process_identity = processes[103].copy()
    owner._managed_device = "CUDA0"
    owner.pid_path.write_text("103", encoding="utf-8")
    owner.mode_path.write_text("CUDA0", encoding="utf-8")
    for role, pid, files in (("supervisor", 101, ("supervisor.owner.json", "supervisor.lock")),
                             ("hub", 102, ("hub.owner.json",))):
        marker = process_utils.process_owner_record(pid, tmp_path, role)
        for file in files:
            (tmp_path / file).write_text(json.dumps(marker), encoding="utf-8")
        (tmp_path / f"{role}.pid").write_text(str(pid), encoding="utf-8")
    with patch.object(native.os, "getpid", return_value=101):
        assert owner.publish_supervisor_vision_owner()
    receipt_path = tmp_path / "llama.cpp.vision-owner.json"
    assert client._managed_process is None and client.process_identity() is None
    return SimpleNamespace(owner=owner, client=client, processes=processes, parents=parents, listener=listener,
                           config=config, route=route, receipt_path=receipt_path, model=model, alias=alias, url=url)


def test_attestation_cross_process_actual_preflight(sibling):
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = sibling.config
    runtime.llama_cpp_managed = sibling.client
    runtime.basalt = None
    runtime.llama_cpp = SimpleNamespace(managed_runtime=sibling.client, model_capabilities=lambda model: {
        "model": model, "details": {"architecture": {"input_modalities": ["image"]}}})
    runtime.loaded_model_inventory = lambda **kwargs: {"complete": True, "models": [{"name": sibling.model,
        "model": sibling.model, "served_model": sibling.alias, "endpoint_url": sibling.url,
        "backend": "llama.cpp-cuda", "status": "loaded"}]}
    with patch.object(native.os, "getpid", return_value=102):
        candidate = runtime.managed_vision_candidate(sibling.model)
        proof = {}
        assert runtime.managed_vision_preflight(sibling.model, candidate, proof=proof) is None
        assert proof["verify"]() and proof["runtime"] is sibling.client
        assert sibling.client.supervisor_vision_identity("different-configured-vision") is None
        # No management/CPU authority gained by verification.
        assert sibling.client.process_identity() is None and sibling.client.current_device() is None
        assert sibling.client._managed_process is None
        sibling.listener[0] = 999
        assert not proof["verify"]()


@pytest.mark.parametrize("mutation", ["missing_receipt", "missing_supervisor_lock", "foreign_hub_parent", "foreign_native_parent",
    "native_reused", "supervisor_reused", "hub_reused", "listener_changed", "wrong_executable", "foreign_pid",
    "alias", "port", "preset", "projector", "wrong_device", "foreign_current"])
def test_attestation_refuses_wrong_or_stale_ownership(sibling, mutation):
    p = sibling.receipt_path.parent
    if mutation == "missing_receipt": sibling.receipt_path.unlink()
    elif mutation == "missing_supervisor_lock": (p / "supervisor.lock").unlink()
    elif mutation == "foreign_hub_parent": sibling.parents[102] = 999
    elif mutation == "foreign_native_parent": sibling.parents[103] = 999
    elif mutation == "native_reused": sibling.processes[103]["creation_identity"] += 1
    elif mutation == "supervisor_reused": sibling.processes[101]["creation_identity"] += 1
    elif mutation == "hub_reused": sibling.processes[102]["creation_identity"] += 1
    elif mutation == "listener_changed": sibling.listener[0] = 999
    elif mutation == "wrong_executable":
        outside = p / "llama-server.exe"; outside.write_bytes(b"outside")
        sibling.processes[103]["executable"] = str(outside)
        receipt = json.loads(sibling.receipt_path.read_text(encoding="utf-8"))
        receipt["native"] = sibling.processes[103]
        sibling.receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    elif mutation == "foreign_pid": sibling.client.pid_path.write_text("999", encoding="utf-8")
    elif mutation == "alias": sibling.route["served_model"] = "foreign"
    elif mutation == "port": sibling.route["url"] = "http://127.0.0.1:12439"
    elif mutation == "preset": (sibling.client.runtime_dir / "hub.models.ini").write_bytes(b"changed")
    elif mutation == "projector": (sibling.client.model_dir / "projector.gguf").write_bytes(b"changed")
    elif mutation == "wrong_device": sibling.client.mode_path.write_text("none", encoding="utf-8")
    with patch.object(native.os, "getpid", return_value=999 if mutation == "foreign_current" else 102):
        assert sibling.client.supervisor_vision_identity(sibling.model) is None


@pytest.mark.skipif(native.os.name != "nt", reason="Windows venv launcher lineage")
def test_windows_owned_launcher_only(sibling):
    with patch.object(native.os, "getpid", return_value=104):
        assert sibling.client.supervisor_vision_identity(sibling.model)
        sibling.parents[104] = 999
        assert sibling.client.supervisor_vision_identity(sibling.model) is None


@pytest.mark.parametrize("change, sent", [("before_send", False), ("peer", False), ("after_send", True), ("redirect", True), ("none", True)])
def test_connected_vision_guard_never_sends_after_identity_change(sibling, monkeypatch, change, sent):
    calls = []
    req = Request(sibling.url + "/v1/chat/completions", data=b"synthetic", method="POST")
    with patch.object(native.os, "getpid", return_value=102):
        identity = sibling.client.supervisor_vision_identity(sibling.model)
        assert identity is not None
        proof = {"runtime": sibling.client, "url": sibling.url,
                 "verify": lambda: sibling.client.supervisor_vision_identity(sibling.model) == identity}
        @contextmanager
        def open_response(request, deadline, should_stop, before_send=None, on_dispatch=None):
            if change == "before_send": sibling.listener[0] = 999
            before_send(request.full_url, ("127.0.0.1", 999 if change == "peer" else 12438))
            calls.append("sent")
            if change == "after_send": sibling.listener[0] = 999
            if change == "redirect": before_send(request.full_url, ("127.0.0.1", 12438))
            yield object()
        monkeypatch.setattr(transport, "_open_interruptible_response", open_response)
        with transport.scoped_managed_vision_proof(proof):
            if change == "none":
                with transport._open_managed_route_response(sibling.client, req, time.monotonic() + 3, None): pass
            else:
                with pytest.raises(transport._ManagedInferenceRouteViolation) as err:
                    with transport._open_managed_route_response(sibling.client, req, time.monotonic() + 3, None): pass
                assert err.value.request_sent is sent
        assert bool(calls) is sent and transport.current_managed_vision_proof() is None


@pytest.mark.parametrize("state", ["provider_unavailable", "wrong_resident_alias", "proof_changed"])
def test_scoped_vision_no_provider_fallback(sibling, monkeypatch, state):
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = sibling.config
    runtime.config["ollama"] = {"enabled": True}
    # Deliberately enable generic fallback to prove the scoped contract does not inherit it.
    runtime.config["llama_cpp"]["fallback_to_ollama"] = True
    runtime.timeout = 3
    runtime.basalt = None
    calls = []
    runtime.llama_cpp = SimpleNamespace(managed_runtime=sibling.client, request_stream=lambda *a, **k:
        calls.append("native") or {"_lah_backend_unavailable": "fixture", "request_not_sent": True})
    runtime.loaded_model_inventory = lambda **kwargs: {"complete": True, "models": [{"name": sibling.model,
        "model": sibling.model, "served_model": "wrong" if state == "wrong_resident_alias" else sibling.alias,
        "endpoint_url": sibling.url, "backend": "llama.cpp-cuda", "status": "loaded"}]}
    def no_ollama(*args, **kwargs):
        pytest.fail("scoped vision must not call Ollama")
    monkeypatch.setattr("local_ai_hub.ollama._open_interruptible_response", no_ollama)
    proof = {"runtime": sibling.client, "model": sibling.model, "alias": sibling.alias, "url": sibling.url,
             "verify": lambda: state != "proof_changed"}
    with transport.scoped_managed_vision_proof(proof):
        result = runtime._request_stream_impl("/api/generate", {"model": sibling.model}, None, timeout=1)
    assert calls == (["native"] if state == "provider_unavailable" else [])
    assert result.get("error") or result.get("_lah_backend_unavailable")
