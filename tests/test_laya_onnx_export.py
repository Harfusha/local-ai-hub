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
