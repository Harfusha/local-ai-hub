import hashlib
import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.pipeline_manifest_validation import validate_pipeline_manifest


def seal(manifest):
    manifest.pop("sha256", None)
    raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    manifest["sha256"] = hashlib.sha256(raw).hexdigest()
    return manifest


def manifest():
    return seal({"schema_version": 1, "task_type": "preprocessing", "examples": [
        {"record_id": str(i), "group_id": str(i), "split": split, "sample": {"input": {"source": source}}}
        for i, (split, source) in enumerate((
            ("train", "def add(a, b): return a + b"),
            ("dev", "class Garden: flowers = []"),
            ("test", "SELECT id FROM invoices WHERE paid = 0"),
        ))
    ]})


def test_seal_and_group_isolation():
    data = manifest()
    validate_pipeline_manifest(data, task_type="preprocessing")
    data["examples"][1]["group_id"] = "0"
    with pytest.raises(ValueError, match="seal mismatch"):
        validate_pipeline_manifest(data, task_type="preprocessing")
    with pytest.raises(ValueError, match="group leaks"):
        validate_pipeline_manifest(seal(data), task_type="preprocessing")


def test_resealed_near_duplicate_and_duplicate_record_are_rejected():
    data = manifest()
    data["examples"][1]["sample"]["input"]["source"] = "def add(a, b): return a + b "
    # Exact content differs while normalized shingles are identical.
    with pytest.raises(ValueError, match="near-duplicate"):
        validate_pipeline_manifest(seal(data), task_type="preprocessing")
    data = manifest()
    data["examples"][1]["record_id"] = "0"
    with pytest.raises(ValueError, match="duplicate pipeline record"):
        validate_pipeline_manifest(seal(data), task_type="preprocessing")

def embedding_manifest():
    data = manifest()
    data["task_type"] = "embedding"
    documents = [
        ["document 0 primary", "orchid seedlings need shade"],
        ["invoice ledger totals", "volcanic ash deposits"],
        ["network packet retransmission", "ancient pottery fragments"],
    ]
    for index, example in enumerate(data["examples"]):
        example["sample"]["input"] = {
            "query": f"query {index}",
            "candidate_texts": documents[index],
        }
    return seal(data)


@pytest.mark.parametrize("shared", [
    "DOCUMENT 0 PRIMARY",
    "document 0 primary ",
])
def test_embedding_rejects_shared_document_with_different_queries(shared):
    data = embedding_manifest()
    validate_pipeline_manifest(data, task_type="embedding")
    data["examples"][1]["sample"]["input"]["candidate_texts"][1] = shared
    with pytest.raises(ValueError, match="source leaks"):
        validate_pipeline_manifest(seal(data), task_type="embedding")


def test_embedding_rejects_near_duplicate_documents_and_query_document_overlap():
    data = embedding_manifest()
    source = "A long source document about a particular retrieval benchmark and its results."
    data["examples"][0]["sample"]["input"]["candidate_texts"][0] = source
    data["examples"][1]["sample"]["input"]["candidate_texts"][0] = source + " "
    with pytest.raises(ValueError, match="source leaks"):
        validate_pipeline_manifest(seal(data), task_type="embedding")
    data["examples"][1]["sample"]["input"]["candidate_texts"][0] = source[:-1] + "!"
    with pytest.raises(ValueError, match="near-duplicate"):
        validate_pipeline_manifest(seal(data), task_type="embedding")
    data["examples"][1]["sample"]["input"]["candidate_texts"][0] = "independent document"
    data["examples"][1]["sample"]["input"]["query"] = source
    with pytest.raises(ValueError, match="source leaks"):
        validate_pipeline_manifest(seal(data), task_type="embedding")


def test_embedding_builder_groups_shared_and_near_duplicate_documents(tmp_path, monkeypatch):
    from local_ai_hub import model_pipeline

    scanned = []
    original = model_pipeline._char_shingles

    def track(text):
        scanned.append(text)
        return original(text)

    monkeypatch.setattr(model_pipeline, "_char_shingles", track)
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    shared = "An invoice ledger records every outstanding payment and its due date."
    cases = [
        ("find payment", shared, "orchid seedlings need shade"),
        ("locate bills", shared, "volcanic ash deposits"),
        ("inspect accounts", shared[:-1] + "!", "network packet retransmission"),
        ("search gardens", "ancient pottery fragments", "ocean salinity measurements"),
        ("trace crashes", "GPU lease expiration timer", "Windows registry settings"),
    ]
    for index, (query, positive, negative) in enumerate(cases):
        sample = {
            "task_types": ["embedding"], "group_id": f"group-{index}",
            "contract_version": "fixture-v1", "model_version": "fixture",
            "provenance": {"source": "synthetic-fixture", "source_id": str(index)},
            "input": {"query": query, "candidate_ids": ["p", "n"], "candidate_texts": [positive, negative]},
        }
        record = store.record(sample, capture_authorized=True)
        store.transition(record["record_id"], "normalized", {"normalizer": "fixture"})
        store.transition(record["record_id"], "candidate", {"selection": "fixture"})
        store.transition(record["record_id"], "approved", {
            "reviewer": "fixture", "reason": "synthetic test", "label": "positive",
        })
    data = store.build_manifest(task_type="embedding")
    assert scanned.count(shared.casefold()) == 1
    validate_pipeline_manifest(data, task_type="embedding")
    splits = {row["group_id"]: row["split"] for row in data["examples"]}
    assert splits["group-0"] == splits["group-1"] == splits["group-2"]
    assert set(splits.values()) == {"train", "dev", "test"}


def test_preprocessing_builder_groups_exact_source_across_contract_versions(monkeypatch):
    import sqlite3
    from contextlib import contextmanager, closing

    short = "return 17"
    long = "def orchard_capacity(trees):\n    return sum(tree.fruit for tree in trees)"
    sources = [
        short, long, "queue.pop()", "await lock.acquire()",
        "SELECT total FROM cart", "class Garden: pass", short, long,
    ]
    # Isolate the manifest builder from capture/teacher execution: these are
    # already-approved synthetic fixtures, representing different source paths
    # and two analyzer contract versions, not production approvals.
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE examples (
                record_id TEXT, group_id TEXT, task_types TEXT,
                sample_json TEXT, stage TEXT, created_at REAL
            );
            CREATE TABLE example_events (
                record_id TEXT, stage TEXT, event_json TEXT, created_at REAL, seq INTEGER
            );
        """)
        originals = {}
        for index, source in enumerate(sources):
            rid, group = f"record-{index}", f"group-{index}"
            sample = {
                "task_types": ["preprocessing"], "group_id": group,
                "input": {"source": source},
                "contract_version": "fixture-v1" if index < 6 else "fixture-v2",
                "provenance": {"source": "synthetic-fixture", "source_id": rid},
                "result": {"summary": f"fixture label {index}"},
            }
            originals[rid] = sample
            db.execute("INSERT INTO examples VALUES (?, ?, ?, ?, 'approved', ?)",
                       (rid, group, json.dumps(["preprocessing"]), json.dumps(sample), index + 1.0))
            db.execute("INSERT INTO example_events VALUES (?, 'approved', ?, ?, ?)",
                       (rid, json.dumps({"label": f"fixture label {index}"}), index + 1.1, index))
        db.commit()

        @contextmanager
        def connect(_self):
            yield db
            db.rollback()

        monkeypatch.setattr(ModelPipelineStore, "_connect", connect)
        store = object.__new__(ModelPipelineStore)
        data = store.build_manifest(task_type="preprocessing", dev_fraction=0.2, test_fraction=0.2)

    validate_pipeline_manifest(data, task_type="preprocessing")
    by_id = {row["record_id"]: row for row in data["examples"]}
    assert len(by_id) == len(sources)
    assert {row["split"] for row in by_id.values()} == {"train", "dev", "test"}
    assert by_id["record-0"]["split"] == by_id["record-6"]["split"]
    assert by_id["record-1"]["split"] == by_id["record-7"]["split"]
    assert all(row["sample"] == originals[rid] for rid, row in by_id.items())
