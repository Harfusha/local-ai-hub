"""Persistent JSON-lines worker for Laya's isolated optional environment."""

from __future__ import annotations

import importlib
import importlib.metadata
import inspect
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any


MODEL_NAME = "local-ai-hub-multilingual"
MAX_LINE_BYTES = 64 * 1024
protocol_stdout = sys.stdout
# Third-party model loading may print progress. Keep stdout exclusively for the
# bounded parent/worker protocol.
sys.stdout = sys.stderr


def _reply(value: dict[str, Any]) -> None:
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=_json_default)
    frame = (raw + "\n").encode("utf-8")
    if len(frame) > MAX_LINE_BYTES:
        raise ValueError("Laya worker response exceeds the size limit")
    protocol_stdout.buffer.write(frame)
    protocol_stdout.buffer.flush()


def _json_default(value: Any) -> Any:
    item = getattr(value, "item", None)
    if callable(item):
        return item()
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        return tolist()
    raise TypeError(f"unsupported Laya result value: {type(value).__name__}")


def _device_of(agent: Any) -> str:
    body = getattr(agent, "model", None)
    parameters = getattr(body, "parameters", None)
    if not callable(parameters):
        raise RuntimeError("Laya model does not expose parameter placement")
    try:
        parameter = next(iter(parameters()))
    except StopIteration as exc:
        raise RuntimeError("Laya model has no parameters") from exc
    device = getattr(parameter, "device", None)
    if device is None:
        raise RuntimeError("Laya model device is unavailable")
    return str(device)


def _check_parent_checkpoint(checkpoint: Path, revision: str, hashes: dict[str, str], receipt: Any) -> None:
    """Check the exact process-local parent proof without reopening model bytes."""
    from local_ai_hub.trained_models import observe_hash_manifest

    if (type(receipt) is not dict or set(receipt) != {"path", "revision", "hashes", "files"}
            or receipt["path"] != str(checkpoint.resolve(strict=True)) or receipt["revision"] != revision
            or receipt["hashes"] != hashes
            or not {"model.safetensors", "tokenizer/tokenizer.json"}.issubset(hashes)):
        raise ValueError("managed Laya checkpoint receipt is invalid")
    current = [[name, path, list(identity)] for name, path, identity in observe_hash_manifest(checkpoint, hashes)]
    if receipt["files"] != current:
        raise ValueError("managed Laya checkpoint changed after parent verification")


class _OpenVINOCacheNotReady(RuntimeError):
    pass


class _OpenVINORuntimeNotReady(RuntimeError):
    """The optional provider is not installed yet; no model load was attempted."""


class _OpenVINOFirstShapeUnqualified(RuntimeError):
    pass


class _OpenVINORouter:
    def __init__(self, agent: Any):
        self.agent = agent
        self.loaded = {MODEL_NAME: agent}

    @property
    def execution_devices(self) -> tuple[str, ...]:
        return self.agent.session.execution_devices if self.loaded else ()

    @property
    def npu_placement(self):
        return getattr(self.agent.session, "npu_placement", None) if self.loaded else None

    @property
    def device_name(self) -> str:
        proof = self.npu_placement
        return proof["device_name"] if proof is not None else str(self.agent.session.core.get_property("NPU", "FULL_DEVICE_NAME"))[:160]

    def predict(self, state: str, questions: dict[str, Any], *, model: str) -> dict[str, Any]:
        if model not in self.loaded:
            raise RuntimeError("Laya OpenVINO agent is not resident")
        self.agent.session.inference_started = False
        result = self.agent.predict(state, questions)
        if self.npu_placement is not None and not self.agent.session.inference_started:
            raise RuntimeError("OpenVINO 5.1 NPU inference was not observed")
        return result

    def unload(self, model: str) -> None:
        self.agent.session = None
        self.loaded.pop(model, None)


def _open_npu(payload: dict[str, Any], checkpoint: Path, revision: str, hashes: dict[str, str], receipt: Any):
    from local_ai_hub.laya_openvino import recheck_npu_graph
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from laya_openvino_worker import load_agent, prepare_first_static_shape, UnqualifiedOpenVINOShape
    try:
        import openvino as ov
    except ModuleNotFoundError as exc:
        if exc.name != "openvino":
            raise
        # Setup may install this optional provider after Hub startup. Only
        # absence of the top-level module before any model load is transient.
        raise _OpenVINORuntimeNotReady("Optional OpenVINO runtime is not installed yet") from exc

    graph_receipt = payload.get("openvino_graph")
    if not isinstance(graph_receipt, dict):
        raise ValueError("Managed NPU Laya requires a graph receipt")
    graph = recheck_npu_graph(graph_receipt)
    agent = load_agent(checkpoint, graph, "NPU", static=True, verified=True,
        qualified_shapes=graph_receipt["qualified_shapes"], cache_root=Path(graph_receipt["cache_root"]),
        graph_sha256=graph_receipt["graph_sha256"], require_cache=True)
    router = _OpenVINORouter(agent)
    try:
        # A static uncompiled graph is not proof of actual NPU placement.
        initial = payload.get("initial_decision")
        if initial is not None:
            if type(initial) is not dict or set(initial) != {"state", "questions"}:
                raise ValueError("invalid first Laya decision input")
            try:
                # Choose the cached shape for the actual typed input, not an
                # arbitrary smaller cache which would immediately be replaced.
                prepare_first_static_shape(agent, initial["state"], initial["questions"])
            except UnqualifiedOpenVINOShape as exc:
                raise _OpenVINOFirstShapeUnqualified("First Laya NPU input is not cache-qualified") from exc
        else:
            # Installation-only verification has no actual decision input.
            for length, markers in graph_receipt["qualified_shapes"]:
                try:
                    agent.session._compile(length, markers)
                    break
                except UnqualifiedOpenVINOShape:
                    continue
        from local_ai_hub.openvino_npu_placement import npu_placement_matches

        if not npu_placement_matches(ov.get_version(), list(router.execution_devices), router.npu_placement):
            raise _OpenVINOCacheNotReady("No cached, parity-qualified Laya NPU shape is available")
        _check_parent_checkpoint(checkpoint, revision, hashes, receipt)
        recheck_npu_graph(graph_receipt)
        return router, "NPU", ov.get_version()
    except Exception:
        router.unload(MODEL_NAME)
        raise


def _open(payload: dict[str, Any], *, managed_verified: bool = False) -> tuple[Any, str, str]:
    checkpoint = Path(payload.get("checkpoint_path", ""))
    revision = payload.get("revision")
    hashes = payload.get("expected_sha256")
    device = payload.get("device")
    if not checkpoint.is_absolute() or checkpoint.name != revision:
        raise ValueError("checkpoint path and pinned revision do not match")
    if not isinstance(hashes, dict) or not hashes:
        raise ValueError("pinned checkpoint hashes are required")
    if not isinstance(device, str) or not device:
        raise ValueError("selected Laya device is invalid")
    receipt = payload.get("verified_checkpoint")
    if managed_verified:
        _check_parent_checkpoint(checkpoint, revision, hashes, receipt)
    elif "verified_checkpoint" in payload:
        raise ValueError("managed checkpoint receipt requires the owned worker mode")
    if device == "NPU":
        if not managed_verified:
            raise ValueError("NPU Laya requires the managed checkpoint and graph receipts")
        return _open_npu(payload, checkpoint, revision, hashes, receipt)
    if "openvino_graph" in payload or "initial_decision" in payload:
        raise ValueError("OpenVINO graph receipt and initial decision are restricted to the exact NPU route")

    module = importlib.import_module("laya")
    router_type = getattr(module, "Router", None)
    if not callable(router_type):
        raise RuntimeError("installed Laya runtime does not expose Router")
    try:
        parameters = inspect.signature(router_type).parameters
    except (TypeError, ValueError) as exc:
        raise RuntimeError("cannot verify installed Laya Router API") from exc
    accepts_extra = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values())

    def accepts(name: str) -> bool:
        return name in parameters or accepts_extra

    options: dict[str, Any] = {
        "models": {MODEL_NAME: str(checkpoint)},
        "device": device,
        "default": MODEL_NAME,
        "max_loaded": 1,
        "preload": False,
    }
    if accepts("sha256_digests"):
        # An explicit empty per-model pin masks the Router's ambient digest
        # fallback only after the parent has verified this exact local snapshot.
        options["sha256_digests"] = {MODEL_NAME: {} if managed_verified and "sha256_digests" in parameters else hashes}
    elif accepts("agent_kwargs"):
        options["agent_kwargs"] = {"expected_sha256": hashes}
    else:
        raise RuntimeError("Laya Router cannot verify pinned checkpoint hashes")
    if accepts("vega"):
        options["vega"] = False

    router = router_type(**options)
    load = getattr(router, "load", None)
    unload = getattr(router, "unload", None)
    loaded = getattr(router, "loaded", None)
    if not callable(load) or not callable(unload) or loaded is None:
        raise RuntimeError("Laya Router lacks its public load/unload API")
    if loaded:
        unload()
        if getattr(router, "loaded", None):
            raise RuntimeError("preloaded Laya model cleanup was not confirmed")
        raise RuntimeError("Laya Router unexpectedly preloaded a model")

    if managed_verified:
        _check_parent_checkpoint(checkpoint, revision, hashes, receipt)
    agent = load(MODEL_NAME)
    if agent is None or MODEL_NAME not in router.loaded:
        raise RuntimeError("Laya Router did not retain the requested checkpoint")
    if managed_verified:
        try:
            _check_parent_checkpoint(checkpoint, revision, hashes, receipt)
        except Exception:
            unload(MODEL_NAME)
            if MODEL_NAME in router.loaded:
                raise RuntimeError("changed Laya checkpoint cleanup was not confirmed")
            raise
    actual_device = _device_of(agent)
    if actual_device != device:
        try:
            unload(MODEL_NAME)
        finally:
            if MODEL_NAME in getattr(router, "loaded", {}):
                raise RuntimeError("Laya device mismatch and unload was not confirmed")
        raise RuntimeError("Laya model loaded on a different device")
    try:
        version = importlib.metadata.version("laya")
    except importlib.metadata.PackageNotFoundError:
        version = str(getattr(module, "__version__", "unreported"))
    return router, actual_device, version


def main(*, managed_verified: bool = False) -> int:
    router = None
    failed = False
    for raw in sys.stdin.buffer:
        if len(raw) > MAX_LINE_BYTES:
            _reply({"success": False, "error": "worker request exceeds the size limit"})
            failed = True
            break
        try:
            request = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            _reply({"success": False, "error": "worker request is invalid JSON"})
            failed = True
            break
        if type(request) is not dict:
            _reply({"success": False, "error": "worker request must be an object"})
            failed = True
            break
        action = request.get("action")
        try:
            if action == "load" and router is None:
                router, device, version = (_open(request, managed_verified=True) if managed_verified else _open(request))
                _reply({"success": True, "loaded": True, "device": device, "version": version,
                        **({"execution_devices": router.execution_devices, "device_name": router.device_name,
                            **({"npu_placement": router.npu_placement} if router.npu_placement is not None else {})}
                           if isinstance(router, _OpenVINORouter) else {})})
            elif action == "predict" and router is not None:
                state, questions = request.get("state"), request.get("questions")
                if type(state) is not str or type(questions) is not dict:
                    raise ValueError("typed Laya input must contain serialized state and questions")
                try:
                    result = router.predict(state, questions, model=MODEL_NAME)
                except Exception as exc:
                    if isinstance(router, _OpenVINORouter):
                        from laya_openvino_worker import UnqualifiedOpenVINOShape
                        if isinstance(exc, UnqualifiedOpenVINOShape) and not router.agent.session.inference_started:
                            _reply({"success": False, "error_code": "laya_openvino_shape_unqualified",
                                    "operation_not_started": True})
                            continue
                    raise
                if type(result) is not dict:
                    raise ValueError("Laya returned an invalid result")
                _reply({"success": True, "result": result,
                        **({"execution_devices": router.execution_devices,
                            **({"npu_placement": router.npu_placement} if router.npu_placement is not None else {})}
                           if isinstance(router, _OpenVINORouter) else {})})
            elif action == "close" and router is not None:
                router.unload(MODEL_NAME)
                loaded = getattr(router, "loaded", None)
                if loaded is None or MODEL_NAME in loaded:
                    raise RuntimeError("Laya Router unload was not confirmed")
                router = None
                _reply({"success": True, "closed": True})
                return 0
            else:
                raise ValueError("unsupported worker action")
        except Exception as exc:
            _reply({"success": False, "error": f"{type(exc).__name__}: {str(exc)[:384]}",
                    **({"error_code": "laya_npu_cache_not_ready"} if isinstance(exc, _OpenVINOCacheNotReady) else {}),
                    **({"error_code": "laya_npu_runtime_not_ready", "operation_not_started": True}
                       if isinstance(exc, _OpenVINORuntimeNotReady) else {}),
                    **({"error_code": "laya_openvino_shape_unqualified", "operation_not_started": True}
                       if isinstance(exc, _OpenVINOFirstShapeUnqualified) else {})})
            failed = True
            break

    if router is not None:
        try:
            router.unload(MODEL_NAME)
            if MODEL_NAME in getattr(router, "loaded", {}):
                failed = True
        except Exception:
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:] in (["--devices"], ["--devices-openvino-npu"]):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        from local_ai_hub.laya_runtime import discover_torch_devices, discover_openvino_npu_devices

        devices = discover_torch_devices()
        if sys.argv[1:] == ["--devices-openvino-npu"]:
            devices += discover_openvino_npu_devices()
        protocol_stdout.write(json.dumps([asdict(device) for device in devices]) + "\n")
        raise SystemExit(0)
    if sys.argv[1:] == ["--managed-verified-checkpoint"]:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        raise SystemExit(main(managed_verified=True))
    raise SystemExit(main())
