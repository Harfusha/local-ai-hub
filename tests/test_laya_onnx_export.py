import contextlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    from model_training import export_laya_onnx
    import laya_openvino_worker

    return export_laya_onnx, laya_openvino_worker


def test_full_export_uses_decision_model_and_verifies_identity(tmp_path, monkeypatch, modules):
    exporter, _ = modules
    checkpoint = tmp_path / "checkpoint"
    for name in exporter.SOURCE_FILES:
        path = checkpoint / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}" if name.endswith(".json") else "exact trained bytes", encoding="utf-8")
    graph = tmp_path / "decisions.onnx"
    full_model = SimpleNamespace(eval=lambda: full_model)
    inputs = object()
    verified = []

    def fake_export(model, args, output, **kwargs):
        assert model is full_model and args is inputs
        assert kwargs["input_names"] == list(exporter.DECISION_INPUTS)
        assert kwargs["output_names"] == ["logits", "act_logits"]
        assert kwargs["dynamic_axes"]["marker_mask"] == {0: "batch", 1: "markers"}
        Path(output).write_bytes(b"complete decision graph")

    def fake_agent(path, *, device, compile, expected_sha256):
        assert Path(path) == checkpoint and device == "cpu" and compile is False
        assert set(expected_sha256) == set(exporter.SOURCE_FILES)
        return SimpleNamespace(model=full_model)

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(no_grad=contextlib.nullcontext,
                        onnx=SimpleNamespace(export=fake_export)))
    monkeypatch.setitem(sys.modules, "laya.agent", SimpleNamespace(Agent=fake_agent))
    for dependency in ("onnx", "onnxscript", "onnxruntime"):
        monkeypatch.setitem(sys.modules, dependency, SimpleNamespace())
    monkeypatch.setattr(exporter, "_decision_example", lambda *_: inputs)
    monkeypatch.setattr(exporter, "_verify_full_graph", lambda model, path, _, max_len: verified.append((model, path, max_len)))
    assert exporter.export_laya_decisions_to_onnx(checkpoint, graph) == graph
    assert verified == [(full_model, graph, 1024)]
    assert exporter.verify_decision_manifest(checkpoint, graph)

    graph.write_bytes(b"different graph")
    with pytest.raises(ValueError, match="verified graph"):
        exporter.verify_decision_manifest(checkpoint, graph)
    graph.write_bytes(b"complete decision graph")
    (checkpoint / "tokenizer/tokenizer_config.json").write_text('{"changed":true}', encoding="utf-8")
    with pytest.raises(ValueError, match="different checkpoint"):
        exporter.verify_decision_manifest(checkpoint, graph)


def test_parallel_layout_refused_before_export(tmp_path, monkeypatch, modules):
    exporter, _ = modules
    checkpoint = tmp_path / "checkpoint"
    checkpoint.mkdir()
    (checkpoint / "rl_agent_config.json").write_text(json.dumps({"option_layout": "parallel"}), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "laya.agent", SimpleNamespace(Agent=lambda *_: pytest.fail("must not load")))
    with pytest.raises(ValueError, match="sequential"):
        exporter.export_laya_decisions_to_onnx(checkpoint, tmp_path / "decision.onnx")


def test_explicit_openvino_device_and_named_outputs(modules):
    _, worker = modules

    class Compiled:
        def __init__(self, devices):
            self.devices = devices

        def get_property(self, name):
            assert name == "EXECUTION_DEVICES"
            return self.devices

        def __call__(self, feeds):
            assert feeds == {"input_ids": [1]}
            return {"act_logits": [3, 4], "logits": [1, 2]}

        def output(self, name):
            return name

    session = worker.OpenVINOSession(Compiled(["GPU.0"]), "GPU")
    assert session.run(["logits", "act_logits"], {"input_ids": [1]}) == [[1, 2], [3, 4]]
    with pytest.raises(RuntimeError, match="Requested OpenVINO GPU"):
        worker.OpenVINOSession(Compiled(["CPU"]), "GPU")
    with pytest.raises(RuntimeError, match="Requested OpenVINO GPU"):
        worker.OpenVINOSession(Compiled(["GPU.0", "CPU"]), "GPU")
    with pytest.raises(RuntimeError, match="Requested OpenVINO GPU.0"):
        worker.OpenVINOSession(Compiled(["GPU.1"]), "GPU.0")
    assert worker.OpenVINOSession(Compiled("NPU"), "NPU").execution_devices == ("NPU",)
    with pytest.raises(RuntimeError, match="Requested OpenVINO NPU"):
        worker.OpenVINOSession(Compiled(["NPU", "CPU"]), "NPU")


def test_npu_static_cache_is_bound_to_exact_graph_driver_and_shape(modules, tmp_path):
    np = pytest.importorskip("numpy")
    _, worker = modules
    compiled = []

    class Model:
        def reshape(self, shapes):
            self.shapes = shapes

    class Compiled:
        def get_property(self, key):
            return "NPU" if key == "EXECUTION_DEVICES" else True
        def output(self, name):
            return name
        def __call__(self, feeds):
            return {"logits": feeds["marker_pos"], "act_logits": np.array([[.1, .2]])}

    class Core:
        driver = "1005540"
        def get_property(self, device, key):
            assert device == "NPU"
            return {"DEVICE_ARCHITECTURE": "3720", "NPU_DRIVER_VERSION": self.driver,
                    "NPU_COMPILER_VERSION": 524291}[key]
        def set_property(self, values):
            self.cache = Path(values["CACHE_DIR"])
        def read_model(self, _):
            return Model()
        def compile_model(self, model, *, device_name, config):
            assert device_name == "NPU" and config == {"PERFORMANCE_HINT": "LATENCY"}
            compiled.append((self.cache, model.shapes))
            blob = self.cache / "owned-compiled.blob"
            if not blob.exists():
                blob.write_bytes(b"fixture compiled artifact")
            return Compiled()

    core = Core()
    graph = tmp_path / "graph.onnx"
    cache = tmp_path / "cache"
    kwargs = {"qualified_shapes": [(64, 2), (128, 4)], "cache_root": cache,
              "graph_sha256": "a" * 64, "runtime_version": "2026.3.1"}
    adapter = worker.StaticOpenVINOSession(core, graph, "NPU", 99, **kwargs)
    assert adapter._compile(64, 2).execution_devices == ("NPU",)
    assert adapter._compile(64, 2) is adapter.session and len(compiled) == 1
    first_path = compiled[0][0]
    assert adapter.cache_ready(64, 2)
    fresh = worker.StaticOpenVINOSession(Core(), graph, "NPU", 99, **kwargs, require_cache=True)
    fresh._compile(64, 2)
    assert compiled[-1][0] == first_path
    changed = Core(); changed.driver = "other"
    different = worker.StaticOpenVINOSession(changed, graph, "NPU", 99, **kwargs, require_cache=True)
    with pytest.raises(worker.UnqualifiedOpenVINOShape):
        different._compile(64, 2)
    assert len(compiled) == 2  # no unqualified recompilation on changed driver
    feeds = {"input_ids": np.ones((1, 100), dtype=np.int64), "attention_mask": np.ones((1, 100), dtype=np.int64),
             "marker_pos": np.array([[0, 1, 2, 3, 4]]), "marker_mask": np.ones((1, 5), dtype=bool),
             "qtype": np.array([0])}
    with pytest.raises(worker.UnqualifiedOpenVINOShape):
        adapter.run(["logits", "act_logits"], feeds)
    assert not adapter.inference_started
    assert len(compiled) == 2
    feeds['marker_pos'] = np.array([[0, 1, 2]])
    feeds['marker_mask'] = np.ones((1, 3), dtype=bool)
    logits, _ = adapter.run(['logits', 'act_logits'], feeds)
    assert adapter.last_shape == (1, 128, 4) and logits.shape == (1, 3)
    assert np.array_equal(logits, feeds['marker_pos'])
    (first_path / 'owned-compiled.blob').write_bytes(b'changed compiled artifact')
    stale = worker.StaticOpenVINOSession(Core(), graph, 'NPU', 99, **kwargs, require_cache=True)
    assert not stale.cache_ready(64, 2)
    with pytest.raises(worker.UnqualifiedOpenVINOShape):
        stale._compile(64, 2)


def test_openvino_agent_reuses_pinned_decoder_without_initializing_ort(monkeypatch, modules, tmp_path):
    _, worker = modules
    checkpoint = tmp_path / 'pinned'
    (checkpoint / 'tokenizer').mkdir(parents=True)
    (checkpoint / 'rl_agent_config.json').write_text(json.dumps({
        'option_layout': 'sequential', 'temperature': [1.0, 2.0, 3.0],
        'temperature_by_options': {'2': 1.5}, 'max_len': 1024}), encoding='utf-8')
    class Agent:
        def __init__(self, *_args, **_kwargs):
            pytest.fail('must not initialize an ORT session')
    class Tokenizer:
        @staticmethod
        def from_pretrained(path, *, local_files_only):
            assert Path(path) == checkpoint / 'tokenizer' and local_files_only
            return SimpleNamespace(pad_token_id=1)
    monkeypatch.setitem(sys.modules, 'laya.onnx_agent', SimpleNamespace(ONNXAgent=Agent))
    monkeypatch.setitem(sys.modules, 'laya.hooks', SimpleNamespace(normalise_hooks=lambda *_: ()))
    monkeypatch.setitem(sys.modules, 'laya.common', SimpleNamespace(
        clamp_temperature=float, resolve_lang_temperatures=lambda _, raw: {'raw': raw}))
    monkeypatch.setitem(sys.modules, 'transformers', SimpleNamespace(AutoTokenizer=Tokenizer))
    monkeypatch.setattr(worker.importlib.metadata, 'version', lambda _: '0.4.31')
    agent = worker._decoder_without_ort(checkpoint)
    assert isinstance(agent, Agent) and agent.session is None
    assert agent.temperature == [1., 2., 3.] and agent.temperature_by_options == {'2': 1.5}
    assert agent.lang_temperatures == {'raw': [1., 2., 3.]} and agent.binning_map is None
    assert agent.tok.pad_token_id == 1 and agent.cfg['max_len'] == 1024
    monkeypatch.setattr(worker.importlib.metadata, 'version', lambda _: 'other')
    with pytest.raises(RuntimeError, match='version'):
        worker._decoder_without_ort(checkpoint)


def test_managed_graph_requires_exact_pinned_source_manifest_and_file_receipt(tmp_path):
    import hashlib
    from local_ai_hub.laya_openvino import configured_npu_graph, verified_npu_graph, recheck_npu_graph
    graph = tmp_path / 'decisions.onnx'
    graph.write_bytes(b'graph')
    digest = hashlib.sha256(b'graph').hexdigest()
    sources = {name: hashlib.sha256(name.encode()).hexdigest() for name in (
        'model.safetensors', 'rl_agent_config.json', 'encoder/config.json',
        'tokenizer/tokenizer.json', 'tokenizer/tokenizer_config.json')}
    manifest = graph.with_suffix('.onnx.json')
    manifest.write_text(json.dumps({'format': 'laya-decisions-fp32-v1',
        'graph_sha256': digest, 'source_sha256': sources}), encoding='utf-8')
    config = {'laya': {'runtime': {'openvino_npu': {'graph_path': str(graph), 'graph_sha256': digest,
        'qualified_shapes': [[64, 2]]}}}}
    settings = configured_npu_graph(config)
    assert settings is not None
    receipt = verified_npu_graph(settings, sources)
    assert recheck_npu_graph(receipt) == graph
    with pytest.raises(ValueError, match='selected checkpoint'):
        verified_npu_graph(settings, {**sources, 'model.safetensors': 'b'*64})
    graph.write_bytes(b'replaced graph')
    with pytest.raises(ValueError, match='changed after verification'):
        recheck_npu_graph(receipt)


def test_cache_prewarm_uses_owned_worker_and_exact_qualified_shapes(tmp_path, monkeypatch):
    import hashlib
    import os
    from local_ai_hub.laya_openvino import prepare_npu_caches
    install = tmp_path / 'install'
    python = install / 'tool-envs' / 'laya' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    python.parent.mkdir(parents=True)
    python.touch()
    worker = install / 'tools' / 'laya_openvino_worker.py'
    worker.parent.mkdir(); worker.touch()
    checkpoint = tmp_path / ('a' * 40)
    names = ('model.safetensors', 'rl_agent_config.json', 'encoder/config.json',
             'tokenizer/tokenizer.json', 'tokenizer/tokenizer_config.json')
    sources = {}
    for name in names:
        path = checkpoint / name; path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode()); sources[name] = hashlib.sha256(name.encode()).hexdigest()
    graph = tmp_path / 'decisions.onnx'; graph.write_bytes(b'graph')
    digest = hashlib.sha256(b'graph').hexdigest()
    graph.with_suffix('.onnx.json').write_text(json.dumps({'format': 'laya-decisions-fp32-v1',
        'graph_sha256': digest, 'source_sha256': sources}), encoding='utf-8')
    settings = {'graph_path': str(graph), 'graph_sha256': digest,
                'qualified_shapes': [[64, 2], [128, 4]], 'cache_root': str(tmp_path / 'compiled-openvino')}
    candidate = {'provider': 'openvino', 'device': 'NPU', 'device_class': 'npu', 'runtime_version': '2026.3.1',
                 'device_name': 'fixture NPU', 'available': True, 'supports_laya': True}
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        receipt = json.loads(kwargs['input'])
        assert receipt['graph']['graph_sha256'] == digest and receipt['checkpoint']['hashes'] == sources
        assert command.count('--qualified-shape') == 2 and '--managed-prepare-cache' in command
        return SimpleNamespace(returncode=0, stdout='\n'.join(json.dumps({'success': True,
            'shape': [1, *shape], 'cache_ready': True, 'candidate': candidate}) for shape in settings['qualified_shapes']))
    monkeypatch.setattr('local_ai_hub.process_utils.run_hidden', run)
    assert prepare_npu_caches(install, checkpoint, settings, sources, None) == candidate
    assert len(calls) == 1 and calls[0][:3] == [str(python), '-I', str(worker)]


def test_cpu_graph_verifier_rejects_probability_drift(monkeypatch, modules, tmp_path):
    np = pytest.importorskip("numpy")
    exporter, _ = modules
    cases = []

    def tensor(values):
        return SimpleNamespace(numpy=lambda: np.asarray(values))

    def example(_, rows, length, markers):
        cases.append((rows, length, markers))
        return (tensor(np.zeros((rows, length))), tensor(np.ones((rows, length))),
                tensor(np.zeros((rows, markers))), tensor(np.ones((rows, markers))), tensor(np.zeros(rows)))

    def model(*tensors):
        rows, markers = tensors[2].numpy().shape
        return tensor(np.tile(np.arange(markers), (rows, 1))), tensor(np.tile([0, 1], (rows, 1)))

    class Session:
        drift = False

        def __init__(self, path, *, providers):
            assert providers == ["CPUExecutionProvider"]

        def run(self, names, feeds):
            assert names == ["logits", "act_logits"]
            logits, actions = model(*(tensor(feeds[name]) for name in exporter.DECISION_INPUTS))
            return [logits.numpy(), actions.numpy() * (-1 if self.drift else 1)]

    monkeypatch.setattr(exporter, "_decision_example", example)
    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(InferenceSession=Session))
    torch = SimpleNamespace(no_grad=contextlib.nullcontext)
    exporter._verify_full_graph(model, tmp_path / "graph.onnx", torch, 1024)
    assert cases == [(1, 24, 2), (2, 32, 3), (3, 40, 4), (1, 1024, 4)]
    Session.drift = True
    with pytest.raises(AssertionError):
        exporter._verify_full_graph(model, tmp_path / "graph.onnx", torch, 1024)


def test_static_buckets_keep_masks_and_exact_marker_width(modules, tmp_path):
    np = pytest.importorskip("numpy")
    _, worker = modules
    compiled_shapes = []
    seen = []

    class Model:
        def reshape(self, shapes):
            self.shapes = shapes

    class Compiled:
        def get_property(self, _):
            return ["GPU.0"]

        def output(self, name):
            return name

        def __call__(self, feeds):
            seen.append({key: value.copy() for key, value in feeds.items()})
            return {"logits": feeds["marker_pos"], "act_logits": np.array([[1., 2.]])}

    class Core:
        def read_model(self, _):
            return Model()

        def compile_model(self, model, *, device_name, config):
            assert device_name == "GPU" and config == {"INFERENCE_PRECISION_HINT": "f32"}
            compiled_shapes.append(model.shapes)
            return Compiled()

    adapter = worker.StaticOpenVINOSession(Core(), tmp_path / "graph.onnx", "GPU", 99)
    assert adapter.execution_devices == ()
    feeds = {"input_ids": np.array([[1, 2, 3], [4, 5, 99]]), "attention_mask": np.array([[1, 1, 1], [1, 1, 0]]),
             "marker_pos": np.array([[0, 1, 2], [0, 1, 0]]), "marker_mask": np.array([[True, True, True], [True, True, False]]),
             "qtype": np.array([0, 1])}
    logits, acts = adapter.run(["logits", "act_logits"], feeds)
    assert np.array_equal(logits, feeds["marker_pos"]) and acts.shape == (2, 2)
    assert adapter.execution_devices == ("GPU.0",) and adapter.last_shape == (1, 128, 3)
    assert compiled_shapes[0] == {"input_ids": [1, 128], "attention_mask": [1, 128],
                                  "marker_pos": [1, 3], "marker_mask": [1, 3], "qtype": [1]}
    for row, actual in enumerate(seen):
        assert np.array_equal(actual["input_ids"][0, :3], feeds["input_ids"][row])
        assert np.array_equal(actual["attention_mask"][0, :3], feeds["attention_mask"][row])
        assert (actual["input_ids"][0, 3:] == 99).all() and (actual["attention_mask"][0, 3:] == 0).all()
        assert np.array_equal(actual["marker_mask"][0], feeds["marker_mask"][row])
    adapter.run(["logits", "act_logits"], feeds)
    assert len(compiled_shapes) == 1
    feeds["input_ids"] = np.zeros((2, 129), dtype=np.int64)
    feeds["attention_mask"] = np.ones((2, 129), dtype=np.int64)
    adapter.run(["logits", "act_logits"], feeds)
    assert adapter.last_shape == (1, 256, 3) and len(compiled_shapes) == 2
    feeds["input_ids"] = np.zeros((2, 1025), dtype=np.int64)
    feeds["attention_mask"] = np.ones((2, 1025), dtype=np.int64)
    with pytest.raises(ValueError, match="not truncated"):
        adapter.run(["logits", "act_logits"], feeds)


@pytest.mark.parametrize("input_length", [80,160])
def test_managed_npu_load_prepares_actual_first_128_shape_not_eager_64(monkeypatch, modules, tmp_path, input_length):
    np = pytest.importorskip("numpy")
    _, worker = modules
    import laya_runtime_worker as runtime_worker
    import local_ai_hub.laya_openvino as graph_policy
    prepared = []
    encoded = []
    inferred = []

    class Model:
        def reshape(self, shapes):
            self.shapes = shapes

    class Compiled:
        def get_property(self, key):
            assert key == "EXECUTION_DEVICES"
            return ["NPU"]

        def output(self, name):
            return name

        def __call__(self, values):
            inferred.append(values["input_ids"].shape)
            return {"logits": values["marker_pos"], "act_logits": np.array([[1., 2.]])}

    class Core:
        def read_model(self, _):
            return Model()

        def compile_model(self, model, *, device_name, config):
            assert device_name == "NPU" and config == {"PERFORMANCE_HINT": "LATENCY"}
            prepared.append((model.shapes["input_ids"], model.shapes["marker_pos"]))
            return Compiled()

    feed = {"input_ids": np.ones((1, input_length), dtype=np.int64), "attention_mask": np.ones((1, input_length), dtype=np.int64),
            "marker_pos": np.array([[1, 5]]), "marker_mask": np.array([[True, True]]), "qtype": np.array([0])}
    session = worker.StaticOpenVINOSession(Core(), tmp_path / "graph.onnx", "NPU", 0, qualified_shapes=[[64, 2], [128, 4]])
    q = {"context_budget": {"type": "choice", "instructions": "choose", "criteria": ["compact", "standard"]}}
    state = "canonical synthetic first input"
    def encode(actual_state, ids, internal, max_len, head_max_len):
        encoded.append((actual_state, ids, max_len, head_max_len))
        assert internal == q
        return ["encoded-by-pinned-agent"]
    def predict(actual_state, questions):
        assert (actual_state, questions) == (state, q)
        session.run(["logits", "act_logits"], feed)
        return {"answers": {"context_budget": {"choice": "standard"}}}
    agent = SimpleNamespace(session=session, cfg={"max_len": 512, "head_max_len": 192},
                            tok=SimpleNamespace(pad_token_id=0), _to_internal=lambda x: x,
                            _encode_state=encode, predict=predict)
    monkeypatch.setitem(sys.modules, "laya.agent", SimpleNamespace(Agent=SimpleNamespace(_check_question=lambda *_: None)))
    monkeypatch.setitem(sys.modules, "laya.onnx_agent", SimpleNamespace(_collate_items_numpy=lambda items, pad: feed if items == [["encoded-by-pinned-agent"]] and pad == 0 else pytest.fail("canonical collation not used")))
    monkeypatch.setitem(sys.modules, "openvino", SimpleNamespace(get_version=lambda: "fixture-version"))
    monkeypatch.setattr(worker, "load_agent", lambda *args, **kwargs: agent)
    monkeypatch.setattr(graph_policy, "recheck_npu_graph", lambda _: tmp_path / "graph.onnx")
    monkeypatch.setattr(runtime_worker, "_check_parent_checkpoint", lambda *_: None)
    payload = {"openvino_graph": {"qualified_shapes": [[64, 2], [128, 4]], "cache_root": str(tmp_path), "graph_sha256": "a" * 64},
               "initial_decision": {"state": state, "questions": q}}
    if input_length > 128:
        with pytest.raises(runtime_worker._OpenVINOFirstShapeUnqualified):
            runtime_worker._open_npu(payload, tmp_path, "pinned", {}, {})
        assert prepared == inferred == []  # No smaller unqualified shape import or native inference.
        return
    router, actual, _ = runtime_worker._open_npu(payload, tmp_path, "pinned", {}, {})
    assert actual == "NPU" and router.execution_devices == ("NPU",)
    assert prepared == [([1, 128], [1, 4])] and inferred == []
    assert encoded == [(state, ["context_budget"], 512, 192)]
    assert router.predict(state, q, model=runtime_worker.MODEL_NAME)["answers"]["context_budget"]["choice"] == "standard"
    assert prepared == [([1, 128], [1, 4])] and inferred == [(1, 128)]
