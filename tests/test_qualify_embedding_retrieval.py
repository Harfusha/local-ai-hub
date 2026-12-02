from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from tools import qualify_embedding_retrieval as qualification


def _dataset() -> dict:
    return {
        "schema": "embedding_retrieval_dataset.v1", "held_out": True, "operator_id": "operator-1",
        "documents": [
            {"document_id": "a", "text": "alpha document", "language": "en"},
            {"document_id": "b", "text": "beta document", "language": "en"},
        ],
        "cases": [
            {"case_id": "q1", "text": "alpha", "language": "en", "relevant_document_ids": ["a"]},
            {"case_id": "q2", "text": "beta", "language": "en", "relevant_document_ids": ["b"]},
        ],
    }


@pytest.mark.skipif(os.name != "nt", reason="qualified snapshots require Windows file-sharing enforcement")
def test_snapshot_digest_matches_embeddings_tree_framing(tmp_path: Path):
    (tmp_path / "model.bin").write_bytes(b"abc")
    name = b"model.bin"
    digest = hashlib.sha256()
    digest.update(len(name).to_bytes(4, "big"))
    digest.update(name)
    digest.update((3).to_bytes(8, "big"))
    digest.update(b"abc")

    assert qualification._snapshot_digest(tmp_path) == digest.hexdigest()


def test_dataset_requires_explicit_held_out_labels(tmp_path: Path):
    import json

    path = tmp_path / "dataset.json"
    value = _dataset()
    value["held_out"] = False
    path.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(ValueError, match="operator attestation"):
        qualification._read_dataset(path)


def test_dataset_size_limit_reads_only_one_byte_past_bound(tmp_path: Path, monkeypatch):
    path = tmp_path / "oversized.json"
    path.write_bytes(b"123456")
    monkeypatch.setattr(qualification, "MAX_DATASET_BYTES", 5)

    with pytest.raises(ValueError, match="exceeds 5 bytes"):
        qualification._read_dataset(path)


@pytest.mark.skipif(os.name != "nt", reason="qualified snapshots require Windows file-sharing enforcement")
def test_candidate_benchmark_measures_real_route_without_qualification(monkeypatch, tmp_path: Path):
    import json

    from local_ai_hub import embeddings

    dataset = _dataset()
    dataset_path = tmp_path / "dataset.json"
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "weights.bin").write_bytes(b"weights")
    digest = qualification._snapshot_digest(snapshot)
    calls = []

    class FakeEmbeddingModel:
        def __init__(self, config):
            assert config["models"]["embedding"] == str(snapshot.resolve())
            assert config["models"]["embedding_backend"] == "sentence-transformers"
            assert config["models"]["embedding_device"] == "cpu"

        def encode_qualified(self, texts, *, query, expected_model_digest, **_kwargs):
            calls.append((texts, query, expected_model_digest))
            vectors = {"alpha document": [1.0, 0.0], "beta document": [0.0, 1.0],
                       "alpha": [1.0, 0.0], "beta": [0.0, 1.0]}
            return {"success": True, "model_digest": digest, "backend": "sentence-transformers",
                    "device": "cpu", "degraded": False,
                    "embedding_space_id": "space-1",
                    "embeddings": [vectors[text] for text in texts]}

        def release(self):
            return True

    monkeypatch.setattr(embeddings, "EmbeddingModel", FakeEmbeddingModel)
    monkeypatch.setattr(qualification, "_host_fingerprint", lambda: "h" * 64)
    monkeypatch.setattr(qualification, "_runtime_versions", lambda _backend: {"sentence-transformers": "1", "torch": "1"})
    monkeypatch.setattr(qualification, "_peak_working_set_bytes", lambda: 1024)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")
    report = qualification.run_candidate_benchmark(
        dataset_path, snapshot=snapshot,
        latency_budget_ms=1000, memory_budget_bytes=2048,
    )

    assert [call[1] for call in calls] == [False, True, True]
    assert all(call[2] == digest for call in calls)
    assert report["candidate_status"] == "candidate_only"
    assert report["qualification_receipt_issued"] is False
    assert report["activation_allowed"] is False
    assert report["dataset"]["sha256"] == hashlib.sha256(dataset_path.read_bytes()).hexdigest()
    assert report["source"]["sha256"] == hashlib.sha256(qualification.SOURCE_FILE.read_bytes()).hexdigest()
    assert report["retrieval_metrics"] == {
        "recall_at_5": 1.0, "recall_at_10": 1.0, "mrr": 1.0, "ndcg_at_10": 1.0,
    }
    assert report["ranked_document_ids"] == {"q1": ["a", "b"], "q2": ["b", "a"]}
    assert report["measurements"]["source"] == "measured_in_this_process"
    assert "load_and_encode" in next(key for key in report["measurements"] if key.startswith("document_"))
    assert "bruteforce" in next(key for key in report["measurements"] if key.startswith("query_"))
    assert report["measurements"]["deadline_mode"].startswith("cooperative")
    assert "cannot be interrupted" in report["measurements"]["deadline_mode"]
    assert "receipt_id" not in report
    assert "state" not in report


def test_unc_snapshot_is_rejected_before_path_access():
    with pytest.raises(ValueError, match="UNC or network"):
        qualification._local_snapshot(Path(r"\\server\share\snapshot"))


def test_report_output_uses_exclusive_create(tmp_path: Path):
    output = tmp_path / "existing.json"
    output.write_text("keep", encoding="utf-8")

    with pytest.raises(FileExistsError):
        qualification._write_report(output, {"candidate_status": "candidate_only"})

    assert output.read_text(encoding="utf-8") == "keep"
    assert list(tmp_path.glob("*.tmp")) == []


def test_report_link_failure_leaves_no_partial_output_or_temporary_file(tmp_path: Path, monkeypatch):
    output = tmp_path / "candidate.json"

    def fail_link(*_args):
        raise OSError("simulated link failure")

    monkeypatch.setattr(qualification.os, "link", fail_link)
    with pytest.raises(OSError, match="simulated link failure"):
        qualification._write_report(output, {"candidate_status": "candidate_only"})

    assert not output.exists()
    assert list(tmp_path.glob(".*.tmp")) == []
