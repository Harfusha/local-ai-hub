import json

from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.training_orchestrator import TrainingOrchestrator
from tools.model_training import shared_training_cli as cli


def test_selected_decision_cli_requires_permission_and_bound_policy(tmp_path, monkeypatch, capsys):
    from test_decision_teacher_training import _synthetic_manifest

    manifest = _synthetic_manifest(tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    limits = tmp_path / "limits.json"
    limits.write_text(json.dumps({"min_macro_f1": 0, "min_coverage": 0, "max_false_accept_rate": 1}),
                      encoding="utf-8")
    root = tmp_path / "models"
    root.mkdir()
    monkeypatch.setattr(cli, "MODEL_STORE", root)
    base = ["--state-dir", str(tmp_path / "state")]
    spec = ["selected", "--manifest", str(manifest_path), "--limits", str(limits),
            "--role", "context_budget", "--output-root", str(root), "--output-dir", str(root / "candidate")]
    assert cli.main(base + ["enqueue-decision", *spec]) == 0
    capsys.readouterr()
    assert cli.main(base + ["run-decision-cpu", *spec]) == 2
    capsys.readouterr()
    assert not (root / "candidate").exists()
    assert cli.main(base + ["run-decision-cpu", *spec, "--seed", "99", "--allow-cpu-training"]) == 2
    capsys.readouterr()
    # Failed jobs require an explicit new enqueue after a mismatched policy.
    assert cli.main(base + ["enqueue-decision", "valid", *spec[1:]]) == 0
    capsys.readouterr()
    assert cli.main(base + ["run-decision-cpu", "valid", *spec[1:], "--allow-cpu-training"]) == 0
    output = capsys.readouterr().out
    assert "complete" in output and str(manifest_path) not in output
    assert (root / "candidate" / "decision.json").is_file()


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


def test_reviewed_selected_decision_cli_preserves_teacher_binding(tmp_path, monkeypatch, capsys):
    import hashlib

    from tools.model_training import selected_decision_adapter as adapter
    from tools.model_training import shared_training_service as service_module

    # Inert plumbing fixture only. Do not run training or assert an actual review.
    manifest = {"schema_version": 1, "task_type": "context_budget",
                "examples": [{"sample": {"provenance": {"source": "authorized-local"}}}]}
    manifest["sha256"] = hashlib.sha256(json.dumps(
        manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()).hexdigest()
    quality = {"teacher_model": "fixture-teacher", "teacher_revision": "fixture-revision",
               "gold_sha256": "a" * 64, "policy_sha256": "b" * 64,
               "evaluation_sha256": "c" * 64, "review_sha256": "d" * 64}

    def fixture_review_gate(envelope, approved, *, task):
        assert task == "decision" and approved == manifest
        supplied = envelope["training"]["teacher_quality"]
        if supplied not in (quality, {**quality, "teacher_revision": "other-revision"}):
            raise ValueError("fixture requires reviewed teacher evidence")

    monkeypatch.setattr(service_module, "_require_teacher_quality", fixture_review_gate)
    root = tmp_path / "models"
    root.mkdir()
    monkeypatch.setattr(cli, "MODEL_STORE", root)
    manifest_path, limits_path, quality_path = (tmp_path / name for name in
                                                 ("manifest.json", "limits.json", "quality.json"))
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    limits_path.write_text(json.dumps({"min_macro_f1": 0, "min_coverage": 0,
                                      "max_false_accept_rate": 1}), encoding="utf-8")
    quality_path.write_text(json.dumps(quality), encoding="utf-8")
    base = ["--state-dir", str(tmp_path / "state")]
    spec = ["selected", "--manifest", str(manifest_path), "--limits", str(limits_path),
            "--role", "context_budget", "--output-root", str(root), "--output-dir", str(root / "candidate")]
    quality_arg = ["--teacher-quality", str(quality_path)]
    assert cli.main(base + ["enqueue-decision", *spec]) == 2
    capsys.readouterr()

    # Real service registration must use the same review evidence as its adapter.
    assert cli.main(base + ["enqueue-decision", *spec, *quality_arg]) == 0
    queued = json.loads(capsys.readouterr().out)
    assert queued["state"] == "queued"

    class ReachedTrainer(Exception):
        pass

    calls = []

    def fixture_train(*args, **kwargs):
        assert kwargs["teacher_quality"] == quality
        calls.append("selected")
        raise ReachedTrainer  # No fit and no candidate artifact.

    monkeypatch.setattr(adapter, "train_selected", fixture_train)

    def inspect_run(service, job_id):
        job = service.orchestrator.store.get_job(job_id)
        trainer = job["recipe"]["trainer"]
        assert trainer in service.decision_outputs
        assert service.admit({"phase": "dispatch", "recipe": job["recipe"]})
        assert not service.admit({"phase": "gpu", "recipe": job["recipe"]})
        try:
            service.orchestrator._trainers[trainer](job)
        except ReachedTrainer:
            return {"job_id": job_id, "state": "queued", "revision": job["revision"]}
        raise AssertionError("fixture must not produce an artifact")

    monkeypatch.setattr(cli.SharedTrainingService, "run", inspect_run)
    assert cli.main(base + ["run-decision-cpu", *spec, *quality_arg]) == 2
    capsys.readouterr()
    assert cli.main(base + ["run-decision-cpu", *spec, "--allow-cpu-training"]) == 2
    capsys.readouterr()
    quality_path.write_text("[]", encoding="utf-8")
    assert cli.main(base + ["run-decision-cpu", *spec, *quality_arg, "--allow-cpu-training"]) == 2
    assert "JSON object" in capsys.readouterr().err
    quality_path.write_text(json.dumps({**quality, "teacher_revision": "other-revision"}), encoding="utf-8")
    assert cli.main(base + ["run-decision-cpu", *spec, *quality_arg, "--allow-cpu-training"]) == 2
    assert "identity changed" in capsys.readouterr().err
    assert not calls
    quality_path.write_text(json.dumps(quality), encoding="utf-8")
    assert cli.main(base + ["run-decision-cpu", *spec, *quality_arg, "--allow-cpu-training"]) == 0
    assert calls == ["selected"]
    assert json.loads(capsys.readouterr().out)["state"] == "queued"
    assert not (root / "candidate").exists()
