from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from local_ai_hub import embedding_contracts, embeddings
from local_ai_hub.services import LocalAIServices


class FakeEncoder:
    def __init__(self, config):
        self.config = config
        self.model_name = config["models"]["embedding"]
        self.backend = config["models"]["embedding_backend"]
        self.device = config["models"]["embedding_device"]
        self._model = None
        self.calls = []
        self.closes = 0
        self.pending = 0
        self.close_ok = True
        self.override = {}
        self.flight_group = SimpleNamespace(stats=lambda: {"inflight": self.pending})

    def encode(self,texts,*,query=False,priority=3,**kwargs):
        self._model = object()
        self.calls.append((texts,query))
        models=self.config["models"]
        return dict({"success":True,"model":self.model_name,"backend":self.backend,"device":self.device,
                     "model_revision":models.get("embedding_revision"),"model_digest":models.get("embedding_digest"),
                     "embedding_dimension":384,"normalized":True,"embedding_space_id":"a"*64,
                     "degraded":False,"fallback":None,"embeddings":[[1.0]+[0.0]*383 for _ in texts]},
                    **self.override)

    def close(self,timeout_seconds=3.0):
        self.closes+=1
        if not self.close_ok:
            return False
        self._model=None
        return True

    def status(self):
        return {"model":self.model_name,"loaded":self._model is not None}

    def embedding_space_id(self):
        return "legacy-space"


@pytest.fixture
def service(tmp_path,monkeypatch):
    cfg={"server":{"state_dir":str(tmp_path)},"models":{"embedding":"BAAI/bge-small-en-v1.5",
         "embedding_backend":"openvino","embedding_device":"NPU.0","embedding_sha256":"b"*64,
         "allow_hf_downloads":True},"features":{"rag":True,"local_models":True},
         "openvino":{"cache_dir":str(tmp_path/"ov"),"cpu_fallback":True}}
    monkeypatch.setattr(embeddings,"EmbeddingModel",FakeEncoder)
    s=LocalAIServices.__new__(LocalAIServices)
    s.config=cfg
    s.embeddings=FakeEncoder(cfg)
    s.telemetry=object()
    s._initialize_embedding_routes()
    return s


def select(service):
    return service.structural_e5_embedding(backend="openvino",device="NPU.0")


def test_lazy_exact_route_preserves_default_and_serial_residency(service):
    assert "structural_e5" not in service.embedding_route_status()
    before=service.embed(["legacy"],query=True)
    assert before["model"]=="BAAI/bge-small-en-v1.5"
    legacy=service.embeddings
    e5=select(service)
    assert e5 is select(service) and e5._model is None and legacy._model is not None
    assert e5.config["server"]==service.config["server"]
    assert e5.config["models"]["embedding"]==embedding_contracts._E5_MODEL
    assert e5.config["models"]["embedding_revision"]==embedding_contracts._E5_REVISION
    assert e5.config["models"]["embedding_digest"]==embedding_contracts._E5_SOURCE_FILES["model.safetensors"][1]
    assert "embedding_sha256" not in e5.config["models"] and e5.config["models"]["allow_hf_downloads"] is False
    assert e5.config["openvino"]["cpu_fallback"] is False and service.config["openvino"]["cpu_fallback"] is True
    assert e5.telemetry is service.telemetry
    actual=service.embed(["structural"],query=False,_selected_embedder=e5)
    assert actual["success"] and actual["model"]==embedding_contracts._E5_MODEL
    assert legacy._model is None and e5._model is not None
    assert service.embedding_route_status()["structural_e5"]["loaded"] is True
    assert service.embed(["legacy again"],query=True)["model"]==legacy.model_name
    assert e5._model is None and legacy._model is not None
    assert service.embeddings is legacy and service.config["models"]["allow_hf_downloads"] is True


def test_foreign_selection_and_actual_wrong_route_fail_closed(service):
    e5=select(service)
    invalid=service.embed(["x"],_selected_embedder=FakeEncoder(e5.config))
    assert invalid["success"] is False and invalid["operation_not_started"]
    assert not e5.calls
    e5.override={"device":"cpu","degraded":True}
    result=service.embed(["x"],_selected_embedder=e5)
    assert result["success"] is False and "embeddings" not in result
    assert result["error_code"]=="embedding_route_identity_mismatch"
    assert len(e5.calls)==1


def test_route_handoff_waits_for_current_calls_and_native_drain(service):
    e5=select(service)
    legacy=service.embeddings
    entered=threading.Event()
    release=threading.Event()
    worker=threading.Thread(target=lambda:service._run_embedding_route(legacy,lambda:(entered.set(),release.wait(2),{"success":True})[-1]))
    worker.start()
    try:
        assert entered.wait(1)
        result=service.embed(["x"],_selected_embedder=e5)
        assert result["error_code"]=="embedding_route_busy"
        assert result["request_not_sent"] and not e5.calls
    finally:
        release.set();worker.join(2)
    legacy.pending=1
    assert service.embed(["x"],_selected_embedder=e5)["error_code"]=="embedding_route_busy"
    legacy.pending=0
    legacy.close_ok=False
    assert service.embed(["x"],_selected_embedder=e5)["error_code"]=="embedding_route_cleanup_unconfirmed"
    assert not e5.calls
    legacy.close_ok=True
    assert service.embed(["x"],_selected_embedder=e5)["success"]


def test_semantic_legacy_path_and_shutdown_share_route_gate(service):
    e5=select(service)
    service.embed(["x"],_selected_embedder=e5)
    from local_ai_hub.services import _LegacySemanticEmbedding
    adapter=_LegacySemanticEmbedding(service)
    assert adapter.embedding_space_id()=="legacy-space"
    assert adapter.encode(["legacy semantic"],query=True)["model"]==service.embeddings.model_name
    assert e5._model is None
    assert service.close_embedding_routes(timeout_seconds=2) is True
    assert service.embeddings._model is None and e5._model is None
    assert service.embed(["after close"])["operation_not_started"]


def test_selection_rejects_unqualified_auto_or_changed_route(service):
    with pytest.raises(ValueError):
        service.structural_e5_embedding(backend="openvino",device="auto")
    e5=select(service)
    with pytest.raises(ValueError):
        service.structural_e5_embedding(backend="openvino",device="GPU.0")
    assert select(service) is e5


def test_selected_bounded_route_and_no_handoff_for_invalid_request(service):
    e5=select(service)
    legacy=service.embeddings
    service.embed(["legacy"])
    result=service.embed(["bad"],query=True,_embedding_operation="document",_selected_embedder=e5)
    assert result["operation_not_started"] and legacy._model is not None and not e5.calls
    cancel=threading.Event()
    cancel.set()
    result=service.embed(["cancelled"],cancel_event=cancel,_selected_embedder=e5)
    assert result["operation_not_started"] and legacy._model is not None and not e5.calls
    assert service.embed(["empty"],wait_timeout=5,_selected_embedder=e5)["success"]
    assert e5._model is not None and legacy._model is None
    e5.config["models"]["embedding_digest"]="0"*64
    result=service.embed(["tampered"],_selected_embedder=e5)
    assert result["operation_not_started"] and result["error_code"]=="embedding_route_unowned"
    assert len(e5.calls)==1


def test_status_transition_and_shutdown_retry_do_not_claim_two_residents(service,monkeypatch):
    legacy=service.embeddings
    e5=select(service)
    service.embed(["legacy"])
    original=legacy.status
    def transition():
        old=original()
        service.embed(["new route"],_selected_embedder=e5)
        return old
    monkeypatch.setattr(legacy,"status",transition)
    status=service.embedding_route_status()
    assert status["active_embedding_route"] is None
    assert status["structural_e5"]["loaded"] is None
    assert status["structural_e5"]["reason"]=="route_transition"
    monkeypatch.setattr(legacy,"status",original)
    e5.close_ok=False
    assert not service.close_embedding_routes(timeout_seconds=2)
    closed=legacy.closes
    e5.close_ok=True
    assert service.close_embedding_routes(timeout_seconds=2)
    assert legacy.closes==closed and e5._model is None


def test_passive_metadata_never_creates_owner_or_waits_for_route_lock(service, monkeypatch):
    legacy = service.embeddings
    monkeypatch.setattr(embeddings, "EmbeddingModel", lambda *_a, **_kw: pytest.fail("unexpected owner"))
    config = service.structural_e5_metadata_config(backend="openvino", device="NPU.0")
    assert config["models"]["embedding"] == embedding_contracts._E5_MODEL
    assert service._structural_embedding_model is None
    assert service.embeddings is legacy and legacy._model is None

    result = []
    def observe():
        try:
            service.structural_e5_metadata_config(backend="openvino", device="NPU.0")
        except RuntimeError as exc:
            result.append(str(exc))

    with service._embedding_route_lock:
        worker = threading.Thread(target=observe)
        worker.start()
        worker.join(timeout=1)
        finished_without_unlock = not worker.is_alive()
    worker.join(timeout=2)
    assert finished_without_unlock
    assert result == ["structural embedding metadata busy"]
    assert service._structural_embedding_model is None


def test_unverified_tensor_backend_cannot_silently_admit(service):
    for backend,device in [("sentence-transformers","cuda"),("sentence-transformers","cpu"),("sentence-transformers","cuda:00"),("torch","cuda:0")]:
        with pytest.raises(ValueError,match="verified offline"):
            service.structural_e5_embedding(backend=backend,device=device)
    assert "structural_e5" not in service.embedding_route_status()


def test_exact_cuda_selected_requires_precision_receipt_and_same_owner_gate(service):
    legacy=service.embeddings
    assert service.embed(["legacy"])["success"]
    e5=service.structural_e5_embedding(backend="sentence-transformers",device="cuda:0")
    precision=embedding_contracts._E5_CUDA_PRECISION
    assert e5.config["models"]["embedding_precision_contract"]==precision
    assert e5.config["models"]["allow_hf_downloads"] is False and e5.config["cpu_retrieval"]["embedding_max_seq_length"]==512
    assert "embedding_precision_contract" not in legacy.config["models"]
    assert service.structural_e5_embedding(backend="sentence-transformers",device="CUDA:0") is e5
    with pytest.raises(ValueError):
        service.structural_e5_embedding(backend="openvino",device="NPU.0")
    failed=service.embed(["no precision proof"],_selected_embedder=e5)
    assert failed["error_code"]=="embedding_route_identity_mismatch" and "embeddings" not in failed
    assert legacy._model is None and e5._model is not None
    e5.override={"embedding_precision_contract":precision}
    assert service.embed(["qualified"],query=True,_selected_embedder=e5)["success"] is True
    e5.override={"embedding_precision_contract":precision,"device":"cuda:1"}
    assert service.embed(["foreign device"],_selected_embedder=e5)["error_code"]=="embedding_route_identity_mismatch"
    assert service.embed(["return to legacy"])["success"] and e5._model is None and legacy._model is not None
    e5.config["models"]["embedding_precision_contract"]="unverified"
    assert service.embed(["bad"],_selected_embedder=e5)["error_code"]=="embedding_route_unowned"


def test_app_status_and_existing_shutdown_phase_cover_optional_route(service,monkeypatch):
    from local_ai_hub.app_status import AppStatusMixin
    from test_audit_close_all_phases import _app_with_faulty_phase
    app,calls,_=_app_with_faulty_phase(monkeypatch,None)
    app.embeddings=service.embeddings
    service.close_lint_daemons=lambda: None
    service.close_context_warmup=lambda: None
    app.services=service
    e5=select(service)
    service.embed(["e5"],_selected_embedder=e5)
    status=AppStatusMixin._embedding_runtime_status(app)
    assert status["active_embedding_route"]=="structural_e5"
    assert status["model"]=="BAAI/bge-small-en-v1.5" and status["structural_e5"]["loaded"] is True
    e5.close_ok=False
    app.close(timeout=1)
    assert app.close_report["failed"]==["embeddings"]
    legacy_closes=service.embeddings.closes
    e5.close_ok=True
    app.close(timeout=1)
    assert app.close_report["success"] is True
    assert service.embeddings.closes==legacy_closes and e5._model is None
