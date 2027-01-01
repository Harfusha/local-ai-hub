import hashlib
import json

from local_ai_hub.app_status import AppStatusMixin
from local_ai_hub.decision_artifacts import decision_artifact_status
from local_ai_hub.laya_decisions import allowed_decision_options


def _manifest(root, model_store):
    directory = root / "models" / "decision_ml"
    directory.mkdir(parents=True)
    artifact_directory = model_store / "candidate"
    artifact_directory.mkdir(parents=True)
    artifact = artifact_directory / "candidate.json"
    report = directory / "report.json"
    artifact.write_text('{"fixture":true}', encoding="utf-8")
    report.write_text('{"fixture":true}', encoding="utf-8")
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    record = {
        "artifact_path": artifact.relative_to(model_store).as_posix(),
        "artifact_sha256": digest(artifact),
        "qualification_path": report.relative_to(root).as_posix(),
        "qualification_sha256": digest(report),
        "qualification_id": digest(report),
        "contract_version": "fixture-v1",
        "legal_options": sorted(allowed_decision_options("context_budget")),
        "activated_revision": 1,
        "operator_reason": "private reason",
    }
    manifest = {
        "format": "local-ai-hub-decision-activation-v1",
        "revision": 1,
        "roles": {"context_budget": record},
        "last_change": {"kind": "activate", "role": "context_budget", "reason": "private reason", "at": 1},
    }
    (directory / "active.json").write_text(json.dumps(manifest), encoding="utf-8")
    return artifact


def test_status_distinguishes_empty_unavailable_and_invalid_receipt(tmp_path):
    assert decision_artifact_status(tmp_path)["roles"] == {}
    app = AppStatusMixin()
    app.config = {"server": {"state_dir": str(tmp_path / "missing")}}
    assert app._decision_artifact_status()["status"] == "unavailable"
    model_store = tmp_path / "model_store"
    model_store.mkdir()
    _manifest(tmp_path, model_store)
    status = decision_artifact_status(tmp_path, model_store_dir=model_store)
    assert status["roles"]["context_budget"]["status"] == "unverified"
    assert status["runtime_execution"] == "not_assessed"
    assert "private reason" not in json.dumps(status)
    assert str(tmp_path) not in json.dumps(status)


def test_status_rechecks_file_integrity_even_after_receipt_check(tmp_path, monkeypatch):
    model_store = tmp_path / "model_store"
    model_store.mkdir()
    artifact = _manifest(tmp_path, model_store)
    monkeypatch.setattr("local_ai_hub.decision_artifacts._cached_qualification", lambda *args: None)
    assert decision_artifact_status(tmp_path, model_store_dir=model_store)["roles"]["context_budget"]["status"] == "files_verified"
    artifact.write_text("changed", encoding="utf-8")
    assert decision_artifact_status(tmp_path, model_store_dir=model_store)["roles"]["context_budget"]["status"] == "unverified"
