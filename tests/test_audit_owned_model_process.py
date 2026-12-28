import sys
import threading
import time
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize(
    ("platform", "device", "mask_present", "avx512_available", "expected_mask"),
    [
        ("linux", "cuda", False, False, False),
        ("win32", "cpu", False, False, False),
        ("win32", "cuda", True, False, False),
        ("win32", "cuda:0", False, True, False),
        ("win32", "cuda:0", False, False, True),
    ],
)
def test_cuda_worker_environment_only_disables_unsupported_avx512(
    monkeypatch, platform, device, mask_present, avx512_available, expected_mask
):
    from local_ai_hub import owned_model

    monkeypatch.setattr(owned_model.sys, "platform", platform)
    monkeypatch.setattr(owned_model, "_windows_avx512_available", lambda: avx512_available)
    monkeypatch.delenv("CUBLASLT_DISABLE_CPU_INSTRUCTIONS_MASK", raising=False)
    if mask_present:
        monkeypatch.setenv("CUBLASLT_DISABLE_CPU_INSTRUCTIONS_MASK", "existing")

    result = owned_model._cuda_worker_environment({"device": device})

    assert (result is not None) is expected_mask
    if expected_mask:
        assert result["CUBLASLT_DISABLE_CPU_INSTRUCTIONS_MASK"] == "1"


def test_owned_model_stderr_reader_stops_after_stream_close():
    from types import SimpleNamespace

    from local_ai_hub.owned_model import _ModelProcess

    class ClosedStream:
        def read1(self, _size):
            raise OSError("stream closed")

        def read(self, _size):
            raise OSError("stream closed")

    process = object.__new__(_ModelProcess)
    process.process = SimpleNamespace(stderr=ClosedStream())
    process._stderr_lock = threading.Lock()
    process._stderr_tail = bytearray()

    process._read_stderr()

    assert process._stderr_tail == b""


def test_owned_model_immediate_eof_waits_for_started_stderr_reader(monkeypatch):
    from io import BytesIO
    from types import SimpleNamespace

    from local_ai_hub import owned_model

    original_thread = threading.Thread

    class ImmediateResponseThread(original_thread):
        def start(self):
            if self.name == "model-response":
                # Exercise the earliest possible EOF during construction.
                self.run()
            else:
                super().start()

    child = SimpleNamespace(stdout=BytesIO(), stderr=BytesIO())
    monkeypatch.setattr(owned_model, "popen_managed", lambda *_a, **_kw: child)
    monkeypatch.setattr(owned_model.threading, "Thread", ImmediateResponseThread)
    process = owned_model._ModelProcess(["fixture"])
    process._stderr_reader.join(timeout=1)
    assert process._responses.get_nowait() is None


def test_owned_model_stderr_reader_bounds_retained_tail():
    from types import SimpleNamespace

    from local_ai_hub.owned_model import _ModelProcess

    class Stream:
        chunks = iter((b"z", b""))

        def read(self, _size):
            return next(self.chunks)

    process = object.__new__(_ModelProcess)
    process.process = SimpleNamespace(stderr=Stream())
    process._stderr_lock = threading.Lock()
    process._stderr_ready = threading.Event()
    process._stderr_tail = bytearray(b"x" * 8192)

    process._read_stderr()

    assert len(process._stderr_tail) == 8192
    assert process._stderr_tail[-1:] == b"z"


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_failed_worker_cleanup_preserves_owner_for_retry(kind):
    from local_ai_hub.embeddings import EmbeddingModel
    from local_ai_hub.reranker import Reranker
    from local_ai_hub import model_lifecycle
    class Model:
        owned_process = True
        calls = 0
        def close(self):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("model process cleanup unconfirmed")
    owner = object.__new__(EmbeddingModel if kind == "embedding" else Reranker)
    owner._load_lock = threading.Lock()
    owner._encoder_lock = threading.Lock()
    owner._predict_lock = threading.Lock()
    owner.model_name = "fake"
    pin = Mock() if kind == "embedding" else None
    if pin is not None:
        owner._snapshot_pin = pin
    if kind == "reranker":
        # This test deliberately bypasses __init__ to control the model state.
        # Seed the release coordination state used by the real Reranker.release().
        owner._release_state_lock = threading.Lock()
        owner._release_pending = False
        owner._deferred_cleanup_state = "idle"
    model = Model()
    owner._model = model_lifecycle.load_model(owner, uses_cuda=True, factory=lambda: model)
    owner.active_backend, owner.active_device = "torch", "cuda"
    try:
        with pytest.raises(RuntimeError, match="cleanup unconfirmed"):
            owner.release()
        assert owner._model is model
        assert owner.active_device == "cuda"
        if pin is not None:
            assert owner._snapshot_pin is pin
            pin.close.assert_not_called()
        assert owner.release() is True
        if pin is not None:
            assert owner._snapshot_pin is None
            pin.close.assert_called_once_with()
    finally:
        model_lifecycle.release_model(owner, used_cuda=True)


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_real_owned_worker_loads_and_runs_isolated_fake_model(tmp_path, monkeypatch, kind):
    from local_ai_hub.owned_model import OwnedNLPModel
    (tmp_path / "sentence_transformers.py").write_text(
        "from types import SimpleNamespace\n"
        "class SentenceTransformer:\n"
        " def __init__(self,*args,**kwargs):\n"
        "  self.max_seq_length=128;self.prompts={'query':'q'};self.config=SimpleNamespace(_commit_hash='b'*40)\n"
        " def encode(self,items,**kwargs):return [[float(len(item)),1.0] for item in items]\n"
        "class CrossEncoder(SentenceTransformer):\n"
        " def predict(self,items,**kwargs):return [0.5 for item in items]\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    model = OwnedNLPModel(kind, "fake", {"device": "cuda"}, max_length=64)
    transport = model._transport
    try:
        assert model.config._commit_hash == "b" * 40
        if kind == "embedding":
            assert model.max_seq_length == 64
            assert model.prompts == {"query": "q"}
            assert model.default_prompt_name is None
            assert model.encode(["hello"], normalize_embeddings=True) == [[5.0, 1.0]]
        else:
            assert model.predict([["query", "document"]]) == [0.5]
    finally:
        model.close()
    assert model._transport is None
    assert transport.process.poll() is not None


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
@pytest.mark.parametrize("allow_downloads", [True, False])
def test_owned_snapshot_failure_preserves_cause_and_never_switches_model(
    tmp_path, monkeypatch, kind, allow_downloads,
):
    from types import SimpleNamespace
    from local_ai_hub.owned_model import _load

    snapshot = tmp_path / "snapshots" / ("a" * 40)
    snapshot.mkdir(parents=True)
    calls = []

    def fail(name, **kwargs):
        calls.append((name, kwargs.get("local_files_only")))
        if len(calls) == 1:
            raise OSError("CUDA allocation failed")
        raise OSError("uncached fallback")

    monkeypatch.setitem(sys.modules, "sentence_transformers",
                        SimpleNamespace(SentenceTransformer=fail, CrossEncoder=fail))
    with pytest.raises(OSError, match="CUDA allocation failed"):
        _load({"kind": kind, "model_name": str(snapshot), "kwargs": {"device": "cuda"},
               "allow_downloads": allow_downloads, "max_length": 128})
    assert calls == [(str(snapshot), True)]


@pytest.mark.parametrize("prompt_size,accepted", [(65527, True), (65528, False)])
def test_owned_model_prompt_metadata_limit_keeps_original_json_byte_count(monkeypatch, prompt_size, accepted):
    from types import SimpleNamespace
    from local_ai_hub.owned_model import _load

    class Model:
        max_seq_length = 128
        config = SimpleNamespace(_commit_hash="a" * 40)

        def __init__(self):
            self.prompts = {"x": "a" * prompt_size}
            self.default_prompt_name = None

    model = Model()
    fake_library = SimpleNamespace(SentenceTransformer=lambda *args, **kwargs: model,
                                   CrossEncoder=lambda *args, **kwargs: model)
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_library)
    spec = {"kind": "embedding", "kwargs": {}, "model_name": "synthetic", "max_length": 128}

    if accepted:
        loaded, _metadata = _load(spec)
        assert loaded is model
    else:
        with pytest.raises(ValueError, match="prompt metadata exceeds its bounded contract"):
            _load(spec)


def test_owned_worker_returns_protocol_error_for_nonfinite_model_output(tmp_path, monkeypatch):
    from local_ai_hub.owned_model import OwnedNLPModel

    (tmp_path / "sentence_transformers.py").write_text(
        "from types import SimpleNamespace\n"
        "class SentenceTransformer:\n"
        " def __init__(self,*args,**kwargs):\n"
        "  self.max_seq_length=128;self.prompts={};self.config=SimpleNamespace(_commit_hash='c'*40)\n"
        "class CrossEncoder(SentenceTransformer):\n"
        " def predict(self,items,**kwargs):return [float('nan') for item in items]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    model = OwnedNLPModel("reranker", "fake", {"device": "cuda"}, max_length=64)
    transport = model._transport
    try:
        with pytest.raises(RuntimeError, match="model response is not valid JSON"):
            model.predict([["query", "document"]])
        assert model._transport is None
        assert transport.process.poll() is not None
    finally:
        model.close()


def test_owned_model_release_avoids_parent_cuda_driver(monkeypatch):
    from local_ai_hub import model_lifecycle
    class Owner:
        pass
    class Model:
        owned_process = True
        closed = False
        def close(self):
            self.closed = True
    owner, model = Owner(), Model()
    monkeypatch.setattr(model_lifecycle.gc, "collect", lambda: pytest.fail("parent touched CUDA cleanup path"))
    model_lifecycle.load_model(owner, uses_cuda=True, factory=lambda: model)
    assert model_lifecycle.release_model(owner, used_cuda=True) is True
    assert model.closed


@pytest.mark.parametrize("kind", ["embedding", "reranker"])
def test_cuda_nlp_candidate_uses_worker_without_importing_models_in_parent(monkeypatch, kind):
    from local_ai_hub import owned_model, model_lifecycle
    from local_ai_hub.embeddings import EmbeddingModel
    from local_ai_hub.reranker import Reranker
    calls = []
    class Model:
        owned_process = True
        model_name = "example"
        def __init__(self, *args, **kwargs):
            calls.append((args, kwargs))
        def close(self):
            pass
    monkeypatch.setattr(owned_model, "OwnedNLPModel", Model)
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    owner = (EmbeddingModel if kind == "embedding" else Reranker)({"models": {}})
    owner._candidate_specs = lambda **_kwargs: [("sentence-transformers", "cuda")]
    owner.model_name, owner.config = "example", {"models": {"allow_hf_downloads": False}}
    owner.trust_remote_code, owner.max_seq_length, owner.max_length = False, 512, 512
    if kind == "reranker":
        # _runtime_fingerprint() consumes the normal constructor's batch_size.
        owner.batch_size = 16
    owner._record_model_provenance = lambda *args, **kwargs: None
    try:
        assert owner._load_candidate(0) is True
        assert calls[0][0][0] == kind
        assert calls[0][1]["allow_downloads"] is False
    finally:
        model_lifecycle.release_model(owner, used_cuda=True)


def test_owned_model_timeout_reaps_actual_child():
    from local_ai_hub.owned_model import _ModelProcess
    process = _ModelProcess([sys.executable, "-u", "-c", "import sys,time;sys.stdin.readline();time.sleep(30)"])
    started = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            process.request({"operation": "load"}, timeout=0.15)
        assert time.monotonic() - started < 4
        assert process.process.poll() is not None
    finally:
        process.close()


def test_owned_model_protocol_roundtrip_and_idempotent_close():
    from local_ai_hub.owned_model import _ModelProcess
    script = "import sys,json\nfor line in sys.stdin:\n data=json.loads(line);print(json.dumps({'success':True,'request_id':data['request_id'],'value':data}),flush=True)"
    process = _ModelProcess([sys.executable, "-u", "-c", script])
    try:
        assert process.request({"operation": "encode", "items": ["hello"]}, timeout=5)["value"]["items"] == ["hello"]
    finally:
        process.close()
        process.close()
    assert process.process.poll() is not None


def test_owned_model_rejects_oversized_input_before_pipe_write():
    from local_ai_hub.owned_model import _ModelProcess
    process = _ModelProcess([sys.executable, "-u", "-c", "import time;time.sleep(30)"])
    try:
        with pytest.raises(ValueError):
            process.request({"items": "x" * (2 * 1024 * 1024)}, timeout=1)
    finally:
        process.close()


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), True, 301])
def test_owned_model_rejects_invalid_timeout_before_transport_use(timeout):
    from local_ai_hub.owned_model import _ModelProcess

    process = _ModelProcess.__new__(_ModelProcess)
    with pytest.raises(ValueError, match="model timeout"):
        process.request({"operation": "load"}, timeout=timeout)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        ("{'success': True, 'request_id': 999}", "identity mismatch"),
        ("{'success': False, 'request_id': 1, 'error': 'worker refused'}", "model worker reported an error"),
    ],
)
def test_owned_model_rejects_bad_worker_response_and_reaps_child(response, message):
    from local_ai_hub.owned_model import _ModelProcess

    script = f"import json,sys,time;sys.stdin.readline();print(json.dumps({response}),flush=True);time.sleep(30)"
    process = _ModelProcess([sys.executable, "-u", "-c", script])
    try:
        with pytest.raises(RuntimeError, match=message):
            process.request({"operation": "load"}, timeout=5)
        assert process.process.poll() is not None
    finally:
        process.close()


def test_owned_model_reports_worker_exit_code_without_raw_stderr():
    from local_ai_hub.owned_model import _ModelProcess

    script = "import sys;sys.stdin.readline();sys.stderr.write('fatal model worker error\\n');sys.stderr.flush();sys.exit(17)"
    process = _ModelProcess([sys.executable, "-u", "-c", script])
    try:
        with pytest.raises(RuntimeError, match="worker exit code: 17") as raised:
            process.request({"operation": "load"}, timeout=5)
        assert "model worker reported an error" in str(raised.value)
        assert "fatal model worker error" not in str(raised.value)
    finally:
        process.close()


def test_owned_model_timeout_does_not_expose_worker_stderr():
    from local_ai_hub.owned_model import _ModelProcess

    script = (
        "import sys\n"
        "print('worker ready', file=sys.stderr, flush=True)\n"
        "sys.stdin.read()\n"
    )
    process = _ModelProcess([sys.executable, "-u", "-c", script])
    try:
        assert process._stderr_ready.wait(timeout=5), "worker did not publish its stderr diagnostic"
        with pytest.raises(TimeoutError, match="model operation timed out") as raised:
            process.request({"operation": "predict"}, timeout=1)
        assert "model worker reported an error" in str(raised.value)
        assert "worker ready" not in str(raised.value)
    finally:
        process.close()


@pytest.mark.parametrize("detail,category", [
    ("CUDA out of memory at C:/private/secret", "model worker out of memory"),
    ("OSError: [WinError 1455] OS error 1455 C:/private", "model worker out of memory"),
    ("ModuleNotFoundError: private_package", "model worker dependency unavailable"),
    ("invalid input: private document content", "model worker reported an error"),
])
def test_owned_model_error_categories_do_not_expose_worker_content(detail, category):
    from local_ai_hub.owned_model import _safe_worker_error

    assert _safe_worker_error(detail) == category


def test_owned_model_memory_category_preserves_reranker_backoff():
    from local_ai_hub.owned_model import _safe_worker_error
    from local_ai_hub.reranker import _reranker_load_retry_seconds

    error = RuntimeError(_safe_worker_error("OSError: OS error 1455 private path"))
    assert _reranker_load_retry_seconds(error) == 300


def test_owned_model_response_error_does_not_expose_worker_content():
    from local_ai_hub.owned_model import _ModelProcess

    script = (
        "import sys,json\n"
        "r=json.loads(sys.stdin.readline())\n"
        "print(json.dumps({'request_id':r['request_id'],'success':False,"
        "'error':'private document content'}),flush=True)\n"
    )
    process = _ModelProcess([sys.executable, "-u", "-c", script])
    try:
        with pytest.raises(RuntimeError, match="model worker reported an error") as raised:
            process.request({"operation": "predict"}, timeout=5)
        assert "private document content" not in str(raised.value)
    finally:
        process.close()


def test_owned_model_rejects_request_after_close():
    from local_ai_hub.owned_model import _ModelProcess

    process = _ModelProcess([sys.executable, "-u", "-c", "import time;time.sleep(30)"])
    process.close()
    with pytest.raises(RuntimeError, match="model process is closed"):
        process.request({"operation": "load"}, timeout=1)



@pytest.mark.parametrize("bad",[None,"device","dtype","tf32","dimension"])
def test_managed_e5_worker_verifies_actual_cuda_precision(tmp_path,monkeypatch,bad):
    from types import SimpleNamespace
    from local_ai_hub.owned_model import _load
    from local_ai_hub.embedding_contracts import _E5_REVISION,_E5_CUDA_PRECISION
    root=tmp_path/"models--intfloat--multilingual-e5-small"/"snapshots"/_E5_REVISION
    root.mkdir(parents=True)
    torch=SimpleNamespace(float32=object(),backends=SimpleNamespace(cuda=SimpleNamespace(matmul=SimpleNamespace(allow_tf32=True)),cudnn=SimpleNamespace(allow_tf32=True)))
    mode=[];torch.set_float32_matmul_precision=mode.append;torch.get_float32_matmul_precision=lambda:mode[-1]
    monkeypatch.setitem(sys.modules,"torch",torch)
    class Model:
        max_seq_length=512;prompts={};default_prompt_name=None
        config=SimpleNamespace(_commit_hash=None)
        def __init__(self,name,**kwargs):
            assert name==str(root) and kwargs=={"local_files_only":True,"device":"cuda:0","trust_remote_code":False,"model_kwargs":{"dtype":torch.float32}}
            assert mode==["highest"] and not torch.backends.cuda.matmul.allow_tf32 and not torch.backends.cudnn.allow_tf32
            if bad=="tf32":torch.backends.cuda.matmul.allow_tf32=True
        def eval(self):return self
        def parameters(self):return [SimpleNamespace(device="cuda:1" if bad=="device" else "cuda:0",dtype=object() if bad=="dtype" else torch.float32)]
        def get_sentence_embedding_dimension(self):return 768 if bad=="dimension" else 384
    monkeypatch.setitem(sys.modules,"sentence_transformers",SimpleNamespace(SentenceTransformer=Model,CrossEncoder=Model))
    spec={"kind":"embedding","model_name":str(root),"kwargs":{"device":"cuda:0","trust_remote_code":False},
          "max_length":512,"allow_downloads":False,"cuda_precision_contract":_E5_CUDA_PRECISION}
    if bad:
        with pytest.raises(RuntimeError,match="E5 CUDA"): _load(spec)
    else:
        _,receipt=_load(spec)
        assert receipt["cuda_precision_contract"]==_E5_CUDA_PRECISION and receipt["cuda_device"]=="cuda:0"


def test_managed_e5_worker_rechecks_source_before_idle_reload_and_after_load(tmp_path,monkeypatch):
    from local_ai_hub import owned_model
    from local_ai_hub.embedding_contracts import _E5_CUDA_PRECISION
    from types import SimpleNamespace
    path=str(tmp_path/"source");starts=[];source=[True];mutate=[False]
    class Transport:
        def __init__(self,*a,**kw):self.closed=False;starts.append(self)
        def request(self,spec,timeout):
            if mutate[0]:source[0]=False
            return {"model_name":path,"max_seq_length":512,"revision":None,"prompts":{},"default_prompt_name":None,
                    "cuda_precision_contract":_E5_CUDA_PRECISION,"cuda_device":"cuda:0"}
        def close(self):self.closed=True
    monkeypatch.setattr(owned_model,"_ModelProcess",Transport)
    monkeypatch.setattr(owned_model.OwnedNLPModel,"_schedule_idle",lambda self:None)
    worker=owned_model.OwnedNLPModel("embedding",path,{"device":"cuda:0"},max_length=512,
        cuda_precision_contract=_E5_CUDA_PRECISION,source_current=lambda:source[0])
    with worker._worker_lock:worker._stop_worker()
    source[0]=False
    with pytest.raises(RuntimeError,match="before CUDA load"):worker._start_worker()
    assert len(starts)==1 and starts[0].closed
    source[0]=True;mutate[0]=True
    with pytest.raises(RuntimeError,match="physical receipt or verified source changed"):worker._start_worker()
    assert len(starts)==2 and starts[1].closed and worker._transport is None
    worker.close()
