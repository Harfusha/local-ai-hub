from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from tools.model_training.orchestrator_adapters import epoch_control


def test_epoch_control_persists_pause_and_resumes(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    orchestrator = TrainingOrchestrator(store)
    orchestrator.enqueue("epoch-job", {"trainer": "fixture"}, "a" * 64)
    checkpoint = tmp_path / "epoch-1"
    checkpoint.mkdir()

    def worker(job):
        if not job["checkpoint"]:
            orchestrator.request_control("epoch-job", "pause", expected_revision=job["revision"])
            epoch_control(job)(checkpoint, 1)
            raise AssertionError("pause must yield")
        return {"resumed_epoch": job["checkpoint"]["epoch"]}

    orchestrator.register("fixture", worker)
    paused = orchestrator.run("epoch-job")
    assert paused["state"] == "paused"
    assert paused["checkpoint_path"] == str(checkpoint.resolve())
    orchestrator.resume("epoch-job", expected_revision=paused["revision"])
    assert orchestrator.run("epoch-job")["resumed_epoch"] == 1
