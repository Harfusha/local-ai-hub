import hashlib
import json

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore
from tools.model_training.record_retention import record_export_impact


def test_record_impact_lists_only_managed_references_without_payload(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    record = store.record({
        "input": {"query": "synthetic private fixture"}, "task_types": ["embedding"],
        "group_id": "fixture", "contract_version": "v1", "provenance": {"source": "synthetic"},
    }, capture_authorized=True)["record_id"]
    directory = tmp_path / "datasets"
    directory.mkdir()
    raw = json.dumps({"examples": [{"record_id": record, "sample": "private fixture"}]}).encode()
    digest = hashlib.sha256(raw).hexdigest()
    name = f"embedding-{digest}.json"
    (directory / name).write_bytes(raw)
    result = record_export_impact(store, record)
    assert result["found"] and not result["deleted"]
    assert result["managed_exports"] == [{"name": name, "size_bytes": len(raw), "sha256": digest}]
    assert "private fixture" not in json.dumps(result)
    assert not result["custom_exports_assessed"] and not result["trained_artifacts_assessed"]
    assert (directory / name).exists()
    with pytest.raises(ValueError):
        record_export_impact(store, "../invalid")


def test_record_impact_rejects_malformed_managed_manifest(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite3")
    directory = tmp_path / "datasets"
    directory.mkdir()
    (directory / ("embedding-" + "0" * 64 + ".json")).write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid examples"):
        record_export_impact(store, "0" * 32)


def test_impact_cli_never_creates_missing_store(tmp_path, capsys):
    from tools.model_training.pipeline_cli import main

    assert main(["--state-dir", str(tmp_path), "record-impact", "0" * 32]) == 2
    assert not (tmp_path / "model_training").exists()
    assert json.loads(capsys.readouterr().out)["success"] is False
    store = ModelPipelineStore(tmp_path / "model_training" / "pipeline.sqlite3")
    record = store.record({
        "input": {"query": "synthetic"}, "task_types": ["embedding"], "group_id": "fixture",
        "contract_version": "v1", "provenance": {"source": "synthetic"},
    }, capture_authorized=True)["record_id"]
    assert main(["--state-dir", str(tmp_path), "record-impact", record]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["found"] and not result["deleted"]
    assert store.get_record(record, retrieval_authorized=True) is not None
