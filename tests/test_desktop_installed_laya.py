from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import local_ai_hub.laya_runtime as laya_runtime


def test_installed_laya_probe_and_prediction_worker_share_install_root(tmp_path: Path, monkeypatch) -> None:
    install_dir = tmp_path / ".venv"
    python = install_dir / "tool-envs" / "laya" / "Scripts" / "python.exe"
    worker = install_dir / "tools" / "laya_runtime_worker.py"
    python.parent.mkdir(parents=True)
    worker.parent.mkdir(parents=True)
    python.write_bytes(b"synthetic interpreter")
    worker.write_text("# synthetic installed worker\n", encoding="utf-8")

    checkpoint = install_dir / "models" / "r1"
    tokenizer = checkpoint / "tokenizer" / "tokenizer.json"
    checkpoint.mkdir(parents=True)
    tokenizer.parent.mkdir()
    model_file = checkpoint / "model.safetensors"
    model_file.write_bytes(b"synthetic model")
    tokenizer.write_text("{}", encoding="utf-8")
    (checkpoint / "rl_agent_config.json").write_text("{}", encoding="utf-8")
    expected_hashes = {
        "model.safetensors": hashlib.sha256(model_file.read_bytes()).hexdigest(),
        "tokenizer/tokenizer.json": hashlib.sha256(tokenizer.read_bytes()).hexdigest(),
    }

    probe_args: list[str] = []

    def fake_run(args, **_kwargs):
        probe_args.extend(args)
        return SimpleNamespace(stdout=json.dumps([{
            "provider": "torch.cpu",
            "device": "cpu",
            "device_class": "cpu",
            "device_name": "Synthetic CPU",
            "runtime_version": "test-runtime",
            "available": True,
            "supports_laya": True,
            "quality_passed": True,
        }]))

    worker_args: dict[str, object] = {}

    class FakeWorkerSession:
        device = "cpu"
        runtime_version = "test-runtime"

        def __init__(self, **kwargs) -> None:
            worker_args.update(kwargs)

    monkeypatch.setattr(laya_runtime.subprocess, "run", fake_run)
    monkeypatch.setattr(laya_runtime, "_LayaWorkerSession", FakeWorkerSession)

    adapter = laya_runtime.managed_laya_adapter(
        install_dir,
        checkpoint_path=str(checkpoint),
        revision="r1",
        expected_sha256=expected_hashes,
        allow_cpu=True,
    )
    model = adapter._load()

    assert probe_args[:3] == [str(python), "-I", str(worker)]
    assert probe_args[3:] == ["--devices"]
    assert worker_args["python"] == python.resolve()
    assert worker_args["worker"] == worker.resolve()
    assert worker_args["device"] == "cpu"
    assert model.device == "cpu"
