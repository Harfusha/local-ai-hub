"""Synthetic explicit Nomic runtime candidate; no model, HTTP, or state I/O."""
from contextlib import contextmanager, ExitStack
from types import SimpleNamespace
import json
import io
import os
import threading
import time
import unittest
from unittest.mock import patch

from local_ai_hub import embeddings as em
from local_ai_hub import nomic_candidate_execution as c
from local_ai_hub import nomic_managed_owner as native
from local_ai_hub import service_repository as sr
from local_ai_hub import services as svc
from local_ai_hub import request_budget as rb
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_FILENAME
from local_ai_hub.nomic_contract import nomic_input_protocol_id
from local_ai_hub.nomic_retrieval_config import nomic_cuda_runtime_fingerprint
from local_ai_hub.priority_gate import CooperativePriorityGate
from tests.test_http_route_operation_acceptance import running_http_hub


MODEL=c.NOMIC_V2_MOE_MODEL
DIGEST=c.NOMIC_Q5_SHA256
TOKEN="1"*64
GEN="2"*32


def config():
    entry={"embedding":True,"model_filename":NOMIC_Q5_FILENAME,"model_sha256":DIGEST,
           "url":"http://127.0.0.1:18776","served_model":"fixture","context_length":512,
           "batch_size":512,"ubatch_size":512,"parallel":1,"fit":"off",
           "cache_type_k":"f16","cache_type_v":"f16","flash_attention":"on",
           "gpu_layers":99,"threads":2,"threads_batch":2}
    return {"features":{"rag":True,"local_models":True},
            "models":{"embedding":MODEL,"embedding_backend":"llama_cpp","embedding_device":"cuda:0",
                     "embedding_url":entry["url"],"embedding_digest":DIGEST,"embedding_normalized":True,
                     "embedding_dimension":256,"embedding_input_protocol":nomic_input_protocol_id(256)},
            "llama_cpp":{"mode":"on","backend":"cuda","managed_model_logicals":[MODEL],"models":{MODEL:entry},
                         "lazy_load_models":True,"managed_with_ollama":False,
                         "fallback_to_ollama":False,"allow_cpu_fallback":False},
            "cpu_retrieval":{"embedding_max_seq_length":512,"embedding_batch_size":64}}


def budget(calls=4,tokens=100000):
    return rb.ExecutionBudget({"timeout_seconds":30.0,"max_model_calls":0,"max_input_tokens_per_call":65536,
        "max_input_tokens":262144,"max_output_tokens":0,"max_retries":0,"max_model_switches":0,
        "max_auxiliary_calls":calls,"max_auxiliary_input_tokens":tokens})


class Store:
    def __init__(self):
        self.events=[]
        self.thread=None
        self.lost=threading.Event()
        self.owner=f"embedding:{os.getpid()}:{threading.get_ident()}"
    def read(self):
        return {"token_digest":TOKEN,"generation":GEN,"owner":self.owner,
                "state":"active","expires_at":time.time()+30}
    @contextmanager
    def keepalive(self,token,generation,*,state):
        assert (token,generation,state)==(TOKEN,GEN,"active")
        assert self.thread is None
        self.thread=threading.get_ident()
        self.events.append("keepalive_enter")
        try:yield self.lost
        finally:
            self.events.append("keepalive_exit")
            self.thread=None


class VirtualEmbedder(em.EmbeddingModel):
    def __init__(self):
        self.config=config()
        self.backend="llama_cpp"
        self.device="cuda:0"
        self.model_name=MODEL
        self.enabled=True
        self._model=None
        self._snapshot_pin=None
        self._embedding_gpu_gate=CooperativePriorityGate()
        self._encoder_lock=threading.RLock()
        self._load_lock=threading.Lock()
        self._execution_local=threading.local()
        self._gpu_reservation_store=Store()
        self._nomic_candidate_active=False
        self._nomic_candidate_owner=None
        self._nomic_candidate_hold=False
        self.events=[]
        self.claim_value=(TOKEN,GEN)
        self.release_ok=True
    def _claim_embedding_gpu(self,*,exclusive_only=False):
        assert exclusive_only is True
        self.events.append("claim")
        return self.claim_value
    def _release_embedding_gpu(self,reservation):
        assert self._gpu_reservation_store.thread is None
        assert reservation==(TOKEN,GEN)
        self.events.append("parent_release")
        return self.release_ok


class Case:
    def __init__(self,mode="success"):
        self.mode=mode
        self.owner=VirtualEmbedder()
        self.store=self.owner._gpu_reservation_store
        self.events=self.owner.events
        self.batch_sizes=[]
        self.texts=[]
        self.cancel=threading.Event()
        case=self
        class Native:
            def __init__(self,cfg,lease):
                assert lease.store is case.store and lease.current()
                assert case.store.thread==threading.get_ident()
                case.events.append("native_construct")
                self.cleanup_event=threading.Event();self.cleanup_event.set()
                self._receipt={"model_digest":DIGEST,"engine_sha256":native.NOMIC_CUDA_ENGINE_SHA256,
                    "build_info":"b13584 (30b3543c)","model":MODEL,"alias":"fixture","device":"CUDA0",
                    "gpu_identity":"9"*64,"native_process_identity":(19,123),
                    "reservation_generation":GEN,"embedding_input_protocol":nomic_input_protocol_id(256),
                    "embedding_dimension":256,"embedding_normalized":True,
                    "embedding_execution_protocol":native.NOMIC_OWNED_EXECUTION_PROTOCOL}
                if mode=="wrong_receipt":self._receipt["model_digest"]="9"*64
            @contextmanager
            def admitted_session(self,deadline,stop):
                assert case.store.thread==threading.get_ident()
                case.events.append("session_enter")
                self.cleanup_event.clear()
                try:
                    if mode=="startup_unknown":raise native.NomicOwnerError("synthetic unknown")
                    yield self
                finally:
                    case.events.append("session_exit")
                    if mode not in ("startup_unknown","cleanup_unknown"):
                        self.cleanup_event.set()
                if mode=="cleanup_unknown":raise native.NomicOwnerError("synthetic unknown")
            def embed(self,texts,*,query,deadline,should_stop):
                assert case.store.thread==threading.get_ident()
                assert not should_stop()
                case.events.append("embed")
                case.batch_sizes.append(len(texts))
                case.texts.extend(texts)
                if mode=="cancel_after_first":case.cancel.set()
                part={"success":True,**self._receipt,"embedding_backend":"llama_cpp","embedding_device":"cuda:0",
                      "embeddings":[[1.0]+[0.0]*255 for _ in texts]}
                if mode=="wrong_row":part["embeddings"][0]=[0.0]
                if mode=="wrong_backend":part["embedding_backend"]="ollama"
                return part
        self.native=Native
    def call(self,texts=None,*,budget_object=None,**change):
        args={"expected_model_digest":DIGEST,"expected_backend":"llama_cpp","expected_device":"cuda:0",
              "query":False,"priority":3,"wait_timeout_seconds":10.0,"cancel_event":self.cancel,
              "runtime_candidate_only":True,"language":"cs"}
        args.update(change)
        with patch.object(native,"NomicManagedOwner",self.native):
            if budget_object is None:
                return self.owner.encode_qualified(texts if texts is not None else ["fictitious"],**args)
            with rb.execution_budget_scope(budget_object):
                return self.owner.encode_qualified(texts if texts is not None else ["fictitious"],**args)


class CandidateTests(unittest.TestCase):
    def test_explicit_cpu_runtime_candidate_uses_cpu_owner_without_qualification(self):
        owner = VirtualEmbedder()
        owner.device = "cpu"
        owner.config["models"]["embedding_device"] = "cpu"
        calls = []

        def cpu_owner(active, texts, **kwargs):
            calls.append((active, texts, kwargs))
            return {"success": True, "candidate_only": True, "production_authorized": False}

        with patch.object(c, "_run_owned_nomic_cpu", cpu_owner):
            result = c.run_nomic_runtime_candidate(
                owner, ["synthetic query"], expected_model_digest=DIGEST,
                expected_backend="llama_cpp", expected_device="cpu", query=True,
                priority=3, wait_timeout_seconds=10.0, cancel_event=threading.Event(), language="en")

        self.assertIs(result["candidate_only"], True)
        self.assertIs(result["production_authorized"], False)
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0][0], owner)
        self.assertEqual(calls[0][1], ["synthetic query"])
        self.assertIsNone(calls[0][2]["retrieval_route"])
        self.assertIs(calls[0][2]["runtime_candidate_only"], True)

    def test_cpu_candidate_returns_vectors_only_after_typed_owner_cleanup(self):
        owner = VirtualEmbedder()
        owner.backend, owner.device = "llama_cpp", "cpu"
        owner._model = None
        owner._cpu_gate = CooperativePriorityGate()
        owner._nomic_cpu_scheduler = object()
        owner._nomic_candidate_active = False
        owner._nomic_candidate_hold = False
        owner._nomic_candidate_owner = None
        runtime_fingerprint = "a" * 64
        manifest_sha256 = "b" * 64

        class Lease:
            def __init__(self):
                self.lost = threading.Event()

            def current(self):
                return not self.lost.is_set()

        lease = Lease()
        receipt = {"device": "cpu", "model_digest": DIGEST,
                   "embedding_execution_protocol": native.NOMIC_OWNED_EXECUTION_PROTOCOL,
                   "embedding_dimension": 256, "embedding_normalized": True,
                   "build_info": "cpu-fixture"}
        cpu_runtime_receipt = {"runtime_fingerprint": runtime_fingerprint,
                               "runtime_manifest_sha256": manifest_sha256,
                               "cleanup_receipt_id": "c" * 64}

        class CpuOwner:
            def __init__(self, _config, _lease):
                self._receipt = receipt
                self.cpu_runtime_receipt = None

            @contextmanager
            def admitted_session(self, _deadline, _stop):
                yield self
                self.cpu_runtime_receipt = cpu_runtime_receipt
                lease.lost.set()

            def embed(self, texts, *, query, deadline, should_stop):
                assert query is True
                assert not should_stop()
                return {"success": True, **receipt, "embedding_backend": "llama_cpp",
                        "embedding_device": "cpu", "embeddings": [[1.0] + [0.0] * 255 for _ in texts]}

        projected = {"llama_cpp": {"models": {MODEL: {"model_dir": "C:\\AI\\models"}}},
                     "nomic_cpu_retrieval": {"model_dir": "C:\\AI\\models",
                                             "runtime_fingerprint": runtime_fingerprint}}
        owner.config["nomic_cpu_retrieval"] = {"enabled": True,
            "runtime_fingerprint": runtime_fingerprint, "host_fingerprint": "d" * 64,
            "model_dir": "C:\\AI\\models", "url": "http://127.0.0.1:18777"}
        owner.config["models"].update(embedding=MODEL, embedding_backend="llama_cpp",
            embedding_device="cpu", embedding_digest=DIGEST, embedding_dimension=256,
            embedding_normalized=True, embedding_input_protocol=nomic_input_protocol_id(256),
            allow_hf_downloads=False)
        owner.config["nomic_cpu_retrieval"].update(host_fingerprint="d" * 64)

        with (patch.object(native.NomicCpuCapacityLease, "acquire", return_value=lease),
              patch.object(native, "NomicManagedOwner", CpuOwner),
              patch.object(native, "observe_nomic_cpu_runtime", return_value={
                  "runtime_fingerprint": runtime_fingerprint,
                  "runtime_manifest_sha256": manifest_sha256}),
              patch("local_ai_hub.nomic_retrieval_config.nomic_cpu_owner_config", return_value=projected),
              patch.object(c, "managed_nomic_preset", return_value=SimpleNamespace(alias="nomic-fixture")),
              patch.object(c, "nomic_tokenize_payload", return_value={"content": "query fixture"}),
              patch.object(c, "validate_managed_nomic_space"),
              patch.object(c.os, "stat", return_value=SimpleNamespace(st_size=1)),
              patch("local_ai_hub.auxiliary_execution.auxiliary_preflight"),
              patch("local_ai_hub.auxiliary_execution.admit_auxiliary"),
              patch("local_ai_hub.auxiliary_execution.auxiliary_call")):
            with rb.execution_budget_scope(budget()):
                result = c.run_nomic_runtime_candidate(
                    owner, ["synthetic query"], expected_model_digest=DIGEST,
                    expected_backend="llama_cpp", expected_device="cpu", query=True,
                    priority=3, wait_timeout_seconds=10.0, cancel_event=threading.Event(), language="en")

        self.assertIs(result["success"], True, result)
        self.assertIs(result["candidate_only"], True)
        self.assertIs(result["production_authorized"], False)
        self.assertIs(result["qualification"], False)
        self.assertIsNone(result["embedding_space_id"])
        self.assertIs(result["cleanup_confirmed"], True)
        self.assertEqual(result["runtime_fingerprint"], runtime_fingerprint)
        self.assertEqual(result["embeddings"], [[1.0] + [0.0] * 255])

    def test_explicit_owned_candidate_64_plus_1_and_budget(self):
        case=Case()
        b=budget()
        texts=[f"fictional item {i}" for i in range(65)]
        out=case.call(texts,budget_object=b)
        self.assertTrue(out["success"],out)
        self.assertEqual(case.batch_sizes,[64,1])
        self.assertEqual(case.texts,texts)
        self.assertIsNone(out["embedding_space_id"])
        self.assertIs(out["production_authorized"],False)
        self.assertIs(out["qualification"],False)
        self.assertTrue(out["cleanup_confirmed"])
        self.assertEqual(case.events,["claim","native_construct","session_enter","embed","embed","session_exit","parent_release"])
        self.assertEqual(case.store.events,["keepalive_enter","keepalive_exit"])
        usage=b.snapshot()["usage"]
        self.assertEqual(usage["auxiliary_calls"],2)
        self.assertEqual(usage["physical_calls"],2)
        self.assertEqual(usage["auxiliary_input_tokens"],512*65)
        self.assertEqual(usage["physical_input_tokens"],512*65)
        self.assertIsNone(case.owner._nomic_candidate_owner)
    def test_budget_and_exact_candidate_refusals(self):
        for bad in ("no-budget","wrong-digest","wrong-device","wrong-backend","wrong-config",
                    "ordinary-qualification","invalid-text","opposite-prefix","cancelled","missing-store"):
            case=Case()
            args={}
            texts=["fictional"]
            b=budget()
            if bad=="no-budget":b=None
            elif bad=="wrong-digest":args["expected_model_digest"]="9"*64
            elif bad=="wrong-device":args["expected_device"]="cpu"
            elif bad=="wrong-backend":args["expected_backend"]="ollama"
            elif bad=="wrong-config":case.owner.config["models"]["embedding_dimension"]=384
            elif bad=="ordinary-qualification":args["runtime_candidate_only"]=False
            elif bad=="invalid-text":texts=["\x00"]
            elif bad=="opposite-prefix":texts=["search_query: fiction"]
            elif bad=="cancelled":case.cancel.set()
            elif bad=="missing-store":case.owner._gpu_reservation_store=None
            out=case.call(texts,budget_object=b,**args)
            self.assertFalse(out["success"],bad)
            self.assertNotIn("embeddings",out)
            self.assertEqual(case.events,[],bad)
    def test_runtime_uncertainty_never_publishes_or_releases(self):
        for bad in ("startup_unknown","cleanup_unknown"):
            case=Case(bad)
            out=case.call(budget_object=budget())
            self.assertFalse(out["success"])
            self.assertTrue(out["cleanup_unconfirmed"])
            self.assertNotIn("embeddings",out)
            self.assertNotIn("parent_release",case.events)
            self.assertTrue(case.owner._nomic_candidate_hold)
            self.assertIsNotNone(case.owner._nomic_candidate_owner)
            self.assertFalse(case.owner.close())
    def test_confirmed_bad_output_budget_or_cancel_no_vectors(self):
        for bad in ("wrong_receipt","wrong_row","wrong_backend","cancel_after_first","budget"):
            case=Case(bad)
            b=budget(calls=1 if bad=="budget" else 4)
            texts=["fictional"]*65 if bad=="budget" else ["fictional"]
            out=case.call(texts,budget_object=b)
            self.assertFalse(out["success"],bad)
            self.assertNotIn("embeddings",out,bad)
            self.assertIn("parent_release",case.events,bad)
            self.assertFalse(case.owner._nomic_candidate_hold)
            if bad=="budget":
                self.assertEqual(case.batch_sizes,[64])
                self.assertEqual(b.snapshot()["usage"]["physical_calls"],1)
    def test_exclusive_claim_and_parent_release_failure(self):
        case=Case();case.owner.claim_value=False
        out=case.call(budget_object=budget())
        self.assertFalse(out["success"])
        self.assertEqual(case.events,["claim"])
        self.assertFalse(case.owner._nomic_candidate_hold)
        case=Case();case.owner.release_ok=False
        out=case.call(budget_object=budget())
        self.assertFalse(out["success"])
        self.assertTrue(out["cleanup_unconfirmed"])
        self.assertNotIn("embeddings",out)
        self.assertTrue(case.owner._nomic_candidate_hold)
    def test_ordinary_native_nomic_paths_refuse_without_fallback(self):
        owner=VirtualEmbedder()
        self.assertFalse(owner.encode(["fiction"])["success"])
        self.assertFalse(owner._encode_owned(["fiction"])["success"])
        self.assertFalse(owner._encode_owned_impl(["fiction"])["success"])
        self.assertFalse(owner._encode_uncached(["fiction"])["success"])
        self.assertIsNone(owner._encode_uncached(["fiction"],cache_only=True))
        self.assertFalse(owner._ensure_model())
        self.assertEqual(owner._candidate_specs(),[])
        self.assertIsNone(owner._encode_llama_cpp(["fiction"]))
        owner.backend="gguf"
        self.assertFalse(owner.encode(["fiction"])["success"])
        self.assertEqual(owner.events,[])
    def test_actual_service_api_dispatches_exact_nomic_provider_without_ollama(self):
        owner=VirtualEmbedder()
        service=object.__new__(sr.ServiceRepositoryMixin)
        service.config=owner.config
        service.embeddings=owner
        service._run_embedding_route=lambda active_owner, dispatch, **kwargs: dispatch()
        method=getattr(sr.ServiceRepositoryMixin.embed,"__wrapped__",sr.ServiceRepositoryMixin.embed)
        from local_ai_hub import nomic_managed_retrieval
        calls=[]
        with (patch.object(nomic_managed_retrieval,"qualified_nomic_retrieval_route",return_value=None),
              patch.object(c,"_run_owned_nomic",side_effect=lambda *a,**k:calls.append((a,k)))):
            result=method(service,["fiction"],query=False)
        self.assertFalse(result["success"],result)
        self.assertFalse(result["production_authorized"])
        self.assertFalse(result["fallback"])
        self.assertTrue(result["request_not_sent"])
        self.assertEqual(calls,[])
    def test_non_nomic_service_route_is_rejected_without_fallback(self):
        owner=VirtualEmbedder()
        owner.config["models"].update({"embedding":"BAAI/bge-small-en-v1.5", "embedding_backend":"ollama"})
        for key in ("embedding_digest", "embedding_sha256", "embedding_input_protocol"):
            owner.config["models"].pop(key, None)
        service=object.__new__(sr.ServiceRepositoryMixin)
        service.config=owner.config
        service.embeddings=owner
        seen=[]
        service._embed_with_owner=lambda texts, **kwargs: seen.append((texts, kwargs)) or {"success": True}
        service._run_embedding_route=lambda active_owner, dispatch, **kwargs: dispatch()
        method=getattr(sr.ServiceRepositoryMixin.embed,"__wrapped__",sr.ServiceRepositoryMixin.embed)

        result=method(service,["fiction"],query=False)

        self.assertFalse(result["success"],result)
        self.assertFalse(result["production_authorized"])
        self.assertFalse(result["fallback"])
        self.assertTrue(result["request_not_sent"])
        self.assertEqual(seen,[])
    def test_explicit_candidate_route_no_handoff_and_real_service_hook(self):
        case=Case()
        service=object.__new__(svc.LocalAIServices)
        service.config=case.owner.config
        service.embeddings=case.owner
        other=SimpleNamespace(close=lambda **k:self.fail("unexpected structural close"))
        service._initialize_embedding_routes()
        service._structural_embedding_model=other
        service._embedding_route_owner=other
        kwargs={"expected_model_digest":DIGEST,"expected_backend":"llama_cpp","expected_device":"cuda:0",
                "query":False,"wait_timeout":10.0}
        with rb.execution_budget_scope(budget()),patch.object(native,"NomicManagedOwner",case.native):
            out=service.probe_nomic_embedding_runtime_candidate(["fiction"],**kwargs)
            self.assertFalse(out["success"])
            self.assertEqual(case.events,[])
            service._embedding_route_owner=case.owner
            out=service.probe_nomic_embedding_runtime_candidate(["fiction"],**kwargs)
            self.assertTrue(out["success"],out)
        self.assertEqual(service._embedding_route_calls,0)
        self.assertEqual(service._embedding_route_epoch,0)

    def test_existing_exclusive_claim_refuses_opencode_not_shared_fallback(self):
        from local_ai_hub import opencode_priority
        owner=VirtualEmbedder()
        with patch.object(opencode_priority,"opencode_has_priority",lambda:True):
            self.assertFalse(em.EmbeddingModel._claim_embedding_gpu(owner,exclusive_only=True))
        self.assertEqual(owner._execution_local.gpu_admission_reason,"nomic_exclusive_reservation_unavailable")
        self.assertEqual(owner.events,[])
    def test_ordinary_st_routing_unchanged(self):
        owner=VirtualEmbedder()
        owner.backend="sentence-transformers"
        owner.device="cpu"
        owner.model_name="ordinary/fixture"
        owner.config["models"].update(embedding=owner.model_name,embedding_backend=owner.backend,
                                      embedding_device=owner.device)
        owner._load_error=None
        owner._ensure_st_model=lambda:True
        self.assertEqual(owner._candidate_specs(),[("sentence-transformers","cpu")])
        self.assertTrue(owner._ensure_model())
        service=object.__new__(sr.ServiceRepositoryMixin)
        service.config=owner.config
        service.embeddings=owner
        hits=[]
        def encode(texts,**kw):
            hits.append((texts,kw))
            return {"success":True,"embeddings":[[0.5]]}
        owner.encode=encode
        result=service._embed_with_owner(["fiction"],query=False)
        self.assertTrue(result["success"])
        self.assertEqual(len(hits),1)

    def test_registered_candidate_shutdown_refuses_before_owner_close(self):
        for point in ("registered","await_gpu","await_encoder"):
            with self.subTest(point=point):
                case=Case()
                service=object.__new__(svc.LocalAIServices)
                service.config=case.owner.config
                service.embeddings=case.owner
                service._initialize_embedding_routes()
                old_encode=case.owner.encode_qualified
                old_gate=case.owner._embedding_gpu_gate
                observations=[]
                def close():
                    self.assertEqual(service._embedding_candidate_route_calls,1)
                    self.assertEqual(service._embedding_route_calls,1)
                    self.assertFalse(case.owner._nomic_candidate_active)
                    observations.append(service.close_embedding_routes(timeout_seconds=0.1))
                    self.assertNotIn(id(case.owner),service._embedding_closed_owners)
                def interleave(*args,**kwargs):
                    close()
                    return old_encode(*args,**kwargs)
                @contextmanager
                def gpu(*a,**kw):
                    close()
                    with old_gate.slot(*a,**kw):yield
                class Encoder:
                    def acquire(self,*a,**kw):
                        close()
                        return True
                    def release(self):pass
                if point=="registered":case.owner.encode_qualified=interleave
                if point=="await_gpu":case.owner._embedding_gpu_gate=SimpleNamespace(slot=gpu)
                if point=="await_encoder":case.owner._encoder_lock=Encoder()
                b=budget()
                kwargs={"expected_model_digest":DIGEST,"expected_backend":"llama_cpp",
                        "expected_device":"cuda:0","query":False,"wait_timeout":10.0}
                with rb.execution_budget_scope(b),patch.object(native,"NomicManagedOwner",case.native):
                    out=service.probe_nomic_embedding_runtime_candidate(["fiction"],**kwargs)
                    self.assertFalse(out["success"])
                    self.assertEqual(case.events,[])
                    self.assertEqual(b.snapshot()["usage"]["physical_calls"],0)
                    self.assertEqual(observations,[False])
                    self.assertEqual(service._embedding_candidate_route_calls,0)
                    self.assertEqual(service._embedding_route_calls,0)
                    self.assertTrue(service._embedding_routes_closed)
                    self.assertTrue(service._embedding_candidate_shutdown.is_set())
                    cold=service.probe_nomic_embedding_runtime_candidate(["fiction"],**kwargs)
                    self.assertEqual(cold["error_code"],"embedding_routes_closed")
                # Restore fixture lock objects before actual incumbent close.
                if point=="await_gpu":case.owner._embedding_gpu_gate=old_gate
                if point=="await_encoder":case.owner._encoder_lock=threading.RLock()
                self.assertTrue(service.close_embedding_routes(timeout_seconds=0.1))
                self.assertIn(id(case.owner),service._embedding_closed_owners)
                self.assertFalse(case.cancel.is_set())

    def test_candidate_registration_finally_and_structural_handoff_fence(self):
        case=Case()
        service=object.__new__(svc.LocalAIServices)
        service.config=case.owner.config
        service.embeddings=case.owner
        service._initialize_embedding_routes()
        other=SimpleNamespace(close=lambda **k:self.fail("unexpected structural close"))
        service._structural_embedding_model=other
        def body(shutdown):
            self.assertFalse(shutdown.is_set())
            self.assertEqual(service._embedding_candidate_route_calls,1)
            blocked=service._run_embedding_route(other,lambda:self.fail("unexpected handoff"))
            self.assertEqual(blocked["error_code"],"embedding_route_busy")
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            service._run_embedding_route(case.owner,body,require_current_owner=True)
        self.assertEqual(service._embedding_candidate_route_calls,0)
        self.assertEqual(service._embedding_route_calls,0)
        self.assertIs(service._embedding_route_owner,case.owner)
        self.assertFalse(service._embedding_routes_closed)

    def test_ordinary_single_owner_close_unchanged(self):
        owner=SimpleNamespace(close=lambda **kw:True)
        service=object.__new__(svc.LocalAIServices)
        service.embeddings=owner
        service._initialize_embedding_routes()
        def ordinary():
            self.assertEqual(service._embedding_candidate_route_calls,0)
            self.assertEqual(service._embedding_route_calls,1)
            self.assertTrue(service.close_embedding_routes(timeout_seconds=0.1))
            return "ordinary"
        self.assertEqual(service._run_embedding_route(owner,ordinary),"ordinary")
        self.assertEqual(service._embedding_route_calls,0)
        self.assertIn(id(owner),service._embedding_closed_owners)

    def test_active_candidate_shutdown_cancels_next_batch_and_preserves_caller_event(self):
        case=Case()
        service=object.__new__(svc.LocalAIServices)
        service.config=case.owner.config
        service.embeddings=case.owner
        service._initialize_embedding_routes()
        original_embed=case.native.embed
        closes=[]
        def embed(instance,texts,**kw):
            part=original_embed(instance,texts,**kw)
            self.assertTrue(case.owner._nomic_candidate_active)
            closes.append(service.close_embedding_routes(timeout_seconds=0.1))
            self.assertNotIn(id(case.owner),service._embedding_closed_owners)
            self.assertTrue(kw["should_stop"]())
            return part
        case.native.embed=embed
        b=budget()
        with rb.execution_budget_scope(b),patch.object(native,"NomicManagedOwner",case.native):
            out=service.probe_nomic_embedding_runtime_candidate(["fiction"]*65,
                expected_model_digest=DIGEST,expected_backend="llama_cpp",expected_device="cuda:0",
                query=False,wait_timeout=10.0,cancel_event=case.cancel)
        self.assertFalse(out["success"])
        self.assertNotIn("embeddings",out)
        self.assertEqual(closes,[False])
        self.assertEqual(case.batch_sizes,[64])
        self.assertEqual(case.events,["claim","native_construct","session_enter","embed","session_exit","parent_release"])
        self.assertEqual(b.snapshot()["usage"]["physical_calls"],1)
        self.assertFalse(case.cancel.is_set())
        self.assertEqual(service._embedding_candidate_route_calls,0)
        self.assertEqual(service._embedding_route_calls,0)
        self.assertTrue(service.close_embedding_routes(timeout_seconds=0.1))

class ManagedRetrievalTests(unittest.TestCase):
    def configured(self, case):
        from local_ai_hub.nomic_retrieval_config import nomic_cuda_runtime_fingerprint
        cfg = case.owner.config
        cfg["server"] = {"state_dir": r"C:\synthetic-hub-state", "port": 18775}
        cfg["models"]["allow_hf_downloads"] = False
        cfg["llama_cpp"] = {"mode": "on", "models": {"foreground": {"url": "http://127.0.0.1:18774"}}}
        cfg["nomic_retrieval"] = {"enabled": True, "model_dir": r"C:\synthetic-nomic", "url": "http://127.0.0.1:18776"}
        fp = nomic_cuda_runtime_fingerprint()
        qualifies, hosts = [], []
        for operation in ("query", "document"):
            purpose = "embedding_retrieval." + operation + ".v1"
            receipt_id = "synthetic-" + operation
            common = {"model": MODEL, "model_digest": DIGEST, "purpose": purpose, "language": "en",
                      "dataset_hash": "3"*64, "runtime_fingerprint": fp, "backend": "llama_cpp",
                      "device": "cuda:0", "valid_until": "2099-01-01T00:00:00Z"}
            qualifies.append({**common, "receipt_id": receipt_id, "evaluation_kind": "held_out",
                "operator_reviewed": True, "reviewer_id": "synthetic-review", "passed": True,
                "artifact_attestation": {"artifact_digest": DIGEST, "pin_mode": "immutable_digest",
                                         "attestation_id": "synthetic-artifact"}})
            hosts.append({**common, "qualification_receipt_id": receipt_id, "host_fingerprint": "4"*64,
                "measured": True, "measurement_kind": "live", "sample_count": 20, "load_state": "cold",
                "p95_total_ms": 100, "latency_budget_ms": 1000, "peak_memory_bytes": 100,
                "memory_budget_bytes": 1000})
        evidence = {"embedding_retrieval_qualifications": qualifies, "embedding_retrieval_host_results": hosts}
        original = case.native
        class Native(original):
            def __init__(self, cfg, lease):
                super().__init__(cfg, lease)
                self._receipt["alias"] = MODEL
            def document_token_count(self, text, *, route):
                assert route["operation"] == "document"
                assert case.store.thread == threading.get_ident()
                case.events.append("tokenize")
                return len(text) + 2
        case.native = Native
        return evidence

    def managed_call(self, case, evidence, *, query=False, texts=None, splitter=None):
        from local_ai_hub import model_capability_matrix as matrix
        from local_ai_hub.nomic_managed_retrieval import run_nomic_managed_retrieval
        with (patch.object(matrix, "host_fingerprint", lambda *_: "4"*64),
              patch.object(matrix, "load_capability_evidence", lambda *_: evidence),
              patch.object(native, "NomicManagedOwner", case.native),
              rb.execution_budget_scope(budget())):
            return run_nomic_managed_retrieval(
                case.owner, texts or ["synthetic input"], query=query, priority=2,
                wait_timeout_seconds=10.0, cancel_event=case.cancel, language="en",
                document_splitter=splitter)

    def test_exact_paired_evidence_and_terminal_actual_owner_result(self):
        from local_ai_hub.nomic_retrieval_config import nomic_cuda_retrieval_space_id
        for query in (False, True):
            case = Case()
            evidence = self.configured(case)
            result = self.managed_call(case, evidence, query=query)
            self.assertTrue(result["success"], result)
            self.assertEqual(result["embedding_space_id"], nomic_cuda_retrieval_space_id(case.owner.config))
            self.assertEqual(result["embedding_dimension"], 256)
            self.assertIs(result["normalized"], True)
            self.assertIs(result["cleanup_confirmed"], True)
            self.assertNotIn("candidate_only", result)
            self.assertNotIn("native_process_identity", result)
            self.assertEqual(case.events, ["claim", "native_construct", "session_enter", "embed",
                                          "session_exit", "parent_release"])
            self.assertEqual(result["qualification_id"], "synthetic-query" if query else "synthetic-document")

    def test_missing_drifted_or_over_budget_evidence_refuses_before_native(self):
        for bad in ("missing", "runtime", "memory", "unreviewed", "wrong-space-config", "cancelled"):
            case = Case()
            evidence = self.configured(case)
            if bad == "missing":
                evidence["embedding_retrieval_host_results"].pop()
            elif bad == "runtime":
                evidence["embedding_retrieval_qualifications"][0]["runtime_fingerprint"] = "9"*64
            elif bad == "memory":
                evidence["embedding_retrieval_host_results"][0]["peak_memory_bytes"] = 1001
            elif bad == "unreviewed":
                evidence["embedding_retrieval_qualifications"][0]["operator_reviewed"] = False
            elif bad == "wrong-space-config":
                case.owner.config["models"]["embedding_dimension"] = 384
            elif bad == "cancelled":
                case.cancel.set()
            result = self.managed_call(case, evidence)
            self.assertFalse(result["success"], bad)
            self.assertNotIn("embeddings", result)
            self.assertEqual(case.events, [], bad)

    def test_managed_cleanup_cancel_and_ownership_fail_closed(self):
        for bad in ("wrong_receipt", "wrong_row", "wrong_backend", "cleanup_unknown", "startup_unknown", "cancel_after_first", "claim", "release"):
            case = Case(bad)
            evidence = self.configured(case)
            if bad == "claim":
                case.owner.claim_value = False
            elif bad == "release":
                case.owner.release_ok = False
            result = self.managed_call(case, evidence)
            self.assertFalse(result["success"], bad)
            self.assertNotIn("embeddings", result)
            if bad in ("cleanup_unknown", "startup_unknown", "release"):
                self.assertTrue(result["cleanup_unconfirmed"])

    def test_chunker_requires_exact_certified_nontruncated_groups(self):
        from local_ai_hub.rag_index import RAGIndexMixin
        case = Case()
        evidence = self.configured(case)
        text = "synthetic source " * 60
        result = self.managed_call(case, evidence, texts=[text, "short"],
                                   splitter=RAGIndexMixin._split_chunks_by_fit)
        self.assertTrue(result["success"], (result, case.events))
        self.assertEqual("".join(result["chunks"][0]), text)
        self.assertTrue(all(len(part) + 2 <= 512 for group in result["chunks"] for part in group))
        self.assertEqual(case.events.count("session_enter"), 1)
        self.assertEqual(case.events.count("embed"), 0)
        self.assertEqual(case.events[-1], "parent_release")
        self.assertNotIn("embeddings", result)
        for splitter in (lambda chunks, fits, **kw: [chunks[0]],
                         lambda chunks, fits, **kw: [chunks[0][:-1]]):
            case = Case()
            evidence = self.configured(case)
            denied = self.managed_call(case, evidence, texts=[text], splitter=splitter)
            self.assertFalse(denied["success"])
            self.assertNotIn("chunks", denied)

    def test_space_mismatch_and_unconfirmed_group_are_not_admitted(self):
        from local_ai_hub import model_capability_matrix as matrix
        from local_ai_hub.nomic_managed_retrieval import qualified_nomic_retrieval_route
        from local_ai_hub.rag_index import RAGIndexMixin
        case = Case()
        evidence = self.configured(case)
        with (patch.object(matrix, "host_fingerprint", lambda *_: "4"*64),
              patch.object(matrix, "load_capability_evidence", lambda *_: evidence)):
            route = qualified_nomic_retrieval_route(case.owner.config, operation="document", language="en")
        result = self.managed_call(case, evidence)
        self.assertTrue(RAGIndexMixin._embedding_route_matches(route, result))
        self.assertFalse(RAGIndexMixin._embedding_route_matches(route, {**result, "embedding_space_id": "a"*64}))
        rag = object.__new__(RAGIndexMixin)
        rag.services = SimpleNamespace(prepare_nomic_document_chunks=lambda *a, **k: {
            "success": True, "cleanup_unconfirmed": True, "chunks": [["synthetic input"]]})
        rejected = rag._prepare_nomic_chunk_groups([("synthetic input", route)])
        self.assertFalse(rejected["success"])
        self.assertNotIn("chunks", rejected)

    def test_public_service_uses_current_owner_and_linked_shutdown(self):
        from local_ai_hub import model_capability_matrix as matrix
        case = Case()
        evidence = self.configured(case)
        service = object.__new__(svc.LocalAIServices)
        service.config = case.owner.config
        service.embeddings = case.owner
        service._initialize_embedding_routes()
        method = getattr(sr.ServiceRepositoryMixin.embed, "__wrapped__", sr.ServiceRepositoryMixin.embed)
        with (patch.object(matrix, "host_fingerprint", lambda *_: "4"*64),
              patch.object(matrix, "load_capability_evidence", lambda *_: evidence),
              patch.object(native, "NomicManagedOwner", case.native),
              rb.execution_budget_scope(budget())):
            service._embedding_route_owner = SimpleNamespace()
            denied = method(service, ["synthetic input"], query=False, language="en",
                            _embedding_operation="document", wait_timeout=10.0)
            self.assertFalse(denied["success"])
            self.assertEqual(case.events, [])
            service._embedding_route_owner = case.owner
            result = method(service, ["synthetic input"], query=False, language="en",
                            _embedding_operation="document", wait_timeout=10.0)
            self.assertTrue(result["success"], result)
        self.assertEqual(service._embedding_route_calls, 0)
        self.assertEqual(service._embedding_candidate_route_calls, 0)
        self.assertEqual(service._embedding_route_epoch, 0)
        self.assertEqual(case.events[-1], "parent_release")

    def test_qualification_drift_after_native_work_never_publishes(self):
        case = Case()
        evidence = self.configured(case)
        original = case.native.embed
        def drift(owner, *a, **k):
            result = original(owner, *a, **k)
            evidence["embedding_retrieval_host_results"].clear()
            return result
        case.native.embed = drift
        out = self.managed_call(case, evidence)
        self.assertFalse(out["success"])
        self.assertNotIn("embeddings", out)
        self.assertIs(out["cleanup_confirmed"], True)
        self.assertNotIn("request_not_sent", out)
        self.assertEqual(case.events[-1], "parent_release")

    def test_late_qualification_change_in_admission_prevents_send(self):
        from local_ai_hub import auxiliary_execution
        case = Case()
        evidence = self.configured(case)
        original = auxiliary_execution.admit_auxiliary
        def drift(*a, **k):
            result = original(*a, **k)
            evidence["embedding_retrieval_host_results"].clear()
            return result
        with patch.object(auxiliary_execution, "admit_auxiliary", drift):
            out = self.managed_call(case, evidence)
        self.assertFalse(out["success"])
        self.assertNotIn("embeddings", out)
        self.assertNotIn("embed", case.events)
        self.assertEqual(case.events[-1], "parent_release")

    def test_explicit_declaration_drift_denies_generic_and_evidence_io(self):
        from local_ai_hub import model_capability_matrix as matrix
        from local_ai_hub.nomic_managed_retrieval import nomic_managed_retrieval_requested
        from local_ai_hub.rag_index import RAGIndexMixin
        for mode in ("model", "backend", "malformed"):
            case = Case()
            self.configured(case)
            cfg = case.owner.config
            if mode == "model":
                cfg["models"]["embedding"] = "bge"
            elif mode == "backend":
                cfg["models"]["embedding_backend"] = "ollama"
            else:
                cfg["nomic_retrieval"] = {"enabled": "true"}
            self.assertTrue(nomic_managed_retrieval_requested(cfg))
            srv = object.__new__(svc.LocalAIServices)
            srv.config = cfg
            srv.embeddings = case.owner
            srv._embed_with_owner = lambda *a, **k: self.fail("generic dispatch")
            srv._run_embedding_route = lambda *a, **k: self.fail("owner admission")
            with patch.object(matrix, "load_capability_evidence", lambda *_: self.fail("evidence I/O")):
                self.assertIsNone(matrix.current_embedding_retrieval_route(cfg, operation="document", language="en"))
                method = getattr(sr.ServiceRepositoryMixin.embed, "__wrapped__", sr.ServiceRepositoryMixin.embed)
                self.assertFalse(method(srv, ["synthetic input"], query=False, language="en")["success"])
                rag = object.__new__(RAGIndexMixin)
                rag.config = cfg
                rag._nomic_namespace_selected = True
                self.assertIsNone(rag._embedding_retrieval_route("document", language="en"))
                self.assertFalse(rag._embedding_route_disabled())
            self.assertEqual(case.events, [])
        for mode in ("disabled", "absent"):
            cfg = {"models": {"embedding": "bge", "embedding_backend": "ollama"}}
            if mode == "disabled":
                cfg["nomic_retrieval"] = {"enabled": False}
            self.assertFalse(nomic_managed_retrieval_requested(cfg))
            self.assertIsNone(matrix.current_embedding_retrieval_route(cfg, operation="document"))
            rag = object.__new__(RAGIndexMixin)
            rag.config = cfg
            rag._nomic_namespace_selected = True
            self.assertIsNone(rag._embedding_retrieval_route("document", language="en"))
            self.assertFalse(rag._embedding_route_disabled())

    def test_manual_document_native_prepare_and_no_false_publication(self):
        from local_ai_hub import model_capability_matrix as matrix
        from local_ai_hub.rag_workspaces import RAGWorkspaceMixin
        from contextlib import nullcontext
        for mode in ("ok", "pending", "prepare_fail", "prepare_raise", "embed_fail", "embed_uncertain", "drift", "late_drift", "removed", "bad_model"):
            case = Case()
            evidence = self.configured(case)
            r = object.__new__(RAGWorkspaceMixin)
            r.config = case.owner.config
            r._nomic_namespace_selected = True
            events = []
            class Conn:
                def close(self): pass
                def execute(self, query, args=()):
                    if query.strip().startswith(("DELETE", "INSERT")):
                        events.append("write")
                    return self
                def fetchone(self): return None
                def executemany(self, query, rows):
                    events.append(("rows", list(rows)))
            r._connect = lambda: Conn()
            r._prepare_ingest_workspace = lambda **kw: ("synthetic-root", "synthetic")
            r._document_language = lambda value: value
            r._embedding_safe_chunks = lambda *a: self.fail("legacy truncate")
            r._publish_ingest_workspace_binding = lambda *a: events.append("bind")
            def lock(*a):
                if mode == "late_drift":
                    evidence["embedding_retrieval_host_results"].clear()
                return nullcontext()
            r._get_workspace_lock = lock
            r._stored_workspace_chunker_version = lambda *a: "existing"
            r._stored_workspace_embedding_space = lambda *a: None
            r._stored_workspace_reindex_target = lambda *a: None
            r._store_workspace_embedding_space = lambda *a: None
            r._bump_workspace_index_generation = lambda *a: events.append("commit")
            r._sqlite_write_retries = 1
            r._sqlite_busy_seconds = .1
            def prepare(texts, **kw):
                events.append("prepare")
                if mode == "prepare_raise":
                    raise RuntimeError("synthetic transport uncertainty")
                if mode == "prepare_fail":
                    return {"success": False, "error_code": "embedding_chunk_limit_unavailable"}
                return self.managed_call(case, evidence, texts=texts, splitter=kw["splitter"])
            def embed(texts, **kw):
                events.append("embed")
                if mode == "embed_uncertain":
                    return {"success": False, "cleanup_unconfirmed": True, "outcome_unknown": True}
                if mode == "embed_fail":
                    return {"success": False, "error_code": "embedding_backend_unavailable"}
                result = self.managed_call(case, evidence, texts=texts)
                if mode == "drift":
                    evidence["embedding_retrieval_host_results"].clear()
                return result
            r.services = SimpleNamespace(prepare_nomic_document_chunks=prepare, embed=embed)
            if mode == "pending":
                evidence["embedding_retrieval_host_results"].clear()
            elif mode == "removed":
                del r.config["nomic_retrieval"]
            elif mode == "bad_model":
                r.config["models"]["embedding"] = "bge"
            with (patch.object(matrix, "host_fingerprint", lambda *_: "4"*64),
                  patch.object(matrix, "load_capability_evidence", lambda *_: evidence)):
                result = r.ingest_document(root="synthetic", workspace="synthetic",
                    title="Synthetic", content="synthetic source " * 90, metadata={"language": "en"})
            if mode == "ok":
                self.assertTrue(result["success"], result)
                self.assertTrue(result["embedded"])
                self.assertIn("commit", events)
                rows = next(event[1] for event in events if type(event) is tuple)
                self.assertGreater(len(rows), 2)
                self.assertTrue(all(len(row[4]) + 2 <= 512 and row[5] and row[6] for row in rows))
            else:
                self.assertFalse(result["success"], (mode,result))
                self.assertNotIn("bind", events)
                self.assertNotIn("write", events)
                self.assertNotIn("commit", events)
                if mode in ("prepare_raise", "embed_uncertain"):
                    self.assertTrue(result["outcome_unknown"])
                if mode == "embed_uncertain":
                    self.assertTrue(result["cleanup_unconfirmed"])
                if mode in ("pending", "removed", "bad_model"):
                    self.assertNotIn("prepare", events)

    def test_native_model_config_drifts_after_claim_or_inference(self):
        for stage in ("admission", "response"):
            case = Case()
            evidence = self.configured(case)
            if stage == "admission":
                from local_ai_hub import auxiliary_execution
                original = auxiliary_execution.admit_auxiliary
                def drift(*a, **k):
                    result = original(*a, **k)
                    case.owner.config["models"]["embedding_backend"] = "ollama"
                    return result
                with patch.object(auxiliary_execution, "admit_auxiliary", drift):
                    result = self.managed_call(case, evidence)
                self.assertNotIn("embed", case.events)
            else:
                original = case.native.embed
                def drift(owner, *a, **k):
                    result = original(owner, *a, **k)
                    case.owner.config["models"]["embedding"] = "bge"
                    return result
                case.native.embed = drift
                result = self.managed_call(case, evidence)
                self.assertIn("embed", case.events)
            self.assertFalse(result["success"])
            self.assertNotIn("embeddings", result)
            self.assertEqual(case.events[-1], "parent_release")

class MeasuredWorkloadTests(unittest.TestCase):
    @staticmethod
    def virtual_manifest():
        import hashlib
        import json
        from local_ai_hub import nomic_candidate_workload as w

        names = sorted(w._REQUIRED_MODULES | {f"fixture-{i}.dll" for i in range(17)})
        raw = json.dumps({"scope": "virtual", "root": r"C:\virtual\bin", "files": [
            {"name": name, "bytes": 1, "sha256": native.NOMIC_CUDA_ENGINE_SHA256 if name == "llama-server.exe"
             else "3" * 64, "stable": True} for name in names
        ]}, separators=(",", ":")).encode("utf-8")
        return raw, hashlib.sha256(raw).hexdigest(), names

    def measured_case(self, mode="ok"):
        from datetime import datetime, timedelta, timezone
        from pathlib import PureWindowsPath
        import math
        import ntpath
        from local_ai_hub import nomic_candidate_workload as w, nomic_candidate_observer as observer
        from local_ai_hub import nomic_candidate_measurements as adapter, nomic_terminal_evidence as terminal
        from local_ai_hub import model_capability_matrix as matrix
        from local_ai_hub.nomic_managed_preset import managed_nomic_preset

        raw, manifest_sha, names = self.virtual_manifest()
        owner = VirtualEmbedder()
        owner.config["_hardware"] = {"gpus": []}
        projected = mode.startswith("projected_")
        if projected:
            import copy
            from local_ai_hub.nomic_retrieval_config import nomic_cuda_measurement_owner_config
            incumbent = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
            owner.model_name, owner.backend, owner.device = incumbent, "sentence-transformers", "cuda:0"
            owner.config["server"] = {"state_dir": r"C:\virtual\state", "ollama_url": "http://127.0.0.1:11434"}
            owner.config["models"] = {"embedding": incumbent, "embedding_backend": owner.backend,
                "embedding_device": owner.device, "embedding_revision": "old", "embedding_sha256": "b"*64,
                "embedding_precision_contract": "legacy", "embedding_dimension": 512}
            owner.config["llama_cpp"] = {"mode": "on", "models": {
                "foreground": {"url": "http://127.0.0.1:12438"}, "preprocessing": {"url": "http://127.0.0.1:12439"}}}
            owner.flight_group = SimpleNamespace(stats=lambda: {"inflight": 1 if mode == "projected_busy" else 0})
            if mode == "projected_resident":
                owner._model = object()
            original_config = copy.deepcopy(owner.config)
            original_claim = owner._claim_embedding_gpu
            def projected_claim(cfg, target):
                self.assertEqual(cfg, nomic_cuda_measurement_owner_config(owner.config, model_dir=target[0], url=target[1]))
                self.assertEqual(owner.config, original_config)
                self.assertIsNot(cfg, owner.config)
                self.assertFalse("nomic_retrieval" in owner.config)
                if mode == "projected_claim_denied":
                    owner.events.append("claim_denied")
                    return False
                reservation = original_claim(exclusive_only=True)
                if mode == "projected_config_drift":
                    owner.config["models"]["embedding"] = "foreign"
                return reservation
            owner._claim_nomic_measurement_gpu = projected_claim
            owner._claim_embedding_gpu = lambda **_kwargs: self.fail("ordinary BGE claim used for Nomic measurement")
        store = owner._gpu_reservation_store
        released = False
        row = None
        original_release = owner._release_embedding_gpu
        if mode == "parent_release":
            owner.release_ok = False

        def release(reservation):
            nonlocal released
            released = original_release(reservation)
            return released

        owner._release_embedding_gpu = release
        base_read = store.read
        store.read = lambda: {**base_read(), "owner_vram_budget_bytes": 4 * 1024**3}
        store.status_snapshot = lambda: ((None, False, None, [], None) if released
                                         else (store.read(), True, None, [row] if row is not None else [], None))
        case = self
        events = owner.events

        class Native:
            def __init__(self, cfg, lease):
                self.config, self.lease = cfg, lease
                self.cleanup_event = threading.Event()
                self.cleanup_event.set()
                self.preset = managed_nomic_preset(MODEL, cfg["llama_cpp"]["models"][MODEL], cfg["llama_cpp"])
                self.engine_path = PureWindowsPath(r"C:\virtual\bin\llama-server.exe")
                self._candidate_measurement = None
                self._managed_process = self._owned_job = self._capacity_lease = None
                self._job_closed = self._marker_cleaned = False
                events.append("construct")

            def _active(self, deadline, stop):
                if not self.lease.current() or stop():
                    raise native.NomicOwnerError("virtual cancelled")

            _current = _active

            def _verify_durable_binding(self, pending, process):
                case.assertIs(process, self._managed_process)
                case.assertEqual(row["lease_id"], pending["lease_id"])
                case.assertTrue(terminal.parent_matches_nomic_intent(store.read(), row))

            @contextmanager
            def measured_candidate_session(self, deadline, stop):
                nonlocal row
                events.append("start")
                self._session_guard_active = True
                self._session_thread = threading.get_ident()
                self._capacity_bound = True
                self.cleanup_event.clear()
                j = object()
                now = time.time()
                birth = 116444736000000000 + math.ceil(now * 10_000_000) + 10_000
                parent = store.read()
                native_id = {"pid": os.getpid() + 10, "creation_identity_type": "windows_creation_filetime_100ns",
                             "creation_identity": birth, "executable": ntpath.normcase(str(self.engine_path))}
                parent_id = {"pid": os.getpid(), "creation_identity_type": "windows_creation_filetime_100ns",
                             "creation_identity": birth - 100, "executable": r"C:\virtual\python.exe"}
                pending = {"lease_id": "4"*32, "generation": "5"*32,
                           "owner": f"nomic-runtime:{os.getpid()}:{'a'*32}", "requested_bytes": 1649355680,
                           "reservation_generation": GEN, "created_at": now, "capacity_gpu_identity": "9"*64}
                pending["nomic_launch_intent"] = terminal.build_launch_intent(
                    parent, pending, parent_id, str(self.engine_path), "a"*32, "f"*64)
                bind = terminal._binding_from_intent(pending["nomic_launch_intent"], native_id)
                row = {**pending, "nomic_launch_binding": bind}
                case.assertTrue(terminal.validate_nomic_capacity_row(row))
                self._capacity_lease = pending
                proc = SimpleNamespace(pid=native_id["pid"], code=None, _local_ai_job_handle=j)
                proc.poll = lambda: proc.code
                self._managed_process, self._owned_job = proc, j
                self._receipt = {"model": MODEL, "alias": self.preset.alias, "device": "CUDA0",
                    "runtime_fingerprint": nomic_cuda_runtime_fingerprint(),
                    "model_digest": DIGEST, "engine_sha256": native.NOMIC_CUDA_ENGINE_SHA256,
                    "build_info": "b13584 (30b3543c)", "gpu_identity": "9"*64,
                    "native_process_identity": (native_id["pid"], native_id["creation_identity"]),
                    "reservation_generation": GEN, "embedding_input_protocol": nomic_input_protocol_id(256),
                    "embedding_dimension": 256, "embedding_normalized": True,
                    "embedding_execution_protocol": native.NOMIC_OWNED_EXECUTION_PROTOCOL}
                measured = observer.RetainedCandidateMeasurement(self)
                self._candidate_measurement = measured
                done = False
                try:
                    measured.ready()
                    yield measured
                    done = True
                finally:
                    proc.code = 0
                    self._terminal_process = proc
                    row["nomic_terminal_receipt"] = {"schema": "nomic-owned-job-terminal-v1",
                        "binding_sha256": terminal._digest(bind), "root_exit_code": 0,
                        "job_active_processes": 1 if mode == "terminal" else 0}
                    events.append("terminal")
                    measured.capture_peak(proc)
                    proc._local_ai_job_handle = None
                    self._job_closed = self._marker_cleaned = True
                    self._capacity_lease = self._managed_process = self._owned_job = None
                    events.append("job_close")
                    self.cleanup_event.set()
                    try:
                        if done:
                            measured.finished()
                    finally:
                        self._candidate_measurement = None
                        measured.detach()
                        self._session_guard_active = False

            def embed(self, texts, *, query, deadline, should_stop):
                self._candidate_measurement.require_measured_embed(texts, query)
                self._active(deadline, should_stop)
                events.append("embed")
                return {"success": True, **self._receipt, "embedding_backend": "llama_cpp",
                        "embedding_device": "cuda:0", "embeddings": [[1.0] + [0.0]*255 for _ in texts]}

        def runtime_check(*args):
            if mode == "runtime":
                raise adapter.MeasurementHold("virtual runtime drift")
            return lambda: True

        def placement(*args):
            if mode == "placement":
                raise adapter.MeasurementHold("virtual missing placement")
            return {"offloaded_layers": 13, "total_offloadable_layers": 13,
                    "cuda0_model_buffer_mib": 100.0,
                    "fresh_startup_log_sha256": "8"*64, "fresh_startup_log_bytes": 100}

        def peak(job):
            events.append("peak")
            if mode == "peak":
                raise OSError("virtual peak failure")
            return 2**30

        def resource(cfg, expected, *, loading):
            return {"gpu_identity": "9"*64, "gpu_index": 0, "timestamp": time.time(),
                    "requested_model_budget_bytes": 1649355680, "loading": loading}

        service = object.__new__(svc.LocalAIServices)
        service.config = owner.config
        service.embeddings = owner
        service._initialize_embedding_routes()
        if mode == "foreign_route":
            service._embedding_route_owner = SimpleNamespace()
        b = budget(calls=79 if mode == "budget" else 80, tokens=102400)
        kwargs = {"approved_manifest_sha256": "0"*64 if mode == "approval" else w.SYNTHETIC_MANIFEST_SHA,
                  "runtime_manifest_raw": raw, "run_id": "virtual-measured",
                  "valid_until": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
                  "wait_timeout": 10.0}
        if projected:
            kwargs["measurement_model_dir"] = r"C:\virtual\nomic"
            if mode != "projected_partial_target":
                kwargs["measurement_url"] = ("http://127.0.0.1:12438" if mode == "projected_conflict"
                                             else "http://127.0.0.1:18776")
        if mode == "projected_foreign":
            service._embedding_route_owner = SimpleNamespace()
        with (patch.object(native, "NomicManagedOwner", Native),
              patch.object(terminal, "windows_host_identity", lambda: "f"*64),
              patch.object(matrix, "host_fingerprint", lambda *_: "4"*64),
              patch.object(w, "RUNTIME_ROSTER_SHA", manifest_sha),
              patch.object(adapter, "RUNTIME_ROSTER_SHA", manifest_sha),
              patch.object(w, "_RUNTIME_BYTES", 27),
              patch.object(w, "_resource", resource),
              patch.object(w, "_runtime_ready", runtime_check),
              patch.object(w, "_configured_cuda_bin", return_value=PureWindowsPath(
                  r"C:\other\bin" if mode == "projected_wrong_root" else r"C:\virtual\bin")),
              patch.object(w, "_ordinary_roster", side_effect=(
                  adapter.MeasurementHold("candidate_runtime_roster_drift") if mode == "projected_extra_files"
                  else OSError("private path") if mode == "projected_missing_bin" else None)),
              patch.object(w, "_observe_loaded", lambda *a: sorted(w._REQUIRED_MODULES)),
              patch.object(w, "_log_anchor", lambda *a: ("virtual log", None, 0, 0)),
              patch.object(w, "_observe_startup_placement", placement),
              patch.object(observer, "_query_retained_peak_bytes", peak),
              rb.execution_budget_scope(b)):
            result = service.probe_nomic_embedding_measurement_workload(**kwargs)
            if result.get("success") is True:
                accepted = adapter.collect_candidate_session(
                    owner_receipt=result["owner_receipt"], planned_requests=result["planned_requests"],
                    observation=result["observation"], terminal=result["terminal"],
                    expected_observation_sha256=adapter.canonical_digest(result["observation"]),
                    expected_terminal_sha256=adapter.canonical_digest(result["terminal"]),
                    expected_host_fingerprint="4"*64, dataset_sha256=w.SYNTHETIC_MANIFEST_SHA,
                    run_id=kwargs["run_id"], started_at=result["started_at"],
                    valid_until=result["valid_until"], now=datetime.now(timezone.utc).isoformat())
                self.assertEqual(len(accepted["requests"]), 80)
                self.assertFalse(accepted["activation_allowed"])
        self.assertEqual(service._embedding_candidate_route_calls, 0)
        self.assertEqual(service._embedding_route_calls, 0)
        if projected:
            if mode == "projected_config_drift":
                original_config["models"]["embedding"] = "foreign"
            self.assertEqual(owner.config, original_config)
            self.assertIs(service.embeddings, owner)
        return result, owner, b.snapshot()["usage"]

    def test_exact_synthetic_outer_owner_and_receipts(self):
        from local_ai_hub import nomic_candidate_measurements as a
        from local_ai_hub import nomic_candidate_workload as w
        import json

        result, owner, usage = self.measured_case()
        self.assertTrue(result["success"], result)
        self.assertFalse(result["production_authorized"])
        self.assertFalse(result["qualification_receipt_issued"])
        self.assertTrue(result["independent_review_required"])
        self.assertEqual(usage["auxiliary_calls"], 80)
        self.assertEqual(usage["physical_calls"], 80)
        self.assertEqual(usage["auxiliary_input_tokens"], 102400)
        self.assertEqual(owner.events.count("embed"), 80)
        self.assertEqual(owner.events[-4:], ["terminal", "peak", "job_close", "parent_release"])
        self.assertIsNone(owner._nomic_candidate_owner)
        self.assertEqual(result["terminal"]["owner_trace_sha256"], a.canonical_digest(result["owner_trace"]))
        self.assertEqual(result["terminal"]["resource_receipt_sha256"], a.canonical_digest(result["resource_receipt"]))
        self.assertEqual(result["terminal"]["runtime_closure_receipt_sha256"], a.canonical_digest(result["runtime_closure_receipt"]))
        self.assertEqual(result["observation_sha256"], a.canonical_digest(result["observation"]))
        self.assertEqual(result["terminal_sha256"], a.canonical_digest(result["terminal"]))
        self.assertEqual(result["observation"]["dataset_sha256"], w.SYNTHETIC_MANIFEST_SHA)
        self.assertNotIn("embeddings", json.dumps(result))
        self.assertNotIn("Syntetický", json.dumps(result, ensure_ascii=False))
        self.assertNotIn("expected_observation_sha256", result)

    def test_outer_refuses_unapproved_or_unverified_work(self):
        for mode, calls in (("approval", 0), ("budget", 0), ("foreign_route", 0),
                            ("runtime", 0), ("placement", 0), ("terminal", 80), ("peak", 80), ("parent_release", 80)):
            with self.subTest(mode=mode):
                result, owner, usage = self.measured_case(mode)
                self.assertFalse(result["success"], result)
                self.assertNotIn("observation", result)
                self.assertNotIn("owner_trace", result)
                self.assertNotIn("embeddings", result)
                self.assertEqual(usage["physical_calls"], calls)
                self.assertEqual(owner.events.count("embed"), calls)
                if mode == "parent_release":
                    self.assertTrue(result["outcome_unknown"])
                    self.assertTrue(owner._nomic_candidate_hold)
                elif mode in ("approval", "foreign_route"):
                    self.assertEqual(owner.events, [])
                else:
                    self.assertEqual(owner.events[-1], "parent_release")

    @unittest.skipUnless(os.name == "nt", "Windows CUDA measurement")
    def test_cuda_preflight_matches_managed_bin_and_refuses_other_files(self):
        import tempfile
        from local_ai_hub import nomic_candidate_workload as w
        from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

        with tempfile.TemporaryDirectory() as state:
            cfg = {**config(), "server": {"state_dir": state}}
            root = LlamaCppManagedRuntime(cfg).runtime_dir / "bin"
            self.assertEqual(w._configured_cuda_bin(cfg), root)
            root.mkdir(parents=True)
            _, _, names = self.virtual_manifest()
            workload = object.__new__(w.NomicHeldOutMeasurementWorkload)
            workload.root = str(root)
            workload.runtime_manifest = {name.casefold(): {"name": name, "bytes": 1} for name in names}
            for name in names:
                (root / name).write_bytes(b"x")
            workload.preflight_runtime(cfg)
            (root / "unlisted.dll").write_bytes(b"x")
            with self.assertRaisesRegex(w.MeasurementHold, "candidate_runtime_roster_drift"):
                workload.preflight_runtime(cfg)

    def test_measured_runtime_drift_never_claims_gpu(self):
        for mode in ("projected_wrong_root", "projected_extra_files", "projected_missing_bin"):
            with self.subTest(mode=mode):
                result, owner, usage = self.measured_case(mode)
                self.assertEqual(result.get("error_code"), "nomic_candidate_runtime_preflight_failed")
                self.assertTrue(result["operation_not_started"])
                self.assertTrue(result["request_not_sent"])
                self.assertNotIn("private path", str(result))
                self.assertEqual(owner.events, [])
                self.assertEqual(usage["physical_calls"], 0)

    def test_exact_runtime_manifest_and_loaded_path_rejections(self):
        from pathlib import PureWindowsPath
        from local_ai_hub import nomic_candidate_workload as w
        from local_ai_hub.nomic_candidate_measurements import MeasurementHold
        raw, digest, names = self.virtual_manifest()
        with (patch.object(w, "RUNTIME_ROSTER_SHA", digest), patch.object(w, "_RUNTIME_BYTES", 27)):
            root, manifest, _ = w._manifest_rows(raw)
            paths = [str(PureWindowsPath(root) / name) for name in names]
            self.assertEqual(w._loaded_names(paths, PureWindowsPath(root), manifest), sorted(names))
            with self.assertRaises(MeasurementHold):
                w._manifest_rows(raw + b" ")
            for bad in (paths[:-1], paths + [r"C:\foreign\ggml-cuda.dll"],
                        paths + [str(PureWindowsPath(root) / "unexpected.dll")]):
                # Ensure the missing case specifically omits a required module.
                if bad == paths[:-1]:
                    bad = [p for p in paths if not p.endswith("ggml-cuda.dll")]
                with self.assertRaises(MeasurementHold):
                    w._loaded_names(bad, PureWindowsPath(root), manifest)
        placed = b"load_tensors: offloaded 13/13 layers to GPU\nload_tensors: CUDA0 model buffer size = 411.50 MiB\n"
        self.assertEqual(w._parse_placement(placed)["cuda0_model_buffer_mib"], 411.5)
        for bad in (placed.replace(b"13/13", b"12/13"), placed.replace(b"CUDA0", b"CUDA1"),
                    placed.replace(b"411.50", b"0.00"), placed.splitlines()[0],
                    placed + b"load_tensors: offloaded 12/13 layers to GPU\n"):
            with self.assertRaises(MeasurementHold):
                w._parse_placement(bad)

    def test_registered_idle_incumbent_projects_only_measured_nomic(self):
        result, owner, usage = self.measured_case("projected_ok")
        self.assertTrue(result["success"], result)
        self.assertTrue(result["candidate_only"])
        self.assertFalse(result["production_authorized"])
        self.assertFalse(result["qualification_receipt_issued"])
        self.assertEqual(usage["physical_calls"], 80)
        self.assertEqual(usage["physical_input_tokens"], 102400)
        self.assertEqual(owner.model_name, "Harfusha/local-ai-hub-bge-small-en-v1-5-code")
        self.assertEqual(owner.config["models"]["embedding_dimension"], 512)
        self.assertEqual(set(owner.config["llama_cpp"]["models"]), {"foreground", "preprocessing"})
        self.assertEqual(owner.events.count("claim"), 1)
        self.assertEqual(owner.events.count("embed"), 80)
        self.assertEqual(owner.events[-1], "parent_release")

    def test_projected_candidate_refuses_busy_resident_foreign_or_invalid_incumbent(self):
        for mode in ("projected_busy", "projected_resident", "projected_foreign", "projected_partial_target",
                     "projected_conflict", "projected_claim_denied"):
            with self.subTest(mode=mode):
                result, owner, usage = self.measured_case(mode)
                self.assertFalse(result["success"])
                self.assertNotIn("construct", owner.events)
                self.assertNotIn("embed", owner.events)
                self.assertEqual(usage["physical_calls"], 0)
                self.assertNotIn("claim", owner.events)
        result, owner, usage = self.measured_case("projected_config_drift")
        self.assertFalse(result["success"])
        self.assertNotIn("construct", owner.events)
        self.assertEqual(usage["physical_calls"], 0)
        self.assertEqual(owner.events, ["claim", "parent_release"])

class NomicProjectedReservationTests(unittest.TestCase):
    def test_real_exclusive_reservation_guard_and_cas_reuse(self):
        import hashlib
        from local_ai_hub import external_gpu_reservation as reservation, opencode_priority, trained_models
        from local_ai_hub import gpu_sharing
        from local_ai_hub.nomic_retrieval_config import nomic_cuda_measurement_owner_config
        from local_ai_hub.state_paths import configured_state_dir

        owner = object.__new__(em.EmbeddingModel)
        owner.model_name = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
        owner.backend, owner.device = "sentence-transformers", "cuda:0"
        owner.active_backend, owner.active_device = owner.backend, owner.device
        owner.config = {"server": {"state_dir": r"C:\virtual\state"}, "models": {
            "embedding": owner.model_name, "embedding_backend": owner.backend, "embedding_device": owner.device,
            "embedding_revision": trained_models.TRAINED_BGE_REVISION,
            "embedding_sha256": trained_models.TRAINED_BGE_WEIGHT_SHA256}, "llama_cpp": {"models": {}}}
        owner._nomic_candidate_active = True
        owner._nomic_candidate_hold = False
        owner._nomic_candidate_owner = owner._model = owner._snapshot_pin = None
        owner._execution_local = threading.local()
        owner._gpu_reservation_path = configured_state_dir(owner.config, create=False) / "external-gpu-reservation"
        target = (r"C:\virtual\nomic", "http://127.0.0.1:18776")
        projected = nomic_cuda_measurement_owner_config(owner.config, model_dir=target[0], url=target[1])
        events = []
        digest = hashlib.sha256(b"a" * 32).hexdigest()
        class Reserve:
            def reserve(self, token, **kw):
                events.append(("reserve", token, kw["owner_vram_budget_bytes"]))
                return {"generation": GEN}
            def renew(self, token, generation, *, state):
                events.append(("renew", token, generation, state))
                return True
        owner._gpu_reservation_store = Reserve()
        with (patch.object(opencode_priority, "opencode_has_priority", lambda: False),
              patch.object(gpu_sharing, "ordinary_cuda_route_matches", lambda *_: True),
              patch.object(reservation, "conservative_gpu_capacity_budget_bytes", lambda: 4 * 1024**3),
              patch.object(os, "urandom", lambda n: b"a"*n)):
            self.assertIs(owner._claim_embedding_gpu(exclusive_only=True), False)
            self.assertEqual(events, [])
            self.assertEqual(owner._claim_nomic_measurement_gpu(projected, target), (digest, GEN))
            self.assertEqual(events, [("reserve", digest, 4*1024**3), ("renew", digest, GEN, "active")])
            events.clear()
            for field, value in (("_model", object()), ("_snapshot_pin", object()),
                                 ("_nomic_candidate_active", False), ("_nomic_candidate_hold", True),
                                 ("_nomic_candidate_owner", object())):
                with patch.object(owner, field, value):
                    self.assertIs(owner._claim_nomic_measurement_gpu(projected, target), False)
            self.assertIs(owner._claim_nomic_measurement_gpu(projected, ()), False)
            with patch.dict(owner.config["models"], {"embedding":"foreign"}):
                self.assertIs(owner._claim_nomic_measurement_gpu(projected, target), False)
            self.assertIs(owner._claim_nomic_measurement_gpu({**projected, "server": {"state_dir": "foreign"}}, target), False)
            with patch.object(opencode_priority, "opencode_has_priority", lambda: True):
                self.assertIs(owner._claim_nomic_measurement_gpu(projected, target), False)
            self.assertEqual(events, [])

class NomicHeldoutCandidateTests(unittest.TestCase):
    def dataset_raw(self):
        documents = [
            {"document_id": f"d-{language}-{index}",
             "text": f"dokument {index}" if language == "cs" else f"document {index}",
             "language": language}
            for language in ("cs", "en") for index in range(20)
        ]
        cases = [
            {"case_id": f"q-{language}-{index}",
             "text": f"dotaz {index}" if language == "cs" else f"query {index}",
             "language": language, "relevant_document_ids": [f"d-{language}-{index}"],
             "judged_negative_document_ids": [row["document_id"] for row in documents
                                               if row["document_id"] != f"d-{language}-{index}"]}
            for language in ("cs", "en") for index in range(20)
        ]
        return json.dumps({"schema":"embedding_retrieval_dataset.v1", "held_out":True,
            "operator_id":"operator-1", "dataset_role":"holdout", "label_scope":"document",
            "documents":documents, "cases":cases}, separators=(",", ":")).encode()

    def test_cpu_holdout_rejects_invalid_attestation_before_owner_admission(self):
        from local_ai_hub import service_repository as repository
        service = object.__new__(repository.ServiceRepositoryMixin)
        calls = []
        service.config = {}
        service.probe_nomic_embedding_runtime_candidate = lambda *args, **kwargs: calls.append(args)
        with rb.execution_budget_scope(budget(calls=80, tokens=65536)):
            result = service.evaluate_nomic_embedding_candidate_holdout(
                self.dataset_raw(), expected_device="cpu", run_id="d" * 32,
                approved_runtime_manifest_sha256="0" * 64, runtime_manifest_raw=b"",
                heldout_attestation={}, valid_until="")
        self.assertFalse(result["success"])
        self.assertTrue(result["operation_not_started"])
        self.assertEqual(result["error_code"], "nomic_holdout_dataset_or_attestation_invalid")
        self.assertEqual(calls, [])
        self.assertTrue(result["candidate_only"])
        self.assertFalse(result["production_authorized"])

    def test_unavailable_holdout_device_is_rejected_before_owner_admission(self):
        from local_ai_hub import service_repository as repository
        service = object.__new__(repository.ServiceRepositoryMixin)
        service.config = {}
        with rb.execution_budget_scope(budget(calls=80, tokens=65536)):
            result = service.evaluate_nomic_embedding_candidate_holdout(
                self.dataset_raw(), expected_device="cuda:9", run_id="e" * 32,
                approved_runtime_manifest_sha256="0" * 64, runtime_manifest_raw=b"",
                heldout_attestation={}, valid_until="")
        self.assertFalse(result["success"])
        self.assertTrue(result["operation_not_started"])
        self.assertFalse(result.get("outcome_unknown", False))
        self.assertTrue(result["terminal"])

    def test_cpu_heldout_runner_forwards_one_candidate_only_workload_to_registered_owner(self):
        import hashlib
        from datetime import datetime, timedelta, timezone
        from local_ai_hub.nomic_candidate_measurements import NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA

        now = datetime.now(timezone.utc)
        expiry = now + timedelta(minutes=10)
        dataset = "d" * 64
        requests = [{"request_id": f"{ordinal:064x}", "role": role, "language": language,
                     "text": f"{role} {language} heldout {ordinal}"}
                    for ordinal, (role, language) in enumerate(
                        (role, language) for role in ("document", "query")
                        for language in ("cs", "en") for _ in range(20))]
        attestation = {"schema":"nomic_operator_heldout_attestation.v1", "operator_id":"operator-1",
                       "dataset_sha256":dataset, "held_out_confirmed":True,
                       "label_provenance":"operator-reviewed records", "attested_at":now.isoformat(),
                       "valid_until":expiry.isoformat()}
        raw_manifest = b"pinned manifest bytes"
        raw_manifest_sha = hashlib.sha256(raw_manifest).hexdigest()
        runtime = {"schema":"hub-nomic-cpu-runtime-receipt/1", "receipt_id":"receipt-1",
                   "runtime_manifest_sha256":raw_manifest_sha,
                   "runtime_roster_sha256":NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                   "runtime_fingerprint":"f" * 64, "cleanup_confirmed":True}
        terminal = {"schema":"nomic_cpu_heldout_terminal.v2", "run_id":"cpu-heldout",
                    "dataset_sha256":dataset, "cpu_runtime_receipt":runtime,
                    "runtime_manifest_sha256":raw_manifest_sha,
                    "runtime_roster_sha256":NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                    "runtime_fingerprint":"f" * 64,
                    "candidate_only":True, "production_authorized":False,
                    "qualification_receipt_issued":False, "activation_allowed":False}
        vector_rows = [{"request_id":row["request_id"], "role":row["role"],
                        "language":row["language"], "embedding":[1.0] * 256} for row in requests]
        calls = []

        def fake_owner(*args, **kwargs):
            calls.append((args, kwargs))
            return {"success":True, "owner_receipt":runtime, "cpu_terminal_receipt":terminal,
                    "rankings_vectors":vector_rows}

        with patch.object(c, "_run_owned_nomic", fake_owner):
            result = c.run_nomic_cpu_heldout_candidate(
                object(), approved_runtime_manifest_sha256=raw_manifest_sha,
                runtime_manifest_raw=raw_manifest, heldout_attestation=attestation,
                dataset_sha256=dataset, requests=requests, run_id="cpu-heldout",
                valid_until=expiry.isoformat(), priority=3, wait_timeout_seconds=120,
                cancel_event=None, measurement_model_dir="unused", measurement_url="unused")

        self.assertTrue(result["success"])
        self.assertFalse(result["production_authorized"])
        self.assertFalse(result["metadata"]["cpu_terminal_receipt"]["activation_allowed"])
        self.assertEqual(len(result["rankings_vectors"]), 80)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1]["expected_device"], "cpu")
        self.assertTrue(calls[0][1]["runtime_candidate_only"])
        workload = calls[0][1]["cpu_heldout_workload"]
        self.assertNotEqual(raw_manifest_sha, NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA)
        self.assertEqual(workload["approved_runtime_manifest_sha256"], raw_manifest_sha)
        self.assertEqual(workload["runtime_manifest_raw_sha256"], raw_manifest_sha)
        self.assertEqual(len(workload["requests"]), 80)

    def test_cpu_heldout_runner_rejects_unpinned_runtime_bytes_before_owner_admission(self):
        from datetime import datetime, timedelta, timezone
        from types import SimpleNamespace
        from local_ai_hub.nomic_candidate_measurements import NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA

        now = datetime.now(timezone.utc)
        expiry = now + timedelta(minutes=10)
        dataset = "e" * 64
        requests = [{"request_id": f"{ordinal:064x}", "role": role, "language": language,
                     "text": f"{role} {language} heldout {ordinal}"}
                    for ordinal, (role, language) in enumerate(
                        (role, language) for role in ("document", "query")
                        for language in ("cs", "en") for _ in range(20))]
        attestation = {"schema":"nomic_operator_heldout_attestation.v1", "operator_id":"operator-1",
                       "dataset_sha256":dataset, "held_out_confirmed":True,
                       "label_provenance":"operator-reviewed records", "attested_at":now.isoformat(),
                       "valid_until":expiry.isoformat()}
        called = []
        with patch.object(c, "_run_owned_nomic", lambda *a, **k: called.append(True)):
            result = c.run_nomic_cpu_heldout_candidate(
                SimpleNamespace(), approved_runtime_manifest_sha256=NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                runtime_manifest_raw=b"not the pinned manifest", heldout_attestation=attestation,
                dataset_sha256=dataset, requests=requests, run_id="cpu-heldout",
                valid_until=expiry.isoformat(), priority=3, wait_timeout_seconds=120,
                cancel_event=None, measurement_model_dir="unused", measurement_url="unused")
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "nomic_cpu_runtime_manifest_unavailable")
        self.assertEqual(called, [])

    def test_cpu_heldout_uses_one_retained_fake_owner_and_samples_before_close(self):
        self._exercise_cpu_heldout(duplicate_inputs=False)

    def test_cpu_heldout_invalid_receipt_after_dispatch_reports_started(self):
        self._exercise_cpu_heldout(duplicate_inputs=True)

    def test_cpu_heldout_startup_failure_distinguishes_session_from_dispatch(self):
        for cleanup in (True, False):
            with self.subTest(cleanup=cleanup):
                self._exercise_cpu_heldout(duplicate_inputs=False, startup_cleanup=cleanup)

    def _exercise_cpu_heldout(self, *, duplicate_inputs, startup_cleanup=None):
        from contextlib import contextmanager, nullcontext
        from datetime import datetime, timedelta, timezone
        from local_ai_hub.nomic_candidate_measurements import (
            NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA, nomic_cpu_capability_fingerprint)

        embedder = VirtualEmbedder()
        embedder.backend, embedder.device = "llama_cpp", "cpu"
        embedder._cpu_gate = CooperativePriorityGate()
        embedder._nomic_cpu_scheduler = object()
        embedder._nomic_candidate_active = False
        embedder._nomic_candidate_hold = False
        embedder._nomic_candidate_owner = None
        runtime_fingerprint, host_fingerprint, engine_sha = "a" * 64, "b" * 64, "c" * 64
        capabilities = {"arch":"amd64", "isa_features":["avx2", "fma"], "logical_cores":16,
                        "physical_ram_bytes":32 * 1024**3,
                        "runtime_manifest_sha256":NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                        "model_sha256":DIGEST}
        capability_sha = nomic_cpu_capability_fingerprint(capabilities)
        runtime = {"runtime_fingerprint":runtime_fingerprint,
                   "runtime_manifest_sha256":NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                   "runtime_roster_sha256":NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                   "host_fingerprint":host_fingerprint, "engine_sha256":engine_sha,
                   "cpu_capabilities":capabilities, "cpu_capabilities_sha256":capability_sha}

        class Lease:
            generation = "2" * 32
            lease_id = "c" * 32
            def __init__(self): self.lost = threading.Event()
            def current(self): return not self.lost.is_set()
            def release(self, cleanup_confirmed=True): self.lost.set(); return True
        lease = Lease()
        owner_receipt = {"schema":"hub-nomic-cpu-runtime-receipt/1", "receipt_id":"r" * 32,
            "model_digest":DIGEST, "backend":"llama_cpp", "device":"cpu",
            "runtime_manifest_sha256":NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
            "runtime_roster_sha256":NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
            "runtime_fingerprint":runtime_fingerprint, "host_fingerprint":host_fingerprint,
            "engine_sha256":engine_sha, "owner_pid":42, "process_generation":lease.generation,
            "launch_receipt_id":"l" * 32, "capacity_lease_receipt_id":lease.lease_id,
            "cpu_capabilities_sha256":capability_sha, "cleanup_receipt_id":"z" * 32,
            "cleanup_confirmed":True}
        receipt = {"device":"cpu", "model_digest":DIGEST,
                   "embedding_execution_protocol":native.NOMIC_OWNED_EXECUTION_PROTOCOL,
                   "build_info":"cpu-fixture"}
        events = []

        class CpuOwner:
            def __init__(self, _config, active_lease):
                self.lease = active_lease
                self._capacity_lease = {"launch_id":owner_receipt["launch_receipt_id"]}
                self._owned_job = 123
                self._job_closed = False
                self._marker_cleaned = False
                self._receipt = receipt
                self.cpu_runtime_receipt = None
                self.embed_count = 0
            @contextmanager
            def admitted_session(self, _deadline, _stop):
                events.append("session_open")
                self._owner_identity = (42, 123.0)
                if startup_cleanup is not None:
                    if startup_cleanup:
                        self._job_closed = self._marker_cleaned = True
                        self.lease.lost.set()
                    raise RuntimeError("CPU server failed before readiness")
                try:
                    yield self
                finally:
                    if events[-1] != "memory_snapshot":
                        events.append("snapshot_missing_before_close")
                    self._job_closed = self._marker_cleaned = True
                    self.cpu_runtime_receipt = owner_receipt
                    self.lease.lost.set()
                    events.append("session_closed")
            def process_identity(self): return (42, 123.0)
            def embed(self, texts, *, query, deadline, should_stop):
                self.embed_count += 1
                events.append("embed")
                return {"success":True, **receipt, "embedding_backend":"llama_cpp",
                        "embedding_device":"cpu", "embeddings":[[1.0] + [0.0] * 255]}
            def cpu_heldout_memory_snapshot(self, _deadline, _stop):
                events.append("memory_snapshot")
                return {"process_identity":(42, 123.0), "preclose_peak_rss_bytes":123456,
                        "retained_job_peak_bytes":234567}

        section = {"model_dir":"C:\\AI\\models", "runtime_fingerprint":runtime_fingerprint}
        projected = {"llama_cpp":{"models":{MODEL:{}}}, "nomic_cpu_retrieval":section}
        embedder.config["nomic_cpu_retrieval"] = dict(section)
        requests = [{"request_id":f"{index:064x}", "role":role, "language":language,
                     "text":f"{role} {language} heldout {index}"}
                    for index, (role, language) in enumerate(
                        (role, language) for role in ("document", "query")
                        for language in ("cs", "en") for _ in range(20))]
        started = datetime.now(timezone.utc)
        workload = {"run_id":"cpu-fake", "dataset_sha256":"d" * 64,
            "valid_until":(started + timedelta(minutes=10)).isoformat(),
            "started_at":started.isoformat(),
            "approved_runtime_manifest_sha256":NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
            "runtime_manifest_raw_sha256":NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA, "requests":requests}
        with (patch.object(native.NomicCpuCapacityLease, "acquire", return_value=lease),
              patch.object(native, "NomicManagedOwner", CpuOwner),
              patch.object(native, "observe_nomic_cpu_runtime", return_value=runtime),
              patch.object(native, "nomic_cpu_runtime_files_current", return_value=True),
              patch("local_ai_hub.nomic_retrieval_config.nomic_cpu_owner_config", return_value=projected),
              patch.object(c, "managed_nomic_preset", return_value=SimpleNamespace(alias="nomic-fixture")),
              (patch("local_ai_hub.nomic_candidate_observer.candidate_input_digest", return_value="1" * 64)
               if duplicate_inputs else nullcontext()),
              patch.object(c, "validate_managed_nomic_space"), patch.object(c.os, "stat", return_value=SimpleNamespace(st_size=1)),
              patch("local_ai_hub.auxiliary_execution.auxiliary_preflight"),
              patch("local_ai_hub.auxiliary_execution.admit_auxiliary"),
              patch("local_ai_hub.auxiliary_execution.auxiliary_call")):
            with rb.execution_budget_scope(budget(calls=80, tokens=40960)):
                result = c._run_owned_nomic(
                    embedder, [requests[0]["text"]], expected_model_digest=DIGEST,
                    expected_backend="llama_cpp", expected_device="cpu", query=False,
                    priority=3, wait_timeout_seconds=120, cancel_event=None,
                    language="cs", runtime_candidate_only=True, cpu_heldout_workload=workload)

        if startup_cleanup is not None:
            self.assertFalse(result["success"])
            self.assertIn("session_open", events)
            self.assertNotIn("embed", events)
            self.assertFalse(result.get("operation_not_started"))
            self.assertEqual(embedder._nomic_candidate_hold, not startup_cleanup)
            if startup_cleanup:
                self.assertTrue(result["request_not_sent"])
                self.assertTrue(result["terminal"])
                self.assertTrue(result["cleanup_confirmed"])
            else:
                self.assertFalse(result.get("request_not_sent"))
                self.assertTrue(result["outcome_unknown"])
                self.assertTrue(result["cleanup_unconfirmed"])
            return
        if duplicate_inputs:
            self.assertFalse(result["success"])
            self.assertEqual(result["error_code"], "nomic_cpu_heldout_measurement_unavailable")
            self.assertFalse(result.get("operation_not_started"))
            self.assertFalse(result.get("request_not_sent"))
            self.assertTrue(result["cleanup_confirmed"])
            self.assertTrue(result["terminal"])
            self.assertNotIn("rankings_vectors", result)
            self.assertEqual(events.count("embed"), 80)
            self.assertEqual(events[-2:], ["memory_snapshot", "session_closed"])
            return
        self.assertTrue(result["success"], (result, events))
        self.assertEqual(len(result["rankings_vectors"]), 80)
        self.assertEqual(result["cpu_terminal_receipt"]["request_count"], 80)
        self.assertEqual(events.count("session_open"), 1)
        self.assertEqual(events.count("embed"), 80)
        self.assertEqual(events[-2:], ["memory_snapshot", "session_closed"])
        self.assertFalse(result["production_authorized"])
        self.assertFalse(result["cpu_terminal_receipt"]["activation_allowed"])


class NomicCpuEgressReceiptTests(unittest.TestCase):
    def test_cpu_egress_accepts_and_revalidates_exact_terminal_bundle(self):
        import copy
        from datetime import datetime, timedelta, timezone
        from local_ai_hub.http_admin import _valid_nomic_cpu_candidate_receipts
        from local_ai_hub.nomic_candidate_measurements import (
            PEAK_BASIS, canonical_digest, cpu_heldout_owner_identity,
            cpu_heldout_terminal_receipt, nomic_cpu_capability_fingerprint,
        )
        from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
        from local_ai_hub.nomic_retrieval_config import (
            NOMIC_CPU_PROFILE, NOMIC_CPU_RECEIPT_SCHEMA, NOMIC_CPU_RUNTIME_ROSTER_SHA,
            nomic_cpu_runtime_fingerprint, nomic_input_protocol_id,
        )

        dataset_sha = "6" * 64
        raw_manifest_sha = "7" * 64
        host = "4" * 64
        engine_sha = "1" * 64
        modules = [{"filename": "llama.dll", "sha256": "8" * 64}]
        closure_sha = canonical_digest(modules)
        caps = {"arch": "amd64", "isa_features": ["avx2", "bmi2", "fma"],
                "logical_cores": 16, "physical_ram_bytes": 32 * (1024 ** 3),
                "runtime_manifest_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA,
                "model_sha256": NOMIC_Q5_SHA256}
        caps_sha = nomic_cpu_capability_fingerprint(caps, host_fingerprint=host)
        runtime_fingerprint = nomic_cpu_runtime_fingerprint(
            engine_sha, "b1384000", closure_sha, raw_manifest_sha)
        runtime = {
            "schema": NOMIC_CPU_RECEIPT_SCHEMA, "receipt_id": "runtime-1",
            "model_digest": NOMIC_Q5_SHA256, "engine_sha256": engine_sha, "build": "b1384000",
            "loaded_modules": modules, "runtime_closure_sha256": closure_sha,
            "runtime_manifest_sha256": raw_manifest_sha,
            "runtime_roster_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA,
            "runtime_fingerprint": runtime_fingerprint, "host_fingerprint": host,
            "cpu_capabilities_sha256": caps_sha, "owner_pid": 42,
            "process_generation": "5" * 32, "launch_receipt_id": "launch-1",
            "capacity_lease_receipt_id": "lease-1", "cleanup_receipt_id": "cleanup-1",
            "backend": "llama_cpp", "device": "cpu", "profile": NOMIC_CPU_PROFILE,
            "dimension": 256, "normalized": True, "input_protocol": nomic_input_protocol_id(256),
            "owner_started": True, "cleanup_confirmed": True,
        }
        owner_sha = cpu_heldout_owner_identity(runtime, (42, 123.0))
        rows = []
        for role in ("query", "document"):
            for language in ("cs", "en"):
                for _ in range(20):
                    index = len(rows)
                    start = 2_000_000 + index * 2_000_000
                    latency = 0.0 if index == 0 else 1.0
                    rows.append({
                        "request_id": f"{index + 1:064x}", "role": role, "language": language,
                        "input_sha256": f"{index + 101:064x}", "started_ns": start,
                        "completed_ns": start + int(latency * 1_000_000), "latency_ms": latency,
                        "owner_identity_sha256": owner_sha, "result_verified": True,
                    })
        measured_at = datetime.now(timezone.utc)
        valid_until = measured_at + timedelta(minutes=10)
        terminal = cpu_heldout_terminal_receipt(
            run_id="a" * 32, dataset_sha256=dataset_sha, runtime_receipt=runtime,
            process_identity=(42, 123.0), cpu_capabilities=caps,
            cpu_capabilities_sha256=caps_sha, measured_at=measured_at.isoformat(),
            valid_until=valid_until.isoformat(), now=measured_at.isoformat(),
            request_rows=rows, preclose_peak_rss_bytes=900_000_000,
            retained_job_peak_bytes=950_000_000, cold_started_ns=0,
            ready_ns=1, terminal_ns=200_000_000)
        public = [{
            "request_id": row["request_id"], "input_sha256": row["input_sha256"],
            "role": row["role"], "language": row["language"], "latency_ms": row["latency_ms"],
            "owner_identity_sha256": owner_sha, "runtime_fingerprint": runtime_fingerprint,
            "cleanup_confirmed": True, "cleanup_receipt_id": "cleanup-1",
        } for row in rows]
        result = {
            "success": True, "dataset_sha256": dataset_sha, "host_fingerprint": host,
            "runtime_fingerprint": runtime_fingerprint, "model_digest": NOMIC_Q5_SHA256,
            "backend": "llama_cpp", "device": "cpu", "candidate_only": True,
            "production_authorized": False, "qualification_receipt_issued": False,
            "activation_allowed": False, "cleanup_confirmed": True, "requests": public,
            "candidate_measurement": {
                "runtime_manifest_sha256": raw_manifest_sha,
                "runtime_roster_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA,
                "cpu_runtime_receipt": runtime, "cpu_terminal_receipt": terminal,
                "terminal_sha256": terminal["terminal_sha256"],
                "owner_identity_sha256": owner_sha, "cpu_capabilities_sha256": caps_sha,
                "peak_memory_bytes": terminal["retained_job_peak_bytes"],
                "peak_memory_basis": PEAK_BASIS,
                "preclose_peak_rss_bytes": terminal["preclose_peak_rss_bytes"],
                "cold_load_ms": (terminal["ready_ns"] - terminal["cold_started_ns"]) / 1e6,
                "operator_attestation_sha256": "a" * 64,
                "provenance_status": "unverified_operator_assertion",
            },
        }
        expected = {"expected_dataset_sha256": dataset_sha,
                    "expected_manifest_sha256": raw_manifest_sha,
                    "expected_run_id": "a" * 32, "expected_count": 80}
        self.assertTrue(_valid_nomic_cpu_candidate_receipts(result, **expected))

        tampered = copy.deepcopy(result)
        tampered["candidate_measurement"]["runtime_roster_sha256"] = raw_manifest_sha
        self.assertFalse(_valid_nomic_cpu_candidate_receipts(tampered, **expected))
        tampered = copy.deepcopy(result)
        tampered["candidate_measurement"]["cpu_terminal_receipt"]["owner_process_created"] = 124.0
        self.assertFalse(_valid_nomic_cpu_candidate_receipts(tampered, **expected))
        tampered = copy.deepcopy(result)
        tampered["requests"][0]["latency_ms"] = 4.0
        self.assertFalse(_valid_nomic_cpu_candidate_receipts(tampered, **expected))

        for section, key, value in (
            ("terminal", "request_count", 80.0),
            ("terminal", "cpu_runtime_receipt", {**runtime, "owner_pid": 42.0}),
            ("public", "latency_ms", False),
            ("public", "text", "synthetic input"),
            ("measurement", "preclose_peak_rss_bytes", 900_000_000.0),
            ("measurement", "cold_load_ms", -0.0001),
            ("result", "fallback", True),
        ):
            with self.subTest(section=section, key=key):
                altered = copy.deepcopy(result)
                measurement = altered["candidate_measurement"]
                fields = {"terminal": measurement["cpu_terminal_receipt"],
                          "public": altered["requests"][0], "measurement": measurement, "result": altered}
                fields[section][key] = value
                self.assertFalse(_valid_nomic_cpu_candidate_receipts(altered, **expected))


class NomicMeasurementAdminTests(unittest.TestCase):
    def admin_case(self, mode="ok", *, alter_holdout=None):
        import base64
        import hashlib
        from datetime import datetime, timedelta, timezone
        from local_ai_hub import http_server, nomic_candidate_measurements as adapter
        from local_ai_hub import nomic_candidate_workload as w
        from local_ai_hub.auxiliary_execution import auxiliary_call
        from local_ai_hub.http_admin import HTTPAdminMixin
        raw = b"x"*5149
        digest = hashlib.sha256(raw).hexdigest()
        run_id = "a"*32
        valid_until = (datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat()
        payload = {"action": "measure_nomic_cuda_candidate", "model": MODEL, "confirm": True,
                   "approved_manifest_sha256": w.SYNTHETIC_MANIFEST_SHA,
                   "runtime_manifest_b64": base64.b64encode(raw).decode("ascii"),
                   "run_id": run_id, "valid_until": valid_until}
        from tests.test_nomic_holdout_adapter import _holdout_bytes
        holdout_raw = _holdout_bytes()
        session = {}
        if mode in ("holdout", "holdout_path", "holdout_digest"):
            payload = {"action":"evaluate_nomic_holdout_candidate", "model":MODEL, "confirm":True,
                "device":"cuda:0", "dataset_path":r"C:\AI\benchmarks\heldout.json",
                "dataset_sha256":hashlib.sha256(holdout_raw).hexdigest(),
                "approved_manifest_sha256":digest,
                "runtime_manifest_b64":base64.b64encode(raw).decode("ascii"),
                "heldout_attestation":{"schema":"nomic_operator_heldout_attestation.v1",
                    "operator_id":"operator-1", "dataset_sha256":hashlib.sha256(holdout_raw).hexdigest(),
                    "held_out_confirmed":True,"label_provenance":"reviewed source records",
                    "attested_at":datetime.now(timezone.utc).isoformat(),"valid_until":valid_until},
                "run_id":run_id, "valid_until":valid_until}
            if mode == "holdout_path": payload["dataset_path"] = r"C:\AI\models\heldout.json"
            if mode == "holdout_digest": payload["dataset_sha256"] = "0" * 64
        handler = SimpleNamespace(_authorization_actor="local", _loopback_client=lambda: True,
            headers={"X-LocalAI-Client":"desktop", "X-LocalAI-Cancel-On-Disconnect":"1", "X-LocalAI-Request-ID":run_id},
            _journal_request_id=run_id, _journal_finished=False, connection=object())
        if mode=="browser": handler.headers["Origin"]="http://127.0.0.1"
        if mode=="native_header": handler.headers.pop("X-LocalAI-Client")
        if mode=="disconnect_header": handler.headers.pop("X-LocalAI-Cancel-On-Disconnect")
        if mode=="foreign": handler._loopback_client=lambda: False
        if mode=="actor": handler._authorization_actor="unrecognized"
        if mode=="journal": handler._journal_finished=True
        if mode=="id": handler.headers["X-LocalAI-Request-ID"]="b"*32
        if mode=="confirm": payload["confirm"]=1
        if mode=="path": payload["model_dir"]=r"C:\other"
        if mode=="manifest": payload["runtime_manifest_b64"]=base64.b64encode(b"y"*5149).decode("ascii")
        if mode=="expiry": payload["valid_until"]=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat()
        if mode=="model": payload["model"]="another model"
        if mode in ("wire_float","wire_base64","wire_missing"):
            payload["measurement_encoding_format"] = "float" if mode == "wire_float" else "base64"
        if mode=="wire_invalid": payload["measurement_encoding_format"] = None
        events=[]
        class Jobs:
            def try_begin_exclusive_resource_release(self):
                if mode=="existing_release": return None
                events.append("begin");return "b"*32
            def register_resource_release_worker(self, token, worker):
                case.assertEqual(token,"b"*32)
                case.assertIs(worker,threading.current_thread())
                return mode!="register"
            def end_resource_release(self,token):
                events.append("end")
            def inference_actions_active(self): return mode=="active"
            def stats(self): return {"counts":{"running":0,"queued":1 if mode=="job_queue" else 0},"counts_truncated":mode=="unknown_jobs"}
        case=self
        def status():
            return {"inflight":1 if mode=="inflight" else 0,"queued":0,"pending_jobs_total":0,
                    "switching":False,"background_gpu_lease":False,"gpu_admission_state":"available",
                    "background_cpu":{"active_leases":0}}
        def measure(**kw):
            events.append("measure")
            case.assertEqual(kw["measurement_model_dir"],r"C:\AI\models\research\moe-20261222")
            case.assertEqual(kw["measurement_url"],"http://127.0.0.1:12675")
            case.assertEqual(kw["run_id"],run_id)
            case.assertEqual(kw["runtime_manifest_raw"],raw)
            case.assertEqual(kw["wait_timeout"],600.0)
            for i in range(80 if mode!="bad_usage" else 79):
                with auxiliary_call(model=MODEL,kind="embedding",input_tokens=512 if i<40 else 2048):
                    pass
            expected_wire = payload.get("measurement_encoding_format")
            case.assertEqual(kw.get("measurement_encoding_format"), expected_wire)
            return {"success":True,"candidate_only":True,"synthetic_only":True,
                    "production_authorized":False,"qualification_receipt_issued":False,
                    "activation_allowed":False,"cleanup_confirmed":True,
                    **({"wire_comparison":{"encoding_format":expected_wire,"requests":[{} for _ in range(80)]}}
                       if expected_wire is not None and mode != "wire_missing" else {})}
        def evaluate_holdout(raw_bytes, **kw):
            events.append("measure")
            case.assertEqual(raw_bytes, holdout_raw)
            case.assertEqual(kw["expected_device"], "cuda:0")
            case.assertEqual(kw["run_id"], run_id)
            case.assertEqual(kw["runtime_manifest_raw"], raw)
            case.assertEqual(kw["approved_runtime_manifest_sha256"], digest)
            for _ in range(80):
                with auxiliary_call(model=MODEL,kind="embedding",input_tokens=512):
                    pass
            import json
            from local_ai_hub.embedding_retrieval_eval import evaluate_retrieval_vectors
            dataset = json.loads(raw_bytes)
            expected = adapter.holdout_request_identities(dataset, run_id)
            scores = evaluate_retrieval_vectors(
                dataset["documents"], [[1.0] for _ in dataset["documents"]], dataset["cases"],
                {case["case_id"]: [1.0] for case in dataset["cases"]})
            requests = [{"request_id":key, "input_sha256":sha, "language":lang,
                         "role":role, "latency_ms":1.0,
                         "owner_identity_sha256":"a"*64, "runtime_fingerprint":"c"*64,
                         "cleanup_confirmed":True, "cleanup_receipt_id":None}
                        for key, (role, lang, sha) in expected.items()]
            report = {**scores, "success":True, "schema":"nomic_embedding_retrieval_candidate.v1",
                    "request_count":80, "requests":requests, "candidate_only":True,
                    "production_authorized":False, "qualification_receipt_issued":False,
                    "activation_allowed":False, "cleanup_confirmed":True,
                    "held_out_claimed_by_operator":True, "operator_id":"operator-1",
                    "dataset_sha256":hashlib.sha256(holdout_raw).hexdigest(),
                    "host_fingerprint":"f"*64, "runtime_fingerprint":"c"*64,
                    "total_elapsed_ms":40.0, "model_digest":DIGEST,
                    "backend":"llama_cpp", "device":"cuda:0",
                    "candidate_measurement":{"peak_memory_bytes":1024,
                        "peak_memory_basis":"retained_windows_job_peak_memory_used_bytes",
                        "cold_load_ms":10.0,"observation_sha256":"d"*64,
                        "owner_identity_sha256":"a"*64, "runtime_manifest_sha256":digest,
                        "cuda_session":{}, "terminal_sha256":"e"*64,
                        "operator_attestation_sha256":adapter.canonical_digest(kw["heldout_attestation"]),
                        "producer":dict.fromkeys(("source_sha256", "service_sha256", "evaluator_sha256"), "d"*64),
                        "provenance_status":"unverified_operator_assertion"}}
            session.update(report["candidate_measurement"], run_id=run_id,
                           dataset_sha256=report["dataset_sha256"], host_fingerprint=report["host_fingerprint"],
                           runtime_fingerprint=report["runtime_fingerprint"],
                           requests=[{**row, "item_count":1, "total_ms":1.0} for row in requests])
            if alter_holdout:
                alter_holdout(report)
            return report
        app = SimpleNamespace(recovery=object(),async_jobs=Jobs(),scheduler=SimpleNamespace(status=status),
                              services=SimpleNamespace(probe_nomic_embedding_measurement_workload=measure,
                                  evaluate_nomic_embedding_candidate_holdout=evaluate_holdout))
        registry=SimpleNamespace(active_count=lambda:1 if mode=="delegate" else 0)
        def invoke(reg, callback, body, *, connection):
            case.assertIs(reg,registry)
            case.assertIs(connection,handler.connection)
            cancel=threading.Event()
            if mode=="cancel":cancel.set()
            return callback(body,cancel_event=cancel)
        patches = [patch.object(http_server,"APP",app),patch.object(http_server,"_ACTIVE_DELEGATES",registry),
              patch.object(http_server,"_invoke_cancellable_request",invoke),
              patch.object(adapter,"RUNTIME_ROSTER_SHA",digest),patch.object(os,"name","nt"),
              patch.dict(os.environ,{"COMPUTERNAME":"AdamPC"})]
        if mode in ("holdout", "holdout_path", "holdout_digest"):
            class FixturePath:
                def __init__(self, value): self.value = str(value)
                def resolve(self, strict=False): return self
                def absolute(self): return self
                def is_absolute(self): return True
                def is_file(self): return True
                def is_relative_to(self, other): return self.value.startswith(other.value + "\\")
                def stat(self): return SimpleNamespace(st_size=len(holdout_raw))
                def open(self, mode):
                    case.assertEqual(mode, "rb")
                    return io.BytesIO(holdout_raw)
                def __eq__(self, other): return isinstance(other, FixturePath) and self.value == other.value
            patches.append(patch("pathlib.Path", FixturePath))
            patches.append(patch.object(adapter, "collect_candidate_session", return_value=session))
        with ExitStack() as stack:
            for item in patches: stack.enter_context(item)
            result=HTTPAdminMixin._handle_nomic_measurement_action(handler,payload)
        return result,events

    def test_local_admin_fixed_measurement_and_no_replayable_invalid_admission(self):
        result,events=self.admin_case()
        self.assertTrue(result["success"],result)
        self.assertEqual(events,["begin","measure","end"])
        self.assertEqual(result["measurement_budget_usage"]["physical_calls"],80)
        for mode in ("browser","native_header","disconnect_header","foreign","actor","journal","id",
                     "confirm","path","manifest","expiry","model","existing_release","register",
                     "active","job_queue","unknown_jobs","inflight","delegate","cancel"):
            with self.subTest(mode=mode):
                result,events=self.admin_case(mode)
                self.assertFalse(result["success"])
                self.assertNotIn("measure",events)
                if "begin" in events: self.assertEqual(events[-1],"end")
        for mode in ("wire_float", "wire_base64"):
            result, events = self.admin_case(mode)
            self.assertTrue(result["success"], result)
            self.assertEqual(events, ["begin","measure","end"])
        result,events=self.admin_case("wire_invalid")
        self.assertFalse(result["success"])
        self.assertNotIn("measure", events)
        result,events=self.admin_case("wire_missing")
        self.assertFalse(result["success"])
        self.assertTrue(result["outcome_unknown"])
        self.assertEqual(events, ["begin","measure","end"])
        result,events=self.admin_case("bad_usage")
        self.assertFalse(result["success"])
        self.assertTrue(result["outcome_unknown"])
        self.assertEqual(events,["begin","measure","end"])
        result,events=self.admin_case("holdout")
        self.assertTrue(result["success"],result)
        self.assertEqual(events,["begin","measure","end"])
        self.assertEqual(result["measurement_budget_usage"]["physical_calls"],80)
        for mode in ("holdout_path", "holdout_digest"):
            result,events=self.admin_case(mode)
            self.assertFalse(result["success"],result)
            self.assertNotIn("measure",events)

    def test_holdout_egress_rejects_mixed_or_private_evidence(self):
        for name, alter in {
            "raw input": lambda r: r["requests"][0].update(text="fixture-private"),
            "reordered": lambda r: r["requests"].reverse(),
            "mismatched latency": lambda r: r["requests"][0].update(latency_ms=1.5),
            "different run": lambda r: r.update(run_id="f" * 32),
            "fallback": lambda r: r.update(fallback=True),
            "partial": lambda r: r.update(partial=True),
            "wrong host": lambda r: r.update(host_fingerprint="e" * 64),
            "wrong observation": lambda r: r["candidate_measurement"].update(observation_sha256="b" * 64),
            "different operator": lambda r: r.update(operator_id="operator-2"),
            "wrong attestation": lambda r: r["candidate_measurement"].update(operator_attestation_sha256="b" * 64),
            "private measurement": lambda r: r["candidate_measurement"].update(text="fixture-private"),
            "private producer": lambda r: r["candidate_measurement"]["producer"].update(text="fixture-private"),
            "private failure": lambda r: r.update(success=False, metadata={"text": "fixture-private"}),
            "private vectors": lambda r: r.update(rankings_vectors=[[1.0]]),
            "unknown rank": lambda r: r["ranked_document_ids"]["q-cs-0"].append("fixture-private"),
            "partial ranks": lambda r: r["ranked_document_ids"]["q-cs-0"].pop(),
            "private scores": lambda r: r["retrieval_metrics"].update(text="fixture-private"),
            "changed rank": lambda r: r["ranked_document_ids"]["q-cs-0"].reverse(),
            "wrong language score": lambda r: r["retrieval_metrics_by_query_language"]["cs"].update(mrr=0.0),
            "missing score": lambda r: r.pop("retrieval_metrics"),
            "unlabelled score": lambda r: r.update(retrieval_metrics_by_query_content_type={}),
            "private success": lambda r: r.update(metadata={"text": "fixture-private"}),
            "partial success": lambda r: r.update(success=1),
        }.items():
            with self.subTest(case=name):
                result, events = self.admin_case("holdout", alter_holdout=alter)
                self.assertEqual(events, ["begin", "measure", "end"])
                self.assertIs(result.get("success"), False)
                self.assertIs(result.get("outcome_unknown"), True)
                self.assertNotIn("requests", result)
                self.assertNotIn("candidate_measurement", result)
                self.assertNotIn("fixture-private", str(result))

    def test_holdout_typed_failure_survives_egress(self):
        def fail(report):
            report.clear()
            report.update(success=False, error_code="nomic_holdout_candidate_cancelled",
                          terminal=True, cancelled=True, retryable=False,
                          candidate_only=True, production_authorized=False)

        result, events = self.admin_case("holdout", alter_holdout=fail)
        self.assertEqual(events, ["begin", "measure", "end"])
        self.assertEqual(result["error_code"], "nomic_holdout_candidate_cancelled")
        self.assertTrue(result["cancelled"])
        self.assertNotIn("requests", result)

    def test_holdout_failure_cannot_claim_live_authority_or_conflicting_cleanup(self):
        for changes in ({"activation_allowed": True}, {"production_authorized": True},
                        {"qualification_receipt_issued": True}, {"candidate_only": False},
                        {"cleanup_confirmed": True, "cleanup_unconfirmed": True},
                        {"terminal": True, "outcome_unknown": True}):
            def fail(report):
                report.clear()
                report.update(success=False, error_code="nomic_holdout_candidate_cancelled", **changes)

            with self.subTest(changes=changes):
                result, _ = self.admin_case("holdout", alter_holdout=fail)
                self.assertEqual(result["error_code"], "nomic_holdout_result_unconfirmed")
                self.assertIs(result["outcome_unknown"], True)
                self.assertIs(result["production_authorized"], False)
                self.assertNotIn("activation_allowed", result)

    def test_exclusive_resource_release_preserves_ordinary_reference_counts(self):
        from local_ai_hub.async_jobs import AsyncJobManager
        manager=object.__new__(AsyncJobManager)
        manager._shutdown=threading.Event()
        manager._mode_transition_lock=threading.RLock()
        manager._lock=threading.RLock()
        manager._resource_release_tokens=set()
        first=manager.try_begin_exclusive_resource_release()
        self.assertIn(first,manager._resource_release_tokens)
        self.assertIsNone(manager.try_begin_exclusive_resource_release())
        second=manager.begin_resource_release()
        self.assertIn(second,manager._resource_release_tokens)
        self.assertEqual(len(manager._resource_release_tokens),2)


def test_http_post_models_manage_dispatches_nomic_measurement_after_local_authorization(running_http_hub, monkeypatch):
    import http.client
    import json
    from urllib.parse import urlsplit
    from local_ai_hub import http_admin

    base_url, _app = running_http_hub
    received = []

    def record_dispatch(handler, body):
        received.append((handler._authorization_actor, handler.headers.get("X-LocalAI-Request-ID"), body))
        return {"success": True, "route_dispatch": True}

    monkeypatch.setattr(http_admin.HTTPAdminMixin, "_handle_nomic_measurement_action", record_dispatch)
    endpoint = urlsplit(base_url)
    for action, run_id in (("measure_nomic_cuda_candidate", "a" * 32),
                           ("evaluate_nomic_holdout_candidate", "b" * 32)):
        payload = {"action": action, "marker": "route-dispatch"}
        connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=10)
        try:
            connection.request(
                "POST",
                "/api/models/manage",
                body=json.dumps(payload),
                headers={
                    "Content-Type": "application/json",
                    "X-LocalAI-Client": "desktop",
                    "X-LocalAI-Cancel-On-Disconnect": "1",
                    "X-LocalAI-Request-ID": run_id,
                },
            )
            response = connection.getresponse()
            result = json.loads(response.read())
        finally:
            connection.close()
        assert response.status == 200
        assert result == {"success": True, "route_dispatch": True, "request_id": run_id}
    assert received == [("local", "a" * 32, {"action": "measure_nomic_cuda_candidate", "marker": "route-dispatch"}),
                        ("local", "b" * 32, {"action": "evaluate_nomic_holdout_candidate", "marker": "route-dispatch"})]
