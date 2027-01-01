import json

from local_ai_hub.model_pipeline import ModelPipelineStore
from tools.model_training.pipeline_cli import main


def test_backfill_preview_never_initializes_or_changes_database(tmp_path, monkeypatch, capsys):
    database = tmp_path / "model_training" / "pipeline.sqlite3"
    ModelPipelineStore(database)
    before = database.read_bytes()

    def forbidden_init(*args, **kwargs):
        raise AssertionError("preview must not initialize a writable store")

    monkeypatch.setattr(ModelPipelineStore, "__init__", forbidden_init)
    assert main(["--state-dir", str(tmp_path), "teacher-backfill", "--task", "embedding"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["task"] == "embedding"
    assert database.read_bytes() == before


def test_backfill_preview_does_not_create_missing_store(tmp_path, capsys):
    assert main(["--state-dir", str(tmp_path), "teacher-backfill", "--task", "embedding"]) == 2
    assert json.loads(capsys.readouterr().out)["success"] is False
    assert not (tmp_path / "model_training").exists()


def test_unconfirmed_backfill_never_creates_store(tmp_path, capsys):
    args = ["--state-dir", str(tmp_path), "teacher-backfill", "--task", "embedding",
            "--confirm-plan", "stale"]
    assert main(args) == 2
    assert "authorization" in json.loads(capsys.readouterr().out)["error"]
    assert main([*args, "--confirm-local-capture"]) == 2
    assert json.loads(capsys.readouterr().out)["success"] is False
    assert not (tmp_path / "model_training").exists()


def test_stale_backfill_never_opens_writable_store(tmp_path, monkeypatch, capsys):
    database = tmp_path / "model_training" / "pipeline.sqlite3"
    ModelPipelineStore(database)
    before = database.read_bytes()

    def forbidden_init(*args, **kwargs):
        raise AssertionError("invalid plan must not initialize a writable store")

    monkeypatch.setattr(ModelPipelineStore, "__init__", forbidden_init)
    assert main(["--state-dir", str(tmp_path), "teacher-backfill", "--task", "embedding",
                 "--confirm-plan", "stale", "--confirm-local-capture"]) == 2
    assert "plan changed" in json.loads(capsys.readouterr().out)["error"]
    assert database.read_bytes() == before
