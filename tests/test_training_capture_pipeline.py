from __future__ import annotations

import json
from types import SimpleNamespace
from pathlib import Path
import pytest

from local_ai_hub.laya_training_collector import LayaTrainingCollector
from local_ai_hub.reranker import Reranker
from local_ai_hub.app import LocalAIApp


class _MockCrossEncoder:
    def __init__(self, scores: list[float]):
        self.model = SimpleNamespace(config=SimpleNamespace(_commit_hash="c" * 40))
        self.scores = scores

    def predict(self, pairs, **_kwargs):
        return self.scores[:len(pairs)]


@pytest.mark.parametrize("top_k", [None, 1])
def test_reranker_captures_training_triplets(tmp_path: Path, top_k: int | None) -> None:
    triplet_file = tmp_path / "retrieval_triplets.jsonl"
    (tmp_path / "src").mkdir()
    docs = ["def acquire_lock(): pass", "def send_email(): pass"]
    rows = []
    for i, text in enumerate(docs):
        relative = f"src/source{i}.py"
        path = tmp_path / relative
        path.write_text(text, encoding="utf-8")
        info = path.stat()
        rows.append((relative, info.st_mtime_ns, info.st_size))
    collector = LayaTrainingCollector(
        mode="personal", personal_roots=[str(tmp_path)], personal_code_roots=[str(tmp_path / "src")],
        triplet_inbox_path=triplet_file, enabled=True,
    )

    reranker = Reranker(
        {
            "server": {"state_dir": str(tmp_path)},
            "models": {"reranker": "test-reranker", "reranker_backend": "torch", "reranker_device": "cpu"},
            "features": {"reranker": True},
            "cache": {"reranker": False},
        },
        training_collector=collector,
    )
    reranker._model = _MockCrossEncoder([0.95, 0.10])
    reranker.active_backend = "torch"
    reranker.active_device = "cpu"
    qualification = {
        "generation_id": "synthetic-test-generation",
        "model": reranker.model_name,
        "model_digest": "a" * 64,
        "receipt_id": "synthetic-test-receipt",
        "host_fingerprint": "synthetic-test-host",
        "runtime_fingerprint": reranker._runtime_fingerprint("torch", "cpu"),
        "backend": "torch",
        "device": "cpu",
        "max_candidates": 8,
        "max_length": reranker.max_length,
    }
    reranker._configured_qualification = lambda: qualification
    reranker._snapshot_digest_value = qualification["model_digest"]
    reranker._runtime_fingerprint_value = qualification["runtime_fingerprint"]

    with collector.scoped_code_rows(tmp_path, rows):
        res = reranker.rerank(query="acquire lock in multi-threaded code", documents=docs, top_k=top_k,
                              qualification=qualification)

    assert res["success"] is True
    assert len(res["results"]) == (2 if top_k is None else top_k)

    assert collector.flush(timeout=2.0) is True
    assert triplet_file.exists()

    lines = [json.loads(line) for line in triplet_file.read_text(encoding="utf-8").strip().splitlines() if line]
    assert len(lines) == 1
    sample = lines[0]
    assert sample["query"] == "acquire lock in multi-threaded code"
    assert sample["positive"] == "def acquire_lock(): pass"
    assert sample["negative"] == "def send_email(): pass"
    assert sample["metadata"]["pos_score"] == 0.95
    assert sample["metadata"]["neg_score"] == 0.10
    assert sample["metadata"]["full_ranking"] is True
    assert sample["metadata"]["independent_ground_truth"] is False

    collector.close()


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
