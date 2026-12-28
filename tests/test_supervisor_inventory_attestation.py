"""Synthetic legacy managed sibling inventory, never starts a native model."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from local_ai_hub import llama_cpp_runtime as native, process_utils
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.scheduler import AffinityScheduler


URL = "http://127.0.0.1:12438"
LOGICAL = "qwen2.5-coder:3b"
ALIAS = "hub-qwen-3"


@pytest.fixture
def sibling(tmp_path, monkeypatch):
    cfg = {"server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
           "ollama": {"enabled": False}, "models": {"fast_code": LOGICAL},
           "features": {"tasks": False, "subagents": False, "vision": False, "work_orchestrator": False},
           "llama_cpp": {"mode": "on", "models": {
               LOGICAL: {"url": URL, "served_model": ALIAS},
               "qwen2.5-coder:1.5b": {"url": URL, "served_model": "hub-qwen-15"}}}}
    owner = native.LlamaCppManagedRuntime(cfg)
    rt = OllamaRuntime(cfg)
    client = rt.llama_cpp_managed
    owner.runtime_dir.mkdir(parents=True)
    preset = owner.runtime_dir / "hub.models.ini"
    preset.write_text("[hub-qwen-3]\n[hub-qwen-15]\n", encoding="utf-8")
    exe = owner.runtime_dir / ("llama-server.exe" if native.os.name == "nt" else "llama-server")
    exe.write_bytes(b"not an executable")
    def identity(pid, path):
        return {"pid": pid, "creation_identity": pid * 10, "creation_identity_type": "synthetic", "executable": str(path)}
    proc = {101: identity(101, tmp_path / "pythonw.exe"), 102: identity(102, tmp_path / "python.exe"),
            103: identity(103, exe), 104: identity(104, tmp_path / "python.exe")}
    parents = {102: 101, 103: 101, 104: 102}
    listener = [103]
    actual_identity = process_utils.process_identity
    monkeypatch.setattr(native, "read_process_identity", proc.get)
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: proc.get(pid) if pid in proc else actual_identity(pid))
    monkeypatch.setattr(native, "process_parent_pid", parents.get)
    monkeypatch.setattr(native, "find_listening_pid", lambda port: listener[0] if port == 12438 else None)
    # Patch only this module's os binding; leave scheduler's actual reservation
    # owner PID intact so the real admission flow is exercised.
    fake_os = SimpleNamespace(**vars(native.os)); current = [101]; fake_os.getpid = lambda: current[0]
    monkeypatch.setattr(native, "os", fake_os)
    args = [str(exe), "--models-preset", str(preset), "--models-max", "1", "--host", "127.0.0.1", "--port", "12438", "--device", "SYCL0"]
    owner._managed_process = SimpleNamespace(pid=103, poll=lambda: None, args=args)
    owner._managed_process_identity = proc[103].copy()
    owner._managed_device = "SYCL0"
    owner.pid_path.write_text("103", encoding="utf-8")
    owner.mode_path.write_text("SYCL0", encoding="utf-8")
    for role, pid, files in (("supervisor", 101, ("supervisor.owner.json", "supervisor.lock")),
                             ("hub", 102, ("hub.owner.json",))):
        record = process_utils.process_owner_record(pid, tmp_path, role)
        for file in files:
            (tmp_path / file).write_text(json.dumps(record), encoding="utf-8")
        (tmp_path / f"{role}.pid").write_text(str(pid), encoding="utf-8")
    monkeypatch.setattr(client, "status", lambda: {"mode": "SYCL0"})
    rows = {ALIAS: {"status": {"value": "loaded"}}, "hub-qwen-15": {"status": {"value": "unloaded"}},
            "hub-oom-unloaded": {"status": {"value": "unloaded"}}}
    monkeypatch.setattr(rt.llama_cpp, "_model_info", lambda *_args, **_kw: dict(rows))
    return SimpleNamespace(owner=owner, client=client, rt=rt, cfg=cfg, current=current, proc=proc, parents=parents,
                           listener=listener, rows=rows, preset=preset, exe=exe, state=tmp_path,
                           receipt=tmp_path / "llama.cpp.inventory-owner.json")


def test_mixed_cuda_residency_is_bound_to_launch_listener_and_asset(sibling, monkeypatch):
    from local_ai_hub.model_file_identity import model_file_stat_identity

    s = sibling
    digest = "a" * 64
    for managed in (s.owner, s.client):
        managed.llama_config.update(managed_with_ollama=True, backend="cuda", managed_model_logicals=[LOGICAL])
        managed.llama_config["models"][LOGICAL].update(model_filename="test.gguf", model_sha256=digest)
        monkeypatch.setattr(managed, "model_dir", s.state)
    monkeypatch.setattr(native, "catalog_pinned_model_entry", lambda name, entry: entry)
    asset = s.state / "test.gguf"
    asset.write_bytes(b"fixture")
    s.owner._managed_process.args[-1] = "CUDA0"
    s.owner._managed_device = "CUDA0"
    s.owner.mode_path.write_text("CUDA0", encoding="utf-8")
    s.owner._verified_preset_models = {LOGICAL: {
        "path": asset, "digest": digest, "stat": model_file_stat_identity(asset),
        "preset_stat": model_file_stat_identity(s.preset)}}
    assert not s.owner.publish_supervisor_residency()
    s.owner._launched_model_digests = ((103, 1030), {LOGICAL: digest})
    assert s.owner.publish_supervisor_residency()
    s.current[0] = 102
    assert s.client.supervisor_inventory_identity(URL) is None
    assert s.client.mixed_residency(LOGICAL) == ((103, 1030), URL, ALIAS, digest)
    row = dict(name=LOGICAL, served_model=ALIAS, endpoint_url=URL, backend="llama.cpp-cuda",
               status="loaded", placement_observed=True)
    monkeypatch.setattr(s.rt.llama_cpp, "loaded_model_inventory", lambda **kw: dict(complete=True, models=[row]))
    assert s.rt.loaded_model_details_for_strategy(LOGICAL) == [{**row, "digest": digest}]
    assert s.rt.resident_model_digest(LOGICAL) == digest
    for key, value in (("served_model", "other"), ("status", "loading"), ("placement_observed", False)):
        original = row[key]
        row[key] = value
        assert s.rt.loaded_model_details_for_strategy(LOGICAL) == []
        row[key] = original
    s.listener[0] = 104
    assert s.client.mixed_residency(LOGICAL) is None
    s.listener[0] = 103
    asset.write_bytes(b"changed weights")
    assert s.rt.resident_model_digest(LOGICAL) is None


def test_inventory_preset_hash_reused_until_file_changes(sibling, monkeypatch):
    runtime = sibling.client
    original = runtime._sha256
    calls = []
    monkeypatch.setattr(runtime, "_sha256", lambda path: (calls.append(path), original(path))[1])
    native_identity = sibling.proc[103]
    first = runtime._inventory_artifact_proof(native_identity)
    assert first is not None
    assert runtime._inventory_artifact_proof(native_identity) == first
    assert calls == [sibling.preset]
    sibling.preset.write_text("[changed]\n", encoding="utf-8")
    assert runtime._inventory_artifact_proof(native_identity) != first
    assert calls == [sibling.preset, sibling.preset]


def test_legacy_supervisor_sibling_receipt_maps_loaded_alias_and_admits_exact_unload(sibling, monkeypatch):
    s = sibling
    s.current[0] = 102
    assert s.client.process_identity() is None
    assert s.rt.loaded_model_inventory(force_refresh=True)["complete"] is False
    s.current[0] = 101
    assert s.owner.publish_supervisor_inventory_owner() is True
    s.current[0] = 104  # actual HTTP interpreter child of the managed launcher
    if native.os.name != "nt":
        s.current[0] = 102
    assert s.client.supervisor_inventory_identity(URL) is not None
    assert s.client.process_identity() is None and s.client.current_device() is None
    observed = s.rt.loaded_model_inventory(force_refresh=True)
    assert observed["complete"] and observed["models"][0]["name"] == LOGICAL
    assert observed["models"][0]["served_model"] == ALIAS
    seen = []
    def unload(alias, *, endpoint_url, **kw):
        seen.append((alias, endpoint_url));s.rows[ALIAS]["status"]["value"] = "unloaded";return True
    monkeypatch.setattr(s.rt.llama_cpp, "unload_model", unload)
    scheduler = AffinityScheduler(s.rt, s.cfg)
    try:
        assert scheduler.acquire_background_gpu(0) is True
        assert seen == [(ALIAS, URL)]
        assert scheduler.release_background_gpu() is True
    finally:
        scheduler.close()


@pytest.mark.parametrize("mutation", ["missing_receipt", "missing_supervisor_lock", "native_reused", "supervisor_reused", "hub_reused", "foreign_native_parent", "foreign_hub_parent", "foreign_current", "listener_changed", "wrong_marker", "wrong_selector", "wrong_preset", "missing_artifact_proof", "noninteger_schema", "wrong_executable", "wrong_alias", "wrong_endpoint", "mixed_route"])
def test_inventory_receipt_rejects_stale_foreign_or_changed_identity(sibling, mutation):
    s = sibling
    assert s.owner.publish_supervisor_inventory_owner() is True
    s.current[0] = 102
    if mutation == "missing_receipt": s.receipt.unlink()
    elif mutation == "missing_supervisor_lock": (s.state / "supervisor.lock").unlink()
    elif mutation == "native_reused": s.proc[103]["creation_identity"] += 1
    elif mutation == "supervisor_reused": s.proc[101]["creation_identity"] += 1
    elif mutation == "hub_reused": s.proc[102]["creation_identity"] += 1
    elif mutation == "foreign_native_parent": s.parents[103] = 999
    elif mutation == "foreign_hub_parent": s.parents[102] = 999
    elif mutation == "foreign_current": s.current[0] = 999
    elif mutation == "listener_changed": s.listener[0] = 999
    elif mutation == "wrong_marker": s.owner.pid_path.write_text("999", encoding="utf-8")
    elif mutation == "wrong_selector": s.owner.mode_path.write_text("none", encoding="utf-8")
    elif mutation == "wrong_preset": s.preset.write_text("changed", encoding="utf-8")
    elif mutation == "missing_artifact_proof":
        s.preset.unlink()
        receipt = json.loads(s.receipt.read_text(encoding="utf-8"))
        receipt.pop("artifacts")
        s.receipt.write_text(json.dumps(receipt), encoding="utf-8")
    elif mutation == "noninteger_schema":
        receipt = json.loads(s.receipt.read_text(encoding="utf-8"))
        receipt["schema_version"] = True
        s.receipt.write_text(json.dumps(receipt), encoding="utf-8")
    elif mutation == "wrong_executable": s.exe.write_bytes(b"changed executable contents")
    elif mutation == "wrong_alias": s.cfg["llama_cpp"]["models"][LOGICAL]["served_model"] = "foreign"
    elif mutation == "wrong_endpoint": s.cfg["llama_cpp"]["models"][LOGICAL]["url"] = "http://127.0.0.1:12439"
    elif mutation == "mixed_route": s.cfg["llama_cpp"]["managed_with_ollama"] = True
    assert s.client.supervisor_inventory_identity(URL) is None
    assert s.client.process_identity() is None and s.client.current_device() is None


def test_receipt_publish_requires_exact_supervisor_launch_preset_and_no_mixed_route(sibling):
    s = sibling
    s.current[0] = 102
    assert s.owner.publish_supervisor_inventory_owner() is False
    s.current[0] = 101
    s.owner._managed_process.args[2] = str(s.state / "unrelated.ini")
    assert s.owner.publish_supervisor_inventory_owner() is False
    s.owner._managed_process.args[2] = str(s.preset)
    s.cfg["llama_cpp"]["managed_with_ollama"] = True
    assert s.owner.publish_supervisor_inventory_owner() is False
    assert not s.receipt.exists()



def test_supervisor_publishes_inventory_only_after_successful_owned_start(sibling, monkeypatch):
    import threading
    from local_ai_hub.supervisor import Supervisor

    s = sibling
    sup = Supervisor.__new__(Supervisor)
    sup.config = s.cfg
    sup.stopping = False
    sup._stop_event = threading.Event()
    sup._managed_llama_worker = None
    sup.runtime = SimpleNamespace(llama_cpp_managed=s.owner)
    sup.log = lambda _message: None
    monkeypatch.setattr(s.owner, "ensure_running", lambda **_kwargs: True)
    monkeypatch.setattr(s.owner, "publish_supervisor_vision_owner", lambda: False)
    sup._start_managed_llama_cpp()
    sup._managed_llama_worker.join(timeout=2)
    assert not sup._managed_llama_worker.is_alive() and s.receipt.is_file()
    s.current[0] = 102
    assert s.client.supervisor_inventory_identity(URL) is not None
