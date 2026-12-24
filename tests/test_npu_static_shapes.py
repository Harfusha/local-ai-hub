from types import SimpleNamespace

import pytest

from local_ai_hub.npu_static_shapes import NpuStaticShape, exact_token_max, sequence_buckets_enabled


class FakeOV:
    def __init__(self):
        self.events = []
        self.request = None
        self.fail_compile = False

    def clear_requests(self):
        self.events.append("clear")
        self.request = None

    def reshape(self, batch, width):
        assert self.request is None
        self.events.append((batch, width))

    def compile(self):
        self.events.append("compile")
        if self.fail_compile:
            raise RuntimeError("compile failed")
        self.request = object()


def test_exact_short_shapes_are_sticky_until_release_and_never_cut_long_inputs():
    ov = FakeOV()
    shape = NpuStaticShape(ov, max_length=512, batch_size=1)
    assert shape.plan(128) == 128
    shape.ensure(128)
    shape.ensure(shape.plan(20))
    assert ov.events == ["clear", (1, 128), "compile"]
    assert shape.plan(129) == 512
    shape.ensure(512)
    assert shape.plan(20) == 512
    shape.ensure(512)
    assert ov.events == ["clear", (1, 128), "compile", "clear", (1, 512), "compile"]
    with pytest.raises(ValueError):
        shape.plan(513)
    with pytest.raises(ValueError):
        shape.ensure(256)
    assert NpuStaticShape(FakeOV(), max_length=512, batch_size=1).plan(None) == 512
    assert NpuStaticShape(FakeOV(), max_length=96, batch_size=1).plan(96) == 96
    shape.release()
    assert shape.compiled_width is None and ov.request is None and shape.plan(20)==128


def test_failed_compile_never_reports_old_shape_or_retains_request():
    ov = FakeOV(); shape = NpuStaticShape(ov, max_length=512, batch_size=2)
    shape.ensure(128)
    ov.fail_compile = True
    with pytest.raises(RuntimeError, match="compile failed"):
        shape.ensure(512)
    assert shape.active_width is None and ov.request is None


def test_exact_count_includes_prefix_pair_and_special_tokens_and_unknown_falls_back():
    calls=[]
    def encode(text, *, text_pair, add_special_tokens, truncation):
        calls.append((text,text_pair,add_special_tokens,truncation))
        return [1] * (len(text.split()) + len((text_pair or "").split()) + 2)
    model=SimpleNamespace(tokenizer=SimpleNamespace(encode=encode))
    assert exact_token_max(model,["query: hello",("what now","answer with context")])==7
    assert calls==[("query: hello",None,True,False),("what now","answer with context",True,False)]
    assert exact_token_max(SimpleNamespace(),["short"]) is None
    assert exact_token_max(SimpleNamespace(tokenizer=SimpleNamespace(encode=lambda *_a,**_k: None)),["short"]) is None


def test_bucket_opt_in_is_exact_npu_and_disk_cache_only():
    cfg={"openvino":{"npu_embedding_sequence_buckets":True,"cache_dir":"cache"}}
    assert sequence_buckets_enabled(cfg,"openvino","NPU",role="embedding")
    assert not sequence_buckets_enabled(cfg,"openvino","NPU",role="reranker")
    assert sequence_buckets_enabled({"openvino":{"npu_reranker_sequence_buckets":True,"cache_dir":"cache"}},"openvino","NPU",role="reranker")
    assert not sequence_buckets_enabled(cfg,"openvino","GPU.0",role="embedding")
    assert not sequence_buckets_enabled(cfg,"torch","NPU",role="embedding")
    assert not sequence_buckets_enabled({"openvino":{"npu_embedding_sequence_buckets":"true","cache_dir":"cache"}},"openvino","NPU",role="embedding")
    assert not sequence_buckets_enabled({"openvino":{"npu_embedding_sequence_buckets":True}},"openvino","NPU",role="embedding")


def test_embedding_real_static_path_admits_shape_and_preserves_prefix_and_long_tokens(tmp_path, monkeypatch):
    torch = pytest.importorskip("torch")
    from local_ai_hub.embeddings import EmbeddingModel

    ov = FakeOV()
    shape = NpuStaticShape(ov, max_length=512, batch_size=1)
    observed = []
    def encode(text, *, text_pair=None, add_special_tokens=True, truncation=False):
        assert truncation is False
        return [1] * (len(text.split()) + 2)
    tokenizer = SimpleNamespace(encode=encode, pad_token_id=0)

    class Model:
        max_seq_length = 512
        prompts = {"query": "query: ", "document": "passage: "}
        tokenizer = None
        def __init__(self):
            self.tokenizer = tokenizer
            self._lah_npu_static_shape = shape
        def __getitem__(self, _):
            return SimpleNamespace(tokenizer=tokenizer)
        def preprocess(self, texts, prompt=None):
            raw = (prompt or "") + texts[0]
            width = len(encode(raw))
            observed.append((raw, width))
            return {"input_ids": torch.ones((1, width), dtype=torch.long), "attention_mask": torch.ones((1, width), dtype=torch.long)}
        def __call__(self, features):
            assert features["input_ids"].shape[1] == shape.active_width
            assert int(features["attention_mask"].sum()) == observed[-1][1]
            return {"sentence_embedding": torch.tensor([[3.0, 4.0]])}

    runtime = EmbeddingModel({"server":{"state_dir":str(tmp_path)},"models":{"embedding":"intfloat/multilingual-e5-small","embedding_backend":"openvino","embedding_device":"NPU"},"features":{"rag":True},"cache":{"embeddings":False},"openvino":{"npu_embedding_sequence_buckets":True,"cache_dir":str(tmp_path)}})
    runtime._model=Model();runtime.active_backend="openvino";runtime.active_device="NPU";runtime._loaded_model_name="intfloat/multilingual-e5-small"
    monkeypatch.setattr(runtime,"_embedding_prompt",lambda query: "query: " if query else "passage: ")
    admitted=[]
    monkeypatch.setattr(runtime,"_admit_embedding_batch",lambda _texts,**kw: admitted.append(kw))
    for query, text in [(True,"word "*125),(False,"word "*126),(True,"short")]:
        vectors,backend=runtime._encode_st_batch([text], query=query, priority=3)
        assert backend=="openvino" and vectors[0]==pytest.approx([0.6,0.8])
    assert [row["static_sequence_length"] for row in admitted]==[128,512,512]
    assert [row["input_tokens"] for row in admitted]==[128,129,4]
    assert observed[0][0].startswith("query: ") and observed[1][0].startswith("passage: ")
    assert ov.events==["clear",(1,128),"compile","clear",(1,512),"compile"]


def test_rerank_common_bucket_and_cache_uses_actual_shape_not_per_pair(tmp_path, monkeypatch):
    from local_ai_hub.reranker import Reranker
    from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError

    ov=FakeOV();shape=NpuStaticShape(ov,max_length=512,batch_size=1)
    events=[]
    def encode(text, *, text_pair=None, add_special_tokens=True, truncation=False):
        return [1]*(len(text.split())+len((text_pair or "").split())+2)
    class Model:
        tokenizer=SimpleNamespace(encode=encode)
        _lah_npu_static_shape=shape
        def predict(self,pairs,**kwargs):
            width=kwargs["processing_kwargs"]["text"]["max_length"]
            assert kwargs["batch_size"]==1 and kwargs["processing_kwargs"]["text"]["truncation"] is False
            assert width==shape.active_width
            assert all(len(encode(q,text_pair=d))<=width for q,d in pairs)
            events.append((width,len(pairs)))
            return [width/1000 for _ in pairs]
    rr=Reranker({"server":{"state_dir":str(tmp_path)},"models":{"reranker":"fake-reranker","reranker_backend":"openvino","reranker_device":"NPU"},"features":{"reranker":True},"cache":{"reranker":True},"cpu_retrieval":{"reranker_batch_size":2,"reranker_max_length":512},"openvino":{"npu_reranker_sequence_buckets":True,"cache_dir":str(tmp_path),"npu_reranker_batch_size":1}})
    rr._model=Model();rr.active_backend="openvino";rr.active_device="NPU"
    monkeypatch.setattr(rr,"_ensure_model",lambda **_kw:True)
    monkeypatch.setattr(rr,"_candidate_specs",lambda: [("openvino","NPU")])
    monkeypatch.setattr(rr,"_cache_identity",lambda **_kw:"stable-cache-identity")
    monkeypatch.setattr(rr,"_execution_identity",lambda:"stable-model-identity")
    admitted=[]
    monkeypatch.setattr(rr,"_admit_pairs",lambda pairs,**kw: admitted.append(kw["payload"]))
    first=rr._rerank_uncached("q",["a","b","c"])
    assert first["success"] and [item["score"] for item in first["results"]]==[.128]*3
    assert events==[(128,2),(128,1)]
    long="word "*126
    second=rr._rerank_uncached("q",["a",long,"b"])
    assert second["success"] and [item["score"] for item in second["results"]]==[.512]*3
    assert events==[(128,2),(128,1),(512,2),(512,1)]
    assert all(x["options"]["batch_size"]==1 for x in admitted)
    assert [x["options"]["static_sequence_length"] for x in admitted]==[128,128,512,512]
    third=rr._rerank_uncached("q",["a","b"])
    assert third["success"] and third["cache_hits"]==2 and len(events)==4
    assert [item["score"] for item in third["results"]]==[.512]*2
    assert rr._static_batch_size("openvino","GPU.0")==2 and rr._static_batch_size("torch","cpu")==2
    with pytest.raises(AuxiliaryAdmissionError):
        rr._rerank_uncached("q",["word "*512])
    assert len(events)==4


def test_npu_compile_failure_falls_back_without_shape_or_wrong_cache(tmp_path, monkeypatch):
    from local_ai_hub.reranker import Reranker
    from local_ai_hub.cache import stable_hash

    ov=FakeOV();ov.fail_compile=True;shape=NpuStaticShape(ov,max_length=512,batch_size=1)
    tokenizer=SimpleNamespace(encode=lambda q, **kw:[1,2,3])
    def must_not_predict(*_args, **_kw):
        pytest.fail("failed NPU compile must not dispatch inference")
    npu=SimpleNamespace(tokenizer=tokenizer,_lah_npu_static_shape=shape,predict=must_not_predict)
    class GPU:
        def __init__(self):self.tokenizer=tokenizer
        def predict(self,pairs,**kwargs):
            assert "processing_kwargs" not in kwargs
            return [.9]*len(pairs)
    rr=Reranker({"server":{"state_dir":str(tmp_path)},"models":{"reranker":"fake-reranker","reranker_backend":"openvino","reranker_device":"auto"},"features":{"reranker":True},"cache":{"reranker":True},"cpu_retrieval":{"reranker_batch_size":2,"reranker_max_length":512},"openvino":{"npu_reranker_sequence_buckets":True,"cache_dir":str(tmp_path),"npu_reranker_batch_size":1}})
    rr._model=npu;rr.active_backend="openvino";rr.active_device="NPU"
    def ensure(**_kw):
        if rr._model is None:
            rr._model=GPU();rr.active_backend="openvino";rr.active_device="GPU.0"
        return True
    monkeypatch.setattr(rr,"_ensure_model",ensure)
    monkeypatch.setattr(rr,"_candidate_specs",lambda:[("openvino","NPU"),("openvino","GPU.0")])
    monkeypatch.setattr(rr,"_execution_identity",lambda:rr.active_device)
    monkeypatch.setattr(rr,"_cache_identity",lambda **_kw:rr.active_device)
    admitted=[]
    monkeypatch.setattr(rr,"_admit_pairs",lambda pairs,static_sequence_length=None,**kw:admitted.append((rr.active_device,{"static_sequence_length":static_sequence_length} if static_sequence_length is not None else {})))
    result=rr._rerank_uncached("q",["doc"])
    assert result["success"] and result["device"]=="GPU.0" and result["results"][0]["score"]==.9
    assert admitted[0]==("NPU",{"static_sequence_length":128}) and all(x==("GPU.0",{}) for x in admitted[1:])
    assert shape.compiled_width is None and ov.request is None
    npu_cache=stable_hash({"identity":"NPU","sequence_protocol":"npu-static-128-or-model-max-v1","static_sequence_length":128})
    assert rr.cache.get(stable_hash({"identity":npu_cache,"q":"q","d":"doc"})) is None
    assert rr.cache.get(stable_hash({"identity":"GPU.0","q":"q","d":"doc"}))==.9


def test_reranker_only_opt_in_does_not_change_embedding_space(tmp_path, monkeypatch):
    from local_ai_hub.embeddings import EmbeddingModel
    cfg={"server":{"state_dir":str(tmp_path)},"models":{"embedding":"intfloat/multilingual-e5-small","embedding_backend":"openvino","embedding_device":"NPU"},"features":{"rag":True},"cache":{"embeddings":False},"openvino":{"cache_dir":str(tmp_path)}}
    runtime=EmbeddingModel(cfg)
    identity="openvino:NPU:intfloat/multilingual-e5-small"
    monkeypatch.setattr(runtime,"_embedding_cache_provenance",lambda _i:({"revision":"a"*40,"digest":"b"*64},None))
    baseline=runtime.embedding_space_id(identity,dimension=384)
    runtime.config["openvino"]["npu_reranker_sequence_buckets"]=True
    assert runtime.embedding_space_id(identity,dimension=384)==baseline
    runtime.config["openvino"]["npu_embedding_sequence_buckets"]=True
    assert runtime.embedding_space_id(identity,dimension=384)!=baseline
