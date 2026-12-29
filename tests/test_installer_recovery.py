"""Failure injection at the managed install publication/recovery boundaries."""

from __future__ import annotations

import json
import shutil
import tomllib
from pathlib import Path

import pytest

from local_ai_hub.generated_assets import publish_generation
from tools import setup_report, update_transaction


@pytest.fixture
def payload(tmp_path):
    source, install = tmp_path / "source", tmp_path / "install"
    config = tmp_path / "input.toml"
    config.write_text("new config", encoding="utf-8")
    for name in ("src", "skills", "tools", "plugins"):
        for root, value in ((source, "new"), (install, "old")):
            directory = root / name
            directory.mkdir(parents=True)
            payload = "shared package baseline" if name in {"skills", "plugins"} else value
            (directory / "payload.txt").write_text(payload, encoding="utf-8")
    (install / "config.toml").write_text("old config", encoding="utf-8")
    publish_generation(install, {}, capability_generation="transaction-test-baseline")
    return source, install, config


def assert_old_payload(install):
    for name in ("src", "skills", "tools", "plugins"):
        expected = "shared package baseline" if name in {"skills", "plugins"} else "old"
        assert (install / name / "payload.txt").read_text(encoding="utf-8") == expected
    assert (install / "config.toml").read_text(encoding="utf-8") == "old config"


@pytest.mark.parametrize("name", [".local-ai-hub-install-ownership.json", ".local-ai-hub-release-assets.json"])
@pytest.mark.parametrize("operation", ["replace", "retire"])
def test_transaction_manifests_cannot_be_supplied_or_retired(payload, name, operation):
    source, install, config = payload
    (source / name).write_text("untrusted", encoding="utf-8")
    (install / name).write_text("original", encoding="utf-8")
    stopped = []
    success, detail = update_transaction.replace_install_payload(
        source, install, config, (name,) if operation == "replace" else (),
        retired_files=(name,) if operation == "retire" else (),
        before_commit=lambda: (stopped.append(True) or True, "stopped"),
    )
    assert not success
    assert "rejected" in detail or "unsafe" in detail
    assert stopped == []
    assert (install / name).read_text(encoding="utf-8") == "original"
    assert_old_payload(install)


@pytest.mark.parametrize("collision", ["repeated_file", "retired_config", "repeated_retired"])
def test_duplicate_targets_are_rejected_before_stopping_runtime(payload, collision):
    source, install, config = payload
    (source / "extra.txt").write_text("new", encoding="utf-8")
    (install / "extra.txt").write_text("old", encoding="utf-8")
    names = ("extra.txt", "extra.txt") if collision == "repeated_file" else ()
    retired = {"retired_config": ("config.toml",), "repeated_retired": ("extra.txt", "extra.txt")}.get(collision, ())
    stopped = []

    success, detail = update_transaction.replace_install_payload(
        source, install, config, names, retired_files=retired,
        before_commit=lambda: (stopped.append(True) or True, "stopped"),
    )

    assert not success
    assert "duplicate install target" in detail
    assert stopped == []
    assert_old_payload(install)
    assert (install / "extra.txt").read_text(encoding="utf-8") == "old"
    assert not list(install.parent.glob(".install.update-stage-*"))


def test_staging_reports_source_change_and_preserves_install(payload, monkeypatch):
    source, install, config = payload
    copytree = shutil.copytree

    def changing_copy(src, dst, *args, **kwargs):
        result = copytree(src, dst, *args, **kwargs)
        if Path(src) == source / "src":
            (source / "src" / "payload.txt").write_text("changed", encoding="utf-8")
        return result

    monkeypatch.setattr(update_transaction.shutil, "copytree", changing_copy)
    success, detail = update_transaction.replace_install_payload(source, install, config, ())
    assert not success
    assert "source changed during staging" in detail
    assert_old_payload(install)


def test_interrupt_during_activation_restores_old_payload_and_runtime(payload):
    source, install, config = payload
    events = []

    def activate():
        events.append("activate")
        raise KeyboardInterrupt

    def restore():
        events.append("restore runtime")
        return True, "runtime restored"

    def completed():
        assert_old_payload(install)
        events.append("payload restored")

    success, detail = update_transaction.replace_install_payload(
        source, install, config, (), before_commit=lambda: (True, "stopped"),
        after_swap=activate, before_rollback=restore, after_rollback=completed,
    )

    assert not success
    assert "installation interrupted" in detail
    assert "rollback completed" in detail
    assert events == ["activate", "restore runtime", "payload restored"]
    assert_old_payload(install)
    assert not list(install.parent.glob(".install.update-stage-*"))


def test_interrupt_between_old_and_new_rename_restores_previous_payload(payload, monkeypatch):
    source, install, config = payload
    replace = update_transaction.os.replace

    def interrupted(source_path, target_path):
        if Path(source_path).parent.name == "payload" and Path(source_path).name == "skills":
            raise KeyboardInterrupt
        replace(source_path, target_path)

    monkeypatch.setattr(update_transaction.os, "replace", interrupted)
    success, detail = update_transaction.replace_install_payload(source, install, config, ())

    assert not success
    assert "installation interrupted" in detail
    assert_old_payload(install)


def test_blocked_fresh_install_rollback_retains_journal_without_old_backups(payload):
    source, previous, config = payload
    install = previous.with_name("fresh")
    guarded = []

    def stop_candidate():
        guarded.append(True)
        return False, "candidate stop could not be confirmed"

    success, detail = update_transaction.replace_install_payload(
        source, install, config, (), after_swap=lambda: (False, "candidate failed"),
        before_rollback=stop_candidate,
    )

    assert not success
    assert "rollback blocked" in detail
    assert guarded == [True]
    stage, = install.parent.glob(".fresh.update-stage-*")
    assert not list((stage / "backup").iterdir())
    assert json.loads((stage / "transaction.json").read_text())["status"] == "swapping"
    assert (install / "src/payload.txt").read_text() == "new"
    with pytest.raises(RuntimeError, match="previous install transaction requires recovery"):
        with update_transaction.installation_update_lock(install):
            pytest.fail("an unconfirmed fresh install must not be overwritten")


def test_failed_rollback_callback_keeps_original_failure_and_blocks_retry(payload):
    source, install, config = payload

    def finish_rollback():
        raise OSError("restart verification failed")

    success, detail = update_transaction.replace_install_payload(
        source, install, config, (), before_commit=lambda: (True, "stopped"),
        after_swap=lambda: (False, "candidate health failed"), after_rollback=finish_rollback,
    )

    assert not success
    assert "candidate health failed" in detail
    assert "rollback completion failed: restart verification failed" in detail
    assert "runtime remains stopped" not in detail
    assert_old_payload(install)
    with pytest.raises(RuntimeError, match="previous install transaction requires recovery"):
        with update_transaction.installation_update_lock(install):
            pytest.fail("unconfirmed recovery must remain visible")


def test_missing_old_backup_does_not_report_successful_rollback(payload):
    source, install, config = payload
    callbacks = []

    def lose_backup():
        stage, = install.parent.glob(".install.update-stage-*")
        shutil.rmtree(stage / "backup/src")
        return False, "injected activation failure"

    success, detail = update_transaction.replace_install_payload(
        source, install, config, (), after_swap=lose_backup,
        after_rollback=lambda: callbacks.append("restored"),
    )

    assert not success
    assert "backup is missing" in detail
    assert "rollback completed" not in detail
    assert callbacks == []
    with pytest.raises(RuntimeError, match="previous install transaction requires recovery"):
        with update_transaction.installation_update_lock(install):
            pytest.fail("missing backups must not permit another installation")


def test_successful_transaction_cleanup_failure_does_not_block_future_updates(payload, monkeypatch):
    source, install, config = payload
    rmtree = update_transaction.shutil.rmtree

    def retain_stage(path, *args, **kwargs):
        if Path(path).name.startswith(".install.update-stage-"):
            raise OSError("temporary antivirus file lock")
        return rmtree(path, *args, **kwargs)

    monkeypatch.setattr(update_transaction.shutil, "rmtree", retain_stage)
    success, detail = update_transaction.replace_install_payload(source, install, config, ())

    assert success
    assert "retained" in detail
    stage, = install.parent.glob(".install.update-stage-*")
    assert json.loads((stage / "transaction.json").read_text())["status"] == "committed"
    with update_transaction.installation_update_lock(install):
        assert (install / "src/payload.txt").read_text() == "new"


@pytest.mark.parametrize("has_old_backup", [False, True])
def test_old_transaction_without_journal_requires_recovery_only_after_live_swap(tmp_path, has_old_backup):
    install = tmp_path / "install"
    backup = tmp_path / ".install.update-stage-old" / "backup"
    backup.mkdir(parents=True)
    if has_old_backup:
        (backup / "config.toml").write_text("previous config", encoding="utf-8")
        with pytest.raises(RuntimeError, match="previous install transaction requires recovery"):
            with update_transaction.installation_update_lock(install):
                pytest.fail("previous data must remain recoverable")
    else:
        with update_transaction.installation_update_lock(install):
            pass


@pytest.mark.parametrize("status", ["swapping", "invalid", None])
def test_uncertain_transaction_journal_blocks_rerun(tmp_path, status):
    install = tmp_path / "install"
    stage = tmp_path / ".install.update-stage-pending"
    stage.mkdir()
    (stage / "transaction.json").write_text(json.dumps({"install": str(install), "status": status}))
    with pytest.raises(RuntimeError, match="previous install transaction requires recovery"):
        with update_transaction.installation_update_lock(install):
            pytest.fail("unfinished publication must not be overwritten")


@pytest.mark.parametrize("status", ["staging", "rolled_back"])
def test_retryable_journal_still_requires_recovery_if_backup_contains_payload(tmp_path, status):
    install = tmp_path / "install"
    stage = tmp_path / ".install.update-stage-pending"
    backup = stage / "backup"
    backup.mkdir(parents=True)
    (stage / "transaction.json").write_text(json.dumps({"install": str(install), "status": status}))
    with update_transaction.installation_update_lock(install):
        pass

    old_config = backup / "config.toml"
    old_config.write_text("previous config", encoding="utf-8")
    with pytest.raises(RuntimeError, match="previous install transaction requires recovery"):
        with update_transaction.installation_update_lock(install):
            pytest.fail("a contradictory journal must not hide a displaced payload")
    assert old_config.read_text(encoding="utf-8") == "previous config"


@pytest.mark.parametrize("packages", [None, [], "not a package map", 1])
def test_retired_manifest_inspection_preserves_unrelated_lock_shapes(tmp_path, packages):
    path = tmp_path / "package-lock.json"
    original = json.dumps({"name": "user-project", "packages": packages})
    path.write_text(original, encoding="utf-8")

    assert update_transaction.legacy_dashboard_manifests(tmp_path) == ((), {})
    assert path.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("failure", ["serialization", "fsync", "replace"])
def test_report_failure_preserves_previous_complete_report(tmp_path, monkeypatch, failure):
    target = tmp_path / "setup-report.json"
    target.write_text('{"status":"previous"}\n', encoding="utf-8")
    value = {"status": object()} if failure == "serialization" else {"status": "completed"}

    def fail(*_args, **_kwargs):
        raise OSError(f"injected {failure} failure")

    if failure in {"fsync", "replace"}:
        monkeypatch.setattr(setup_report.os, failure, fail)
    with pytest.raises((TypeError, OSError)):
        setup_report.write_install_report(target, value)

    assert json.loads(target.read_text()) == {"status": "previous"}
    assert list(tmp_path.iterdir()) == [target]


def test_report_success_publishes_flushed_json(tmp_path, monkeypatch):
    target = tmp_path / "setup-report.json"
    synced = []
    fsync = setup_report.os.fsync

    def record_sync(fd):
        synced.append(fd)
        fsync(fd)

    monkeypatch.setattr(setup_report.os, "fsync", record_sync)
    assert setup_report.write_install_report(target, {"status": "completed"}) == target
    assert len(synced) == 1
    assert json.loads(target.read_text()) == {"status": "completed"}


@pytest.mark.parametrize("report", [
    {"status": "failed"},
    {"status": "requires_manual_migration"},
    {"desktop": {"status": "failed"}},
    {"installed": {"local_nlp": "not_installed"}, "selected": {"local_nlp": True}},
    {"installed": {"agent_components": {"codex": {"skills": "failed_or_partial"}}}},
    {"selected": {"token_economy": True}, "token_economy": {"dependencies": "failed_or_missing"}},
    {"model_provisioning": {"ollama_models": {"status": "partial"}}},
    {"model_provisioning": {"hugging_face_models": {"status": "unavailable"}}},
    {"model_provisioning": {"openvino_models": {"status": "dependencies_unavailable"}}},
    {"model_provisioning": {"laya_cpu_verified": False}},
    {"selected": {"laya_runtime": True}, "model_provisioning": {
        "laya_checkpoint": {"integrity_check": "failed"},
    }},
    {"selected": {"laya_runtime": True}, "model_provisioning": {"laya_checkpoint": {"status": "missing"}}},
    {"provider_integration": {"antigravity": {"selected_for_setup": True, "plugin": "selected_but_plugin_not_present"}}},
])
def test_report_identifies_components_requiring_repair(report):
    assert setup_report.setup_needs_repair(report)


@pytest.mark.parametrize("report", [
    {"status": "completed"},
    {"model_provisioning": {"laya_cpu_verified": None}},
    {"model_provisioning": {"laya_cpu_verified": True}},
    {"status": "completed_with_manual_steps", "manual_actions": ["Restart the coding agent."]},
    {"installed": {"local_nlp": "not_installed"}, "selected": {"local_nlp": False}},
    {"installed": {"service": "not_selected"}, "desktop": {"status": "not_selected"}},
    {"installed": {"agent_components": {"claude": {"mcp": "configured_with_manual_steps"}}}},
    {"model_provisioning": {"hugging_face_models": {"status": "skipped"}, "fp4_model_catalog": {"status": "unavailable"}}},
    {"selected": {"laya_runtime": False}, "model_provisioning": {"laya_checkpoint": {"status": "missing"}}},
    {"provider_integration": {"codex": {"selected_for_setup": True, "configured": "configured_with_manual_steps", "plugin": "bundled_external_installation_and_trust_not_probed"}}},
])
def test_report_keeps_routine_activation_and_skipped_components_separate(report):
    assert not setup_report.setup_needs_repair(report)


def test_managed_copy_contains_declared_build_assets_and_local_recovery_guides(tmp_path):
    checkout = Path(__file__).resolve().parents[1]
    source = tmp_path / "source"
    source.mkdir()
    install = tmp_path / "install"

    # Snapshot only the files this contract checks. Copying the whole checkout
    # races concurrent UI edits and includes unrelated generated workspace data.
    project = tomllib.loads((checkout / "pyproject.toml").read_text(encoding="utf-8"))
    declared = {relative for paths in project["tool"]["setuptools"]["data-files"].values()
                for relative in paths}
    required = declared | set(update_transaction.PAYLOAD_FILES) | {
        "MANIFEST.in", "docs/INSTALLATION.md", "docs/INSTALLER_RECOVERY.md",
        "desktop/Cargo.toml", "desktop/Cargo.lock",
    }
    for relative in required:
        original = checkout / relative
        if original.is_file():
            target = source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(original, target)
    for directory in update_transaction.REQUIRED_PAYLOAD_DIRECTORIES:
        (source / directory).mkdir(exist_ok=True)

    success, detail = update_transaction.replace_install_payload(
        source, install, source / "config.toml.example", update_transaction.PAYLOAD_FILES,
    )

    assert success, detail
    project = tomllib.loads((install / "pyproject.toml").read_text(encoding="utf-8"))
    for paths in project["tool"]["setuptools"]["data-files"].values():
        for relative in paths:
            assert (install / relative).read_bytes() == (checkout / relative).read_bytes(), relative
    for relative in (
        "MANIFEST.in", "docs/INSTALLATION.md", "docs/INSTALLER_RECOVERY.md",
        "desktop/Cargo.toml", "desktop/Cargo.lock",
    ):
        assert (install / relative).read_bytes() == (checkout / relative).read_bytes(), relative


@pytest.mark.parametrize("fail_activation", [False, True])
def test_shipped_assets_and_build_manifest_publish_or_rollback_together(payload, fail_activation):
    source, install, config = payload
    paths = ("browser_bridge/manifest.json", "docs/INSTALLER_RECOVERY.md", "desktop/Cargo.toml", "MANIFEST.in")
    for relative in paths:
        for root, content in ((source, "new"), (install, "previous")):
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    # The transaction requires every declared payload file in the source.
    for name in update_transaction.PAYLOAD_FILES:
        if not (source / name).exists():
            (source / name).write_text("new", encoding="utf-8")
    # Runtime/operator state is outside the payload even when all shipped
    # documentation and browser assets are refreshed.
    state = install / "state" / "operator.json"
    state.parent.mkdir()
    state.write_text("preserve", encoding="utf-8")

    success, detail = update_transaction.replace_install_payload(
        source, install, config, update_transaction.PAYLOAD_FILES,
        after_swap=lambda: (not fail_activation, "injected activation failure"),
    )

    assert success is not fail_activation, detail
    for relative in paths:
        assert (install / relative).read_text() == ("previous" if fail_activation else "new")
    assert state.read_text() == "preserve"


@pytest.mark.parametrize("directory", ["desktop", "browser_bridge", "docs"])
def test_shipped_asset_path_must_be_a_directory(payload, directory):
    source, install, config = payload
    (source / directory).write_text("invalid distribution", encoding="utf-8")

    success, detail = update_transaction.replace_install_payload(source, install, config, ())

    assert not success
    assert "update source is not a directory" in detail
    assert_old_payload(install)
