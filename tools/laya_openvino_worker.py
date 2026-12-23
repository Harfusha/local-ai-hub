"""Opt-in full Laya ONNX worker. The managed default is unchanged until real parity passes.

Generate a verified graph with model_training/export_laya_onnx.py --full.
Run with the original checkpoint, --graph, and explicit --device GPU or CPU.
Requires the existing Laya runtime plus CPU onnxruntime and OpenVINO in an isolated environment.
"""

from __future__ import annotations

import argparse
import gc
import importlib.metadata
import json
import re
import sys
from pathlib import Path


class OpenVINOSession:
    """The small session interface Laya's existing ONNXAgent decoder consumes."""

    def __init__(self, compiled, device: str):
        self.compiled = compiled
        self.execution_devices = tuple(compiled.get_property("EXECUTION_DEVICES"))
        if not self.execution_devices or any(
            actual != device and not (device == "GPU" and actual.startswith("GPU."))
            for actual in self.execution_devices
        ):
            raise RuntimeError(f"Requested OpenVINO {device}, got {self.execution_devices}")

    def run(self, names, feeds):
        results = self.compiled(feeds)
        return [results[self.compiled.output(name)] for name in names]


class StaticOpenVINOSession:
    """Use actual marker width and padded sequence buckets, one compiled shape at a time."""

    BUCKETS = (128, 256, 512, 1024)

    def __init__(self, core, graph: Path, device: str, pad_id: int):
        self.core, self.graph, self.device, self.pad_id = core, graph, device, pad_id
        self.session = None
        self.last_shape = None

    @property
    def execution_devices(self):
        return self.session.execution_devices if self.session is not None else ()

    def _compile(self, length: int, markers: int):
        shape = (1, length, markers)
        if self.session is not None and self.last_shape == shape:
            return self.session
        # A second shape can otherwise retain another copy of compiled weights in shared RAM.
        self.session = None
        self.last_shape = None
        gc.collect()
        model = self.core.read_model(str(self.graph))
        model.reshape({"input_ids": [1, length], "attention_mask": [1, length],
                       "marker_pos": [1, markers], "marker_mask": [1, markers], "qtype": [1]})
        compiled = self.core.compile_model(model, device_name=self.device,
                                           config={"INFERENCE_PRECISION_HINT": "f32"})
        self.session = OpenVINOSession(compiled, self.device)
        self.last_shape = shape
        return self.session

    def run(self, names, feeds):
        import numpy as np

        rows, length = feeds["input_ids"].shape
        marker_rows, markers = feeds["marker_pos"].shape
        if (rows < 1 or length < 1 or markers < 2 or marker_rows != rows
                or feeds["attention_mask"].shape != (rows, length)
                or feeds["marker_mask"].shape != (rows, markers)
                or feeds["qtype"].shape != (rows,)):
            raise ValueError("Invalid Laya decision tensor shapes")
        bucket = next((size for size in self.BUCKETS if length <= size), None)
        if bucket is None:
            raise ValueError(f"Laya input length {length} exceeds the static 1024-token envelope; not truncated")
        session = self._compile(bucket, markers)
        outputs = [[] for _ in names]
        for row in range(rows):
            row_feeds = {name: tensor[row:row+1] for name, tensor in feeds.items()}
            if length < bucket:
                row_feeds["input_ids"] = np.pad(row_feeds["input_ids"], ((0, 0), (0, bucket-length)),
                                                constant_values=self.pad_id)
                row_feeds["attention_mask"] = np.pad(row_feeds["attention_mask"], ((0, 0), (0, bucket-length)))
            for output, value in zip(outputs, session.run(names, row_feeds), strict=True):
                output.append(np.array(value, copy=True))
        return [np.concatenate(output, axis=0) for output in outputs]


def load_agent(checkpoint: Path, graph: Path, device: str, *, static: bool = False):
    """Use Laya's own tokenizer, temperatures, option handling, and result decoding."""
    if not re.fullmatch(r"(?:CPU|GPU(?:\.\d+)?)", device):
        raise ValueError("An explicit OpenVINO CPU or GPU device is required")
    from model_training.export_laya_onnx import verify_decision_manifest

    hashes = verify_decision_manifest(checkpoint, graph)
    import onnxruntime as ort
    import openvino as ov
    from laya.onnx_agent import ONNXAgent

    # Laya 0.4.31 cannot accept an injected session at construction. Do not let
    # it start a CUDA session before we explicitly select the OpenVINO device.
    if "CUDAExecutionProvider" in ort.get_available_providers():
        raise RuntimeError("Use an isolated CPU ONNX Runtime package for the OpenVINO Laya worker")
    agent = ONNXAgent(str(checkpoint), onnx_path=str(graph), expected_sha256=hashes)
    agent.session = None
    gc.collect()
    core = ov.Core()
    if static:
        agent.session = StaticOpenVINOSession(core, graph, device, agent.tok.pad_token_id)
        return agent
    # OpenVINO may choose BF16/FP16 automatically. Laya confidence is calibrated
    # on the original model, so retain FP32 for the first parity-qualified path.
    compiled = core.compile_model(core.read_model(str(graph)), device_name=device,
                                  config={"INFERENCE_PRECISION_HINT": "f32"})
    agent.session = OpenVINOSession(compiled, device)
    return agent


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--graph", required=True, type=Path)
    parser.add_argument("--device", default="GPU")
    parser.add_argument("--static", action="store_true", help="Compile bounded batch-1 sequence/marker shapes on demand")
    args = parser.parse_args(argv)
    # Support the same bounded JSON-lines messages as the existing managed worker.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from laya_runtime_worker import MAX_LINE_BYTES, _reply
    agent = None
    try:
        agent = load_agent(args.checkpoint.resolve(strict=True), args.graph.resolve(strict=True), args.device,
                           static=args.static)
        _reply({"success": True, "loaded": True, "device": args.device,
                "execution_devices": agent.session.execution_devices,
                "device_pending": args.static,
                "precision_hint": "f32",
                "version": importlib.metadata.version("laya")})
        for raw in sys.stdin.buffer:
            if len(raw) > MAX_LINE_BYTES:
                raise ValueError("Worker request exceeds the size limit")
            request = json.loads(raw)
            if not isinstance(request, dict):
                raise ValueError("Worker request must be an object")
            if request.get("action") == "close":
                agent.session = None
                _reply({"success": True, "closed": True})
                return 0
            state, questions = request.get("state"), request.get("questions")
            if request.get("action") != "predict" or type(state) is not str or type(questions) is not dict:
                raise ValueError("Expected a typed Laya predict request")
            result = agent.predict(state, questions)
            if type(result) is not dict:
                raise RuntimeError("Laya returned an invalid result")
            result.setdefault("routing", {"model": "local-ai-hub-multilingual", "repo": str(args.checkpoint),
                                          "reason": "explicit verified OpenVINO Laya checkpoint"})
            _reply({"success": True, "result": result, "execution_devices": agent.session.execution_devices,
                    **({"static_shape": agent.session.last_shape} if args.static else {})})
        return 0
    except Exception as exc:
        _reply({"success": False, "error": f"{type(exc).__name__}: {str(exc)[:384]}"})
        return 1
    finally:
        if agent is not None:
            agent.session = None


if __name__ == "__main__":
    raise SystemExit(main())
