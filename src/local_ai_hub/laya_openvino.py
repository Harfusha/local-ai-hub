"""Local, graph-pinned NPU qualification for the existing isolated Laya worker."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping

from .trained_models import observe_hash_manifest, verified_hash_manifest_receipt

_SOURCE_FILES = {"model.safetensors", "rl_agent_config.json", "encoder/config.json",
                 "tokenizer/tokenizer.json", "tokenizer/tokenizer_config.json"}


def configured_npu_graph(config: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """An unconfigured or unqualified optional NPU never replaces a working device."""
    try:
        laya = (config or {}).get("laya", {})
        if laya.get("enabled", True) is False:
            return None
        cfg = laya.get("runtime", {}).get("openvino_npu", {})
        if not isinstance(cfg, Mapping) or not cfg.get("graph_path"):
            return None
        graph = Path(cfg["graph_path"])
        digest, shapes = cfg.get("graph_sha256"), cfg.get("qualified_shapes")
        if (not graph.is_absolute() or graph.is_symlink() or graph.suffix != ".onnx"
                or not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None
                or not isinstance(shapes, list) or not 1 <= len(shapes) <= 32
                or any(not isinstance(shape, list) or len(shape) != 2 or
                       type(shape[0]) is not int or not 64 <= shape[0] <= 1024 or
                       type(shape[1]) is not int or not 2 <= shape[1] <= 32 for shape in shapes)):
            return None
        return {"graph_path": str(graph.resolve(strict=True)), "graph_sha256": digest,
                "qualified_shapes": sorted([list(shape) for shape in set(tuple(item) for item in shapes)]),
                "cache_root": str(graph.parent.resolve(strict=True) / "compiled-openvino")}
    except (OSError, TypeError, ValueError, AttributeError):
        return None


def verified_npu_graph(settings: Mapping[str, Any], checkpoint_hashes: Mapping[str, str]) -> dict[str, Any]:
    """Bind the full graph's local export manifest and pinned digest once per identity."""
    graph = Path(settings["graph_path"])
    digest = settings["graph_sha256"]
    manifest_path = graph.with_suffix(graph.suffix + ".json")
    if manifest_path.is_symlink() or manifest_path.stat().st_size > 64 * 1024:
        raise ValueError("Invalid Laya decision graph manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sources = manifest.get("source_sha256")
    if (manifest.get("format") != "laya-decisions-fp32-v1" or manifest.get("graph_sha256") != digest
            or not isinstance(sources, dict) or set(sources) != _SOURCE_FILES
            or any(checkpoint_hashes.get(name) != value for name, value in sources.items())):
        raise ValueError("Laya OpenVINO graph is not bound to the selected checkpoint")
    _, observations = verified_hash_manifest_receipt(graph.parent, {graph.name: digest},
        identity=("laya-full-decision-onnx", digest))
    if observations is None:
        raise ValueError("Laya graph file identity could not be verified")
    return {**settings, "files": [[name, path, list(identity)] for name, path, identity in observations]}


def recheck_npu_graph(receipt: Mapping[str, Any]) -> Path:
    """Owned child verifies the parent's current graph file identity, not its 1.3 GB bytes again."""
    if set(receipt) != {"graph_path", "graph_sha256", "qualified_shapes", "cache_root", "files"}:
        raise ValueError("Invalid managed Laya graph receipt")
    graph = Path(receipt["graph_path"])
    if not graph.is_absolute() or graph.is_symlink():
        raise ValueError("Invalid managed Laya graph path")
    observed = [[name, path, list(identity)] for name, path, identity in
                observe_hash_manifest(graph.parent, {graph.name: receipt["graph_sha256"]})]
    if observed != receipt["files"]:
        raise ValueError("Managed Laya graph changed after verification")
    return graph


def prepare_npu_caches(install_dir: Path, checkpoint: Path, settings: Mapping[str, Any],
                       checkpoint_hashes: Mapping[str, str], cancel_event: Any) -> dict[str, Any] | None:
    """Use the owned isolated worker to prepare only missing qualified local caches."""
    import os
    from .process_utils import run_hidden

    # Verify the graph and its selected source once at the service boundary.
    graph_receipt = verified_npu_graph(settings, checkpoint_hashes)
    hashes, observations = verified_hash_manifest_receipt(checkpoint, checkpoint_hashes,
        identity=("Harfusha/local-ai-hub-laya-run-expanded", checkpoint.name))
    if observations is None:
        return None
    receipt = {"graph": graph_receipt, "checkpoint": {"path": str(checkpoint.resolve(strict=True)),
        "revision": checkpoint.name, "hashes": hashes,
        "files": [[name, path, list(identity)] for name, path, identity in observations]}}
    binary = Path("Scripts/python.exe") if os.name == "nt" else Path("bin/python")
    python = install_dir / "tool-envs" / "laya" / binary
    worker = install_dir / "tools" / "laya_openvino_worker.py"
    if not python.is_file() or not worker.is_file():
        return None
    command = [str(python), "-I", str(worker), "--checkpoint", str(checkpoint),
        "--graph", settings["graph_path"], "--device", "NPU", "--static", "--prepare-cache", "--managed-prepare-cache",
        "--cache-directory", settings["cache_root"]]
    for length, markers in settings["qualified_shapes"]:
        command.extend(("--qualified-shape", str(length), str(markers)))
    result = run_hidden(command, input=json.dumps(receipt), capture_output=True, encoding="utf-8", errors="replace",
        max_output_bytes=64 * 1024, timeout=max(600, len(settings["qualified_shapes"]) * 240 + 120),
        cancel_event=cancel_event)
    if result.returncode != 0:
        return None
    try:
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        observed = {tuple(row["shape"])[1:] for row in rows
                    if row.get("success") is True and row.get("cache_ready") is True
                    and row.get("shape", [0])[0] == 1}
        candidate = rows[0]["candidate"]
    except (AttributeError, TypeError, ValueError, KeyError, IndexError):
        return None
    if (observed != {tuple(shape) for shape in settings["qualified_shapes"]} or len(rows) != len(observed)
            or not isinstance(candidate, dict) or any(row.get("candidate") != candidate for row in rows)
            or candidate.get("device") != "NPU" or candidate.get("provider") != "openvino"):
        return None
    return candidate
