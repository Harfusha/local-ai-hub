from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import local_ai_hub.laya_runtime as laya_runtime
from local_ai_hub.laya_decisions import DecisionCategory, DecisionInput, DecisionMode, DecisionRequest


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

    from local_ai_hub import background_gpu

    monkeypatch.setattr(background_gpu, "_host_memory_admission", lambda _required: None)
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


def test_model_unavailable_log_exposes_only_fixed_gpu_capacity_category(tmp_path: Path, caplog) -> None:
    adapter = laya_runtime.LayaRuntimeAdapter(
        checkpoint_path=tmp_path / "r1",
        revision="r1",
        expected_sha256={
            "model.safetensors": "a" * 64,
            "tokenizer/tokenizer.json": "b" * 64,
        },
        device_candidates=[laya_runtime.DeviceCandidate(
            provider="torch.cpu", device="cpu", device_class="cpu",
            device_name="Synthetic CPU", runtime_version="test-runtime",
            available=True, supports_laya=True, quality_passed=True,
        )],
    )
    request = DecisionRequest(
        decision_id="safe-decision",
        mode=DecisionMode.ADVISORY,
        category=DecisionCategory.MODEL_ROUTE,
        repository_id="safe-repository",
        task_id=None,
        session_id="safe-session",
        evidence_ids=("safe-evidence",),
        options=("fast", "smart"),
    )
    decision_input = DecisionInput.from_mapping({
        "state": {
            "task_type": "code", "complexity": "fast", "context_present": "true",
            "semantic_required": "true",
        },
        "training_content": {"task_input": "safe task"},
    })

    class FailingLifecycle:
        status = {"provider_close_configured": True}

        @contextmanager
        def inference_session(self, _loader):
            raise RuntimeError("private request payload") from laya_runtime._LayaCapacityUnavailable(
                "private GPU lease identifier"
            )
            yield None

    caplog.set_level("WARNING", logger=laya_runtime.__name__)
    outcome = adapter._evaluate_decision(
        request, decision_input, session_lifecycle=FailingLifecycle(),
    )

    assert outcome.decision.reason_codes == ("MODEL_UNAVAILABLE",)
    assert len(caplog.records) == 1
    assert caplog.records[0].message == "Laya decision unavailable; category=gpu_capacity"
    assert caplog.records[0].exc_info is None
    assert "private request payload" not in caplog.text
    assert "private GPU lease identifier" not in caplog.text
