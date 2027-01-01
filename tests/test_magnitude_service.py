import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import psutil

from local_ai_hub import magnitude_service


@pytest.fixture
def service(tmp_path):
    (tmp_path / "bin").mkdir()
    executable = tmp_path / "bin" / "magnitude.exe"
    executable.write_bytes(b"runtime")
    manifest = tmp_path / "installation.json"
    manifest.write_text("{}", encoding="utf-8")
    dependency = tmp_path / "lib" / "support.dll"
    dependency.parent.mkdir()
    dependency.write_bytes(b"support")
    runtime_files = (
        {"path": str(executable.resolve()), "sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
         "size_bytes": executable.stat().st_size},
        {"path": str(dependency.resolve()), "sha256": hashlib.sha256(dependency.read_bytes()).hexdigest(),
         "size_bytes": dependency.stat().st_size},
    )
    return magnitude_service.MagnitudeOwnedService(
        executable=executable, installation=manifest,
        executable_sha256=hashlib.sha256(b"runtime").hexdigest(),
        manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(), runtime_files=runtime_files,
        model_store=tmp_path, cache_root=tmp_path, port=18080, admission_valid=lambda: True,
    )


def test_owned_service_launch_and_close_only_private_child(service, monkeypatch):
    calls = []

    class Child:
        stdin = None
        pid = 123

        def wait(self, *, timeout):
            pass

    child = Child()

    def spawn(args, **kwargs):
        calls.append(("spawn", args, kwargs))
        return child

    monkeypatch.setattr(magnitude_service, "popen_managed", spawn)
    monkeypatch.setattr(magnitude_service, "terminate_tree",
                        lambda pid, **kwargs: calls.append(("reap", pid, kwargs)) or True)
    monkeypatch.setattr(magnitude_service, "MagnitudeOwnerGuard", lambda process, **kwargs: (process, kwargs))
    service.start()
    _, args, kwargs = calls[0]
    assert args[1] == "serve" and "--exit-on-stdin-eof" in args
    assert "--auth-token" not in args and kwargs["env"]["MAGNITUDE_ICN_AUTH_TOKEN"]
    assert kwargs["stdin"] == subprocess.PIPE
    config_path = Path(args[args.index("--local-models-config") + 1])
    assert config_path.parent == service.cache_root
    assert json.loads(config_path.read_text(encoding="utf-8")) == {
        "roots": [], "added": [], "hidden": [], "drafters": [],
    }
    assert service.process is child
    service.close()
    assert not config_path.exists()
    assert service.process is None and calls[-1][0] == "reap"
    assert calls[-1][1] == child.pid and calls[-1][2]["process_handle"] is child


def test_launch_failure_removes_only_owned_config(service, monkeypatch):
    unrelated = service.cache_root / "local-models-existing.json"
    unrelated.write_text("untouched", encoding="utf-8")

    def fail_spawn(args, **kwargs):
        config_path = Path(args[args.index("--local-models-config") + 1])
        assert config_path.is_file()
        raise OSError("spawn failed")

    monkeypatch.setattr(magnitude_service, "popen_managed", fail_spawn)
    with pytest.raises(OSError, match="spawn failed"):
        service.start()
    assert list(service.cache_root.glob("local-models-*.json")) == [unrelated]
    assert service._local_config_path is None


def test_start_retries_pending_config_cleanup_before_spawn(service, monkeypatch):
    config = service.cache_root / "owned-config.json"
    config.write_text("{}", encoding="utf-8")
    service._local_config_path = config
    unlink = Path.unlink

    def fail_unlink(path, **kwargs):
        if path == config:
            raise PermissionError("config busy")
        return unlink(path, **kwargs)

    def fail_spawn(args, **kwargs):
        assert not config.exists()
        raise OSError("spawn failed")

    monkeypatch.setattr(Path, "unlink", fail_unlink)
    monkeypatch.setattr(magnitude_service, "popen_managed", fail_spawn)
    with pytest.raises(PermissionError, match="config busy"):
        service.start()
    assert service._local_config_path == config and service.process is None
    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(OSError, match="spawn failed"):
        service.start()
    assert service._local_config_path is None and not config.exists()


def test_launch_refuses_changed_binary_or_lost_admission(service, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Process must not be launched")

    monkeypatch.setattr(magnitude_service, "popen_managed", forbidden)
    service.admission_valid = lambda: False
    with pytest.raises(PermissionError):
        service.start()
    service.admission_valid = lambda: {"state": "rejected"}
    with pytest.raises(PermissionError):
        service.start()
    service.admission_valid = lambda: True
    service.executable.write_bytes(b"changed")
    with pytest.raises(ValueError, match="identity"):
        service.start()


def test_changed_dependency_blocks_launch_before_spawn(service, monkeypatch):
    calls = []
    monkeypatch.setattr(magnitude_service, "popen_managed", lambda *a, **k: calls.append((a, k)))
    service.runtime_files[1][0].write_bytes(b"changed")
    with pytest.raises(ValueError, match="runtime dependency identity"):
        service.start()
    assert calls == []


def test_expired_or_cancelled_closure_check_blocks_spawn(service, monkeypatch):
    calls = []
    monkeypatch.setattr(magnitude_service, "popen_managed", lambda *a, **k: calls.append((a, k)))
    service.should_stop = lambda: True
    with pytest.raises(InterruptedError, match="cancelled or expired"):
        service.start()
    assert calls == []


def test_protocol_inspection_requires_owned_health_and_advertised_chat(service, monkeypatch):
    service.guard = SimpleNamespace(instance_id="owned")
    responses = {
        "/health": {"instance_id": "owned"},
        "/openapi.json": {"paths": {
            "/v1/chat/completions": {"post": {}},
            "/api/v1/models/{model_id}/load-plan": {"post": {}},
        }},
    }
    monkeypatch.setattr(service, "read_metadata", lambda path, **_: responses[path])
    result = service.inspect_protocol(deadline=100)
    assert result["chat_available"] and result["load_plan_paths"]
    assert not result["runtime_qualified"] and result["model_loaded"] == "not_checked"
    responses["/health"]["instance_id"] = "other"
    with pytest.raises(ValueError, match="identity"):
        service.inspect_protocol(deadline=100)
    responses["/health"]["instance_id"] = "owned"
    responses["/openapi.json"]["paths"].clear()
    with pytest.raises(ValueError, match="protocol"):
        service.inspect_protocol(deadline=100)


def test_failed_owner_capture_reaps_only_launched_child(service, monkeypatch):
    class Child:
        stdin = None
        pid = 123
        waited = False

        def wait(self, *, timeout):
            pass

    child = Child()
    monkeypatch.setattr(magnitude_service, "popen_managed", lambda *args, **kwargs: child)
    monkeypatch.setattr(magnitude_service, "terminate_tree",
                        lambda pid, **kwargs: setattr(child, "waited", True) or True)

    def reject(*args, **kwargs):
        raise ValueError("identity changed")

    monkeypatch.setattr(magnitude_service, "MagnitudeOwnerGuard", reject)
    with pytest.raises(ValueError, match="identity changed"):
        service.start()
    assert child.waited and service.process is None


def test_unconfirmed_cleanup_retains_owned_handle_and_revokes_guard(service, monkeypatch):
    child = SimpleNamespace(pid=123, stdin=None, wait=lambda **_: None)
    service.process = child
    service.guard = object()
    monkeypatch.setattr(magnitude_service, "terminate_tree", lambda *args, **kwargs: False)
    with pytest.raises(RuntimeError, match="unconfirmed"):
        service.close()
    assert service.process is child and service.guard is None
    monkeypatch.setattr(magnitude_service, "terminate_tree", lambda *args, **kwargs: True)
    service.close()
    assert service.process is None


def test_reap_timeout_retries_wait_without_releasing_tree_twice(service, monkeypatch):
    calls = []

    def wait(*, timeout):
        calls.append("wait")
        if calls.count("wait") == 1:
            raise subprocess.TimeoutExpired("owned", timeout)

    child = SimpleNamespace(pid=123, stdin=None, wait=wait)
    service.process = child
    monkeypatch.setattr(magnitude_service, "terminate_tree",
                        lambda *args, **kwargs: calls.append("tree") or True)
    with pytest.raises(subprocess.TimeoutExpired):
        service.close()
    assert service.process is child
    service.close()
    assert calls == ["tree", "wait", "wait"] and service.process is None


def test_stdin_close_error_still_reaps_owned_tree(service, monkeypatch):
    def fail_close():
        raise BrokenPipeError("child closed stdin")

    calls = []
    child = SimpleNamespace(pid=123, stdin=SimpleNamespace(close=fail_close),
                            wait=lambda **_: calls.append("wait"))
    service.process = child
    service.guard = object()
    monkeypatch.setattr(magnitude_service, "terminate_tree",
                        lambda *args, **kwargs: calls.append("tree") or True)
    service.close()
    assert calls == ["tree", "wait"]
    assert service.process is None and service.guard is None


def test_config_cleanup_failure_can_be_retried_after_reap(service, monkeypatch):
    config = service.cache_root / "owned-config.json"
    config.write_text("{}", encoding="utf-8")
    service._local_config_path = config
    service.process = SimpleNamespace(pid=123, stdin=None, wait=lambda **_: None)
    monkeypatch.setattr(magnitude_service, "terminate_tree", lambda *args, **kwargs: True)
    unlink = Path.unlink
    attempts = []

    def fail_once(path, **kwargs):
        if path == config and not attempts:
            attempts.append(path)
            raise PermissionError("config busy")
        return unlink(path, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_once)
    with pytest.raises(PermissionError, match="config busy"):
        service.close()
    assert service.process is None and service._local_config_path == config
    service.close()
    assert not config.exists() and service._local_config_path is None


def test_owned_process_tree_is_reaped_on_close(service):
    from local_ai_hub.process_utils import popen_managed, terminate_tree

    script = ("import subprocess,sys,time; "
              "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
              "print(p.pid,flush=True); time.sleep(60)")
    process = popen_managed([sys.executable, "-c", script], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    service.process = process
    try:
        child_pid = int(process.stdout.readline().strip())
        child = psutil.Process(child_pid)
        child_created = child.create_time()
        service.close(timeout=3)
        assert service.process is None
        deadline = time.monotonic() + 3
        while psutil.pid_exists(child_pid) and time.monotonic() < deadline:
            try:
                if child.create_time() != child_created or child.status() == psutil.STATUS_ZOMBIE:
                    break
            except psutil.NoSuchProcess:
                break
            time.sleep(.05)
        if psutil.pid_exists(child_pid):
            try:
                assert child.create_time() != child_created or child.status() == psutil.STATUS_ZOMBIE
            except psutil.NoSuchProcess:
                pass
    finally:
        if service.process is not None:
            terminate_tree(process.pid, process_handle=process, grace_seconds=3)
        if process.stdout:
            process.stdout.close()


def test_load_plan_validates_advertised_schema_without_loading(service, monkeypatch):
    guard = SimpleNamespace(instance_id="owned")
    service.guard = guard
    schema = {"paths": {"/api/v1/models/{model_id}/load-plan": {"post": {
        "requestBody": {},
        "responses": {"200": {"content": {"application/json": {"schema": {
            "$ref": "#/components/schemas/ModelLoadPlan",
        }}}}},
    }}}}
    monkeypatch.setattr(service, "read_metadata", lambda *args, **kwargs: schema)
    calls = []

    def request(path, body, **kwargs):
        calls.append((path, body, kwargs["expected_guard"]))
        return {"contextWindowTokens": 4096, "requiredMemoryBytes": 1234,
                "device": {"backend": "cuda", "id": "cuda:0"}}

    monkeypatch.setattr(service, "_request_json", request)
    with pytest.raises(ValueError, match="protocol"):
        service.plan_load("nemo95", deadline=100)
    assert not calls
    operation = schema["paths"]["/api/v1/models/{model_id}/load-plan"]["post"]
    del operation["requestBody"]
    plan = service.plan_load("nemo95", deadline=100)
    assert (plan.context_tokens, plan.required_bytes, plan.device_id) == (4096, 1234, "cuda:0")
    assert calls == [("/api/v1/models/nemo95/load-plan", None, guard)]
    operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"] = "https://example.invalid/schema"
    with pytest.raises(ValueError, match="protocol"):
        service.plan_load("nemo95", deadline=100)
    assert len(calls) == 1


def test_local_inventory_and_fixed_context_are_candidate_bound(service, monkeypatch):
    service.guard = object()
    service.model_folder = service.model_store
    model = service.model_folder / "model.gguf"
    model.write_bytes(b"GGUF")
    inventory = {"reconciliationComplete": True, "models": [{
        "modelId": "local:abc", "state": {"_tag": "Ready"},
        "files": [{"path": str(model), "sizeBytes": 4}],
    }]}
    config = {"roots": [], "added": [], "hidden": [], "drafters": [], "contexts": []}
    monkeypatch.setattr(service, "read_metadata", lambda path, **k:
                        inventory if path == "/api/v1/local-models" else config)
    calls = []

    def request(path, body, **kwargs):
        calls.append((path, kwargs))
        return body

    monkeypatch.setattr(service, "_request_json", request)
    assert service.find_local_model(model, 4, deadline=100) == "local:abc"
    with pytest.raises(ValueError):
        service.find_local_model(model, 5, deadline=100)
    service.configure_context("local:abc", 4096, deadline=100)
    assert config["contexts"] == [{"modelId": "local:abc", "context": {"_tag": "Fixed", "tokens": 4096}}]
    assert calls[0][1]["method"] == "PUT" and calls[0][1]["expected_guard"] is service.guard
    inventory["models"].append(inventory["models"][0])
    with pytest.raises(ValueError, match="ambiguous"):
        service.find_local_model(model, 4, deadline=100)


def test_instance_load_requires_cuda_identity_budget_and_ready_response(service, monkeypatch):
    from local_ai_hub.basalt_capacity import NativeCapacityGrant
    from local_ai_hub import basalt_resource_guard

    guard = service.guard = object()
    plan = magnitude_service.MagnitudeLoadPlan("local:abc", 4096, 1000, "cuda:" + "a" * 32, guard)
    sample = SimpleNamespace(gpu_uuid="GPU-" + "a" * 32, vram_free_bytes=5000)
    monkeypatch.setattr(basalt_resource_guard, "sample_resources", lambda index: sample)
    schema = {"paths": {"/api/v1/instances": {"post": {
        "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/EnsureModelInstanceRequest"}}}},
        "responses": {"200": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/ModelInstance"}}}}},
    }}}}
    monkeypatch.setattr(service, "read_metadata", lambda *a, **k: schema)
    calls = []
    ready = {"id": "instance", "modelId": "local:abc", "lifecycle": {
        "_tag": "Ready", "allocation": {"contextWindowTokens": 4096},
        "device": {"id": plan.device_id, "backend": "cuda"},
    }}
    monkeypatch.setattr(service, "_request_json", lambda *a, **k: calls.append(a) or ready)
    grant = NativeCapacityGrant("nemo95", 4096, "magnitude-native", 3000, 1000, "lease",
                                lambda *a, **k: True, lambda: True)
    assert service.ensure_instance(plan, logical_model="nemo95", grant=grant, deadline=100) is ready
    sample.gpu_uuid = "GPU-" + "b" * 32
    with pytest.raises(PermissionError):
        service.ensure_instance(plan, logical_model="nemo95", grant=grant, deadline=100)
    sample.gpu_uuid = "GPU-" + "a" * 32
    sample.vram_free_bytes = 3999
    with pytest.raises(PermissionError):
        service.ensure_instance(plan, logical_model="nemo95", grant=grant, deadline=100)
    assert len(calls) == 1
