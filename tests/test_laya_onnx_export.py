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
