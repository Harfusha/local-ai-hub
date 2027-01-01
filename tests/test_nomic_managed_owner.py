"""Synthetic direct Nomic owner controls; no native process or network."""
from contextlib import contextmanager, nullcontext
import io
import json
import os
from pathlib import Path, PureWindowsPath
import threading
import time
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
import hashlib

from local_ai_hub import nomic_managed_owner as m
from local_ai_hub.nomic_managed_preset import NomicManagedPreset
from local_ai_hub.nomic_retrieval_config import nomic_cuda_runtime_fingerprint


def test_cpu_capacity_lease_is_scheduler_fenced_and_cleanup_gated():
    class Scheduler:
        def __init__(self):
            self.live = {}
            self.releases = []
        def acquire_background_cpu(self, owner, required_memory_bytes, *, cpu_threads, allow_during_foreground):
            lease_id = "a" * 32
            self.live[lease_id] = (owner, required_memory_bytes, cpu_threads)
            return {"state": "accepted", "lease_id": lease_id}
        def background_cpu_lease_current(self, lease_id, owner, required_memory_bytes, cpu_threads):
            return self.live.get(lease_id) == (owner, required_memory_bytes, cpu_threads)
        def release_background_cpu(self, lease_id, owner):
            self.releases.append((lease_id, owner))
            self.live.pop(lease_id, None)
            return True
    scheduler = Scheduler()
    lease = m.NomicCpuCapacityLease.acquire(
        scheduler, owner="nomic-cpu-test", required_memory_bytes=700_000_000, cpu_threads=4)
    assert lease is not None and lease.current()
    assert lease.release(cleanup_confirmed=False) is False
    assert scheduler.releases == [] and lease.current()
    assert lease.release(cleanup_confirmed=True) is True
    assert scheduler.releases == [("a" * 32, "nomic-cpu-test")]
    assert lease.current() is False


def test_cpu_owner_mock_launch_uses_cpu_lease_then_drains_before_release(monkeypatch):
    class Scheduler:
        def __init__(self):
            self.live = {"a" * 32: ("nomic-cpu-test", 700_000_000, 4)}
            self.events = []
        def background_cpu_lease_current(self, lease_id, owner, required, threads):
            return self.live.get(lease_id) == (owner, required, threads)
        def release_background_cpu(self, lease_id, owner):
            self.events.append("capacity-release")
            self.live.pop(lease_id, None)
            return True
    scheduler = Scheduler()
    lease = m.NomicCpuCapacityLease(scheduler, "a" * 32, "nomic-cpu-test", 700_000_000,
                                    4, "a" * 32, threading.Event())
    o = owner()
    o.cpu_selected = True
    o.cuda_selected = False
    o.lease = lease
    o.runtime_observation = {"runtime_fingerprint": "9" * 64, "engine_sha256": "8" * 64}
    o.config = {"nomic_cpu_retrieval": {"host_fingerprint": "7" * 64}}
    o._resource_check = lambda **_: {"requested_bytes": 700_000_000, "cpu_threads": 4,
                                     "runtime_fingerprint": "9" * 64}
    o._prepare_assets = lambda *a: None
    o._verify_runner_capabilities = lambda *a: None
    o._write_launch_receipt = lambda *a: None
    marker = {"exists": False}
    def write_marker(_process):
        o._pid_written = True
        o._pid_marker_identity = (1, 2, 3, 4, 5, 6)
        marker["exists"] = True
    o._write_pid_marker = write_marker
    o._verify_loaded = lambda *a: {"model_digest": m.NOMIC_Q5_SHA256}
    o._request = lambda path, *a: {"status": "ok"}
    o.runtime_dir = SimpleNamespace(exists=lambda: False, is_symlink=lambda: False)
    o.pid_path = SimpleNamespace(exists=lambda: False, is_symlink=lambda: False)
    o.log_path = SimpleNamespace(exists=lambda: False, is_symlink=lambda: False,
                                 open=lambda *a, **k: io.BytesIO())
    o._same_assets = lambda: True
    o._capacity_bound = False
    o._started_once = False
    o._capacity_lease = None
    proc = fake_job_process()
    process_info = {"creation_identity": 91, "executable": str(o.engine_path)}
    ports = iter([None, None, None, 17])
    class Marker:
        def exists(self): return marker["exists"]
        def is_symlink(self): return False
        def read_text(self, **_): return str(proc.pid)
        def unlink(self): marker["exists"] = False
    o.pid_path = Marker()
    o._marker_cleaned = False
    with (patch.object(m, "find_listening_pid", lambda _port: next(ports)),
          patch.object(m, "popen_managed", lambda *a, **k: proc),
          patch.object(m, "hidden_run_kwargs", lambda **k: {}),
          patch.object(m, "process_identity", lambda _pid: process_info),
          patch.object(o, "_verify_free_port", lambda _port: None),
          patch.object(m, "Path", lambda _path: SimpleNamespace(resolve=lambda **_: o.engine_path)),
          patch.object(m, "_ordinary", lambda *a, **k: None),
          patch.object(m, "model_file_stat_identity", lambda _p: (1, 2, 3, 4, 5, 6)),
          patch.object(m, "_release_process_job", close_fake_job),
          patch.object(o, "_drain_original_job", lambda _proc: True)):
        o.start(time.monotonic() + 10)
        assert lease.current() and o._managed_device == "cpu"
        assert o.close() is True
    assert scheduler.events == ["capacity-release"]
    assert o.cleanup_event.is_set() and lease.lost.is_set()


def test_cpu_runtime_resolver_requires_observed_exact_manifest(tmp_path, monkeypatch):
    from local_ai_hub.nomic_candidate_measurements import (
        nomic_cpu_capability_fingerprint,
    )
    from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
    from local_ai_hub.nomic_retrieval_config import _digest, nomic_cpu_runtime_fingerprint
    root = tmp_path / "runtime" / "llama.cpp-nomic-cpu"
    root.mkdir(parents=True)
    engine_bytes, module_bytes = b"synthetic runner", b"synthetic module"
    (root / "llama-server.exe").write_bytes(engine_bytes)
    (root / "ggml-cpu.dll").write_bytes(module_bytes)
    modules = [
        {"filename": "ggml-cpu.dll", "sha256": hashlib.sha256(module_bytes).hexdigest()},
        {"filename": "llama-server.exe", "sha256": hashlib.sha256(engine_bytes).hexdigest()},
    ]
    closure = _digest(modules)
    manifest = {"schema": 1, "backend": "llama_cpp", "device": "cpu", "build": "b1384000",
                "engine": "llama-server.exe", "engine_sha256": modules[1]["sha256"], "modules": modules}
    import json
    raw = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    (root / "runtime-manifest.json").write_bytes(raw)
    manifest_sha = hashlib.sha256(raw).hexdigest()
    fingerprint = nomic_cpu_runtime_fingerprint(manifest["engine_sha256"], manifest["build"], closure, manifest_sha)
    capabilities = {"arch": "amd64", "isa_features": ["avx2", "fma"], "logical_cores": 16,
                    "physical_ram_bytes": 32 * (1024 ** 3), "runtime_manifest_sha256": manifest_sha,
                    "model_sha256": NOMIC_Q5_SHA256}
    # Test fixture uses synthetic runtime bytes, so replace the runtime roster
    # pin in this test only. Capability digest still excludes host identity.
    monkeypatch.setattr("local_ai_hub.nomic_candidate_measurements.NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA",
                        manifest_sha)
    cap_sha = nomic_cpu_capability_fingerprint(capabilities)
    config = {"server": {"state_dir": str(tmp_path)},
              "_hardware": {"fixture": True},
              "nomic_cpu_retrieval": {"runtime_fingerprint": fingerprint,
                                      "cpu_capabilities_sha256": cap_sha, "host_fingerprint": "e" * 64}}
    monkeypatch.setattr("local_ai_hub.model_capability_matrix.host_fingerprint", lambda _hardware: "f" * 64)
    monkeypatch.setattr("local_ai_hub.nomic_candidate_measurements.observe_nomic_cpu_capabilities",
                        lambda *, runtime_manifest_sha256: (capabilities, cap_sha))
    observed = m.observe_nomic_cpu_runtime(config)
    assert observed is not None
    assert observed["runtime_fingerprint"] == fingerprint
    assert observed["host_fingerprint"] == "f" * 64
    assert observed["cpu_capabilities_sha256"] == cap_sha
    (root / "ggml-cpu.dll").write_bytes(b"changed module")
    assert m.observe_nomic_cpu_runtime(config) is None


class FakeLease:
    def __init__(self):
        self.ok = True
        self.lost = threading.Event()
        self.generation = "2" * 32
        self.token = "8" * 64
        self.owner = f"embedding:{os.getpid()}:7"
        self.store = FakeStore(self)
    def current(self):
        return self.ok


class FakeStore:
    """Synthetic store for old transport tests; full store integration separate."""
    def __init__(self,lease):
        self.lease=lease
        self.calls=[]
        self.row=None
    def begin_nomic_capacity_lease(self,token,generation,*,launch_id,engine,**sample):
        from local_ai_hub.nomic_terminal_evidence import build_launch_intent
        self.calls.append("intent")
        now=time.time()
        base=116444736000000000+int(now*10_000_000)
        parent={"owner":self.lease.owner,"generation":generation,"token_digest":token,
                "state":"active","owner_vram_budget_bytes":sample["total_bytes"],"expires_at":now+30}
        identity={"pid":os.getpid(),"creation_identity":base-100000000,
                  "creation_identity_type":"windows_creation_filetime_100ns","executable":"c:\\virtual\\python.exe"}
        row={"owner":f"nomic-runtime:{os.getpid()}:{launch_id}","lease_id":"4"*32,"generation":"5"*32,
             "reservation_generation":generation,"requested_bytes":sample["requested_bytes"],
             "capacity_gpu_identity":sample["capacity_gpu_identity"],"created_at":now}
        row["nomic_launch_intent"]=build_launch_intent(parent,row,identity,engine,launch_id,"7"*64)
        self.row=row
        return row
    def authorize_pending_nomic_launch(self,token,generation,row,**sample):
        self.calls.append("authorize")
        return (self.lease.ok and not self.lease.lost.is_set()
                and row == self.row and generation == self.lease.generation and token == self.lease.token)
    def bind_nomic_capacity_launch(self,*a):
        self.calls.append("bind")
        return True
    def record_nomic_terminal(self,*a):
        self.calls.append("terminal")
        return True
    def release_nomic_terminal_capacity(self,*a):
        self.calls.append("release")
        return True


def fake_sample():
    return {"requested_bytes":1000,"total_bytes":5000,"available_bytes":4000,
            "free_sample_timestamp":time.time(),"capacity_gpu_identity":"6"*64,"protected_free_bytes":1000}


def fake_job_process(*,code=None):
    p=SimpleNamespace(pid=17,code=code,_local_ai_job_handle=object())
    p.poll=lambda:p.code
    p.wait=lambda **kw:p.code
    return p


def attach_cleanup(o,proc):
    o._started_once=True
    o.cleanup_event.clear()
    o._managed_process=proc
    o._owned_job=proc._local_ai_job_handle
    o._capacity_lease={"lease_id":"4"*32,"generation":"5"*32}
    o._capacity_bound=True
    o._pid_written=True
    o._pid_marker_identity=(1,2,2,4,5,6)
    marker={"available":True,"removed":False,"identity":o._pid_marker_identity,"text":str(proc.pid)}
    def read(*a,**k):
        if not marker["available"]:raise OSError("temporarily unavailable")
        return marker["text"]
    o.pid_path=SimpleNamespace(is_symlink=lambda:False,exists=lambda:not marker["removed"],
                              read_text=read,unlink=lambda:marker.__setitem__("removed",True))
    return marker


def close_fake_job(proc):
    proc._local_ai_job_handle=None
    return True


def owner():
    out = object.__new__(m.NomicManagedOwner)
    out._lock = threading.RLock()
    out.lease = FakeLease()
    out._owner_identity = (17, 91)
    out._managed_device = "CUDA0"
    out._api_key = "synthetic-only"
    out._receipt = {"model_digest": m.NOMIC_Q5_SHA256, "device": "CUDA0"}
    out.preset = NomicManagedPreset("nomic-ai/nomic-embed-text-v2-moe", "fixture", "http://127.0.0.1:18776")
    out._same_assets = lambda: True
    out._resource_check = lambda **kwargs: fake_sample() if kwargs.get("loading") else None
    out._verify_runner_capabilities = lambda *a: None
    out._verify_durable_binding = lambda *a: None
    out.process_identity = lambda: (17, 91)
    out.engine_path = PureWindowsPath(r"C:\\virtual\\llama-server.exe")
    out.model_path = Path("/virtual/nomic-embed-text-v2-moe.Q5_K_M.gguf")
    out.cleanup_event = threading.Event()
    out.cleanup_event.set()
    out._started_once = False
    out._session_guard_active = True
    out._session_thread = threading.get_ident()
    out._session_deadline = time.monotonic()+10
    out._session_should_stop = None
    out._managed_process = None
    out._managed_process_identity = None
    out._pid_written = False
    out._pid_marker_identity = None
    out._terminal_process = None
    out._failed_launch_process = None
    out._capacity_lease = None
    out._capacity_bound = True  # Existing already-ready transport fixture.
    out._owned_job = None
    out._job_closed = False
    out._marker_cleaned = False
    return out


class NomicOwnerTests(unittest.TestCase):
    def test_namespace_and_exact_cuda_config(self):
        from local_ai_hub.nomic_managed_preset import NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256
        from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL,nomic_input_protocol_id
        logical=NOMIC_V2_MOE_MODEL
        entry={"embedding":True,"model_filename":NOMIC_Q5_FILENAME,"model_sha256":NOMIC_Q5_SHA256,
               "url":"http://127.0.0.1:18776","served_model":"fixture","context_length":512,
               "batch_size":512,"ubatch_size":512,"parallel":1,"fit":"off",
               "cache_type_k":"f16","cache_type_v":"f16","flash_attention":"on",
               "gpu_layers":99,"threads":2,"threads_batch":2}
        config={"server":{"state_dir":str(Path("/virtual-state").resolve())},
                "_hardware":{"gpus":[{"vendor":"nvidia","integrated":False,"shared_memory":False}]},
                "llama_cpp":{"mode":"on","backend":"cuda","managed_model_logicals":[logical],
                "models":{logical:entry},"lazy_load_models":True,"managed_with_ollama":False,
                "fallback_to_ollama":False,"allow_cpu_fallback":False},
                "models":{"embedding":logical,"embedding_backend":"llama_cpp","embedding_device":"cuda:0","embedding_url":entry["url"],
                "embedding_digest":NOMIC_Q5_SHA256,"embedding_normalized":True,
                "embedding_dimension":256,"embedding_input_protocol":nomic_input_protocol_id(256)},
                "cpu_retrieval":{"embedding_max_seq_length":512,"embedding_batch_size":64}}
        state=Path(config["server"]["state_dir"])
        store=m.ExternalGpuReservationStore(state/"external-gpu-reservation")
        lease=m.NomicExclusiveLease(store,"1"*64,"2"*32,f"embedding:{os.getpid()}:123",threading.Event())
        with patch.object(m.LlamaCppManagedRuntime,"_route_model_dir",lambda *a:state/"models"):
            o=m.NomicManagedOwner(config,lease)
            self.assertNotEqual(o.runtime_dir,o.engine_dir)
            self.assertTrue(o.runtime_dir.name.endswith("-embedding"))
            self.assertEqual(o.pid_path.parent,o.runtime_dir)
            self.assertEqual(o.engine_path.parent.parent,o.engine_dir)
            self.assertEqual(o.model_path,state/"models"/NOMIC_Q5_FILENAME)
            self.assertTrue(o.cleanup_event.is_set())
            entry["flash_attention"]="off"
            with self.assertRaises(m.NomicOwnerError):
                m.NomicManagedOwner(config,lease)
        self.assertEqual(config["llama_cpp"]["managed_model_logicals"],[logical])

    def test_exact_native_args(self):
        o = owner()
        args = o._launch_args()
        expected = {"--model": str(o.model_path), "--alias": "fixture",
                    "--host": "127.0.0.1", "--port": "18776", "--device": "CUDA0",
                    "--n-gpu-layers": "99", "--ctx-size": "512", "--parallel": "1",
                    "--batch-size": "512", "--ubatch-size": "512", "--pooling": "mean",
                    "--embd-normalize": "2", "--cache-ram": "0", "--fit": "off",
                    "--flash-attn": "on", "--threads": "2", "--threads-batch": "2",
                    "--spec-type": "none", "--cache-type-k": "f16", "--cache-type-v": "f16"}
        for flag, value in expected.items():
            self.assertEqual(args.count(flag), 1)
            self.assertEqual(args[args.index(flag) + 1], value)
        self.assertIn("--embedding", args)
        self.assertNotIn("--models-preset", args)
        self.assertNotIn("--model-draft", args)
        self.assertNotIn("--hf-repo", args)

    def test_existing_asset_proof_and_capability_gate(self):
        for bad in (None, "marker", "engine", "model", "capability", "resource", "lease"):
            o = owner()
            o.state_dir = Path("/virtual")
            o.engine_dir = Path("/virtual/runtime/llama.cpp-b13584-cuda")
            o.engine_path = o.engine_dir / "bin" / "llama-server.exe"
            o.model_path = Path("/virtual/models") / m.NOMIC_Q5_FILENAME
            o.entry = {}
            o.llama_config = {}
            o._engine_stat = o._model_stat = None
            checks = []
            o._sha256 = lambda path: checks.append("engine") or (
                "0"*64 if bad=="engine" else m.NOMIC_CUDA_ENGINE_SHA256)
            o._verify_model_asset_once = lambda *a, **k: checks.append("model") is None and bad != "model"
            o._runner_options = lambda *a: checks.append("help") or frozenset({
                "--model", "--alias", "--host", "--port", "--device", "--n-gpu-layers",
                "--threads", "--threads-batch", "--api-key", "--no-ui", "--spec-type", "--flash-attn"})
            o._resource_check = lambda **kwargs: checks.append("capacity")
            if bad == "resource":
                o._resource_check = lambda **kwargs: (_ for _ in ()).throw(m.NomicOwnerError("capacity"))
            if bad == "lease":
                o.lease.ok = False
            def preset(*a, **kwargs):
                if bad=="capability":
                    raise ValueError("capability")
                return o.preset
            marker = ":".join(spec[1] for spec in m.CUDA_WINDOWS_X64)
            with (patch.object(m, "_ordinary", lambda *a, **k: SimpleNamespace(st_size=1)),
                  patch.object(Path, "read_text", lambda *a, **k: "bad" if bad=="marker" else marker),
                  patch.object(m, "model_file_stat_identity", lambda *args: (1,2,100,3,4,5)),
                  patch.object(m, "managed_nomic_preset", preset)):
                if bad is None:
                    o._prepare_assets(time.monotonic()+10,None)
                    m.NomicManagedOwner._verify_runner_capabilities(o,time.monotonic()+10,None)
                    self.assertEqual(checks,["engine","model","capacity","help"])
                else:
                    with self.assertRaises((m.NomicOwnerError, ValueError)):
                        o._prepare_assets(time.monotonic()+10,None)
                        m.NomicManagedOwner._verify_runner_capabilities(o,time.monotonic()+10,None)
                    if bad in ("lease","marker"):
                        self.assertEqual(checks,[])
                    elif bad=="engine":
                        self.assertEqual(checks,["engine"])
                    elif bad=="model":
                        self.assertEqual(checks,["engine","model"])
                    elif bad=="resource":
                        self.assertEqual(checks,["engine","model"])
                    else:
                        self.assertEqual(checks,["engine","model","capacity","help"])

    def test_exact_native_resource_producer_and_fail_closed(self):
        for bad in (None, "foreign", "unknown", "integrated", "stale", "low", "host", "gpu-change"):
            o=owner()
            # Exercise the actual owner implementation, not the fixture's
            # no-I/O _resource_check used for transport/response tests.
            resource={"available":True,"vendor":"nvidia","backend":"cuda",
                      "capacity_gpu_index":0,"capacity_gpu_identity":"9"*64,
                      "vram_total_mb":16000,"vram_available_mb":15000,"timestamp":time.time()}
            o._gpu_identity=None
            o._model_stat=(1,2,500000000,3,4,5)
            o.config={"scheduler":{}}
            if bad=="foreign":resource["capacity_gpu_index"]=1
            if bad=="unknown":resource.pop("capacity_gpu_identity")
            if bad=="integrated":resource["integrated"]=True
            if bad=="stale":resource["timestamp"]-=100
            if bad=="low":resource["vram_available_mb"]=500
            if bad=="gpu-change":o._gpu_identity="8"*64
            modules={"local_ai_hub.gpu_monitor":SimpleNamespace(get_gpu_telemetry=lambda:dict(resource)),
                     "local_ai_hub.background_gpu":SimpleNamespace(_host_memory_admission=lambda n:
                         "low" if bad=="host" else None)}
            with patch.dict(sys.modules,modules):
                if bad is None:
                    m.NomicManagedOwner._resource_check(o,loading=True)
                    self.assertEqual(o._gpu_identity,"9"*64)
                    m.NomicManagedOwner._resource_check(o,loading=False)
                else:
                    with self.assertRaises(m.NomicOwnerError):
                        m.NomicManagedOwner._resource_check(o,loading=True)

    def test_actual_store_lease_checks(self):
        token, generation = "1" * 64, "2" * 32
        owner_id = f"embedding:{os.getpid()}:123"
        record = {"token_digest": token, "generation": generation, "owner": owner_id,
                  "state": "active", "expires_at": time.time() + 100}
        lost = threading.Event()
        lease = m.NomicExclusiveLease(SimpleNamespace(read=lambda: dict(record)), token, generation, owner_id, lost)
        self.assertTrue(lease.current())
        for field, value in (("token_digest", "3" * 64), ("generation", "3" * 32),
                             ("owner", "foreign"), ("state", "idle"), ("expires_at", 0),
                             ("expires_at", float("nan")), ("expires_at", True)):
            old = record[field]
            record[field] = value
            self.assertFalse(lease.current(), field)
            record[field] = old
        lost.set()
        self.assertFalse(lease.current())

    def test_transport_checks_peer_before_send_and_after_response(self):
        for drift in ("none", "lease", "identity", "peer", "redirect", "after", "no_callback"):
            o = owner()
            sent = []
            @contextmanager
            def fake(req, deadline, should_stop, *, before_send, allow_redirects):
                self.assertFalse(allow_redirects)
                if drift == "lease":
                    o.lease.ok = False
                if drift == "identity":
                    o.process_identity = lambda: (17, 92)
                if drift != "no_callback":
                    before_send("http://127.0.0.1:18776/other" if drift == "redirect" else req.full_url,
                                ("127.0.0.1", 18775 if drift == "peer" else 18776))
                    sent.append(req.full_url)
                if drift == "after":
                    o.lease.ok = False
                yield object()
            with (patch.object(m, "_open_interruptible_response", fake),
                  patch.object(m, "_cancel_response_on_stop", lambda *a: nullcontext()),
                  patch.object(m, "_read_response_body", lambda *a, **k: b'{"tokens":[1]}')):
                if drift == "none":
                    self.assertEqual(o._request("/tokenize", {"x": 1}, time.monotonic() + 10, None), {"tokens": [1]})
                    self.assertEqual(len(sent), 1)
                else:
                    with self.assertRaises(m.NomicOwnerError):
                        o._request("/tokenize", {"x": 1}, time.monotonic() + 10, None)
                    self.assertEqual(len(sent), 1 if drift == "after" else 0)

    def test_document_callback_matches_cpu_session_and_receipt(self):
        o = owner()
        o.cpu_selected = True
        o._receipt["device"] = "cpu"
        route = {"operation": "document", "model": o.preset.logical, "backend": "llama_cpp",
                 "device": "cpu", "model_digest": m.NOMIC_Q5_SHA256}
        calls = []
        o._request = lambda path, body, *_: calls.append((path, body["content"])) or {"tokens": [0] * 512}
        self.assertEqual(o.document_token_count("alpha", route=route), 512)
        with self.assertRaises(m.NomicOwnerError):
            o.document_token_count("alpha", route=dict(route, device="cuda:0"))
        o._receipt["device"] = "CUDA0"
        with self.assertRaises(m.NomicOwnerError):
            o.document_token_count("alpha", route=route)
        self.assertEqual(calls, [("/tokenize", "search_document: alpha")])

    def test_document_callback_exact_route_no_cold_fallback(self):
        o=owner()
        route={"operation":"document","model":o.preset.logical,"backend":"llama_cpp","device":"cuda:0",
               "model_digest":m.NOMIC_Q5_SHA256}
        calls=[]
        o._request=lambda path,body,*a: calls.append((path,body)) or {"tokens":[0]*794}
        self.assertEqual(o.document_token_count("a\r\nb",route=route),794)
        self.assertEqual(calls[0][1]["content"],"search_document: a\nb")
        for field,value in (("operation","query"),("backend","auto"),("device","cpu"),
                            ("model_digest","0"*64),("model_revision","old"),("model","other")):
            with self.assertRaises(m.NomicOwnerError):
                o.document_token_count("x",route={**route,field:value})
        o._receipt=None
        with self.assertRaises(m.NomicOwnerError):
            o.document_token_count("x",route=route)
        self.assertEqual(len(calls),1)

    def test_native_metadata_exact_direct_model(self):
        for bad in (None, "alias", "sleep", "slots", "context", "path", "modalities", "build", "ftype", "count", "embd"):
            o = owner()
            o._gpu_identity = "9" * 64
            props = {"model_alias":"fixture","is_sleeping":False,"total_slots":1,
                     "default_generation_settings":{"n_ctx":512},"model_path":str(o.model_path),
                     "modalities":{"vision":False,"video":False,"audio":False},
                     "build_info":"b13584 (30b3543c)","model_ftype":17}
            models={"object":"list","data":[{"id":"fixture","object":"model",
                     "meta":{"n_ctx":512,"n_embd":768,"ftype":17}}]}
            if bad == "alias": props["model_alias"]="other"
            if bad == "sleep": props["is_sleeping"]=True
            if bad == "slots": props["total_slots"]=True
            if bad == "context": props["default_generation_settings"]["n_ctx"]=513
            if bad == "path": props["model_path"]="wrong"
            if bad == "modalities": props["modalities"]["audio"]=0
            if bad == "build": props["build_info"]="other"
            if bad == "ftype": props["model_ftype"]=16
            if bad == "count": models["data"]=[]
            if bad == "embd": models["data"][0]["meta"]["n_embd"]=256
            o._request=lambda path,*a: props if path=="/props" else models
            with patch.object(m,"Path",lambda x: SimpleNamespace(resolve=lambda **kw: o.model_path if x==str(o.model_path) else None)):
                if bad is None:
                    result=o._verify_loaded(time.monotonic()+10,None)
                    self.assertEqual(result["native_process_identity"],(17,91))
                    self.assertEqual(result["model_digest"],m.NOMIC_Q5_SHA256)
                    self.assertEqual(result["engine_sha256"],m.NOMIC_CUDA_ENGINE_SHA256)
                else:
                    with self.assertRaises(m.NomicOwnerError):
                        o._verify_loaded(time.monotonic()+10,None)

    def test_batch_same_owned_path_and_no_partial_result(self):
        for bad in (None, "overlength", "row", "owner", "tail"):
            o = owner()
            calls = []
            def fake(path, body, deadline, should_stop):
                calls.append((path, body))
                if path == "/tokenize":
                    return {"tokens": [1] * (513 if bad == "overlength" else 20)}
                self.assertEqual(path, "/v1/embeddings")
                inputs = body["input"]
                rows = [{"index": i, "object": "embedding", "embedding": [1.0] * 768}
                        for i in reversed(range(len(inputs)))]
                if len(inputs) == 1 and bad == "row":
                    rows[0]["index"] = True
                if len(inputs) == 1 and bad == "tail":
                    rows[0]["embedding"][-1] = float("inf")
                if len(inputs) == 1 and bad == "owner":
                    o.lease.ok = False
                return {"object": "list", "model": "fixture", "data": rows}
            o._request = fake
            if bad is None:
                result = o.embed([f"doc {i}" for i in range(65)], query=False, deadline=time.monotonic()+10)
                self.assertEqual(len(result["embeddings"]), 65)
                self.assertEqual([len(x) for x in result["embeddings"]], [256] * 65)
                self.assertEqual([len(p["input"]) for path,p in calls if path == "/v1/embeddings"], [64,1])
                self.assertEqual(result["embedding_backend"], "llama_cpp")
            else:
                with self.assertRaises(m.NomicOwnerError):
                    o.embed([f"doc {i}" for i in range(65)], query=False, deadline=time.monotonic()+10)
                if bad == "overlength":
                    self.assertFalse(any(path == "/v1/embeddings" for path,_ in calls))

    def test_cleanup_never_releases_borrowed_lease_and_uncertain_holds(self):
        for stopped in (False, True):
            o=owner()
            proc=fake_job_process(code=0 if stopped else None)
            marker=attach_cleanup(o,proc)
            with (patch.object(m,"wait_job_object_empty",lambda *a,**k:stopped),
                  patch.object(m,"terminate_job_object",lambda *a:stopped),
                  patch.object(m,"_release_process_job",close_fake_job),
                  patch.object(m,"_ordinary",lambda *a,**k:None),
                  patch.object(m,"model_file_stat_identity",lambda p:marker["identity"])):
                self.assertIs(o.close(),stopped)
            self.assertIs(o.cleanup_event.is_set(),stopped)
            self.assertIsNone(o._receipt)
            self.assertTrue(o.lease.current())
            self.assertEqual(o.lease.store.calls,["terminal","release"] if stopped else [])
            if not stopped:self.assertIs(o._managed_process,proc)

    def test_session_does_not_return_success_before_positive_cleanup(self):
        o = owner()
        o.start = lambda deadline, should_stop: None
        o.close = lambda: False
        o.state_dir = Path("/virtual")
        from local_ai_hub import file_locks
        with (patch.object(m, "_ordinary", lambda *a, **k: None),
              patch.object(file_locks, "exclusive_file_update", lambda *a, **k: nullcontext())):
            with self.assertRaises(m.NomicOwnerError):
                with o.admitted_session(time.monotonic()+10):
                    pass
        self.assertFalse(o._session_guard_active)

    def test_nested_budget_deadline_and_cancel_interrupt_transport(self):
        from local_ai_hub import request_budget
        o=owner()
        route={"operation":"document","model":o.preset.logical,"backend":"llama_cpp","device":"cuda:0",
               "model_digest":m.NOMIC_Q5_SHA256}
        budget_deadline=time.monotonic()+1
        class Budget:
            def __init__(self):
                self.deadline=SimpleNamespace(deadline=budget_deadline)
                self.cancelled=False
            def check(self,stage):
                if self.cancelled:
                    raise request_budget.BudgetExceededError("cancelled")
        budget=Budget()
        def fake(path,body,deadline,stop):
            self.assertLessEqual(deadline,budget_deadline)
            self.assertFalse(stop())
            budget.cancelled=True
            self.assertTrue(stop())
            return {"tokens":[0]}
        o._request=fake
        with patch.object(request_budget,"current_execution_budget",lambda:budget):
            with self.assertRaises(request_budget.BudgetExceededError):
                o.document_token_count("synthetic",route=route)

    def test_late_lease_observation_refuses_expired_deadline(self):
        o=owner()
        clock=[10.]
        o.lease.current=lambda:clock.__setitem__(0,20.) or True
        with patch.object(m.time,"monotonic",lambda:clock[0]):
            with self.assertRaises(m.NomicOwnerError):
                o._active(15.,None)

    def test_keepalive_loss_is_physical_stop_callback(self):
        o=owner()
        @contextmanager
        def fake(req,deadline,stop,*,before_send,allow_redirects):
            before_send(req.full_url,("127.0.0.1",18776))
            self.assertFalse(stop())
            o.lease.lost.set()
            o.lease.ok=False
            self.assertTrue(stop())
            yield object()
        with (patch.object(m,"_open_interruptible_response",fake),
              patch.object(m,"_cancel_response_on_stop",lambda *a:nullcontext()),
              patch.object(m,"_read_response_body",lambda *a,**k:b'{"tokens":[1]}')):
            with self.assertRaises(m.NomicOwnerError):
                o._request("/tokenize",None,time.monotonic()+10,None)

    def test_current_request_and_job_callbacks_captured_for_transport_thread(self):
        from local_ai_hub import client, async_jobs, monotonic_deadline
        o=owner()
        event=threading.Event()
        job=[False]
        nested=monotonic_deadline.MonotonicDeadline.from_deadline(time.monotonic()+1)
        token=client.CURRENT_REQUEST_CANCEL_EVENT.set(event)
        try:
            with (patch.object(async_jobs,"capture_job_cancellation",lambda:lambda:job[0]),
                  monotonic_deadline.deadline_scope(nested)):
                effective,stop,_=o._bound_operation(time.monotonic()+10,None)
                self.assertEqual(effective,nested.deadline)
            # Even outside the original ContextVar scope the captured
            # callback still observes cancellation and deadline shortening.
            self.assertFalse(stop())
            job[0]=True
            self.assertTrue(stop())
            job[0]=False
            event.set()
            self.assertTrue(stop())
            event.clear()
            nested.shorten_to(monotonic_deadline.MonotonicDeadline.from_deadline(time.monotonic()-1))
            self.assertTrue(stop())
        finally:
            client.CURRENT_REQUEST_CANCEL_EVENT.reset(token)

    def test_terminal_marker_retry_preserves_witness_and_stale_identity(self):
        o=owner()
        proc=fake_job_process(code=0)
        marker=attach_cleanup(o,proc)
        marker["available"]=False
        pin=marker["identity"]
        jobs=[]
        def closed(p):
            jobs.append(p)
            return close_fake_job(p)
        with (patch.object(m,"wait_job_object_empty",lambda *a,**k:True),
              patch.object(m,"_release_process_job",closed),
              patch.object(m,"_ordinary",lambda *a,**k:None),
              patch.object(m,"model_file_stat_identity",lambda p:marker["identity"])):
            self.assertFalse(o.close())
            self.assertIs(o._managed_process,proc)
            self.assertIs(o._terminal_process,proc)
            marker["available"]=True
            marker["identity"]=(1,3,2,4,5,6)
            self.assertFalse(o.close())
            self.assertFalse(marker["removed"])
            marker["identity"]=pin
            marker["text"]="99"
            self.assertFalse(o.close())
            self.assertFalse(marker["removed"])
            marker["text"]="17"
            self.assertTrue(o.close())
            self.assertTrue(marker["removed"])
        self.assertEqual(jobs,[proc])
        self.assertEqual(o.lease.store.calls,["terminal","release"])
        self.assertTrue(o.cleanup_event.is_set())

    def test_exact_exclusive_marker_identity(self):
        import stat
        o=owner()
        pin=(1,2,2,4,5,6)
        marker=io.StringIO()
        marker.fileno=lambda:99
        o.pid_path=SimpleNamespace(open=lambda *a,**k:marker,read_text=lambda *a,**k:"17")
        proc=SimpleNamespace(pid=17)
        fd=SimpleNamespace(st_mode=stat.S_IFREG,st_dev=1,st_ino=2,st_size=2,st_mtime_ns=4)
        with (patch.object(m.os,"fstat",lambda fdno:fd),
              patch.object(m,"_ordinary",lambda *a,**k:None),
              patch.object(m,"model_file_stat_identity",lambda p:pin)):
            o._write_pid_marker(proc)
        self.assertTrue(o._pid_written)
        self.assertEqual(o._pid_marker_identity,pin)

    def test_startup_baseexception_attempts_exact_cleanup_and_propagates(self):
        o=owner()
        o._receipt=None
        o._capacity_bound=False
        o.state_dir=Path("/virtual")
        o.runtime_dir=SimpleNamespace(exists=lambda:False,is_symlink=lambda:False)
        o.pid_path=SimpleNamespace(exists=lambda:False,is_symlink=lambda:False)
        o.log_path=SimpleNamespace(exists=lambda:False,is_symlink=lambda:False,
                                   open=lambda *a,**k:io.BytesIO())
        o._prepare_assets=lambda *a:None
        o._verify_free_port=lambda *a:None
        o._write_launch_receipt=lambda *a:None
        o._write_pid_marker=lambda p:setattr(o,"_pid_written",True)
        proc=fake_job_process()
        ports=iter([None,None,None,17])
        stops=[]
        def interrupt(*a,**k):raise KeyboardInterrupt()
        o._request=interrupt
        from local_ai_hub import file_locks
        with (patch.object(m,"find_listening_pid",lambda p:next(ports)),
              patch.object(m,"popen_managed",lambda *a,**k:proc),
              patch.object(m,"wait_job_object_empty",lambda *a,**k:False),
              patch.object(m,"terminate_job_object",lambda job:stops.append(job) or True),
              patch.object(m,"hidden_run_kwargs",lambda **k:{}),
              patch.object(m,"process_identity",lambda p:{"creation_identity":91,"executable":str(o.engine_path)}),
              patch.object(m,"Path",lambda p:SimpleNamespace(resolve=lambda **kw:o.engine_path)),
              patch.object(m,"_ordinary",lambda *a,**k:None),
              patch.object(file_locks,"exclusive_file_update",lambda *a,**k:nullcontext())):
            with self.assertRaises(KeyboardInterrupt):
                with o.admitted_session(time.monotonic()+10):
                    self.fail("unexpected yield")
        self.assertEqual(stops,[proc._local_ai_job_handle])
        self.assertIs(o._managed_process,proc)
        self.assertFalse(o.cleanup_event.is_set())
        self.assertFalse(o._session_guard_active)

    def test_bounded_start_waits_exact_health_before_loaded_metadata(self):
        o = owner()
        o._receipt = None
        o._capacity_bound=False
        o.runtime_dir = SimpleNamespace(exists=lambda: False, is_symlink=lambda: False)
        o.pid_path = SimpleNamespace(exists=lambda: False, is_symlink=lambda: False,
                                     open=lambda *a, **k: io.StringIO())
        o.log_path = SimpleNamespace(exists=lambda: False, is_symlink=lambda: False,
                                     open=lambda *a, **k: io.BytesIO())
        o._prepare_assets = lambda *a: None
        o._verify_free_port = lambda *a: None
        o._write_launch_receipt = lambda *a: None
        o._write_pid_marker = lambda process: setattr(o,"_pid_written",True)
        proc = fake_job_process()
        ports = iter([None, None, None, 17, 17])
        calls = []
        def request(path, data, deadline, stop):
            calls.append(path)
            if calls == ["/health"]:
                raise HTTPError(o.preset.url, 503, "loading", {}, io.BytesIO())
            return {"status": "ok"}
        o._request = request
        o._verify_loaded = lambda *a: calls.append("metadata") or {"ok": True}
        with (patch.object(m, "find_listening_pid", lambda port: next(ports)),
              patch.object(m, "popen_managed", lambda *a, **k: proc),
              patch.object(m, "hidden_run_kwargs", lambda **k: {}),
              patch.object(m, "process_identity", lambda pid: {"creation_identity":91,"executable":str(o.engine_path)}),
              patch.object(m, "Path", lambda path: SimpleNamespace(resolve=lambda **kw: o.engine_path)),
              patch.object(m.time, "sleep", lambda t: None)):
            o.start(time.monotonic()+10)
        self.assertEqual(calls, ["/health", "/health", "metadata"])
        self.assertEqual(o.lease.store.calls,["intent","authorize","bind"])
        self.assertTrue(o._capacity_bound)
        self.assertIs(o._managed_process, proc)
        self.assertFalse(o.cleanup_event.is_set())


    def test_child_openmp_policy_isolated(self):
        for prefix in ("OMP_", "omp_", "KMP_", "kMp_"):
            for name in ("BLOCKTIME", "SETTINGS", "NUM_THREADS", "WAIT_POLICY"):
                for value in ("0", "999"):
                    parent={prefix+name:value,"Unrelated":"kept","CUDA_VISIBLE_DEVICES":"9",
                            "CUDA_DEVICE_ORDER":"PCI_BUS_ID","gGmL_TEST":"inherited"}
                    with patch.dict(os.environ,parent,clear=True):
                        before = dict(os.environ)
                        unrelated = {key: val for key, val in before.items()
                                     if key.casefold() == "unrelated"}
                        self.assertEqual(list(unrelated.values()), ["kept"])
                        self.assertEqual(m.NomicManagedOwner._launch_environment(),
                                         {**unrelated, "CUDA_VISIBLE_DEVICES":"0", "KMP_BLOCKTIME":"0"})
                        self.assertEqual(dict(os.environ), before)

    def test_failed_managed_launch_keeps_original_reaper_witness(self):
        from local_ai_hub import file_locks
        for kind in ("owned", "untyped", "foreign", "no_witness"):
            o=owner()
            o._capacity_bound=False
            o.state_dir=Path("/virtual")
            o.runtime_dir=SimpleNamespace(exists=lambda:False,is_symlink=lambda:False)
            o.pid_path=SimpleNamespace(exists=lambda:False,is_symlink=lambda:False)
            o.log_path=SimpleNamespace(exists=lambda:False,is_symlink=lambda:False,
                                       open=lambda *a,**k:io.BytesIO())
            o._prepare_assets=lambda *a:None
            o._verify_free_port=lambda *a:None
            o._write_launch_receipt=lambda *a:None
            original=type("VirtualPopen",(),{})()
            original.pid=17
            original.poll=lambda:0
            error=KeyboardInterrupt()
            if kind!="no_witness":
                error.cleanup_unconfirmed=True if kind!="untyped" else 1
                error.cleanup_process=original if kind!="foreign" else object()
            calls=[]
            o._terminate_owned_process=lambda *a:calls.append(a) or True
            def reject(*a,**k):raise error
            with (patch.object(m,"find_listening_pid",lambda p:None),
                  patch.object(m,"popen_managed",reject),
                  patch.object(m.subprocess,"Popen",type(original)),
                  patch.object(m,"hidden_run_kwargs",lambda **k:{}),
                  patch.object(m,"_ordinary",lambda *a,**k:None),
                  patch.object(file_locks,"exclusive_file_update",lambda *a,**k:nullcontext())):
                with self.assertRaises(KeyboardInterrupt) as caught:
                    with o.admitted_session(time.monotonic()+10):
                        self.fail("unexpected yield")
                self.assertIs(caught.exception,error)
                self.assertIs(o._failed_launch_process,original if kind=="owned" else None)
                self.assertFalse(o.close())
                self.assertFalse(o.cleanup_event.is_set())
                self.assertEqual(calls,[])


    def test_unbound_original_job_drains_but_never_releases_capacity(self):
        o=owner()
        proc=fake_job_process(code=0)
        marker=attach_cleanup(o,proc)
        o._capacity_bound=False
        with (patch.object(m,"wait_job_object_empty",lambda *a,**k:True),
              patch.object(m,"_release_process_job",lambda *a:self.fail("must retain Job"))):
            self.assertFalse(o.close())
        self.assertEqual(o.lease.store.calls,[])
        self.assertIs(o._managed_process,proc)
        self.assertIsNotNone(proc._local_ai_job_handle)
        self.assertFalse(marker["removed"])
        self.assertFalse(o.cleanup_event.is_set())

    def test_job_terminal_before_close_and_marker_and_store_release(self):
        for bad in (None,"terminal","marker","lost","close"):
            o=owner();proc=fake_job_process(code=0);marker=attach_cleanup(o,proc)
            events=[]
            def terminal(*a):
                events.append("terminal")
                return bad!="terminal"
            def job_close(p):
                events.append("job_close")
                return bad!="close" and close_fake_job(p)
            def marker_unlink():
                events.append("marker_unlink")
                marker["removed"]=True
            def release(*a):
                events.append("release")
                return True
            o.lease.store.record_nomic_terminal=terminal
            o.lease.store.release_nomic_terminal_capacity=release
            o.pid_path.unlink=marker_unlink
            if bad=="marker":marker["identity"]=(1,3,2,4,5,6)
            if bad=="lost":o.lease.ok=False
            with (patch.object(m,"wait_job_object_empty",lambda *a,**k:True),
                  patch.object(m,"_release_process_job",job_close),
                  patch.object(m,"_ordinary",lambda *a,**k:None),
                  patch.object(m,"model_file_stat_identity",lambda p:marker["identity"])):
                self.assertIs(o.close(),bad is None)
            expected={None:["terminal","job_close","marker_unlink","release"],
                      "terminal":["terminal"],"close":["terminal","job_close"],
                      "marker":["terminal","job_close"],"lost":["terminal","job_close","marker_unlink"]}
            self.assertEqual(events,expected[bad])
            self.assertIs(o.cleanup_event.is_set(),bad is None)


class NomicCandidateMeasurementTests(unittest.TestCase):
    @contextmanager
    def measured_fixture(self, *, peak_failure=None, terminal_ok=True):
        """Virtual existing owner, real admitted_session/embed/close methods."""
        from local_ai_hub import file_locks, nomic_candidate_observer as observer
        from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id

        o = owner()
        o._session_guard_active = False
        o._session_thread = None
        o._session_deadline = None
        o._capacity_bound = False
        o._receipt = None
        o.state_dir = Path("/virtual")
        o._bound_operation = lambda deadline, stop: (deadline, stop, None)
        o._current = lambda deadline, stop: None
        proc = fake_job_process()
        original_job = proc._local_ai_job_handle
        events, marker = [], {}
        receipt = {
            "model": NOMIC_V2_MOE_MODEL, "alias": o.preset.alias,
            "model_digest": m.NOMIC_Q5_SHA256, "engine_sha256": m.NOMIC_CUDA_ENGINE_SHA256,
            "build_info": "stock " + m.NOMIC_CUDA_BUILD, "device": "CUDA0",
            "runtime_fingerprint": nomic_cuda_runtime_fingerprint(),
            "gpu_identity": "6" * 64, "native_process_identity": (proc.pid, 91),
            "reservation_generation": o.lease.generation,
            "embedding_input_protocol": nomic_input_protocol_id(256),
            "embedding_dimension": 256, "embedding_normalized": True,
            "embedding_execution_protocol": m.NOMIC_OWNED_EXECUTION_PROTOCOL,
        }

        def start(deadline, stop):
            self.assertTrue(o._session_guard_active)
            self.assertEqual(o._session_thread, threading.get_ident())
            events.append("start")
            marker.update(attach_cleanup(o, proc))
            # The existing helper owns the original marker dictionary.
            o.pid_path.unlink = lambda: (events.append("marker"), marker.__setitem__("removed", True))
            o.pid_path.exists = lambda: not marker["removed"]
            o._receipt = dict(receipt)

        def request(path, data, deadline, stop):
            if path == "/tokenize":
                return {"tokens": [0, 7, 2]}
            self.assertEqual(path, "/v1/embeddings")
            events.append("embed")
            return {"model": o.preset.alias, "object": "list", "data": [
                {"index": i, "object": "embedding", "embedding": [1.0] + [0.0] * 767}
                for i, _ in enumerate(data["input"])
            ]}

        def terminate(job):
            self.assertIs(job, original_job)
            events.append("drain")
            proc.code = 0
            return True

        def terminal(*args):
            events.append("terminal")
            return terminal_ok

        def query_peak(job):
            self.assertIs(job, original_job)
            self.assertIs(proc._local_ai_job_handle, original_job)
            self.assertIs(o._terminal_process, proc)
            self.assertEqual(proc.poll(), 0)
            events.append("peak")
            if peak_failure is not None:
                raise peak_failure
            return 1024 ** 3

        def release_job(process):
            events.append("job_close")
            return close_fake_job(process)

        def release_capacity(*args):
            events.append("capacity_release")
            return True

        o.start = start
        o._request = request
        o.lease.store.record_nomic_terminal = terminal
        o.lease.store.release_nomic_terminal_capacity = release_capacity
        with (patch.object(file_locks, "exclusive_file_update", lambda *a, **k: nullcontext()),
              patch.object(m, "_ordinary", lambda *a, **k: None),
              patch.object(m, "model_file_stat_identity", lambda *a: marker["identity"]),
              patch.object(m, "wait_job_object_empty", lambda *a, **k: proc.poll() is not None),
              patch.object(m, "terminate_job_object", terminate),
              patch.object(m, "_release_process_job", release_job),
              patch.object(observer, "_query_retained_peak_bytes", query_peak)):
            yield o, proc, events

    @staticmethod
    def request_plan(o, index, texts, query, language):
        from local_ai_hub.nomic_candidate_observer import candidate_input_digest
        return {"request_id": f"{index:064x}", "role": "query" if query else "document",
                "language": language, "item_count": len(texts),
                "input_sha256": candidate_input_digest(o.preset, texts, query=query)}

    def test_exact_owner_measurement_fragment_and_existing_adapter(self):
        from datetime import datetime, timedelta
        from local_ai_hub import nomic_candidate_measurements as adapter
        from local_ai_hub.nomic_retrieval_config import nomic_cuda_runtime_fingerprint

        plans = []
        with self.measured_fixture() as (o, proc, events):
            with o.measured_candidate_session(time.monotonic() + 10) as measured:
                for i, (query, language) in enumerate(
                        (q, lang) for q in (True, False) for lang in ("cs", "en") for _ in range(20)):
                    texts = ([f"Příliš\r\n žluťoučký {language} {i}"] if query
                             else [f"synthetic {language} {i}", f"text {i}"])
                    plan = self.request_plan(o, i, texts, query, language)
                    plans.append(plan)
                    result = measured.embed(texts, query=query, language=language, plan=plan,
                                            deadline=time.monotonic() + 10)
                    self.assertTrue(result["success"])
                    self.assertEqual(len(result["embeddings"]), len(texts))
            self.assertTrue(o.cleanup_event.is_set())
            self.assertIsNone(proc._local_ai_job_handle)
            self.assertIsNone(measured._owner)
            self.assertIsNone(measured._process)
            self.assertIsNone(measured._job)
            self.assertEqual(events.count("embed"), 80)
            self.assertEqual(events[-6:], ["drain", "terminal", "peak", "job_close", "marker", "capacity_release"])

        fragment = measured.observation_fields()
        fields = fragment["owner_observation_fields"]
        self.assertEqual(fields["peak_memory_bytes"], 1024 ** 3)
        self.assertEqual(fields["peak_memory_basis"], adapter.PEAK_BASIS)
        self.assertLess(fields["cold_started_ns"], fields["ready_ns"])
        self.assertLessEqual(fields["ready_ns"], fields["requests"][0]["started_ns"])
        self.assertLessEqual(fragment["peak_observed_ns"], fields["terminal_ns"])
        self.assertTrue(all(row["load_state"] == "warm" for row in fields["requests"]))
        self.assertNotIn("Příliš", json.dumps(fragment, ensure_ascii=False))
        self.assertNotIn("embeddings", json.dumps(fragment))
        self.assertFalse(fragment["activation_allowed"])
        # This is explicitly a synthetic EXTERNAL terminal fixture, not an
        # assertion by the owner that parent release or loaded closure occurred.
        terminal = {"schema": "nomic_wide_stock_cuda_terminal_v1",
                    "owner_identity_sha256": fields["owner_identity_sha256"],
                    "runtime_manifest_sha256": adapter.RUNTIME_ROSTER_SHA,
                    "owner_trace_sha256": "a" * 64, "resource_receipt_sha256": "b" * 64,
                    "runtime_closure_receipt_sha256": "c" * 64, "guard": [],
                    "owner_verified": True, "placement_confirmed": True,
                    "runtime_closure_verified": True, "source_final_verified": True,
                    "job_root_terminal": True, "marker_cleaned": True, "capacity_cas_released": True,
                    "parent_released": True, "cleanup_verified": True}
        observation = {"schema": "nomic_owned_candidate_measurement.v1", "run_id": "virtual",
                       "dataset_sha256": "d" * 64, "host_fingerprint": "e" * 64,
                       "runtime_fingerprint": nomic_cuda_runtime_fingerprint(),
                       "terminal_sha256": adapter.canonical_digest(terminal),
                       "resource_receipt_sha256": terminal["resource_receipt_sha256"], **fields}
        now = datetime.fromisoformat(fields["measured_at"]) + timedelta(seconds=1)
        binding = {"owner_receipt": fragment["owner_receipt"], "planned_requests": plans,
                   "observation": observation, "terminal": terminal,
                   "expected_observation_sha256": adapter.canonical_digest(observation),
                   "expected_terminal_sha256": adapter.canonical_digest(terminal),
                   "expected_host_fingerprint": "e" * 64, "dataset_sha256": "d" * 64, "run_id": "virtual",
                   "started_at": (now - timedelta(seconds=10)).isoformat(),
                   "valid_until": (now + timedelta(seconds=60)).isoformat()}
        budgets = {role: {lang: {"latency_budget_ms": 10000, "memory_budget_bytes": 2 ** 31}
                          for lang in ("cs", "en")} for role in ("query", "document")}
        review = adapter.aggregate_candidate_measurements([binding], languages=["cs", "en"],
                                                          budgets=budgets, now=now.isoformat())
        self.assertFalse(review["activation_allowed"])
        for group in review["groups"]:
            self.assertEqual(group["warm_requests"], 20)
            self.assertEqual(group["cold_requests"], 0)
            self.assertNotIn("qualification_receipt_id", group["host_measurement_draft"])
        for second in (1, 20):  # Same language, then the first English query.
            first = 0
            duplicate = json.loads(json.dumps(binding))
            duplicate["planned_requests"][second]["input_sha256"] = duplicate["planned_requests"][first]["input_sha256"]
            duplicate["observation"]["requests"][second]["input_sha256"] = duplicate["planned_requests"][first]["input_sha256"]
            plan = duplicate["planned_requests"][second]
            duplicate["observation"]["requests"][second]["owner_result_identity_sha256"] = adapter.canonical_digest({
                "owner_identity_sha256": adapter.canonical_digest(adapter.owner_identity(duplicate["owner_receipt"])),
                "plan": plan, "dimension": 256, "normalized": True, "query": True,
            })
            duplicate["expected_observation_sha256"] = adapter.canonical_digest(duplicate["observation"])
            with self.assertRaisesRegex(adapter.MeasurementHold, "less_than_20_distinct_inputs"):
                adapter.aggregate_candidate_measurements([duplicate], languages=["cs", "en"],
                                                          budgets=budgets, now=now.isoformat())
        with self.assertRaises(adapter.MeasurementHold):
            adapter.collect_candidate_session(**{**binding, "terminal": None}, now=now.isoformat())

    def test_peak_failure_does_not_prevent_exact_cleanup(self):
        from local_ai_hub.nomic_candidate_measurements import MeasurementHold
        for failure in (OSError("virtual"), KeyboardInterrupt()):
            with self.subTest(failure=type(failure).__name__):
                with self.measured_fixture(peak_failure=failure) as (o, proc, events):
                    with self.assertRaises(MeasurementHold):
                        with o.measured_candidate_session(time.monotonic() + 10) as measured:
                            texts = ["test"]
                            plan = self.request_plan(o, 1, texts, True, "en")
                            measured.embed(texts, query=True, language="en", plan=plan,
                                           deadline=time.monotonic() + 10)
                    self.assertTrue(o.cleanup_event.is_set())
                    self.assertIsNone(proc._local_ai_job_handle)
                    self.assertEqual(events[-4:], ["peak", "job_close", "marker", "capacity_release"])
                    self.assertIsNone(measured._owner)
                    with self.assertRaises(MeasurementHold):
                        measured.observation_fields()

    def test_unmeasured_dispatch_and_missing_terminal_do_not_export(self):
        from local_ai_hub.nomic_candidate_measurements import MeasurementHold
        with self.measured_fixture() as (o, _, events):
            with self.assertRaises(MeasurementHold):
                with o.measured_candidate_session(time.monotonic() + 10) as measured:
                    o.embed(["unplanned"], query=True, deadline=time.monotonic() + 10)
            self.assertNotIn("embed", events)
            self.assertTrue(o.cleanup_event.is_set())
            with self.assertRaises(MeasurementHold):
                measured.observation_fields()
        with self.measured_fixture(terminal_ok=False) as (o, proc, events):
            with self.assertRaises(m.NomicOwnerError):
                with o.measured_candidate_session(time.monotonic() + 10) as measured:
                    texts = ["test"]
                    measured.embed(texts, query=False, language="en",
                                   plan=self.request_plan(o, 1, texts, False, "en"),
                                   deadline=time.monotonic() + 10)
            self.assertFalse(o.cleanup_event.is_set())
            self.assertIsNotNone(proc._local_ai_job_handle)
            self.assertNotIn("peak", events)
            self.assertNotIn("capacity_release", events)
            with self.assertRaises(MeasurementHold):
                measured.observation_fields()

    def test_ordinary_owner_does_not_query_measurements(self):
        with self.measured_fixture() as (o, _, events):
            with o.admitted_session(time.monotonic() + 10) as actual:
                self.assertIs(actual, o)
                self.assertTrue(o.embed(["ordinary"], query=True, deadline=time.monotonic() + 10)["success"])
            self.assertTrue(o.cleanup_event.is_set())
            self.assertNotIn("peak", events)

    def test_win32_peak_requires_original_nonnull_handle_and_complete_record(self):
        import ctypes
        from local_ai_hub import nomic_candidate_observer as observer
        from local_ai_hub.nomic_candidate_measurements import MeasurementHold

        if ctypes.sizeof(ctypes.c_void_p) != 8:
            self.skipTest("Nomic CUDA owner is Windows x64 only")

        class Query:
            def __init__(self):
                self.mode = "good"
                self.calls = 0

            def __call__(self, handle, kind, output, size, written):
                self.calls += 1
                self.parent.assertEqual((handle, kind, size), (12345, 9, 144))
                self.parent.assertEqual(output._obj.__class__.PeakJobMemoryUsed.offset, 136)
                output._obj.PeakJobMemoryUsed = 0 if self.mode == "zero" else 987654
                written._obj.value = 143 if self.mode == "short" else 144
                return 0 if self.mode == "failed" else 1

        query = Query()
        query.parent = self
        fake_ctypes = SimpleNamespace(**{name: getattr(ctypes, name) for name in (
            "sizeof", "c_void_p", "Structure", "c_int64", "c_uint32", "c_size_t",
            "c_uint64", "c_int", "POINTER", "c_int32", "byref")},
            WinDLL=lambda *args, **kwargs: SimpleNamespace(QueryInformationJobObject=query))
        with (patch.object(observer, "os", SimpleNamespace(name="nt")),
              patch.object(observer, "ctypes", fake_ctypes)):
            self.assertEqual(observer._query_retained_peak_bytes(12345), 987654)
            for mode in ("zero", "short", "failed"):
                query.mode = mode
                with self.assertRaises(MeasurementHold):
                    observer._query_retained_peak_bytes(12345)
            for invalid in (None, 0, -1, False, (1 << 64) - 1):
                with self.assertRaises(MeasurementHold):
                    observer._query_retained_peak_bytes(invalid)
            self.assertEqual(query.calls, 4)

    def test_heldout_workload_requires_operator_attestation_and_unique_role_language_inputs(self):
        from datetime import datetime, timedelta, timezone
        from local_ai_hub.nomic_candidate_measurements import MeasurementHold, RUNTIME_ROSTER_SHA
        from local_ai_hub.nomic_candidate_workload import NomicHeldOutMeasurementWorkload

        requests = []
        index = 0
        for role in ("query", "document"):
            for language in ("cs", "en"):
                for ordinal in range(20):
                    requests.append({"request_id": f"{index:064x}", "role": role,
                                     "language": language, "text": f"{role} {language} heldout {ordinal}"})
                    index += 1
        now = datetime.now(timezone.utc)
        expiry = now + timedelta(minutes=20)
        dataset = "d" * 64
        attestation = {"schema": "nomic_operator_heldout_attestation.v1", "operator_id": "operator-1",
                       "dataset_sha256": dataset, "held_out_confirmed": True,
                       "label_provenance": "operator supplied held-out labels",
                       "attested_at": now.isoformat(), "valid_until": expiry.isoformat()}
        with patch("local_ai_hub.nomic_candidate_workload._manifest_rows",
                   return_value=(Path("/virtual"), {}, "a" * 64)):
            workload = NomicHeldOutMeasurementWorkload(
                approved_runtime_manifest_sha256=RUNTIME_ROSTER_SHA, runtime_manifest_raw=b"fixture",
                heldout_attestation=attestation, dataset_sha256=dataset, requests=requests,
                run_id="fixture-run", valid_until=expiry.isoformat(), device="cuda:0")
        self.assertEqual(len(workload.requests), 80)
        self.assertEqual(len(workload._validate_requests(requests)), 80)
        self.assertEqual(workload.dataset_sha256, dataset)

        duplicate = [dict(request) for request in requests]
        duplicate[1]["text"] = "  QUERY   CS HELDOUT 0  "
        with self.assertRaises(MeasurementHold):
            workload._validate_requests(duplicate)
        for role, prefix in (("query", "search_query: "), ("document", "search_document: ")):
            with self.subTest(role=role):
                alias = [dict(request) for request in requests]
                matching = [index for index, row in enumerate(alias) if row["role"] == role]
                alias[matching[1]]["text"] = prefix + alias[matching[0]]["text"]
                with self.assertRaisesRegex(MeasurementHold, "candidate_heldout_duplicate_input"):
                    workload._validate_requests(alias)
        for start, prefix in ((0, "search_query: "), (40, "search_document: ")):
            with self.subTest(prefix=prefix):
                repeated = [dict(request) for request in requests]
                repeated[start + 20]["text"] = prefix + repeated[start]["text"].upper()
                with self.assertRaisesRegex(MeasurementHold, "candidate_heldout_duplicate_input"):
                    workload._validate_requests(repeated)
                for invalid in (prefix, prefix + " \t", prefix + prefix + "content",
                                prefix + " SEARCH_QUERY: content", prefix + "search_document: content",
                                " Search_Document: content", "ＳＥＡＲＣＨ＿ＱＵＥＲＹ： content"):
                    malformed = [dict(request) for request in requests]
                    malformed[start]["text"] = invalid
                    with self.assertRaisesRegex(MeasurementHold, "candidate_heldout_prefix_invalid"):
                        workload._validate_requests(malformed)
                canonical = [dict(request) for request in requests]
                canonical[start]["text"] = prefix + canonical[start]["text"]
                self.assertEqual(workload._validate_requests(canonical), canonical)

        over_limit = [dict(request) for request in requests] + [
            {"request_id": f"{index + extra:064x}", "role": "query", "language": "cs",
             "text": f"extra query {extra}"} for extra in range(41)]
        with self.assertRaises(MeasurementHold):
            workload._validate_requests(over_limit)
        wrong_runtime = dict(approved_runtime_manifest_sha256="0" * 64, runtime_manifest_raw=b"fixture",
                             heldout_attestation=attestation, dataset_sha256=dataset,
                             requests=requests, run_id="fixture-run", valid_until=expiry.isoformat(),
                             device="cuda:0")
        with self.assertRaises(MeasurementHold):
            NomicHeldOutMeasurementWorkload(**wrong_runtime)
        wrong_device = dict(approved_runtime_manifest_sha256=RUNTIME_ROSTER_SHA, runtime_manifest_raw=b"fixture",
                           heldout_attestation=attestation, dataset_sha256=dataset,
                           requests=requests, run_id="fixture-run", valid_until=expiry.isoformat(), device="cpu")
        with self.assertRaises(MeasurementHold):
            NomicHeldOutMeasurementWorkload(**wrong_device)

    def test_cpu_heldout_candidate_is_rejected_without_measured_owner_observer(self):
        from local_ai_hub.nomic_candidate_execution import run_nomic_heldout_candidate

        result = run_nomic_heldout_candidate(
            object(), device="cpu", approved_runtime_manifest_sha256="0" * 64,
            runtime_manifest_raw=b"", heldout_attestation={}, dataset_sha256="d" * 64,
            requests=[], run_id="cpu-heldout", valid_until="", priority=3,
            wait_timeout_seconds=1.0, cancel_event=None,
            measurement_model_dir="", measurement_url="",
        )
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "nomic_cpu_heldout_owner_observer_unavailable")
        self.assertTrue(result["operation_not_started"])
        self.assertTrue(result["terminal"])
        self.assertFalse(result.get("outcome_unknown", False))

    def test_cpu_capability_fingerprint_binds_arch_isa_ram_and_runtime_not_host_id(self):
        from local_ai_hub.nomic_candidate_measurements import (
            NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA, nomic_cpu_capability_fingerprint,
        )
        snapshot = {
            "arch": "amd64", "isa_features": ["avx2", "fma", "bmi2"],
            "logical_cores": 16, "physical_ram_bytes": 32 * (1024 ** 3),
            "runtime_manifest_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
            "model_sha256": "a6546bdf4e46288c93d79e6292bbdd8efa7ca87c242a8e60afa9cbacdc641471",
        }
        first = nomic_cpu_capability_fingerprint(snapshot, host_fingerprint="a" * 64)
        second = nomic_cpu_capability_fingerprint(snapshot, host_fingerprint="b" * 64)
        self.assertEqual(first, second)
        self.assertNotEqual(first, nomic_cpu_capability_fingerprint(
            {**snapshot, "isa_features": ["avx2", "fma"]}))
        with self.assertRaisesRegex(ValueError, "cpu_capability_profile_mismatch"):
            nomic_cpu_capability_fingerprint({**snapshot, "arch": "arm64"})
        with self.assertRaisesRegex(ValueError, "cpu_capability_profile_mismatch"):
            nomic_cpu_capability_fingerprint({**snapshot, "physical_ram_bytes": 16 * (1024 ** 3)})
        with self.assertRaisesRegex(ValueError, "cpu_capability_profile_mismatch"):
            nomic_cpu_capability_fingerprint({**snapshot, "runtime_manifest_sha256": "0" * 64})

    def test_cpu_heldout_terminal_receipt_binds_retained_measurement_and_cleanup(self):
        from local_ai_hub.nomic_candidate_measurements import (
            NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA, cpu_heldout_owner_identity, cpu_heldout_terminal_receipt,
            nomic_cpu_capability_fingerprint,
        )
        caps = {"arch": "amd64", "isa_features": ["avx2", "fma", "bmi2"],
                "logical_cores": 16, "physical_ram_bytes": 32 * (1024 ** 3),
                "runtime_manifest_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                "model_sha256": "a6546bdf4e46288c93d79e6292bbdd8efa7ca87c242a8e60afa9cbacdc641471"}
        runtime = {"schema": "hub-nomic-cpu-runtime-receipt/1", "receipt_id": "runtime-1",
                   "model_digest": caps["model_sha256"], "engine_sha256": "1" * 64,
                   "build": "b1384000", "loaded_modules": [], "runtime_closure_sha256": "2" * 64,
                   "runtime_manifest_sha256": "7" * 64,
                   "runtime_roster_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                   "runtime_fingerprint": "3" * 64, "host_fingerprint": "4" * 64,
                   "owner_pid": 42, "process_generation": "5" * 32,
                   "launch_receipt_id": "launch-1", "capacity_lease_receipt_id": "lease-1",
                   "cleanup_receipt_id": "cleanup-1", "backend": "llama_cpp", "device": "cpu",
                   "cleanup_confirmed": True}
        owner_sha = cpu_heldout_owner_identity(runtime, (42, 123.0))
        rows = []
        for role in ("query", "document"):
            for language in ("cs", "en"):
                for index in range(20):
                    start = (len(rows) + 1) * 2_000_000
                    latency_ms = 0.0 if not rows else 1.0
                    rows.append({"request_id": f"{len(rows) + 1:064x}", "role": role,
                                 "language": language, "input_sha256": f"{len(rows) + 101:064x}",
                                 "started_ns": start,
                                 "completed_ns": start + int(latency_ms * 1_000_000),
                                 "latency_ms": latency_ms, "owner_identity_sha256": owner_sha,
                                 "result_verified": True})
        measured_at = "2026-12-31T12:00:00+00:00"
        receipt = cpu_heldout_terminal_receipt(
            run_id="run-1", dataset_sha256="6" * 64, runtime_receipt=runtime,
            process_identity=(42, 123.0), cpu_capabilities=caps,
            cpu_capabilities_sha256=nomic_cpu_capability_fingerprint(caps),
            measured_at=measured_at, valid_until="2026-12-31T12:10:00+00:00",
            now="2026-12-31T12:01:00+00:00", request_rows=rows,
            preclose_peak_rss_bytes=900_000_000, retained_job_peak_bytes=950_000_000,
            cold_started_ns=0, ready_ns=1, terminal_ns=200_000_000)
        self.assertEqual(receipt["schema"], "nomic_cpu_heldout_terminal.v2")
        self.assertEqual(receipt["host_fingerprint"], "4" * 64)
        self.assertEqual(receipt["request_count"], 80)
        self.assertTrue(receipt["cleanup_confirmed"])
        self.assertEqual(receipt["cleanup_receipt_id"], "cleanup-1")
        self.assertFalse(receipt["activation_allowed"])
        for second in (1, 20, 60):
            repeated = [dict(row) for row in rows]
            repeated[second]["input_sha256"] = rows[0 if second < 40 else 40]["input_sha256"]
            with self.subTest(second=second), self.assertRaisesRegex(ValueError, "less_than_20_distinct_inputs"):
                cpu_heldout_terminal_receipt(
                    run_id="run-1", dataset_sha256="6" * 64, runtime_receipt=runtime,
                    process_identity=(42, 123.0), cpu_capabilities=caps,
                    cpu_capabilities_sha256=nomic_cpu_capability_fingerprint(caps),
                    measured_at=measured_at, valid_until="2026-12-31T12:10:00+00:00",
                    now="2026-12-31T12:01:00+00:00", request_rows=repeated,
                    preclose_peak_rss_bytes=900_000_000, retained_job_peak_bytes=950_000_000,
                    cold_started_ns=0, ready_ns=1_000_000, terminal_ns=200_000_000)
        invalid_clock_cases = (
            ("pre_cold", 2_500_000, 2_600_000, 200_000_000),
            ("pre_ready", 0, 3_500_000, 200_000_000),
            ("crossing_ready", 0, 2_500_000, 200_000_000),
        )
        for case, cold, ready, terminal in invalid_clock_cases:
            with self.subTest(case=case):
                with self.assertRaisesRegex(ValueError, "cpu_heldout_request_receipt_invalid"):
                    cpu_heldout_terminal_receipt(
                        run_id="run-1", dataset_sha256="6" * 64, runtime_receipt=runtime,
                        process_identity=(42, 123.0), cpu_capabilities=caps,
                        cpu_capabilities_sha256=nomic_cpu_capability_fingerprint(caps),
                        measured_at=measured_at, valid_until="2026-12-31T12:10:00+00:00",
                        now="2026-12-31T12:01:00+00:00", request_rows=rows,
                        preclose_peak_rss_bytes=900_000_000, retained_job_peak_bytes=950_000_000,
                        cold_started_ns=cold, ready_ns=ready, terminal_ns=terminal)
        for malformed_terminal in (None, "200000000"):
            with self.subTest(terminal_ns=malformed_terminal):
                with self.assertRaisesRegex(ValueError, "cpu_heldout_peak_or_timing_invalid"):
                    cpu_heldout_terminal_receipt(
                        run_id="run-1", dataset_sha256="6" * 64, runtime_receipt=runtime,
                        process_identity=(42, 123.0), cpu_capabilities=caps,
                        cpu_capabilities_sha256=nomic_cpu_capability_fingerprint(caps),
                        measured_at=measured_at, valid_until="2026-12-31T12:10:00+00:00",
                        now="2026-12-31T12:01:00+00:00", request_rows=rows,
                        preclose_peak_rss_bytes=900_000_000, retained_job_peak_bytes=950_000_000,
                        cold_started_ns=0, ready_ns=1, terminal_ns=malformed_terminal)
        for field in ("role", "language"):
            for malformed in ([], {}):
                with self.subTest(field=field, malformed=type(malformed).__name__):
                    malformed_rows = [dict(row) for row in rows]
                    malformed_rows[0][field] = malformed
                    with self.assertRaisesRegex(ValueError, "cpu_heldout_request_receipt_invalid"):
                        cpu_heldout_terminal_receipt(
                            run_id="run-1", dataset_sha256="6" * 64, runtime_receipt=runtime,
                            process_identity=(42, 123.0), cpu_capabilities=caps,
                            cpu_capabilities_sha256=nomic_cpu_capability_fingerprint(caps),
                            measured_at=measured_at, valid_until="2026-12-31T12:10:00+00:00",
                            now="2026-12-31T12:01:00+00:00", request_rows=malformed_rows,
                            preclose_peak_rss_bytes=900_000_000, retained_job_peak_bytes=950_000_000,
                            cold_started_ns=0, ready_ns=1, terminal_ns=200_000_000)
        with self.assertRaisesRegex(ValueError, "cpu_heldout_freshness_invalid"):
            cpu_heldout_terminal_receipt(
                run_id="run-1", dataset_sha256="6" * 64, runtime_receipt=runtime,
                process_identity=(42, 123.0), cpu_capabilities=caps,
                cpu_capabilities_sha256=nomic_cpu_capability_fingerprint(caps),
                measured_at=measured_at, valid_until="2026-12-31T12:10:00+00:00",
                now="2026-12-31T12:11:00+00:00", request_rows=rows,
                preclose_peak_rss_bytes=900_000_000, retained_job_peak_bytes=950_000_000,
                cold_started_ns=0, ready_ns=1, terminal_ns=200_000_000)

def _candidate_shadow_owner_for_test(startup_receipt, *, cleanup=True):
    owner = object.__new__(m.NomicManagedOwner)
    owner.cleanup_event = threading.Event()
    owner._receipt = None
    owner._shadow_terminal_receipt = None
    owner._job_closed = False
    owner._marker_cleaned = False
    owner._capacity_lease = None
    owner._managed_process = None
    owner._owned_job = None
    owner._process = None
    owner.cpu_selected = False

    @contextmanager
    def admitted_session(_deadline, _should_stop=None):
        owner._receipt = startup_receipt
        try:
            yield owner
        finally:
            owner._receipt = None  # Real owner.close() clears the active observation.
            owner.cleanup_event.set()
            owner._job_closed = cleanup
            owner._marker_cleaned = cleanup
            owner._capacity_lease = None if cleanup else object()
            owner._managed_process = None
            owner._owned_job = None
            owner._process = None

    owner.admitted_session = admitted_session
    return owner


def _candidate_shadow_startup_receipt(**changes):
    receipt = {
        "native_process_identity": (4321, 987654321),
        "runtime_fingerprint": "a" * 64,
        "model_digest": m.NOMIC_Q5_SHA256,
    }
    receipt.update(changes)
    return receipt


def test_candidate_shadow_session_owner_receipt_issued_only_after_cleanup():
    owner = _candidate_shadow_owner_for_test(_candidate_shadow_startup_receipt())

    assert owner.candidate_shadow_terminal_receipt() is None
    with owner.candidate_shadow_session(10.0, None) as active_owner:
        assert active_owner is owner
        assert owner.candidate_shadow_terminal_receipt() is None
        assert not owner.cleanup_event.is_set()
        startup = dict(active_owner._receipt)

    assert owner._receipt is None
    receipt = owner.candidate_shadow_terminal_receipt()
    assert isinstance(receipt, m.NomicShadowTerminalReceipt)
    assert receipt.schema == "hub-nomic-shadow-terminal-owner-receipt/1"
    assert receipt.cleanup_confirmed is True
    assert receipt.device == "cuda:0"
    assert receipt.native_process_identity == (4321, 987654321)
    assert startup["candidate_shadow_session_id"] == receipt.session_id
    assert receipt.startup_receipt_sha256 == m._receipt_sha256(startup)
    assert owner.cleanup_event.is_set()


def test_candidate_shadow_session_owner_exception_cleans_up_without_receipt():
    owner = _candidate_shadow_owner_for_test(_candidate_shadow_startup_receipt())

    try:
        with owner.candidate_shadow_session(10.0, None):
            assert owner.candidate_shadow_terminal_receipt() is None
            raise RuntimeError("cancelled")
    except RuntimeError as exc:
        assert str(exc) == "cancelled"
    else:
        raise AssertionError("candidate shadow exception must propagate")

    assert owner.cleanup_event.is_set()
    assert owner.candidate_shadow_terminal_receipt() is None


def test_candidate_shadow_session_owner_unconfirmed_cleanup_withholds_receipt():
    owner = _candidate_shadow_owner_for_test(_candidate_shadow_startup_receipt(), cleanup=False)
    case = unittest.TestCase()

    with case.assertRaisesRegex(m.NomicOwnerError, "cleanup receipt unavailable"):
        with owner.candidate_shadow_session(10.0, None):
            assert owner.candidate_shadow_terminal_receipt() is None

    assert owner.cleanup_event.is_set()
    assert owner.candidate_shadow_terminal_receipt() is None


def test_candidate_shadow_session_owner_missing_startup_receipt_fails_closed():
    owner = _candidate_shadow_owner_for_test(None)
    case = unittest.TestCase()

    with case.assertRaisesRegex(m.NomicOwnerError, "startup receipt unavailable"):
        with owner.candidate_shadow_session(10.0, None):
            raise AssertionError("session must not yield without startup receipt")

    assert owner.cleanup_event.is_set()
    assert owner.candidate_shadow_terminal_receipt() is None


def test_candidate_shadow_session_owner_invalid_startup_identity_fails_closed():
    case = unittest.TestCase()
    invalid_receipts = (
        _candidate_shadow_startup_receipt(native_process_identity=(0, 7)),
        _candidate_shadow_startup_receipt(runtime_fingerprint="not-a-digest"),
        _candidate_shadow_startup_receipt(model_digest="0" * 64),
    )
    for startup in invalid_receipts:
        with case.subTest(startup=startup):
            owner = _candidate_shadow_owner_for_test(startup)
            with case.assertRaisesRegex(m.NomicOwnerError, "startup identity invalid"):
                with owner.candidate_shadow_session(10.0, None):
                    pass
            assert owner.cleanup_event.is_set()
            assert owner.candidate_shadow_terminal_receipt() is None


def test_candidate_shadow_session_owner_receipt_is_unavailable_while_active():
    owner = _candidate_shadow_owner_for_test(_candidate_shadow_startup_receipt())

    with owner.candidate_shadow_session(10.0, None):
        assert owner.cleanup_event.is_set() is False
        assert owner.candidate_shadow_terminal_receipt() is None

    assert owner.candidate_shadow_terminal_receipt() is not None


if __name__ == "__main__":
    unittest.main()
