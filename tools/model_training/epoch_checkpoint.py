"""Local epoch-boundary checkpoints for the CUDA QLoRA trainer."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
from typing import Any


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inventory(directory: Path) -> dict[str, str]:
    files = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or path.resolve() != path:
            raise ValueError("linked checkpoint entries are not allowed")
        if path.is_file() and path != directory / "checkpoint.json":
            files[path.relative_to(directory).as_posix()] = _digest(path)
    return files


def base_snapshot_digest(directory: Path) -> str:
    """Bind resume to actual local base files, including snapshot symlink targets."""
    if not directory.is_dir():
        raise ValueError("checkpointing requires a local base snapshot")
    entries = [(p.relative_to(directory).as_posix(), _digest(p))
               for p in sorted(directory.rglob("*")) if p.is_file()]
    if not entries:
        raise ValueError("base snapshot is empty")
    return hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode()).hexdigest()


def save_epoch_checkpoint(*, root: Path, epoch: int, identity: dict, model: Any,
                          optimizer: Any, scaler: Any, torch: Any, metrics: list) -> Path:
    if type(epoch) is not int or epoch < 1 or len(metrics) != epoch:
        raise ValueError("invalid checkpoint epoch")
    if root.absolute() != root.resolve():
        raise ValueError("linked checkpoint root is not allowed")
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    destination = root / f"epoch-{epoch:06d}"
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(prefix="pending-", dir=root) as temporary:
        stage = Path(temporary).resolve() / "checkpoint"
        stage.mkdir()
        model.save_pretrained(stage / "adapter", safe_serialization=True)
        torch.save({"optimizer": optimizer.state_dict(), "scaler": scaler.state_dict(),
                    "cpu_rng": torch.get_rng_state(), "cuda_rng": torch.cuda.get_rng_state_all()},
                   stage / "state.pt")
        metadata = {"schema": "qlora_epoch_checkpoint.v1", "epoch": epoch,
                    "identity": identity, "metrics": metrics, "files": _inventory(stage)}
        (stage / "checkpoint.json").write_text(json.dumps(metadata, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
        if destination.exists():
            raise FileExistsError(destination)
        stage.rename(destination)
    return destination


def restore_epoch_checkpoint(*, directory: Path, root: Path, identity: dict, model: Any,
                             optimizer: Any, scaler: Any, torch: Any, load_adapter: Any) -> tuple[int, list]:
    if root.absolute() != root.resolve():
        raise ValueError("linked checkpoint root is not allowed")
    root = root.resolve()
    if directory.is_symlink() or directory.resolve() != directory.absolute() or directory.parent.resolve() != root:
        raise ValueError("checkpoint must be a direct, unlinked child of the run checkpoint root")
    directory = directory.resolve()
    if (directory / "checkpoint.json").is_symlink():
        raise ValueError("linked checkpoint metadata is not allowed")
    metadata = json.loads((directory / "checkpoint.json").read_text(encoding="utf-8"))
    if not isinstance(metadata, dict):
        raise ValueError("invalid checkpoint metadata")
    epoch = metadata.get("epoch")
    if (metadata.get("schema") != "qlora_epoch_checkpoint.v1" or metadata.get("identity") != identity
            or type(epoch) is not int or epoch < 1 or directory.name != f"epoch-{epoch:06d}"
            or type(metadata.get("metrics")) is not list or len(metadata["metrics"]) != epoch
            or not metadata.get("files") or metadata["files"] != _inventory(directory)):
        raise ValueError("checkpoint identity or inventory mismatch")
    if any(path.name.startswith("epoch-") and path.name > directory.name for path in root.iterdir()):
        raise ValueError("resume must use the latest checkpoint")
    state = torch.load(directory / "state.pt", map_location="cpu", weights_only=True)
    if len(state["cuda_rng"]) != torch.cuda.device_count():
        raise ValueError("checkpoint CUDA device count mismatch")
    load_adapter(model, directory / "adapter")
    optimizer.load_state_dict(state["optimizer"])
    scaler.load_state_dict(state["scaler"])
    torch.set_rng_state(state["cpu_rng"])
    torch.cuda.set_rng_state_all(state["cuda_rng"])
    return epoch, metadata["metrics"]


def load_lora_adapter(model: Any, directory: Path) -> None:
    from peft import get_peft_model_state_dict, set_peft_model_state_dict
    from safetensors.torch import load_file

    weights = load_file(str(directory / "adapter_model.safetensors"), device="cpu")
    if set(weights) != set(get_peft_model_state_dict(model)):
        raise ValueError("checkpoint adapter keys do not match the current model")
    result = set_peft_model_state_dict(model, weights)
    if result.unexpected_keys:
        raise ValueError("checkpoint adapter contains unexpected keys")
