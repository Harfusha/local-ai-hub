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

from local_ai_hub import nomic_managed_owner as m
from local_ai_hub.nomic_managed_preset import NomicManagedPreset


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
    out._receipt = {"model_digest": m.NOMIC_Q5_SHA256}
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


if __name__ == "__main__":
    unittest.main()
