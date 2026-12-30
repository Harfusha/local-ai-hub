"""Synthetic explicit Nomic runtime candidate; no model, HTTP, or state I/O."""
from contextlib import contextmanager, ExitStack
from types import SimpleNamespace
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
from local_ai_hub.priority_gate import CooperativePriorityGate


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
        receipt={"success":True,"model_digest":native.NOMIC_Q5_SHA256,
                 "engine_sha256":native.NOMIC_CUDA_ENGINE_SHA256,"build_info":native.NOMIC_CUDA_BUILD,
                 "embedding_backend":"llama_cpp","embedding_device":"cuda:0",
                 "cleanup_confirmed":True,"embeddings":[[0.0]*256]}
        with patch.object(c,"run_nomic_runtime_candidate",return_value=receipt):
            result=method(service,["fiction"],query=False)
        self.assertTrue(result["success"],result)
        self.assertRegex(result["embedding_space_id"], r"^[a-f0-9]{64}$")
        self.assertEqual(result["backend"],"llama_cpp")
        self.assertEqual(result["device"],"cuda:0")
        self.assertFalse(result["fallback"])
        self.assertEqual(len(result["embeddings"][0]), 256)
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
        self.assertTrue(result["success"], result)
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
            self.assertEqual(matrix.current_embedding_retrieval_route(cfg, operation="document")["model"], "bge")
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
