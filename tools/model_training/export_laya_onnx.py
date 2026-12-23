"""Export a legacy encoder or the complete trained Laya decision model to ONNX."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)
DECISION_INPUTS = ("input_ids", "attention_mask", "marker_pos", "marker_mask", "qtype")
DECISION_OUTPUTS = ("logits", "act_logits")
DECISION_AXES = {
    **{name: {0: "batch", 1: "sequence"} for name in DECISION_INPUTS[:2]},
    **{name: {0: "batch", 1: "markers"} for name in DECISION_INPUTS[2:4]},
    "qtype": {0: "batch"}, "logits": {0: "batch", 1: "markers"},
    "act_logits": {0: "batch"},
}
SOURCE_FILES = (
    "model.safetensors", "rl_agent_config.json", "encoder/config.json",
    "tokenizer/tokenizer.json", "tokenizer/tokenizer_config.json",
)


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def decision_manifest_path(graph: Path) -> Path:
    return graph.with_suffix(graph.suffix + ".json")


def verify_decision_manifest(checkpoint: Path, graph: Path) -> dict[str, str]:
    """Reject an encoder-only, unverified, or different checkpoint graph."""
    metadata = json.loads(decision_manifest_path(graph).read_text(encoding="utf-8"))
    if metadata.get("format") != "laya-decisions-fp32-v1" or metadata.get("graph_sha256") != sha256_file(graph):
        raise ValueError("Full Laya ONNX export is missing or does not match its verified graph")
    hashes = metadata.get("source_sha256")
    if not isinstance(hashes, dict) or set(hashes) != set(SOURCE_FILES):
        raise ValueError("Full Laya ONNX export has no source checkpoint identity")
    if any(sha256_file(checkpoint / name) != hashes[name] for name in SOURCE_FILES):
        raise ValueError("Full Laya ONNX export belongs to a different checkpoint")
    return hashes


def _decision_example(torch, rows: int, length: int, markers: int):
    ids = torch.arange(rows * length, dtype=torch.long).reshape(rows, length) % 97
    attention = torch.ones_like(ids)
    positions = torch.arange(1, markers + 1, dtype=torch.long).repeat(rows, 1)
    mask = torch.ones((rows, markers), dtype=torch.bool)
    attention[1:, -1] = 0
    mask[1:, -1] = False
    return ids, attention, positions, mask, torch.arange(rows, dtype=torch.long) % 3


def _verify_full_graph(model, graph: Path, torch, max_len: int) -> None:
    import numpy as np
    import onnxruntime as ort

    session = ort.InferenceSession(str(graph), providers=["CPUExecutionProvider"])
    for rows, length, markers in ((1, 24, 2), (2, 32, 3), (3, 40, 4), (1, max_len, 4)):
        tensors = _decision_example(torch, rows, length, markers)
        with torch.no_grad():
            reference = model(*tensors)
        outputs = session.run(list(DECISION_OUTPUTS), dict(zip(DECISION_INPUTS, (x.numpy() for x in tensors))))
        for observed, expected in zip(outputs, reference, strict=True):
            expected = expected.numpy()
            if observed.shape != expected.shape or not np.isfinite(observed).all() or not np.isfinite(expected).all():
                raise ValueError("Laya ONNX output is non-finite or its shape differs from the original decision model")
            def probabilities(values):
                exp = np.exp(values - values.max(axis=-1, keepdims=True))
                return exp / exp.sum(axis=-1, keepdims=True)
            np.testing.assert_allclose(probabilities(observed), probabilities(expected), atol=1e-3, rtol=0)


def export_laya_decisions_to_onnx(checkpoint_dir: str | Path, output_path: str | Path) -> Path:
    """Export encoder and decision heads, preserving the original checkpoint/calibration.

    The five-input/two-output contract follows the Laya 0.4.31 full exporter.
    Trace two rows and verify varying marker widths; width one needs a masked second slot.
    https://github.com/NandhaKishorM/laya/blob/v0.4.31/scripts/export_onnx.py
    """
    import torch
    from laya.agent import Agent

    checkpoint = Path(checkpoint_dir).resolve(strict=True)
    out = Path(output_path).resolve()
    if out.suffix.lower() != ".onnx":
        raise ValueError("Expected an .onnx output path")
    config = json.loads((checkpoint / "rl_agent_config.json").read_text(encoding="utf-8"))
    if config.get("option_layout", "sequential") != "sequential":
        raise ValueError("The Laya 0.4.31 ONNX decoder supports sequential option layout only")
    for dependency in ("onnx", "onnxscript", "onnxruntime"):
        try:
            importlib.import_module(dependency)
        except ImportError as exc:
            raise RuntimeError(f"Full Laya ONNX export requires {dependency} in the isolated model tooling environment") from exc
    hashes = {name: sha256_file(checkpoint / name) for name in SOURCE_FILES}
    model = Agent(str(checkpoint), device="cpu", compile=False, expected_sha256=hashes).model.eval()
    out.parent.mkdir(parents=True, exist_ok=True)
    with torch.no_grad():
        torch.onnx.export(
            model, _decision_example(torch, 2, 16, 2), str(out),
            input_names=list(DECISION_INPUTS), output_names=list(DECISION_OUTPUTS),
            dynamic_axes=DECISION_AXES, opset_version=18, external_data=False,
        )
    _verify_full_graph(model, out, torch, int(config.get("max_len", 1024)))
    decision_manifest_path(out).write_text(json.dumps({
        "format": "laya-decisions-fp32-v1", "source_sha256": hashes,
        "graph_sha256": sha256_file(out),
    }, indent=2), encoding="utf-8")
    return out


def export_laya_to_onnx(
    checkpoint_dir: str | Path,
    output_path: str | Path,
    opset_version: int = 17,
) -> Path:
    """Export ModernBERT encoder from Laya checkpoint to ONNX."""
    import torch

    ckpt = Path(checkpoint_dir)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    from transformers import AutoModel, AutoTokenizer

    encoder_path = ckpt / "encoder" if (ckpt / "encoder").exists() else ckpt
    tokenizer_path = ckpt / "tokenizer" if (ckpt / "tokenizer").exists() else ckpt

    logger.info("Loading tokenizer from %s", tokenizer_path)
    tokenizer = AutoTokenizer.from_pretrained(str(tokenizer_path))

    logger.info("Loading PyTorch model from %s", encoder_path)
    if (ckpt / "rl_agent_config.json").is_file() and (ckpt / "model.safetensors").is_file():
        # Laya stores trained encoder weights in the full model, not encoder/config.json.
        from laya.agent import Agent
        model = Agent(str(ckpt), device="cpu", compile=False).model.encoder
    else:
        model = AutoModel.from_pretrained(str(encoder_path))
    model.eval()

    dummy_text = "Task: analyze repository architecture context source"
    inputs = tokenizer(dummy_text, return_tensors="pt")
    input_ids = inputs["input_ids"]
    attention_mask = inputs.get("attention_mask", torch.ones_like(input_ids))

    logger.info("Exporting to ONNX at %s (opset %d)...", out, opset_version)
    torch.onnx.export(
        model,
        (input_ids, attention_mask),
        str(out),
        input_names=["input_ids", "attention_mask"],
        output_names=["last_hidden_state"],
        dynamic_axes={
            "input_ids": {0: "batch_size", 1: "sequence_length"},
            "attention_mask": {0: "batch_size", 1: "sequence_length"},
            "last_hidden_state": {0: "batch_size", 1: "sequence_length"},
        },
        opset_version=opset_version,
        do_constant_folding=True,
    )

    logger.info("ONNX export completed successfully: %s", out)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Export Laya checkpoint to ONNX")
    parser.add_argument("--checkpoint", required=True, help="Path to Laya checkpoint directory")
    parser.add_argument("--output", help="Output .onnx path")
    parser.add_argument("--full", action="store_true", help="Export and verify the full trained decision model")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)
    if args.full:
        export_laya_decisions_to_onnx(args.checkpoint, args.output or "state/models/laya/laya_decisions.onnx")
    else:
        export_laya_to_onnx(args.checkpoint, args.output or "state/models/laya/laya_encoder.onnx")
