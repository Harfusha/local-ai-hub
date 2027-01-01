"""Opt-in full Laya ONNX worker. The managed default is unchanged until real parity passes.

Generate a verified graph with model_training/export_laya_onnx.py --full.
Run with the original checkpoint, --graph, and explicit --device GPU, NPU or CPU.
Requires the pinned Laya runtime plus OpenVINO in its isolated environment; no ORT session is created.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import importlib.metadata
import json
import re
import sys
import threading
import tempfile
from pathlib import Path


class UnqualifiedOpenVINOShape(RuntimeError):
    """No inference started for a shape without a qualified, cached placement."""


def _linked(path: Path) -> bool:
    try:
        return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)
    except FileNotFoundError:
        return False


class OpenVINOSession:
    """The small session interface Laya's existing ONNXAgent decoder consumes."""

    def __init__(self, compiled, device: str, *, core=None, runtime_version=None, npu_probe=None):
        self.compiled = compiled
        self.npu_placement = None
        reported = compiled.get_property("EXECUTION_DEVICES")
        self.execution_devices = (reported,) if isinstance(reported, str) else tuple(reported)
        openvino51_npu = False
        if device == "NPU":
            from local_ai_hub.openvino_npu_placement import is_openvino51, observe_openvino51_npu, npu_placement_matches

            openvino51_npu = is_openvino51(runtime_version)
        if openvino51_npu:
            after = observe_openvino51_npu(core, runtime_version)
            if (after != npu_probe or type(reported) not in (list, tuple)
                    or not npu_placement_matches(runtime_version, list(reported), after)):
                raise RuntimeError("OpenVINO 5.1 compiled NPU placement differs from the physical device")
            self.npu_placement = after
        elif not self.execution_devices or any(
            actual != device and not (device == "GPU" and actual.startswith("GPU."))
            for actual in self.execution_devices
        ):
            raise RuntimeError(f"Requested OpenVINO {device}, got {self.execution_devices}")

    def _checked_execution(self):
        if self.npu_placement is not None:
            reported = self.compiled.get_property("EXECUTION_DEVICES")
            if type(reported) not in (list, tuple) or tuple(reported) != self.execution_devices:
                raise RuntimeError("OpenVINO NPU placement changed during dispatch")

    def run(self, names, feeds):
        self._checked_execution()
        results = self.compiled(feeds)
        self._checked_execution()
        return [results[self.compiled.output(name)] for name in names]


class StaticOpenVINOSession:
    """Use actual marker width and padded sequence buckets, one compiled shape at a time."""

    BUCKETS = (128, 256, 512, 1024)

    def __init__(self, core, graph: Path, device: str, pad_id: int, *,
                 qualified_shapes=None, cache_root: Path | None = None,
                 graph_sha256: str | None = None, runtime_version: str | None = None,
                 require_cache: bool = False, identity_check=None):
        self.core, self.graph, self.device, self.pad_id = core, graph, device, pad_id
        self.runtime_version = runtime_version
        self.session = None
        self.last_shape = None
        self.inference_started = False
        self.qualified_shapes = (tuple(sorted({tuple(shape) for shape in qualified_shapes}))
                                 if qualified_shapes is not None else None)
        self.cache_root = cache_root
        self.require_cache = require_cache
        self.identity_check = identity_check
        self.cache_identity = None
        if cache_root is not None:
            if (device != "NPU" or not isinstance(graph_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", graph_sha256)
                    or not isinstance(runtime_version, str) or not runtime_version):
                raise ValueError("NPU compile cache requires a verified graph and runtime identity")
            self.cache_identity = {
                "graph_sha256": graph_sha256, "runtime_version": runtime_version, "device": device,
                "architecture": str(core.get_property(device, "DEVICE_ARCHITECTURE")),
                "driver": str(core.get_property(device, "NPU_DRIVER_VERSION")),
                "compiler": str(core.get_property(device, "NPU_COMPILER_VERSION")),
                "performance_hint": "LATENCY",
            }
            if any(not value or value == "None" for value in self.cache_identity.values()):
                raise ValueError("NPU compile cache device identity is incomplete")

    @property
    def execution_devices(self):
        return self.session.execution_devices if self.session is not None else ()

    @property
    def npu_placement(self):
        return self.session.npu_placement if self.session is not None else None

    @staticmethod
    def _cache_artifacts(directory: Path) -> list[list[str | int]]:
        # OpenVINO owns the compiled bytes; verify the exact prepared inventory
        # and the native cache-hit receipt rather than hashing large blobs on
        # every shape transition. No query or tensor data is written here.
        blobs = sorted(directory.glob("*.blob"))
        if not blobs or len(blobs) > 16 or any(_linked(p) or not p.is_file() for p in blobs):
            raise ValueError("OpenVINO compiled cache artifact is missing or linked")
        return [[path.name, info.st_size, info.st_mtime_ns] for path in blobs for info in (path.stat(),)]

    def _cache_location(self, shape):
        identity = {**self.cache_identity, "shape": list(shape)}
        key = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        cache = self.cache_root / key
        if (_linked(self.cache_root) or _linked(cache) or cache.resolve().parent != self.cache_root.resolve()):
            raise ValueError("OpenVINO compile cache path is not owned")
        return cache, cache / "identity.json", identity

    def cache_ready(self, length: int, markers: int) -> bool:
        if self.cache_root is None:
            return False
        try:
            cache, marker, identity = self._cache_location((1, length, markers))
            prepared = {"identity": identity, "artifacts": self._cache_artifacts(cache)}
            return (not _linked(marker) and marker.stat().st_size <= 16 * 1024
                    and json.loads(marker.read_text(encoding="utf-8")) == prepared)
        except (OSError, ValueError, UnicodeError):
            return False

    def _compile(self, length: int, markers: int):
        shape = (1, length, markers)
        if self.qualified_shapes is not None and (length, markers) not in self.qualified_shapes:
            raise UnqualifiedOpenVINOShape("Laya static shape has not passed device parity")
        if self.session is not None and self.last_shape == shape:
            return self.session
        cache = None
        marker = None
        identity = None
        if self.cache_root is not None:
            cache, marker, identity = self._cache_location(shape)
            if self.require_cache:
                try:
                    prepared = {"identity": identity, "artifacts": self._cache_artifacts(cache)}
                    if (_linked(marker) or marker.stat().st_size > 16 * 1024
                            or json.loads(marker.read_text(encoding="utf-8")) != prepared):
                        raise ValueError("cache identity not ready")
                except (OSError, ValueError, UnicodeError) as exc:
                    raise UnqualifiedOpenVINOShape("No qualified OpenVINO cache for this Laya shape") from exc
            else:
                cache.mkdir(parents=True, exist_ok=True)
            self.core.set_property({"CACHE_DIR": str(cache)})
        # A second shape can otherwise retain another copy of compiled weights in shared RAM.
        self.session = None
        self.last_shape = None
        gc.collect()
        model = self.core.read_model(str(self.graph))
        model.reshape({"input_ids": [1, length], "attention_mask": [1, length],
                       "marker_pos": [1, markers], "marker_mask": [1, markers], "qtype": [1]})
        config = {"PERFORMANCE_HINT": "LATENCY"} if self.device == "NPU" else {"INFERENCE_PRECISION_HINT": "f32"}
        npu_probe = None
        if self.device == "NPU":
            from local_ai_hub.openvino_npu_placement import is_openvino51, observe_openvino51_npu

            if is_openvino51(self.runtime_version):
                npu_probe = observe_openvino51_npu(self.core, self.runtime_version)
        compiled = self.core.compile_model(model, device_name=self.device, config=config)
        self.session = OpenVINOSession(compiled, self.device, core=self.core,
                                       runtime_version=self.runtime_version, npu_probe=npu_probe)
        self.last_shape = shape
        if self.identity_check is not None:
            self.identity_check()
        if self.require_cache and (compiled.get_property("LOADED_FROM_CACHE") is not True
                                   or self._cache_artifacts(cache) != prepared["artifacts"]):
            self.session = self.last_shape = None
            raise UnqualifiedOpenVINOShape("OpenVINO did not confirm a compiled NPU cache hit")
        if marker is not None and not self.require_cache:
            # Only a successfully compiled, exact-device artifact permits a
            # subsequent managed cache-only session. No inference inputs saved.
            prepared = {"identity": identity, "artifacts": self._cache_artifacts(cache)}
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache, delete=False) as handle:
                json.dump(prepared, handle, sort_keys=True)
                temporary = Path(handle.name)
            try:
                temporary.replace(marker)
            finally:
                temporary.unlink(missing_ok=True)
        return self.session

    def _shape_for_feeds(self, feeds):
        rows, length = feeds["input_ids"].shape
        marker_rows, markers = feeds["marker_pos"].shape
        if (rows < 1 or length < 1 or markers < 2 or marker_rows != rows
                or feeds["attention_mask"].shape != (rows, length)
                or feeds["marker_mask"].shape != (rows, markers)
                or feeds["qtype"].shape != (rows,)):
            raise ValueError("Invalid Laya decision tensor shapes")
        shape = (next(((size, width) for size, width in self.qualified_shapes
                       if length <= size and markers <= width), None)
                 if self.qualified_shapes is not None else
                 next(((size, markers) for size in self.BUCKETS if length <= size), None))
        if shape is None:
            if self.qualified_shapes is not None:
                raise UnqualifiedOpenVINOShape("Laya input exceeds qualified OpenVINO shape; not truncated")
            raise ValueError(f"Laya input length {length} exceeds the static 1024-token envelope; not truncated")
        bucket, marker_bucket = shape
        return rows, length, markers, bucket, marker_bucket

    def prepare(self, feeds):
        """Load only the qualified shape needed by the real first request; no inference."""
        _, _, _, bucket, marker_bucket = self._shape_for_feeds(feeds)
        self._compile(bucket, marker_bucket)

    def run(self, names, feeds):
        import numpy as np

        rows, length, markers, bucket, marker_bucket = self._shape_for_feeds(feeds)
        session = self._compile(bucket, marker_bucket)
        outputs = [[] for _ in names]
        for row in range(rows):
            row_feeds = {name: tensor[row:row+1] for name, tensor in feeds.items()}
            if length < bucket:
                row_feeds["input_ids"] = np.pad(row_feeds["input_ids"], ((0, 0), (0, bucket-length)),
                                                constant_values=self.pad_id)
                row_feeds["attention_mask"] = np.pad(row_feeds["attention_mask"], ((0, 0), (0, bucket-length)))
            if markers < marker_bucket:
                row_feeds["marker_pos"] = np.pad(row_feeds["marker_pos"], ((0, 0), (0, marker_bucket-markers)))
                row_feeds["marker_mask"] = np.pad(row_feeds["marker_mask"], ((0, 0), (0, marker_bucket-markers)),
                                                  constant_values=False)
            self.inference_started = True
            for name, output, value in zip(names, outputs, session.run(names, row_feeds), strict=True):
                output.append(np.array(value[:, :markers] if name == "logits" else value, copy=True))
        return [np.concatenate(output, axis=0) for output in outputs]


def prepare_first_static_shape(agent, state: str, questions: dict) -> None:
    """Use the pinned ONNXAgent's own encoding and padding, without running a graph."""
    from laya.agent import Agent
    from laya.onnx_agent import _collate_items_numpy

    if type(state) is not str or type(questions) is not dict or not questions:
        raise ValueError("typed Laya shape preparation requires state and questions")
    ids = list(questions)
    for qid in ids:
        Agent._check_question(qid, questions[qid])
    internal = {qid: agent._to_internal(questions[qid]) for qid in ids}
    items = agent._encode_state(state, ids, internal, agent.cfg.get("max_len", 512),
                                agent.cfg.get("head_max_len", 192))
    # Mirror the pinned single-state predict_batch collation. Normal prediction
    # still uses its upstream encoder/decoder; these local tensors are discarded.
    agent.session.prepare(_collate_items_numpy([items], agent.tok.pad_token_id))


def _decoder_without_ort(checkpoint: Path):
    """The pinned ONNXAgent has no injected-session constructor; initialize only its decoder state.

    Keep the upstream question encoding, calibrated probabilities, hooks and
    result decoder unchanged. The version guard makes a future upstream
    constructor change explicit instead of silently changing decision quality.
    The caller has already verified the local checkpoint and decision graph.
    """
    if importlib.metadata.version("laya") != "0.4.31":
        raise RuntimeError("Unsupported Laya decoder version for OpenVINO session injection")
    from laya.onnx_agent import ONNXAgent
    from laya.hooks import normalise_hooks
    from laya.common import clamp_temperature, resolve_lang_temperatures
    from transformers import AutoTokenizer

    agent = ONNXAgent.__new__(ONNXAgent)
    agent.hooks = normalise_hooks(None, None, None)
    agent.hooks_raise = agent.hooks_concurrent = True
    agent.hooks_timeout = agent._hooks_lock = None
    agent._hooks_mutex = threading.Lock()
    agent.model_id = agent.model_id_or_path = str(checkpoint)
    agent.subfolder = agent.revision = None
    agent.cfg = json.loads((checkpoint / "rl_agent_config.json").read_text(encoding="utf-8"))
    if agent.cfg.get("option_layout", "sequential") != "sequential":
        raise ValueError("Laya ONNX decoder requires the verified sequential option layout")
    agent.tok = AutoTokenizer.from_pretrained(str(checkpoint / "tokenizer"), local_files_only=True)
    agent.temperature_raw = agent.cfg.get("temperature", [1.0, 1.0, 1.0])
    agent.temperature_by_options_raw = agent.cfg.get("temperature_by_options", {})
    agent.temperature = [clamp_temperature(t) for t in agent.temperature_raw]
    agent.temperature_by_options = {key: clamp_temperature(value) for key, value in agent.temperature_by_options_raw.items()}
    agent.binning_map = None
    agent.lang_temperatures = resolve_lang_temperatures(None, agent.temperature_raw)
    agent.session = None
    return agent


def load_agent(checkpoint: Path, graph: Path, device: str, *, static: bool = False,
               verified: bool = False, qualified_shapes=None, cache_root: Path | None = None,
               graph_sha256: str | None = None, require_cache: bool = False):
    """Reject retired neural Decision runtime, even for pre-verified graphs."""
    raise RuntimeError("neural Laya Decision runtime retired; use classical CPU Decision artifacts")
    if not re.fullmatch(r"(?:CPU|NPU|GPU(?:\.\d+)?)", device):
        raise ValueError("An explicit OpenVINO CPU, GPU or NPU device is required")
    if device == "NPU" and (not static or not qualified_shapes):
        raise ValueError("OpenVINO NPU requires explicitly parity-qualified static shapes")
    if not verified:
        from model_training.export_laya_onnx import decision_manifest_path, verify_decision_manifest
        verify_decision_manifest(checkpoint, graph)
        if cache_root is not None:
            manifest_hash = json.loads(decision_manifest_path(graph).read_text(encoding="utf-8"))["graph_sha256"]
            if graph_sha256 is not None and graph_sha256 != manifest_hash:
                raise ValueError("Pinned OpenVINO graph differs from its export manifest")
            graph_sha256 = manifest_hash
    import openvino as ov

    agent = _decoder_without_ort(checkpoint)
    core = ov.Core()
    if static:
        agent.session = StaticOpenVINOSession(core, graph, device, agent.tok.pad_token_id,
            qualified_shapes=qualified_shapes, cache_root=cache_root, graph_sha256=graph_sha256,
            runtime_version=ov.get_version(), require_cache=require_cache)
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
    parser.add_argument("--qualified-shape", nargs=2, type=int, action="append", metavar=("LENGTH", "MARKERS"),
                        help="Only a shape with an actual device parity receipt")
    parser.add_argument("--cache-directory", type=Path, help="Owned local compiled NPU cache root")
    parser.add_argument("--prepare-cache", action="store_true", help="Compile only previously qualified static shapes, then exit")
    parser.add_argument("--managed-prepare-cache", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    # Support the same bounded JSON-lines messages as the existing managed worker.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if args.device == "NPU":
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from laya_runtime_worker import MAX_LINE_BYTES, _reply
    agent = None
    try:
        if args.prepare_cache:
            if args.device != "NPU" or not args.static or not args.qualified_shape or args.cache_directory is None:
                raise ValueError("NPU cache preparation requires explicit qualified static shapes and an owned cache directory")
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
            from local_ai_hub.gpu_monitor import get_system_power_status
            from local_ai_hub.background_gpu import _host_memory_admission
            if get_system_power_status().get("on_battery") is not False or _host_memory_admission(4 * 1024**3) is not None:
                raise RuntimeError("Prepare the NPU cache while on AC with actual host memory headroom")
            # Inspect the tiny local cache receipt first. Existing qualified
            # shapes need neither model/tokenizer construction nor compilation.
            import openvino as ov
            from model_training.export_laya_onnx import decision_manifest_path, verify_decision_manifest
            checkpoint, graph = args.checkpoint.resolve(strict=True), args.graph.resolve(strict=True)
            digest = json.loads(decision_manifest_path(graph).read_text(encoding="utf-8"))["graph_sha256"]
            verified = False
            graph_identity = None
            def identity_check():
                if args.managed_prepare_cache:
                    recheck_npu_graph(graph_receipt)
                    _check_parent_checkpoint(checkpoint, checkpoint.name, checkpoint_receipt["hashes"], checkpoint_receipt)
                else:
                    info = graph.stat()
                    if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != graph_identity:
                        raise ValueError("Laya graph changed during compilation")
            if args.managed_prepare_cache:
                from local_ai_hub.laya_openvino import recheck_npu_graph
                from laya_runtime_worker import _check_parent_checkpoint
                raw = sys.stdin.buffer.readline(MAX_LINE_BYTES + 1)
                if len(raw) > MAX_LINE_BYTES:
                    raise ValueError("Managed NPU cache receipt is too large")
                receipt = json.loads(raw)
                graph_receipt, checkpoint_receipt = receipt["graph"], receipt["checkpoint"]
                if (recheck_npu_graph(graph_receipt) != graph or graph_receipt["graph_sha256"] != digest
                        or graph_receipt["qualified_shapes"] != args.qualified_shape
                        or Path(graph_receipt["cache_root"]) != args.cache_directory.resolve()):
                    raise ValueError("Managed NPU cache receipt does not match the requested graph and shapes")
                _check_parent_checkpoint(checkpoint, checkpoint.name, checkpoint_receipt["hashes"], checkpoint_receipt)
                verified = True
            core = ov.Core()
            candidate = {"provider": "openvino", "device": "NPU", "device_class": "npu",
                "device_name": str(core.get_property("NPU", "FULL_DEVICE_NAME"))[:160],
                "runtime_version": str(ov.get_version())[:160], "available": True, "supports_laya": True}
            session = StaticOpenVINOSession(core, graph, "NPU", 0, qualified_shapes=args.qualified_shape,
                cache_root=args.cache_directory.resolve(), graph_sha256=digest, runtime_version=ov.get_version(),
                identity_check=identity_check)
            for length, markers in args.qualified_shape:
                if session.cache_ready(length, markers):
                    _reply({"success": True, "shape": [1, length, markers], "cache_prepared": False,
                            "cache_ready": True, "candidate": candidate})
                    continue
                if not verified:
                    verify_decision_manifest(checkpoint, graph)
                    info = graph.stat()
                    graph_identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
                    verified = True
                if get_system_power_status().get("on_battery") is not False or _host_memory_admission(4 * 1024**3) is not None:
                    raise RuntimeError("NPU cache preparation deferred because resources changed")
                session._compile(length, markers)
                _reply({"success": True, "shape": [1, length, markers], "execution_devices": session.execution_devices,
                        **({"npu_placement": session.npu_placement} if session.npu_placement is not None else {}),
                        "cache_prepared": True, "cache_ready": True, "candidate": candidate})
            return 0
        agent = load_agent(args.checkpoint.resolve(strict=True), args.graph.resolve(strict=True), args.device,
                           static=args.static, qualified_shapes=args.qualified_shape,
                           cache_root=args.cache_directory.resolve() if args.cache_directory else None)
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
                    **({"npu_placement": agent.session.npu_placement} if agent.session.npu_placement is not None else {}),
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
