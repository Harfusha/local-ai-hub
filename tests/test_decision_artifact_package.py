from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest

from local_ai_hub.decision_artifact_package import build_decision_candidate_package, stage_decision_candidate
from local_ai_hub.laya_decisions import allowed_decision_options
from tools.model_training import package_decision_candidate
from tools.model_training import stage_decision_candidate as stage_decision_candidate_cli


@pytest.fixture(autouse=True)
def _isolate_model_store(tmp_path, monkeypatch):
    model_store = tmp_path / "model_store"
    model_store.mkdir()
    monkeypatch.setattr("local_ai_hub.decision_artifacts.DEFAULT_MODEL_STORE_ROOT", model_store)


def _package() -> bytes:
    role = "context_budget"
    options = sorted(allowed_decision_options(role))
    artifact = json.dumps({
        "format": "local-ai-hub-linear-decision-v1",
        "role": role,
        "options": options,
        "bias": {option: 0.0 for option in options},
        "weights": {},
        "temperature": 1.0,
        "min_probability": 0.5,
        "min_margin": 0.1,
    }, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(artifact).hexdigest()
    qualification = json.dumps({
        "schema": "local-ai-hub-decision-qualification",
        "schema_version": 2,
        "decision_contract": {"role": role, "version": "contract-v2", "legal_options": options},
        "candidate": {"model": {"artifact_sha256": digest}},
    }, sort_keys=True, separators=(",", ":")).encode()
    members = []
    for name, content in (("candidate.json", artifact), ("qualification.json", qualification)):
        members.append({
            "name": name,
            "sha256": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content),
            "content_base64": base64.b64encode(content).decode(),
        })
    return json.dumps({
        "schema": "local-ai-hub-decision-candidate-package",
        "schema_version": 1,
        "role": role,
        "contract_version": "contract-v2",
        "legal_options": options,
        "members": members,
    }, sort_keys=True, separators=(",", ":")).encode()



def test_package_builder_binds_existing_bytes_for_offline_staging(tmp_path, monkeypatch):
    # Synthetic contract fixture only; no real qualification or training receipt.
    monkeypatch.setattr("local_ai_hub.decision_artifact_package._qualified", lambda *args: None)
    source = json.loads(_package())
    members = {member["name"]: base64.b64decode(member["content_base64"]) for member in source["members"]}
    package, digest = build_decision_candidate_package(
        members["candidate.json"], members["qualification.json"]
    )
    assert hashlib.sha256(package).hexdigest() == digest
    manifest = json.loads(package)
    assert manifest["schema"] == "local-ai-hub-decision-candidate-package"
    staged = stage_decision_candidate(tmp_path, package, expected_sha256=digest)
    assert Path(staged["artifact_path"]).read_bytes() == members["candidate.json"]
    assert Path(staged["qualification_path"]).read_bytes() == members["qualification.json"]
    assert Path(staged["artifact_path"]).is_relative_to(tmp_path / "model_store")
    assert Path(staged["qualification_path"]).is_relative_to(tmp_path)
    assert not (tmp_path / "model_store" / "decision_ml" / "active.json").exists()


def test_offline_package_stages_immutable_candidate_without_activation(tmp_path, monkeypatch):
    # Isolate immutable filesystem behavior. Qualification rejection is tested
    # separately; this synthetic fixture is not a production training receipt.
    monkeypatch.setattr("local_ai_hub.decision_artifact_package._qualified", lambda *args: None)
    package = _package()
    digest = hashlib.sha256(package).hexdigest()
    result = stage_decision_candidate(tmp_path, package, expected_sha256=digest)
    assert result["status"] == "candidate_staged"
    assert result["reused"] is False
    assert Path(result["artifact_path"]).read_bytes()
    assert Path(result["qualification_path"]).read_bytes()
    assert not (tmp_path / "models" / "decision_ml" / "active.json").exists()
    assert stage_decision_candidate(tmp_path, package, expected_sha256=digest)["reused"] is True


def test_package_digest_member_and_contract_mismatches_fail_closed(tmp_path):
    package = _package()
    with pytest.raises(ValueError, match="digest or size"):
        stage_decision_candidate(tmp_path, package, expected_sha256="0" * 64)
    value = json.loads(package)
    value["members"][0]["content_base64"] = base64.b64encode(b"tampered").decode()
    tampered = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="member identity"):
        stage_decision_candidate(tmp_path, tampered, expected_sha256=hashlib.sha256(tampered).hexdigest())
    value = json.loads(package)
    value["contract_version"] = "stale-contract"
    stale = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    with pytest.raises(ValueError, match="qualification evidence does not verify"):
        stage_decision_candidate(tmp_path, stale, expected_sha256=hashlib.sha256(stale).hexdigest())


def test_unqualified_package_is_rejected_before_staging(tmp_path):
    package = _package()
    with pytest.raises(ValueError, match="qualification evidence does not verify"):
        stage_decision_candidate(tmp_path, package, expected_sha256=hashlib.sha256(package).hexdigest())
    assert not (tmp_path / "model_training" / "decision-candidates").exists()
    assert not (tmp_path / "model_store" / "decision_ml" / "candidates").exists()


def test_existing_candidate_id_with_changed_file_is_not_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.decision_artifact_package._qualified", lambda *args: None)
    package = _package()
    digest = hashlib.sha256(package).hexdigest()
    staged = stage_decision_candidate(tmp_path, package, expected_sha256=digest)
    Path(staged["artifact_path"]).write_bytes(b"operator changed candidate")
    with pytest.raises(FileExistsError, match="conflicting files"):
        stage_decision_candidate(tmp_path, package, expected_sha256=digest)


def test_package_cli_round_trip_and_refuses_overwrite(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("local_ai_hub.decision_artifact_package._qualified", lambda *args: None)
    source = json.loads(_package())
    members = {member["name"]: base64.b64decode(member["content_base64"]) for member in source["members"]}
    candidate_path = tmp_path / "candidate.json"
    qualification_path = tmp_path / "qualification.json"
    output_path = tmp_path / "candidate-package.json"
    candidate_path.write_bytes(members["candidate.json"])
    qualification_path.write_bytes(members["qualification.json"])

    args = ["--candidate", str(candidate_path), "--qualification", str(qualification_path), "--output", str(output_path)]
    assert package_decision_candidate.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert output_path.read_bytes() == _package()
    assert report == {
        "package_sha256": hashlib.sha256(_package()).hexdigest(),
        "size_bytes": len(_package()),
    }

    with pytest.raises(SystemExit) as exc_info:
        package_decision_candidate.main(args)
    assert exc_info.value.code == 2
    assert output_path.read_bytes() == _package()


def test_package_cli_atomic_write_failure_leaves_no_partial_file(tmp_path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.decision_artifact_package._qualified", lambda *args: None)
    source = json.loads(_package())
    members = {member["name"]: base64.b64decode(member["content_base64"]) for member in source["members"]}
    candidate_path = tmp_path / "candidate.json"
    qualification_path = tmp_path / "qualification.json"
    output_path = tmp_path / "candidate-package.json"
    candidate_path.write_bytes(members["candidate.json"])
    qualification_path.write_bytes(members["qualification.json"])

    def fail_link(*args):
        raise OSError("synthetic atomic publish failure")

    monkeypatch.setattr(package_decision_candidate.os, "link", fail_link)
    with pytest.raises(SystemExit) as exc_info:
        package_decision_candidate.main([
            "--candidate", str(candidate_path), "--qualification", str(qualification_path),
            "--output", str(output_path),
        ])
    assert exc_info.value.code == 2
    assert not output_path.exists()
    assert list(tmp_path.glob(".candidate-package.json.*.tmp")) == []


def test_stage_cli_requires_pinned_digest_and_does_not_activate(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("local_ai_hub.decision_artifact_package._qualified", lambda *args: None)
    package_path = tmp_path / "candidate-package.json"
    package = _package()
    package_path.write_bytes(package)
    digest = hashlib.sha256(package).hexdigest()

    args = ["--state-dir", str(tmp_path), "--package", str(package_path), "--sha256", digest]
    assert stage_decision_candidate_cli.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result == {
        "candidate_id": digest,
        "role": "context_budget",
        "reused": False,
        "status": "candidate_staged",
    }
    assert not (tmp_path / "model_store" / "decision_ml" / "active.json").exists()

    with pytest.raises(SystemExit) as exc_info:
        stage_decision_candidate_cli.main([*args[:-1], "0" * 64])
    assert exc_info.value.code == 2
    assert not (tmp_path / "model_store" / "decision_ml" / "active.json").exists()


def test_staging_recovers_after_only_model_store_rename_succeeds(tmp_path, monkeypatch):
    import local_ai_hub.decision_artifact_package as package_module

    monkeypatch.setattr("local_ai_hub.decision_artifact_package._qualified", lambda *args: None)
    package = _package()
    digest = hashlib.sha256(package).hexdigest()
    model_target = tmp_path / "model_store" / "decision_ml" / "candidates" / digest
    state_target = tmp_path / "model_training" / "decision-candidates" / digest
    real_replace = package_module.os.replace
    replace_calls = 0

    def fail_second_rename(source, destination):
        nonlocal replace_calls
        replace_calls += 1
        if replace_calls == 2:
            raise OSError("synthetic interruption between independent stores")
        return real_replace(source, destination)

    monkeypatch.setattr(package_module.os, "replace", fail_second_rename)
    with pytest.raises(OSError, match="synthetic interruption"):
        stage_decision_candidate(tmp_path, package, expected_sha256=digest)
    assert (model_target / "candidate.json").is_file()
    assert not state_target.exists()

    monkeypatch.setattr(package_module.os, "replace", real_replace)
    recovered = stage_decision_candidate(tmp_path, package, expected_sha256=digest)
    assert recovered["status"] == "candidate_staged"
    assert recovered["reused"] is False
    assert (model_target / "candidate.json").is_file()
    assert (state_target / "package.json").read_bytes() == package
    assert stage_decision_candidate(tmp_path, package, expected_sha256=digest)["reused"] is True
