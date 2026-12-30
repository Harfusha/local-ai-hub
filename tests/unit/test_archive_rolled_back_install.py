import json
from types import SimpleNamespace

import pytest

from tools.archive_rolled_back_install import inspect, main
from tools import archive_rolled_back_install as tool


@pytest.fixture
def retained(tmp_path):
    install = tmp_path / ".hub"
    install.mkdir()
    stage = tmp_path / "..hub.update-stage-example"
    (stage / "backup").mkdir(parents=True)
    recovery = tmp_path / "..hub.auto-update-recovery"
    recovery.mkdir()
    (recovery / "update.json").write_text(json.dumps({
        "install": str(install), "operation": "source_setup", "status": "rolled_back",
    }), encoding="utf-8")
    (stage / "transaction.json").write_text(json.dumps({
        "install": str(install), "status": "swapping",
    }), encoding="utf-8")
    return install, stage, recovery


def test_swapping_refuses_apply_and_preserves_records(retained):
    install, stage, recovery = retained
    before = (stage / "transaction.json").read_bytes(), (recovery / "update.json").read_bytes()
    result = inspect(install, stage)
    assert result["stage_backup_empty"] is True
    assert result["archive_authorized"] is False
    assert main(["--install", str(install), "--stage", str(stage), "--apply"]) == 2
    assert before == ((stage / "transaction.json").read_bytes(), (recovery / "update.json").read_bytes())


def test_rejects_mismatched_identity(retained):
    install, stage, _ = retained
    (stage / "transaction.json").write_text('{"install":"other","status":"swapping"}', encoding="utf-8")
    with pytest.raises(ValueError, match="identity mismatch"):
        inspect(install, stage)


def test_rejects_duplicate_fields(retained):
    install, stage, _ = retained
    (stage / "transaction.json").write_text('{"status":"swapping","status":"rolled_back"}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        inspect(install, stage)


def test_rejects_linked_record(retained):
    install, stage, _ = retained
    record = stage / "transaction.json"
    target = stage / "other.json"
    record.rename(target)
    try:
        record.symlink_to(target)
    except OSError:
        pytest.skip("symlink creation unavailable")
    with pytest.raises(ValueError, match="linked path"):
        inspect(install, stage)


def test_adoption_binds_current_payload_and_rejects_differences(retained, monkeypatch):
    install, stage, _ = retained
    state = install / "state"
    state.mkdir()
    (install / "setup-report.json").write_text(json.dumps({
        "status": "requires_manual_migration", "install_dir": str(install),
        "state_dir": str(state), "migration": {"stage": "apply", "backups": []},
    }), encoding="utf-8")
    payload = stage / "payload"
    payload.mkdir()
    for root in (install, payload):
        (root / "config.toml").write_text(f"[server]\nstate_dir = {json.dumps(str(state))}\n", encoding="utf-8")
        (root / "config.runtime.toml").write_text("[models]\n", encoding="utf-8")
        for name in ("plugins", "skills"):
            (root / name).mkdir()
            (root / name / "example").write_text("same", encoding="utf-8")
    monkeypatch.setattr(tool, "_git", lambda root, *args: "" if args[0] == "status" else "abc")
    monkeypatch.setattr(tool, "_installed_identity", lambda *args: (SimpleNamespace(install_id="id"), None))
    monkeypatch.setattr(tool, "_ready", lambda url: {
        "ready": True, "install_id": "id", "runtime_source_sha256": "a" * 64, "version": "1",
    })
    monkeypatch.setattr(tool.importlib.metadata, "version", lambda name: "1")
    first = tool.adoption_evidence(install, stage, state, "http://127.0.0.1/ready")
    assert first["digest"] == tool.adoption_evidence(install, stage, state, "http://127.0.0.1/ready")["digest"]
    (payload / "plugins" / "example").write_text("different", encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected plugins differences"):
        tool.adoption_evidence(install, stage, state, "http://127.0.0.1/ready")


def test_apply_requires_explicit_adoption(retained):
    install, stage, _ = retained
    assert main(["--install", str(install), "--stage", str(stage), "--apply"]) == 2
    assert stage.exists()
