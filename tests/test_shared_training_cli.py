import json

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from tools.model_training import shared_training_cli as cli


def test_status_is_redacted_and_cpu_run_requires_explicit_permission(tmp_path, capsys, monkeypatch):
    database = tmp_path / "model_training" / "pipeline.sqlite3"
    orchestrator = TrainingOrchestrator(ModelPipelineStore(database))
    orchestrator.enqueue("nomic-test", {
        "trainer": "embedding_nomic_contrastive",
        "dataset_path": str(tmp_path / "private.jsonl"),
    }, "a" * 64)
    calls = []

    def run(service, job_id):
        calls.append(job_id)
        assert service.admit({"phase": "dispatch", "recipe": {"trainer": "embedding_nomic_contrastive"}})
        assert not service.admit({"phase": "gpu", "trainer": "embedding_nomic_contrastive"})
        return {"job_id": job_id, "state": "complete", "revision": 3, "private": "hidden"}

    monkeypatch.setattr(cli.SharedTrainingService, "run", run)
    base = ["--state-dir", str(tmp_path)]
    assert cli.main(base + ["status", "nomic-test"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["state"] == "queued"
    assert "private" not in json.dumps(status)
    assert cli.main(base + ["run-nomic-cpu", "nomic-test"]) == 2
    capsys.readouterr()
    assert not calls
    assert cli.main(base + ["run-nomic-cpu", "nomic-test", "--allow-cpu-training"]) == 0
    assert calls == ["nomic-test"]
    assert "hidden" not in capsys.readouterr().out


def test_cpu_command_rejects_other_trainers_and_missing_database(tmp_path, capsys, monkeypatch):
    base = ["--state-dir", str(tmp_path)]
    assert cli.main(base + ["status", "missing"]) == 2
    capsys.readouterr()
    store = ModelPipelineStore(tmp_path / "model_training" / "pipeline.sqlite3")
    TrainingOrchestrator(store).enqueue("gpu", {"trainer": "preprocessing_qwen_shared"}, "b" * 64)
    monkeypatch.setattr(cli.SharedTrainingService, "run", lambda *_: (_ for _ in ()).throw(AssertionError()))
    assert cli.main(base + ["run-nomic-cpu", "gpu", "--allow-cpu-training"]) == 2
    capsys.readouterr()


def test_cancel_requires_current_revision_and_never_stops_running_job(tmp_path, capsys):
    store = ModelPipelineStore(tmp_path / "model_training" / "pipeline.sqlite3")
    orchestrator = TrainingOrchestrator(store)
    recipe = {"trainer": "embedding_nomic_contrastive"}
    queued = orchestrator.enqueue("queued", recipe, "a" * 64)
    running = orchestrator.enqueue("running", recipe, "b" * 64)
    revision = store.save_job("running", recipe, "b" * 64, "running",
                              expected_revision=running["revision"])
    base = ["--state-dir", str(tmp_path), "cancel"]
    assert cli.main(base + ["queued", "--expected-revision", "0"]) == 2
    assert store.get_job("queued")["state"] == "queued"
    assert cli.main(base + ["queued", "--expected-revision", str(queued["revision"])]) == 0
    assert store.get_job("queued")["state"] == "cancelled"
    assert cli.main(base + ["running", "--expected-revision", str(revision)]) == 2
    assert store.get_job("running")["state"] == "running"
    capsys.readouterr()
