import time
from types import SimpleNamespace
import pytest
from local_ai_hub import trained_models as em, reranker_contracts as rr, gpu_monitor, opencode_priority
from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.reranker import Reranker
from local_ai_hub.external_gpu_reservation import ExternalGpuReservationStore


def configured(cls, store, candidate, active=None):
    m=cls.__new__(cls)
    m._gpu_reservation_store=store
    m.backend,m.device='auto','auto'
    m._model=object() if active else None
    m.active_backend,m.active_device=active or (None,None)
    m._candidate_specs=lambda **kw:list(candidate)
    if cls is EmbeddingModel:
        m.model_name='Harfusha/local-ai-hub-bge-small-en-v1-5-code'
        m.config={'models':{'embedding_revision':em.TRAINED_BGE_REVISION,'embedding_sha256':em.TRAINED_BGE_WEIGHT_SHA256}}
        m._st_candidates=None;m._st_candidate_index=-1
    else:
        m.model_name=rr.BGE_RERANKER
        m.config={'models':{'reranker_revision':rr.BGE_REVISION,'reranker_sha256':rr.BGE_WEIGHT_SHA256}}
        m._candidates=None;m._candidate_index=-1
        m._resident_cuda_storage=lambda:(0,None)
    return m

@pytest.fixture
def fake_gpu(tmp_path, monkeypatch):
    monkeypatch.setattr(opencode_priority,'opencode_has_priority',lambda:False)
    monkeypatch.setattr(gpu_monitor,'get_gpu_telemetry',lambda **kw:{'available':True,'timestamp':time.time(),'vram_total_mb':16384,'vram_available_mb':8192})
    monkeypatch.setattr(em,'local_trained_bge_weight_bytes',lambda:133_462_128)
    monkeypatch.setattr(rr,'local_bge_weight_bytes',lambda:2_271_071_852)
    return ExternalGpuReservationStore(tmp_path/'external-gpu-reservation')

@pytest.mark.parametrize('warm',[False,True])
def test_auto_exact_cuda_uses_two_shared_leases(fake_gpu,warm):
    e=configured(EmbeddingModel,fake_gpu,[('sentence-transformers','cuda'),('onnx-directml','DmlExecutionProvider'),('sentence-transformers','cpu')],('sentence-transformers','cuda:0') if warm else None)
    r=configured(Reranker,fake_gpu,[('torch','cuda:0'),('torch','cpu')],('torch','cuda') if warm else None)
    a,b=e._claim_embedding_gpu(),r._claim_gpu_reservation()
    assert isinstance(a,tuple) and a[0].startswith('capacity:')
    assert isinstance(b,tuple) and b[0].startswith('capacity:')
    state=fake_gpu.capacity_snapshot();assert state['reservation'] is None and len(state['leases'])==2
    assert e._release_embedding_gpu(a) and r._release_gpu_reservation(b)

def test_loaded_auto_cpu_does_not_claim_or_probe_gpu(tmp_path,monkeypatch):
    e=EmbeddingModel({'server':{'state_dir':str(tmp_path)},'models':{'embedding':'org/model','embedding_backend':'auto','embedding_device':'auto'},'cache':{'embeddings':False}})
    e._model,e.active_backend,e.active_device=object(),'sentence-transformers','cpu'
    monkeypatch.setattr(e,'_candidate_specs',lambda **kw:pytest.fail('resident CPU must not probe other routes'))
    monkeypatch.setattr(e,'_claim_embedding_gpu',lambda:pytest.fail('resident CPU must not reserve GPU'))
    monkeypatch.setattr(e,'_encode_uncached',lambda *a,**kw:{'success':True,'embeddings':[[1.0,2.0]]})
    assert e._encode_owned(['uncached'])['success'] is True

def test_auto_ordinary_does_not_join_foreign_exclusive(fake_gpu):
    foreign=fake_gpu.reserve('a'*64,owner='foreign:123:task',owner_vram_budget_bytes=16*1024**3)
    assert foreign is not None
    e=configured(EmbeddingModel,fake_gpu,[('sentence-transformers','cuda:0')])
    assert e._claim_embedding_gpu() is False
    assert fake_gpu.read()['generation']==foreign['generation']

def test_shared_lease_physical_route_fence(fake_gpu):
    from local_ai_hub.gpu_sharing import capacity_guard,ordinary_cuda_route_allowed
    e=configured(EmbeddingModel,fake_gpu,[('sentence-transformers','cuda'),('onnx-directml','DmlExecutionProvider')])
    claim=e._claim_embedding_gpu();assert isinstance(claim,tuple)
    with capacity_guard(fake_gpu,*claim) as lost:
        assert not lost.is_set()
        assert ordinary_cuda_route_allowed('embedding','sentence-transformers','cuda:0',True)
        assert ordinary_cuda_route_allowed('embedding','sentence-transformers','cpu',False)
        assert not ordinary_cuda_route_allowed('embedding','sentence-transformers','cuda:1',True)
        e._candidate_specs=lambda **kw:[('onnx-directml','DmlExecutionProvider')]
        assert e._load_candidate(0) is False # actual loader must refuse drift before construction
    assert ordinary_cuda_route_allowed('embedding','onnx-directml','DmlExecutionProvider',True)
    assert e._release_embedding_gpu(claim)
@pytest.mark.parametrize('cls,first',[(EmbeddingModel,('sentence-transformers','cuda:1')),(Reranker,('torch','cuda:1'))])
def test_other_device_keeps_existing_exclusive_policy(fake_gpu,cls,first):
    m=configured(cls,fake_gpu,[first])
    claim=m._claim_embedding_gpu() if cls is EmbeddingModel else m._claim_gpu_reservation()
    assert isinstance(claim,tuple) and not claim[0].startswith('capacity:')
    assert fake_gpu.capacity_snapshot()['leases']==[]
    assert m._release_embedding_gpu(claim) if cls is EmbeddingModel else m._release_gpu_reservation(claim)

def test_reranker_shared_lease_fences_drift(fake_gpu):
    from local_ai_hub.gpu_sharing import capacity_guard,ordinary_cuda_route_allowed
    r=configured(Reranker,fake_gpu,[('torch','cuda:0'),('onnx-directml','DmlExecutionProvider')])
    claim=r._claim_gpu_reservation();assert isinstance(claim,tuple)
    with capacity_guard(fake_gpu,*claim):
        r._candidate_specs=lambda:[('torch','cuda:1')]
        assert r._load_candidate(0) is False
        assert ordinary_cuda_route_allowed('reranker','torch','cpu',False)
        assert not ordinary_cuda_route_allowed('reranker','onnx-directml','DmlExecutionProvider',True)
    assert r._release_gpu_reservation(claim)

def test_auto_cpu_preflight_route_change_reenters_admission(tmp_path,monkeypatch):
    e=EmbeddingModel({'server':{'state_dir':str(tmp_path)},'models':{'embedding':'org/model','embedding_backend':'auto','embedding_device':'auto'},'cache':{'embeddings':False}})
    e._model,e.active_backend,e.active_device=object(),'sentence-transformers','cpu'
    monkeypatch.setattr(e,'_candidate_specs',lambda **kw:[('sentence-transformers','cuda')])
    original=e.flight_group.do
    def drift(key,fn,*args,**kw):
        if key.startswith('cpu-fallback:'):
            with e._encoder_lock:e.active_device='cuda'
        return original(key,fn,*args,**kw)
    monkeypatch.setattr(e.flight_group,'do',drift)
    monkeypatch.setattr(e,'_encode_uncached',lambda *a,**kw:pytest.fail('unadmitted GPU must not execute'))
    monkeypatch.setattr(e,'_claim_embedding_gpu',lambda:False)
    assert e._encode_owned(['uncached'])['error_code']=='gpu_reserved'
