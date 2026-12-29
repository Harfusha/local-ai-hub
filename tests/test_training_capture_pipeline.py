from __future__ import annotations

import json
from types import SimpleNamespace
from pathlib import Path
import pytest

from local_ai_hub.laya_training_collector import LayaTrainingCollector
from local_ai_hub.app import LocalAIApp


class _DummyApp:
    def __init__(self, collector):
        self.training_collector = collector
        self.telemetry = SimpleNamespace(record_laya_decision=lambda *args, **kwargs: True)
        self.logger = SimpleNamespace(debug=lambda *args: None, warning=lambda *args: None)

    _record_laya_runtime_decision = LocalAIApp._record_laya_runtime_decision


def test_app_laya_observation_does_not_turn_its_output_into_a_label(tmp_path: Path) -> None:
    laya_file = tmp_path / "laya_inbox.jsonl"
    collector = LayaTrainingCollector(
        mode="personal", personal_roots=[str(tmp_path)], laya_inbox_path=laya_file,
        enabled=True,
    )
    app = _DummyApp(collector)

    request = SimpleNamespace(
        category=SimpleNamespace(value="model_route"),
        state={"task": "refactor", "files": 5},
        repository_id="repo1",
        task_id="task_123",
        session_id="sess_abc",
        provider_label="generic_mcp",
        options=("qwen2.5-coder:7b",),
    )
    decision = SimpleNamespace(
        suggestion="qwen2.5-coder:7b",
        status=SimpleNamespace(value="success"),
        metadata=lambda: {"category": "model_route", "suggestion": "qwen2.5-coder:7b"},
    )

    recorded = app._record_laya_runtime_decision(request, decision)
    assert recorded is True

    assert collector.flush(timeout=2.0) is True
    assert not laya_file.exists()
    assert collector.get_stats()["laya_samples_collected"] == 0

    collector.close()


def test_verification_receipt_without_evidence_content_gate_counts_metadata(tmp_path: Path) -> None:
    dpo_file = tmp_path / "dpo_receipts.jsonl"
    (tmp_path / "src").mkdir()
    collector = LayaTrainingCollector(
        mode="personal", personal_roots=[str(tmp_path)], personal_code_roots=[str(tmp_path / "src")],
        dpo_inbox_path=dpo_file, enabled=True,
    )
    try:
        assert collector.record_dpo_pair(
            root=str(tmp_path), category="verification_receipt",
            prompt="Task task_123 criterion: pytest passing",
            chosen=json.dumps({"task_id": "task_123", "passed": True}),
            rejected="", verification_passed=True,
            metadata={"receipt_id": "rcpt_001", "evidence_id": "ev_001"},
        ) is None
        assert collector.flush() and not dpo_file.exists()
        assert collector.get_stats()["metadata_observations"]["dpo"] == 1
    finally:
        collector.close()
