import hashlib
import json
import os
import sqlite3
import subprocess
import tomllib
from contextlib import closing
from pathlib import Path
from threading import Thread

import pytest

from tools import agent_state_migration
from local_ai_hub.project_identity import project_scope_id
from local_ai_hub.state_lifecycle import CURRENT_STATE_VERSION, read_state_version, write_state_version
from tools import state_migrations, update_install


def layout(root, version):
    from local_ai_hub.generated_assets import publish_generation
    from local_ai_hub.install_identity import INSTALL_MANIFEST_NAME

    for name in ("src", "tools", "skills", "plugins"):
        directory = root / name
        directory.mkdir(parents=True)
        value = "shared package baseline" if name in {"skills", "plugins"} else version
        (directory / "version.txt").write_text(value, encoding="utf-8")
    (root / "pyproject.toml").write_text(f'[project]\nversion = "{version}"\n', encoding="utf-8")
    for name in update_install.PAYLOAD_FILES:
        (root / name).touch(exist_ok=True)
    publish_generation(root, {}, capability_generation=f"test-layout-{version}")
    (root / INSTALL_MANIFEST_NAME).write_text(json.dumps({
        "schema_version": 2,
        "product": "local-ai-hub",
        "install_id": f"test-install-{version}",
        "install_root": str(root.resolve()),
        "managed_paths": ["src", "tools", "skills", "plugins", *update_install.PAYLOAD_FILES],
        "external_ownership": [],
    }), encoding="utf-8")


def mark_state_owned(state, install):
    from local_ai_hub.install_identity import STATE_OWNER_MANIFEST_NAME

    install_manifest = json.loads((install / ".local-ai-hub-install-ownership.json").read_text(encoding="utf-8"))
    (state / STATE_OWNER_MANIFEST_NAME).write_text(json.dumps({
        "schema_version": 1,
        "product": "local-ai-hub",
        "state_dir": str(state.resolve()),
        "install_id": install_manifest["install_id"],
        "install_root": str(install.resolve()),
    }), encoding="utf-8")


def test_update_preflight_migrates_adjacent_legacy_defaults_on_a_private_copy(tmp_path):
    install = tmp_path / "install"
    install.mkdir()
    state = tmp_path / "state"
    originals = {
        "defaults.toml": (
            '[local_ai_hub]\nconfig_schema_version = 1\n'
            f'[server]\nstate_dir = "{state.as_posix()}"\n'
            '[features]\ndashboard = true\n'
            '[monitoring]\ndashboard_enabled = true\n'
        ),
        "config.toml": (
            '[local_ai_hub]\nconfig_schema_version = 1\n'
            f'[setup]\ninstall_dir = "{install.as_posix()}"\n'
            '[hardware]\nprofile = "cpu"\n'
        ),
        "config.runtime.toml": (
            '[local_ai_hub]\nconfig_schema_version = 1\n'
            '[features]\ndashboard = false\n'
        ),
    }
    for name, content in originals.items():
        (install / name).write_bytes(content.encode("utf-8"))

    assert update_install.configured_state(install) == state
    assert {path.name: path.read_bytes() for path in install.iterdir()} == {
        name: content.encode("utf-8") for name, content in originals.items()
    }


@pytest.mark.parametrize(
    ("staged_bytes", "expected_success"),
    [(b"verified portable snapshot", True), (b"operator edit during update staging", False)],
)
def test_direct_update_rechecks_verified_payload_before_stopping_service(
    tmp_path, monkeypatch, staged_bytes, expected_success,
):
    from local_ai_hub import generated_assets

    source, install = tmp_path / "release", tmp_path / "install"
    asset = "plugins/codex/local-ai-hub/skills/local-ai-orchestrator/references/tools.md"
    (source / Path(asset).parent).mkdir(parents=True)
    (source / asset).write_bytes(b"verified portable snapshot")
    target = install / asset
    target.parent.mkdir(parents=True)
    target.write_bytes(b"managed generation")
    previous = generated_assets.publish_generation(
        install, {asset: b"managed generation"}, capability_generation="one",
    )
    from tools.install_ownership import write_install_manifest

    write_install_manifest(install, [asset])
    config = tmp_path / "config.toml"
    config.write_text("[local_ai_hub]\nconfig_schema_version = 1\n", encoding="utf-8")
    recovery = tmp_path / "recovery"
    stops = []
    monkeypatch.setattr(update_install, "verify_source_revision", lambda revision, *, source_root: revision)
    monkeypatch.setattr(
        update_install, "stop_existing_runtime",
        lambda *_args, **_kwargs: (stops.append(True) is None, "stopped"),
    )

    def replace_before_commit(_source, _install, _config, _files, **callbacks):
        assert callbacks["incoming_verified"] is True
        target.write_bytes(staged_bytes)
        return callbacks["before_commit"]()

    monkeypatch.setattr(update_install, "replace_install_payload", replace_before_commit)
    result = update_install._activate_prepared(
        source, install, tmp_path / "state", tmp_path / "wheel.whl", tmp_path / "wheelhouse",
        "8.2.2", "8.2.1", 1, recovery, config,
        verified_source_revision="a" * 40,
    )

    assert result["success"] is expected_success
    assert stops == ([True] if expected_success else [])
    assert target.read_bytes() == staged_bytes
    assert generated_assets.read_generation(install)["generation_id"] == previous["generation_id"]
    assert not recovery.exists()


@pytest.mark.parametrize(
    "stop_report",
    [
        {
            "success": False,
            "stopped": False,
            "service_manager": {
                "backend": "systemctl", "supported": False, "success": True,
                "timed_out": False, "reason": "managed_user_unit_not_installed",
            },
            "supervisor_stopped": True,
            "hub_stopped": True,
            "managed_ollama_stopped": True,
            "port_listener_pid": 4321,
            "errors": ["hub_port_listener_remains"],
        },
        {
            "success": False,
            "stopped": False,
            "service_manager": {
                "backend": "systemctl", "supported": False, "success": True,
                "timed_out": False, "reason": "managed_user_unit_not_installed",
            },
            "supervisor_stopped": False,
            "hub_stopped": True,
            "managed_ollama_stopped": True,
            "port_listener_pid": None,
            "errors": ["supervisor_stop_unverified"],
        },
    ],
    ids=["residual-listener", "incomplete-stop"],
)
def test_update_refuses_state_migration_and_candidate_start_when_runtime_stop_is_unconfirmed(
    tmp_path, monkeypatch, stop_report,
):
    from types import SimpleNamespace

    from tools import update_transaction

    install, source = tmp_path / "install", tmp_path / "release"
    layout(install, "8.2.1")
    layout(source, "8.2.2")
    from tools.setup import write_install_manifest

    write_install_manifest(install)
    state = tmp_path / "state"
    state.mkdir()
    (state / "records.json").write_bytes(b'{"preserve":true}')
    (state / "service.managed").touch()
    write_state_version(state, version=CURRENT_STATE_VERSION)
    config = install / "config.toml"
    config.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n[setup]\nbackup_existing_configs = false\n'
        f'[server]\nstate_dir = "{state.as_posix()}"\n',
        encoding="utf-8",
    )
    python = install / ".venv" / "python.exe"
    python.parent.mkdir()
    python.write_bytes(b"fixture python")
    service = install / "tools" / "service.py"
    service.write_bytes(b"fixture service")
    monkeypatch.setattr(update_install, "configured_state", lambda _root: state)
    # This case is about refusing an unverified runtime stop. Keep migration
    # preflight out of the way so its unrelated schema fixture cannot mask the
    # stop-order contract under test.
    monkeypatch.setattr(
        update_install,
        "inspect_state_migration_path",
        lambda _state: {"status": "ready", "version": CURRENT_STATE_VERSION},
    )
    monkeypatch.setattr(update_install, "venv_python", lambda _venv: python)
    monkeypatch.setattr(update_install, "prepare_dependencies", lambda *_args: None)

    runner_calls = []

    def fake_stop_runner(args, **kwargs):
        runner_calls.append((args, kwargs))
        return SimpleNamespace(
            returncode=1, stdout=json.dumps(stop_report), stderr="",
        )

    monkeypatch.setattr(update_install, "run", fake_stop_runner)
    ollama_identity = {
        "pid": 4321,
        "creation_identity": "fixture-creation-time",
        "creation_identity_type": "windows_creation_time_100ns",
        "executable": "C:\\AI\\Ollama\\ollama.exe",
    }
    ollama_snapshot = {
        "scope": "loopback",
        "listener_state": "present",
        "listener_pid": 4321,
        "identity": ollama_identity,
    }
    monkeypatch.setattr(update_transaction, "_installed_ollama_url", lambda *_args: "http://127.0.0.1:11434")
    monkeypatch.setattr(update_transaction, "_ollama_listener_snapshot", lambda _url: ollama_snapshot)
    monkeypatch.setattr(update_install, "stop_existing_runtime", update_transaction.stop_existing_runtime)
    monkeypatch.setattr(
        update_install, "run_state_migrations",
        lambda *_args, **_kwargs: pytest.fail("state migration must wait for confirmed stop"),
    )
    monkeypatch.setattr(
        agent_state_migration, "migrate_project_projection_ownership_on_update",
        lambda *_args, **_kwargs: pytest.fail("project migration must wait for confirmed stop"),
    )
    monkeypatch.setattr(
        update_install, "install_runtime",
        lambda *_args, **_kwargs: pytest.fail("candidate runtime install must wait for confirmed stop"),
    )
    restore_calls = []
    monkeypatch.setattr(
        update_install, "start_service",
        lambda *args, **kwargs: restore_calls.append((args, kwargs)),
    )

    def snapshot(root):
        return {
            path.relative_to(root): path.read_bytes()
            for path in root.rglob("*") if path.is_file()
        }

    original_state = snapshot(state)
    original_install = snapshot(install)
    result = update_install.install_candidate(
        source, install, state, tmp_path / "candidate.whl", "8.2.2", "8.2.1",
    )

    assert result["success"] is False
    assert "managed runtime stop was not confirmed" in result["message"]
    assert "prior service restored after stop refusal" in result["message"]
    assert runner_calls and runner_calls[0][0][-2:] == ["stop", "--leave-managed-ollama-running"]
    assert len(restore_calls) == 1
    assert restore_calls[0][0][2] == "8.2.1"
    assert restore_calls[0][1] == {"restoring": True}
    assert snapshot(state) == original_state
    assert snapshot(install) == original_install


@pytest.mark.parametrize("failure", [None, "projection", "restore"])
def test_update_migrates_projection_ownership_and_restores_current_state_on_failure(tmp_path, monkeypatch, failure):
    install, source = tmp_path / "install", tmp_path / "source"
    layout(install, "8.2.1")
    layout(source, "8.2.2")
    (install / "config.toml").write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n[setup]\nbackup_existing_configs = true\n',
        encoding="utf-8",
    )
    runtime = install / ".venv" / "runtime.txt"
    runtime.parent.mkdir()
    runtime.write_text("old", encoding="utf-8")
    state = install / "state"
    state.mkdir()
    state_migrations.run_state_migrations(state)
    mark_state_owned(state, install)
    (state / "service.managed").touch()
    operator = state / "operator.txt"
    operator.write_text("original", encoding="utf-8")
    legacy = state / "agent_project_projection.sqlite"
    with closing(sqlite3.connect(legacy)) as con:
        con.execute("CREATE TABLE records (repo_root TEXT NOT NULL, record_kind TEXT NOT NULL, "
                    "record_id TEXT NOT NULL, PRIMARY KEY (repo_root, record_kind, record_id))")
        con.execute("CREATE TABLE snapshots (repo_root TEXT PRIMARY KEY, generation TEXT NOT NULL)")
        con.execute("INSERT INTO records VALUES (?, 'task', 'task-owned')", (str(tmp_path / "repo"),))
        con.commit()

    def snapshot():
        contents = {}
        for path in state.rglob("*"):
            if not path.is_file():
                continue
            if path.name == "supervisor.lock.guard":
                continue
            data = path.read_bytes()
            if data.startswith(b"SQLite format 3\x00"):
                # SQLite's backup API can change header counters; compare the
                # actual schema and records alongside exact non-database bytes.
                with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as con:
                    data = "\n".join(con.iterdump()).encode()
            contents[path.relative_to(state)] = data
        return contents

    original = snapshot()
    starts = []
    monkeypatch.setattr(update_install, "configured_state", lambda _root: state)
    monkeypatch.setattr(update_install, "prepare_dependencies", lambda *_args: None)
    monkeypatch.setattr(update_install, "install_runtime", lambda *_args: runtime.write_text("new", encoding="utf-8"))
    monkeypatch.setattr(update_install, "stop_existing_runtime", lambda *_args, **_kwargs: (True, "stopped"))
    monkeypatch.setattr(update_install, "start_service", lambda _root, _python, version, *, restoring=False:
                        starts.append((version, restoring)))
    migrate_ownership = agent_state_migration.migrate_project_projection_ownership_on_update

    def migrate_with_failure(path):
        result = migrate_ownership(path)
        if failure is not None:
            operator.write_text("partially migrated", encoding="utf-8")
            raise RuntimeError("projection cutover failed after writing")
        return result

    monkeypatch.setattr(agent_state_migration, "migrate_project_projection_ownership_on_update", migrate_with_failure)
    if failure == "restore":
        def fail_restore(*_args):
            raise OSError("verified state restore unavailable")

        monkeypatch.setattr(
            update_install, "restore_state_backup",
            lambda *args, **kwargs: fail_restore(*args),
        )

    result = update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", "8.2.2", "8.2.1")

    assert result["success"] is (failure is None)
    assert read_state_version(state) == CURRENT_STATE_VERSION
    assert result["backups"]
    backup = Path(result["backups"][0])
    assert (backup / "operator.txt").read_text() == "original"
    marker = state / "project_projection_ownership_migration_v1.json"
    if failure == "projection":
        assert result["previous_install_restored"] is True
        assert starts == [("8.2.1", True)]
        assert runtime.read_text() == "old"
        assert (install / "src" / "version.txt").read_text() == "8.2.1"
        assert snapshot() == original
        assert not marker.exists()
        assert Path(result["failed_candidate_state"]).is_dir()
    else:
        with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
            assert con.execute("SELECT record_kind, record_id FROM agent_project_projection_records").fetchall() == [
                ("task", "task-owned"),
            ]
        assert marker.is_file()
        assert runtime.read_text() == "new"
        assert (install / "src" / "version.txt").read_text() == "8.2.2"
        if failure == "restore":
            assert starts == []
            assert operator.read_text() == "partially migrated"
            recovery = Path(result["recovery_directory"])
            assert (recovery / ".venv" / "runtime.txt").read_text() == "old"
            assert list(tmp_path.glob(".install.update-stage-*/backup/src/version.txt"))
            assert "verified state restore unavailable" in result["message"]
            assert "previous_install_restored" not in result
        else:
            assert starts == [("8.2.2", False)]
            assert operator.read_text() == "original"


@pytest.mark.parametrize("fail_activation", [False, True])
def test_update_commit_journal_migration_and_rollback(tmp_path, monkeypatch, fail_activation):
    install, source = tmp_path / "install", tmp_path / "source"
    layout(install, "6.1.1")
    layout(source, "6.1.2")
    (install / "config.toml").write_text("[setup]\nbackup_existing_configs = true\n", encoding="utf-8")
    (install / ".venv").mkdir()
    state = install / "state"
    state_migrations.run_state_migrations(state)
    write_state_version(state, version=15)
    (state / "service.managed").touch()
    journal = state / "git-commit-journal.sqlite"
    with closing(sqlite3.connect(journal)) as db, db:
        db.execute("""CREATE TABLE git_tree_checks_v1 (
            id TEXT PRIMARY KEY, root TEXT NOT NULL, tree TEXT NOT NULL,
            command_id TEXT NOT NULL, environment_id TEXT NOT NULL, checks TEXT NOT NULL,
            digest TEXT NOT NULL, observed REAL NOT NULL, expires REAL NOT NULL
        )""")
        db.execute("INSERT INTO git_tree_checks_v1 VALUES ('old','/repo','tree','cmd','env','[]','digest',1,2)")
    monkeypatch.setattr(update_install, "configured_state", lambda root: state)
    monkeypatch.setattr(update_install, "prepare_dependencies", lambda *args: None)
    monkeypatch.setattr(update_install, "install_runtime", lambda *args: None)
    monkeypatch.setattr(update_install, "stop_existing_runtime", lambda *args, **kwargs: (True, "stopped"))

    def start(*args, restoring=False):
        if fail_activation and not restoring:
            raise RuntimeError("candidate health failed")

    monkeypatch.setattr(update_install, "start_service", start)
    result = update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", "6.1.2", "6.1.1")

    assert result["success"] is not fail_activation
    assert read_state_version(state) == (15 if fail_activation else CURRENT_STATE_VERSION)
    from local_ai_hub.change_commit_journal import verify_commit_journal_for_update

    if fail_activation:
        with closing(sqlite3.connect(journal)) as db:
            assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
            assert "attempt" not in {row[1] for row in db.execute("PRAGMA table_info(git_tree_checks_v1)")}
            assert db.execute("SELECT id, root, digest FROM git_tree_checks_v1").fetchall() == [("old", "/repo", "digest")]
        assert not verify_commit_journal_for_update(journal)
    else:
        with closing(sqlite3.connect(journal)) as db:
            assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
            assert "attempt" in {row[1] for row in db.execute("PRAGMA table_info(git_tree_checks_v1)")}
            assert db.execute("SELECT count(*) FROM git_tree_checks_v1").fetchone() == (0,)
        assert verify_commit_journal_for_update(journal)


def test_runtime_rejects_legacy_commit_journal_until_update(tmp_path):
    from local_ai_hub.change_commit_journal import CommitJournal

    state = tmp_path / "state"
    state.mkdir()
    journal = state / "git-commit-journal.sqlite"
    with closing(sqlite3.connect(journal)) as db, db:
        db.execute("""CREATE TABLE git_tree_checks_v1 (
            id TEXT PRIMARY KEY, root TEXT NOT NULL, tree TEXT NOT NULL,
            command_id TEXT NOT NULL, environment_id TEXT NOT NULL, checks TEXT NOT NULL,
            digest TEXT NOT NULL, observed REAL NOT NULL, expires REAL NOT NULL
        )""")
        db.execute("INSERT INTO git_tree_checks_v1 VALUES ('old','/repo','tree','cmd','env','[]','digest',1,2)")

    with pytest.raises(RuntimeError, match="run the Local AI Hub updater"):
        CommitJournal(state)

    with closing(sqlite3.connect(journal)) as db:
        assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert db.execute("SELECT id, root, digest FROM git_tree_checks_v1").fetchall() == [("old", "/repo", "digest")]


@pytest.mark.parametrize("marker, reason", [
    ("future", "newer than supported"),
    ("corrupt", "marker is corrupt"),
    ("absent", "unversioned state contains unsupported data"),
])
def test_update_rejects_unknown_offline_state_before_runtime_work(tmp_path, monkeypatch, marker, reason):
    install, source = tmp_path / "install", tmp_path / "source"
    layout(install, "8.2.1")
    layout(source, "8.2.2")
    state = install / "state"
    state.mkdir()
    (state / "operator.bin").write_bytes(b"keep")
    if marker == "future":
        write_state_version(state, version=CURRENT_STATE_VERSION + 1)
    elif marker == "corrupt":
        (state / "state_version.json").write_bytes(b"{")
    config = install / "config.toml"
    config.write_text(
        f'[setup]\ninstall_dir = "{install.as_posix()}"\n'
        f'[server]\nstate_dir = "{state.as_posix()}"\n', encoding="utf-8",
    )
    before = {path: path.read_bytes() for path in install.rglob("*") if path.is_file()}

    def unexpected(*_args, **_kwargs):
        pytest.fail("unknown state must fail preflight before dependency preparation or service stop")

    monkeypatch.setattr(update_install, "prepare_dependencies", unexpected)
    monkeypatch.setattr(update_install, "stop_existing_runtime", unexpected)
    with pytest.raises(RuntimeError, match=reason):
        update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", "8.2.2", "8.2.1")
    assert {path: path.read_bytes() for path in install.rglob("*") if path.is_file()} == before
    assert not update_install.update_recovery_path(install).exists()


@pytest.mark.parametrize("failure", [
    None, "activation", "migration", "rollback_stop", "missing_step", "backup", "corrupt_backup",
])
def test_update_applies_consecutive_steps_or_restores_install(tmp_path, monkeypatch, failure):
    install, source = tmp_path / "install", tmp_path / "source"
    layout(install, "6.1.1")
    layout(source, "6.1.2")
    if failure is None:
        (install / "package.json").write_text(json.dumps({
            "name": "local-ai-hub-frontend",
            "description": "Local AI Hub frontend TypeScript dashboard",
            "scripts": {"build": "node tools/build_dashboard.mjs"},
        }), encoding="utf-8")
        (install / "package-lock.json").write_text(json.dumps({
            "name": "local-ai-hub-frontend",
            "packages": {"": {"name": "local-ai-hub-frontend", "devDependencies": {"typescript": "5.7.2"}}},
        }), encoding="utf-8")
        (install / "tsconfig.json").write_text(json.dumps({
            "compilerOptions": {"rootDir": "src/local_ai_hub/ui_static"},
            "include": ["src/local_ai_hub/ui_static/**/*.ts"],
        }), encoding="utf-8")
    config = install / "config.toml"
    original_config = (
        b"# preserve user configuration\r\n[local_ai_hub]\r\nconfig_schema_version = 1\r\n"
        b"[setup]\r\nbackup_existing_configs = true\r\n"
    )
    config.write_bytes(original_config)
    venv = install / ".venv"
    venv.mkdir()
    (venv / "runtime.txt").write_text("old", encoding="utf-8")
    state = install / "state"
    state.mkdir()
    payload = state / "records.json"
    payload.write_text(json.dumps({"records": ["original"]}), encoding="utf-8")
    (state / "service.managed").touch()
    write_state_version(state, version=1)
    events = []

    def step(path, number):
        assert events[0] == "stop"
        data = path / "records.json"
        records = json.loads(data.read_text())["records"]
        records.append(str(number))
        data.write_text(json.dumps({"records": records}), encoding="utf-8")
        if failure == "migration" and number == 3:
            raise RuntimeError("second migration failed")

    migrations = tuple(state_migrations.StateMigration(
        number - 1, number, lambda path, n=number: step(path, n),
        lambda path, n=number: json.loads((path / "records.json").read_text())["records"][-1] == str(n),
    ) for number in (2, 3))
    if failure == "missing_step":
        migrations = migrations[:1]
    if failure == "backup":
        def incomplete_backup(path, version):
            partial = path.with_name(f"{path.name}.backup-v{version}-partial")
            partial.mkdir()
            raise OSError("backup copy failed")

        monkeypatch.setattr(state_migrations, "_make_backup", incomplete_backup)
    monkeypatch.setattr(update_install, "configured_state", lambda root: state)
    monkeypatch.setattr(update_install, "inspect_state_migration_path", lambda path: state_migrations.inspect_state_migration_path(
        path, migrations=migrations, target_version=3,
    ))
    monkeypatch.setattr(update_install, "run_state_migrations", lambda path, **kwargs: state_migrations.run_state_migrations(
        path, migrations=migrations, target_version=3, **kwargs,
    ))
    def prepare(*args):
        assert failure != "missing_step"

    monkeypatch.setattr(update_install, "prepare_dependencies", prepare)

    def install_runtime(*args):
        assert (source / "src/version.txt").read_text() == "6.1.2"
        (venv / "runtime.txt").write_text("new", encoding="utf-8")

    def start(*args, restoring=False):
        installed = (install / "src/version.txt").read_text(encoding="utf-8")
        assert restoring is (installed == "6.1.1")
        events.append(f"start {installed}")
        if failure == "corrupt_backup" and installed == "6.1.2":
            saved, = state.parent.glob("state.backup-v1-*/records.json")
            saved.write_bytes(saved.read_bytes().replace(b"original", b"modified"))
        if failure in {"activation", "rollback_stop", "corrupt_backup"} and installed == "6.1.2":
            payload.write_text(json.dumps({"records": ["written by failed candidate"]}), encoding="utf-8")
            raise RuntimeError("candidate health failed")

    def stop(*args, **kwargs):
        events.append("stop")
        if failure == "rollback_stop" and events.count("stop") == 2:
            return False, "could not confirm candidate stop"
        return True, "stopped"

    monkeypatch.setattr(update_install, "install_runtime", install_runtime)
    monkeypatch.setattr(update_install, "start_service", start)
    monkeypatch.setattr(update_install, "stop_existing_runtime", stop)
    if failure == "missing_step":
        with pytest.raises(RuntimeError, match="migration"):
            update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", "6.1.2", "6.1.1")
        assert not events
        assert read_state_version(state) == 1
        assert (install / "src/version.txt").read_text() == "6.1.1"
        return

    result = update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", "6.1.2", "6.1.1")
    assert result["success"] is (failure is None)
    if failure is None:
        assert not any((install / name).exists() for name in ("package.json", "package-lock.json", "tsconfig.json"))
    assert config.read_bytes() == original_config
    restored = failure in {"activation", "migration", "backup"}
    assert read_state_version(state) == (1 if restored else 3)
    expected_records = {
        None: ["original", "2", "3"], "activation": ["original"],
        "migration": ["original"], "rollback_stop": ["written by failed candidate"], "backup": ["original"],
        "corrupt_backup": ["written by failed candidate"],
    }
    assert json.loads(payload.read_text())["records"] == expected_records[failure]
    assert (venv / "runtime.txt").read_text() == ("old" if restored else "new")
    assert (install / "src/version.txt").read_text() == ("6.1.1" if restored else "6.1.2")
    if restored:
        assert result["previous_install_restored"] is True
        assert "runtime remains stopped" not in result["message"]
    expected_events = {
        None: ["stop", "start 6.1.2"], "activation": ["stop", "start 6.1.2", "stop", "start 6.1.1"],
        "migration": ["stop", "start 6.1.1"], "rollback_stop": ["stop", "start 6.1.2", "stop"],
        "backup": ["stop", "start 6.1.1"],
        "corrupt_backup": ["stop", "start 6.1.2", "stop"],
    }
    assert events == expected_events[failure]
    backup, = state.parent.glob("state.backup-v1-*")
    if failure == "backup":
        assert backup.name.endswith("-partial")
        assert result["backups"] == []
    else:
        assert result["backups"] == [str(backup)]
        assert read_state_version(backup) == 1
        saved_record = "modified" if failure == "corrupt_backup" else "original"
        assert json.loads((backup / "records.json").read_text()) == {"records": [saved_record]}
    if failure == "corrupt_backup":
        assert "state backup verification failed for records.json" in result["message"]
        assert "previous_install_restored" not in result
        assert Path(result["recovery_directory"]) == update_install.update_recovery_path(install)
    if failure in {"rollback_stop", "corrupt_backup"}:
        assert "rollback blocked" in result["message"]
        assert (update_install.update_recovery_path(install) / ".venv/runtime.txt").read_text() == "old"
        with pytest.raises(RuntimeError, match="previous update requires recovery"):
            with update_install.installation_update_lock(install):
                pass


@pytest.mark.parametrize("backup_enabled", [True, False])
def test_v8_activation_failure_only_confirms_rollback_when_vectors_are_restored(
    tmp_path, monkeypatch, backup_enabled,
):
    install, source = tmp_path / "install", tmp_path / "source"
    previous, candidate = "7.0.0", "8.0.0"
    layout(install, previous)
    layout(source, candidate)
    config = install / "config.toml"
    config.write_text(
        f"[setup]\nbackup_existing_configs = {str(backup_enabled).lower()}\n",
        encoding="utf-8",
    )
    (install / ".venv").mkdir()
    state = install / "state"
    state.mkdir()
    write_state_version(state, version=CURRENT_STATE_VERSION)
    mark_state_owned(state, install)
    (state / "service.managed").touch()
    database = state / "rag.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript("""
            CREATE TABLE rag_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO rag_meta VALUES ('index_fingerprint', 'old-fingerprint');
            CREATE TABLE chunks(text TEXT, embedding TEXT NOT NULL, embedding_space TEXT NOT NULL);
            INSERT INTO chunks VALUES ('operator text', '[0.1,0.2]', 'old-space');
        """)

    def row():
        with closing(sqlite3.connect(database)) as connection:
            return connection.execute("SELECT text, embedding, embedding_space FROM chunks").fetchone()

    original = row()
    starts = []

    def start(_install, _python, version, *, restoring=False):
        starts.append((version, restoring))
        if not restoring:
            assert row() == ("operator text", "[]", "")
            raise RuntimeError("candidate readiness failed")

    def prepare_venv(command, **_kwargs):
        assert command[1:3] == ["-m", "venv"]
        Path(command[-1]).mkdir()

    # This fixture is already at the target schema. Exercise real backup and
    # restore with its minimal RAG schema, without unrelated numbered checks.
    monkeypatch.setattr(
        update_install, "inspect_state_migration_path",
        lambda path: state_migrations.inspect_state_migration_path(path, migrations=()),
    )
    monkeypatch.setattr(
        update_install, "run_state_migrations",
        lambda path, **kwargs: state_migrations.run_state_migrations(path, migrations=(), **kwargs),
    )
    monkeypatch.setattr(update_install, "configured_state", lambda _install: state)
    monkeypatch.setattr(update_install, "prepare_dependencies", lambda *_args: None)
    monkeypatch.setattr(update_install, "install_runtime", lambda *_args: None)
    monkeypatch.setattr(update_install, "run", prepare_venv)
    monkeypatch.setattr(update_install, "start_service", start)
    monkeypatch.setattr(update_install, "stop_existing_runtime", lambda *_args, **_kwargs: (True, "stopped"))

    result = update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", candidate, previous)

    assert result["success"] is False
    assert "candidate readiness failed" in result["message"]
    # Configuration backup preference does not disable state/vector recovery.
    assert result.get("previous_install_restored", False) is True
    assert row() == original
    assert starts == [(candidate, False), (previous, True)]


def test_same_schema_backup_does_not_change_live_state(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    write_state_version(state, version=3)
    (state / "records.json").write_bytes(b"preserve existing data")
    result = state_migrations.run_state_migrations(state, target_version=3, backup_current=True)
    assert result["status"] == "current"
    backup, = state.parent.glob("state.backup-v3-*")
    assert (backup / "records.json").read_bytes() == (state / "records.json").read_bytes()


def test_update_preflight_stops_on_retired_memory_identity_without_touching_install(tmp_path, monkeypatch):
    install, source, state = tmp_path / "install", tmp_path / "source", tmp_path / "state"
    layout(install, "6.1.1")
    layout(source, "6.1.2")
    (install / ".venv").mkdir()
    state.mkdir()
    write_state_version(state, version=13)
    database = state / "agent_state.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE agent_memory_records (record_id TEXT, provenance TEXT)")
        con.execute("INSERT INTO agent_memory_records VALUES ('memory-1', '{\"tenant_key\":\"old\"}')")
        con.commit()
    before = database.read_bytes()
    monkeypatch.setattr(update_install, "configured_state", lambda _root: state)
    monkeypatch.setattr(update_install, "prepare_dependencies", lambda *_args: pytest.fail("preflight must run first"))
    monkeypatch.setattr(update_install, "run_state_migrations", lambda *_args, **_kwargs: pytest.fail("preflight must stop update"))

    with pytest.raises(RuntimeError, match="retired tenant identity"):
        update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", "6.1.2", "6.1.1")

    assert database.read_bytes() == before
    assert read_state_version(state) == 13
    assert (install / "tools/version.txt").read_text(encoding="utf-8") == "6.1.1"
    assert not list(tmp_path.glob("state.backup-v*"))



def test_auto_update_opaque_backup_preflight_runs_before_dependencies_or_service_stop(tmp_path, monkeypatch):
    install, source, state = tmp_path / "install", tmp_path / "source", tmp_path / "state"
    layout(install, "6.1.1")
    layout(source, "6.1.2")
    state.mkdir()
    write_state_version(state, version=CURRENT_STATE_VERSION)
    old = (state / "state_version.json").read_bytes()
    monkeypatch.setattr(update_install, "configured_state", lambda _root: state)
    monkeypatch.setattr(update_install, "inspect_state_migration_path", lambda _root: {
        "status": "current", "version": CURRENT_STATE_VERSION, "backups": [],
        "opaque_external_model_links": True,
    })
    monkeypatch.setattr(state_migrations, "_external_model_links", lambda _root: [{"path": "models"}])
    monkeypatch.setattr(state_migrations, "_validate_external_model_links", lambda *_args: None)
    monkeypatch.setattr(update_install, "prepare_dependencies", lambda *_args: pytest.fail("no dependencies"))
    monkeypatch.setattr(update_install, "stop_existing_runtime", lambda *_args: pytest.fail("no stop"))
    monkeypatch.setattr(update_install, "_activate", lambda *_args, **_kwargs: pytest.fail("no activation"))
    with pytest.raises(state_migrations.StateMigrationPreflightError) as error:
        update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", "6.1.2", "6.1.1")
    assert error.value.reason_code == "state_backup_opaque_links_unsupported"
    assert (state / "state_version.json").read_bytes() == old
    assert (install / "tools/version.txt").read_text(encoding="utf-8") == "6.1.1"
    assert not list(tmp_path.glob("state.backup-v*"))


@pytest.mark.parametrize("asset_directory", ["browser_bridge", "docs"])
def test_update_rejects_state_inside_newly_managed_asset_directories(tmp_path, monkeypatch, asset_directory):
    install, source = tmp_path / "install", tmp_path / "source"
    layout(install, "8.2.1")
    layout(source, "8.2.2")
    state = install / asset_directory / "operator-state"
    state.mkdir(parents=True)
    record = state / "keep.txt"
    record.write_text("user data", encoding="utf-8")
    monkeypatch.setattr(update_install, "configured_state", lambda _root: state)
    monkeypatch.setattr(update_install, "prepare_dependencies", lambda *_args: pytest.fail("must reject before preparation"))

    with pytest.raises(ValueError, match="state overlaps"):
        update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", "8.2.2", "8.2.1")

    assert record.read_text() == "user data"
    assert (install / "src/version.txt").read_text() == "8.2.1"


@pytest.mark.parametrize("failure_mode", ["activation_interrupt", "newer_original"])
def test_update_state_recovery_uses_observed_restoration_instead_of_schema_marker(
    tmp_path, monkeypatch, failure_mode,
):
    install, source = tmp_path / "install", tmp_path / "source"
    layout(install, "8.2.1")
    layout(source, "8.2.2")
    (install / "config.toml").write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n[setup]\nbackup_existing_configs = true\n',
        encoding="utf-8",
    )
    state = install / "state"
    state.mkdir()
    state_migrations.run_state_migrations(state)
    mark_state_owned(state, install)
    (state / "service.managed").touch()
    (state / "operator.json").write_text("original", encoding="utf-8")
    venv = install / ".venv"
    venv.mkdir()
    (venv / "runtime.txt").write_text("old", encoding="utf-8")
    events = []
    replace = state_migrations.os.replace

    def fail_state_rollback(source_path, target_path):
        source_path, target_path = Path(source_path), Path(target_path)
        replace(source_path, target_path)
        if source_path.name == "work" and source_path.parent.name.startswith(".state.migration-") and target_path == state:
            raise KeyboardInterrupt("cancelled after candidate state publication")

    def migrate(path, **_kwargs):
        def change(staged):
            if failure_mode == "newer_original":
                (path / "newer-state.json").write_text("preserve newer original", encoding="utf-8")
            else:
                (staged / "operator.json").write_text("partial conversion", encoding="utf-8")

        return state_migrations._apply_staged_state_change(path, CURRENT_STATE_VERSION, change)

    def install_runtime(*_args):
        (venv / "runtime.txt").write_text("new", encoding="utf-8")

    def stop(*_args, **_kwargs):
        events.append("stop")
        return True, "stopped"

    def start(*_args, restoring=False):
        events.append("restored" if restoring else "started candidate")

    monkeypatch.setattr(update_install, "configured_state", lambda _root: state)
    monkeypatch.setattr(update_install, "prepare_dependencies", lambda *_args: None)
    monkeypatch.setattr(update_install, "install_runtime", install_runtime)
    monkeypatch.setattr(update_install, "run_state_migrations", migrate)
    monkeypatch.setattr(update_install, "stop_existing_runtime", stop)
    monkeypatch.setattr(update_install, "start_service", start)
    if failure_mode == "activation_interrupt":
        monkeypatch.setattr(state_migrations.os, "replace", fail_state_rollback)

    result = update_install.install_candidate(
        source, install, state, tmp_path / "wheel.whl", "8.2.2", "8.2.1",
    )

    assert result["success"] is False
    # Both scenarios retain the same schema marker, but only one has actually
    # preserved/restored the original data and can resume the previous service.
    assert read_state_version(state) == CURRENT_STATE_VERSION
    backup, = state.parent.glob("state.backup-*")
    assert (backup / "operator.json").read_text() == "original"
    if failure_mode == "activation_interrupt":
        assert "rollback completed" in result["message"]
        assert result["previous_install_restored"] is True
        assert events == ["stop", "restored"]
        assert (state / "operator.json").read_text() == "original"
        assert (install / "src/version.txt").read_text() == "8.2.1"
        assert (venv / "runtime.txt").read_text() == "old"
    else:
        assert result["previous_install_restored"] is True
        assert events == ["stop", "restored"]
        assert (state / "operator.json").read_text() == "original"
        assert (state / "newer-state.json").read_text() == "preserve newer original"
        assert not (backup / "newer-state.json").exists()
        assert (install / "src/version.txt").read_text() == "8.2.1"
        assert (venv / "runtime.txt").read_text() == "old"


def test_v8_update_runs_state_migrations_and_rolls_back_in_reverse_order(tmp_path, monkeypatch):
    install, source = tmp_path / "install", tmp_path / "source"
    layout(install, "7.9.9")
    layout(source, "8.0.0")
    subprocess.run(["git", "init", "--quiet", str(install)], check=True, capture_output=True)
    (install / ".local-ai-hub").mkdir()
    (install / ".local-ai-hub" / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(install), "add", ".local-ai-hub/.gitignore"], check=True, capture_output=True)
    subprocess.run([
        "git", "-C", str(install), "-c", "user.name=Fixture", "-c",
        "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "old checkout",
    ], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(install), "remote", "add", "origin",
         "https://example.invalid/org/update-install.git"],
        check=True,
    )
    (install / "config.toml").write_text("# preserve\n", encoding="utf-8")
    venv = install / ".venv"
    venv.mkdir()
    (venv / "runtime.txt").write_text("old", encoding="utf-8")
    state = install / "state"
    state.mkdir()
    (state / "service.managed").touch()
    with closing(sqlite3.connect(state / "agent_state.sqlite")) as con:
        con.execute("CREATE TABLE legacy_state (value TEXT NOT NULL)")
        con.execute("INSERT INTO legacy_state VALUES ('preserve')")
        con.commit()
    write_state_version(state, version=1)
    config = {"models": {}, "cpu_retrieval": {}, "rag": {}}
    fingerprint = update_install.rag_index_fingerprint(config)
    database = state / "rag.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE rag_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        con.execute("INSERT INTO rag_meta VALUES('migration_value', 'before')")
        con.execute("INSERT INTO rag_meta VALUES('index_fingerprint', ?)", (fingerprint,))
        con.commit()

    events = []
    project_migrations = []

    real_project_migration = agent_state_migration.migrate_project_state_on_update

    def migrate_project_state(state_dir, repo_root, **kwargs):
        project_migrations.append((state_dir, repo_root, kwargs.get("allow_partial")))
        events.append("project-state-migration")
        with closing(sqlite3.connect(state_dir / "agent_state.sqlite")) as con:
            assert con.execute("SELECT value FROM legacy_state").fetchone() == ("preserve",)
        return real_project_migration(state_dir, repo_root, **kwargs)

    def migrate(path):
        events.append("state-migration")
        with closing(sqlite3.connect(path / "rag.sqlite3")) as con:
            con.execute("UPDATE rag_meta SET value='after' WHERE key='migration_value'")
            con.commit()

    def verify(path):
        with closing(sqlite3.connect(path / "rag.sqlite3")) as con:
            return con.execute("SELECT value FROM rag_meta WHERE key='migration_value'").fetchone() == ("after",)

    migration = state_migrations.StateMigration(
        1, 2, migrate, verify,
    )
    real_reset = update_install.apply_embedding_reset

    def reset(path, *, index_fingerprint, create_backup=True):
        events.append("embedding-reset")
        assert index_fingerprint == fingerprint
        assert create_backup is True
        return real_reset(path, index_fingerprint=index_fingerprint, create_backup=create_backup)

    monkeypatch.setattr(update_install, "configured_state", lambda _root: state)
    monkeypatch.setattr(update_install, "load_config", lambda *_args, **_kwargs: config)
    monkeypatch.setattr(update_install, "venv_python", lambda _venv: tmp_path / "python.exe")
    monkeypatch.setattr(update_install, "install_runtime", lambda *_args: None)
    monkeypatch.setattr(agent_state_migration, "migrate_project_state_on_update", migrate_project_state)
    monkeypatch.setattr(update_install, "run_state_migrations", lambda path, **kwargs: state_migrations.run_state_migrations(
        path, migrations=(migration,), target_version=2, **kwargs,
    ))
    monkeypatch.setattr(update_install, "apply_embedding_reset", reset)
    monkeypatch.setattr(update_install, "stop_existing_runtime", lambda *_args, **_kwargs: (True, "stopped"))

    def start(_install, _python, _version, restoring=False):
        if restoring:
            events.append("start-previous")
            return
        events.append("start-candidate")
        with closing(sqlite3.connect(database)) as con:
            assert con.execute("SELECT value FROM rag_meta WHERE key='migration_value'").fetchone() == ("after",)
            assert con.execute("SELECT value FROM rag_meta WHERE key='embedding_reset_version'").fetchone() == ("8.0",)
            assert con.execute("SELECT value FROM rag_meta WHERE key='index_fingerprint'").fetchone() == (fingerprint,)
        raise RuntimeError("injected candidate health failure")

    def replace_payload(_source, _install, _config, _files, **kwargs):
        stopped, detail = kwargs["before_commit"]()
        if not stopped:
            return False, detail
        try:
            return kwargs["after_swap"]()
        except Exception as exc:
            restored, detail = kwargs["before_rollback"]()
            if restored:
                kwargs["after_rollback"]()
            return False, str(exc) if restored else detail

    monkeypatch.setattr(update_install, "start_service", start)
    monkeypatch.setattr(update_install, "replace_install_payload", replace_payload)

    result = update_install._activate(
        source, install, state, tmp_path / "wheel.whl", tmp_path / "wheelhouse",
        "8.0.0", "7.9.9", 1, tmp_path / "recovery",
    )

    assert events == ["project-state-migration", "state-migration", "embedding-reset", "start-candidate", "start-previous"], result["message"]
    assert len(project_migrations) == 1
    staged_state, migrated_install, allow_partial = project_migrations[0]
    assert staged_state != state and migrated_install == install and allow_partial is True
    manifest = json.loads((install / ".local-ai-hub" / "project.json").read_text(encoding="utf-8"))
    assert manifest["project_id"] == project_scope_id(install)
    assert result["success"] is False
    assert result["previous_install_restored"] is True
    assert read_state_version(state) == 1
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT value FROM rag_meta WHERE key='migration_value'").fetchone() == ("before",)
        # Rollback restores the previous release's coherent state. A forward
        # cache reset must never rewrite the verified original backup.
        assert con.execute("SELECT value FROM rag_meta WHERE key='embedding_reset_version'").fetchone() is None


@pytest.mark.parametrize("backup_enabled", [True, False])
def test_update_uses_persisted_backup_preference_for_runtime_and_state(tmp_path, monkeypatch, backup_enabled):
    from tools.install_ownership import write_install_manifest, write_state_owner_manifest

    install, source, state = tmp_path / "install", tmp_path / "source", tmp_path / "state"
    install.mkdir()
    source.mkdir()
    (install / ".venv").mkdir()
    (install / "config.toml").write_text("[setup]\nbackup_existing_configs = " + str(backup_enabled).lower() + "\n", encoding="utf-8")
    write_install_manifest(install, [])
    state.mkdir()
    write_state_owner_manifest(state, install)
    (state / "records.json").write_text('{"preserve":true}\n', encoding="utf-8")
    recovery = tmp_path / "recovery"
    events = []
    migration_options = []
    runtime_copies = []
    real_copytree = update_install.shutil.copytree
    def copytree(source, destination, **kwargs):
        if Path(source) == recovery / ".venv":
            runtime_copies.append((Path(source), Path(destination)))
        return real_copytree(source, destination, **kwargs)
    monkeypatch.setattr(update_install.shutil, "copytree", copytree)

    monkeypatch.setattr(update_install, "configured_state", lambda _root: state)
    monkeypatch.setattr(update_install, "load_config", lambda *_args, **_kwargs: {"setup": {"backup_existing_configs": backup_enabled}})
    monkeypatch.setattr(update_install, "install_runtime", lambda python, *_args: events.append(("runtime", python.parent.parent)))
    monkeypatch.setattr(update_install, "venv_python", lambda venv: Path(venv) / "python.exe")
    def run(command, **_kwargs):
        if command[1:3] == ["-m", "venv"]:
            Path(command[-1]).mkdir()
    monkeypatch.setattr(update_install, "run", run)
    monkeypatch.setattr(
        update_install,
        "run_state_migrations",
        lambda *_args, **kwargs: (migration_options.append(kwargs) or {"status": "current", "version": 3, "backups": []}),
    )
    monkeypatch.setattr(update_install, "stop_existing_runtime", lambda *_args, **_kwargs: (True, "stopped"))

    def reset(_state):
        events.append("reset")
        return {"status": "migrated", "backup": None}

    monkeypatch.setattr(update_install, "apply_embedding_reset", reset)
    def replace_payload(*_args, **callbacks):
        stopped, detail = callbacks["before_commit"]()
        return callbacks["after_swap"]() if stopped else (False, detail)

    monkeypatch.setattr(update_install, "replace_install_payload", replace_payload)

    result = update_install._activate(
        source,
        install,
        state,
        tmp_path / "wheel.whl",
        tmp_path / "wheelhouse",
        "8.1.0",
        "8.0.0",
        3,
        recovery,
    )

    assert result["success"] is True
    # State rollback is mandatory even when optional configuration backups are disabled.
    assert migration_options[0]["backup_current"] is True
    assert migration_options[0]["create_backup"] is True
    assert ("runtime", install) in events
    assert bool(runtime_copies) is backup_enabled
    assert (install / ".venv").is_dir()


def test_update_lock_blocks_other_operations(tmp_path):
    install = tmp_path / "install"
    attempted = []

    def contender():
        with pytest.raises(TimeoutError):
            with update_install.installation_update_lock(install, timeout=0):
                pass
        attempted.append(True)

    with update_install.installation_update_lock(install):
        thread = Thread(target=contender)
        thread.start()
        thread.join(timeout=2)
    assert attempted == [True]


@pytest.mark.parametrize("payload_directory", ["desktop", "browser_bridge"])
def test_update_rejects_state_inside_optional_payload_before_stopping(tmp_path, monkeypatch, payload_directory):
    install, source = tmp_path / "install", tmp_path / "source"
    layout(install, "8.2.0")
    state = install / payload_directory / "state"
    state.mkdir(parents=True)
    record = state / "user-record.json"
    record.write_bytes(b'{"preserve":true}')
    monkeypatch.setattr(update_install, "configured_state", lambda _root: state)
    monkeypatch.setattr(update_install, "prepare_dependencies", lambda *args: pytest.fail("overlap must be rejected first"))
    monkeypatch.setattr(update_install, "_activate", lambda *args: pytest.fail("state must not be swapped or deleted"))

    with pytest.raises(ValueError, match="state overlaps the install payload"):
        update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", "8.2.1", "8.2.0")
    assert record.read_bytes() == b'{"preserve":true}'


def _serve_update_probe(install, port, listening):
    """Stand in for the service executable on an isolated loopback port."""
    from http.server import BaseHTTPRequestHandler
    from socketserver import TCPServer

    from local_ai_hub.runtime_source_identity import package_source_fingerprint

    class LoopbackServer(TCPServer):
        # The probe uses a numeric address. HTTPServer would resolve its FQDN
        # before signalling readiness, making startup depend on host DNS.
        allow_reuse_address = True

    payload = json.dumps({
        "ready": True,
        "version": (install / "src/version.txt").read_text(encoding="utf-8"),
        "install_id": update_install.read_install_identity(install).install_id,
        "runtime_source_sha256": package_source_fingerprint(install / "src/local_ai_hub"),
        "pid": os.getpid(),
    }).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != "/ready":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with LoopbackServer(("127.0.0.1", port), Handler) as server:
        with listening:
            listening.send(server.server_address)
        server.serve_forever()


@pytest.mark.parametrize("fail_migration", [False, True])
def test_update_restarts_selected_payload_over_loopback(tmp_path, monkeypatch, fail_migration):
    import multiprocessing
    import socket
    from http.client import HTTPConnection

    install, source = tmp_path / "install", tmp_path / "source"
    previous, candidate = "8.2.1", "8.2.2"
    for root, version in ((install, previous), (source, candidate)):
        layout(root, version)
        package = root / "src/local_ai_hub"
        package.mkdir()
        (package / "__init__.py").write_text(f'VERSION = "{version}"', encoding="utf-8")
    (install / ".venv").mkdir()
    state = install / "state"
    state.mkdir()
    state_migrations.run_state_migrations(state)
    mark_state_owned(state, install)
    (state / "service.managed").touch()
    record = state / "operator.txt"
    record.write_text("original", encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = install / "config.toml"
    config.write_text(
        f'[setup]\ninstall_dir = "{install.as_posix()}"\nbackup_existing_configs = true\n'
        f'[server]\nstate_dir = "{state.as_posix()}"\nport = {port}\n',
        encoding="utf-8",
    )
    original_config = config.read_bytes()
    ctx = multiprocessing.get_context("spawn")
    processes = []

    def launch(args, *, env, timeout):
        assert args[1:] == [str(install / "tools/service.py"), "start"]
        assert env["LOCAL_AI_CONFIG"] == str(config)
        receiver, sender = ctx.Pipe(duplex=False)
        with receiver:
            with sender:
                process = ctx.Process(target=_serve_update_probe, args=(install, port, sender), daemon=True)
                process.start()
                processes.append(process)
            assert receiver.poll(min(timeout, 15)), f"probe {process.pid} did not bind port {port}"
            try:
                assert receiver.recv() == ("127.0.0.1", port)
            except EOFError:
                process.join(1)
                pytest.fail(f"probe {process.pid} exited before readiness (exit code {process.exitcode})")

    def stop(*_args, **_kwargs):
        process = processes[-1]
        process.terminate()
        process.join(5)
        return not process.is_alive(), "probe stopped"

    def fail_after_write(path):
        (path / "operator.txt").write_text("partial", encoding="utf-8")
        raise RuntimeError("injected migration failure")

    if fail_migration:
        monkeypatch.setattr(agent_state_migration, "migrate_project_projection_ownership_on_update", fail_after_write)
    monkeypatch.setattr(update_install, "prepare_dependencies", lambda *_args: None)
    monkeypatch.setattr(update_install, "install_runtime", lambda *_args: None)
    monkeypatch.setattr(update_install, "run", launch)
    monkeypatch.setattr(update_install, "stop_existing_runtime", stop)
    try:
        update_install.start_service(install, Path("python"), previous)
        result = update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", candidate, previous)
        assert result["success"] is not fail_migration, result
        if fail_migration:
            assert "injected migration failure" in result["message"]
            assert config.read_bytes() == original_config
            assert result["previous_install_restored"] is True
        assert record.read_text(encoding="utf-8") == "original"
        assert len(processes) == 2 and not processes[0].is_alive()
        # Rollback restores the previous config schema. Probe the port directly.
        with closing(HTTPConnection("127.0.0.1", port, timeout=5)) as client:
            client.request("GET", "/ready")
            response = client.getresponse()
            assert response.status == 200
            ready = json.load(response)
        assert ready["pid"] == processes[1].pid
        assert ready["version"] == (previous if fail_migration else candidate)
    finally:
        if processes and processes[-1].is_alive():
            stop()


def _test_runtime_fingerprint(root):
    from local_ai_hub.runtime_source_identity import package_source_fingerprint
    package = root / "src" / "local_ai_hub"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_bytes(b"")
    return package_source_fingerprint(package)


@pytest.mark.parametrize("change_source,wrong_report", [(False, True), (True, False)])
def test_activation_rejects_same_version_different_source(tmp_path, monkeypatch, change_source, wrong_report):
    from types import SimpleNamespace

    fingerprint = _test_runtime_fingerprint(tmp_path)
    (tmp_path / "config.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr(update_install, "read_install_identity", lambda _: SimpleNamespace(install_id="expected"))
    monkeypatch.setattr(update_install, "_wait_for_rebind", lambda *_a, **_kw: None)

    def run(*_args, **_kwargs):
        if change_source:
            (tmp_path / "src" / "local_ai_hub" / "changed.py").write_text("VALUE = 1", encoding="utf-8")

    class Client:
        def __init__(self, **_kwargs):
            pass

        def get(self, *_args, **_kwargs):
            return {"ready": True, "version": "8.2.1", "install_id": "expected",
                    "runtime_source_sha256": "0" * 64 if wrong_report else fingerprint}

        def close(self):
            pass

    monkeypatch.setattr(update_install, "run", run)
    monkeypatch.setattr(update_install, "HubClient", Client)
    with pytest.raises(RuntimeError, match="readiness"):
        update_install.start_service(tmp_path, tmp_path / "python", "8.2.1")


def test_activation_rejects_other_install_with_matching_source(tmp_path, monkeypatch):
    from types import SimpleNamespace

    fingerprint = _test_runtime_fingerprint(tmp_path)
    (tmp_path / "config.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr(update_install, "read_install_identity", lambda _: SimpleNamespace(install_id="expected"))
    monkeypatch.setattr(update_install, "_wait_for_rebind", lambda *_a, **_kw: None)
    monkeypatch.setattr(update_install, "run", lambda *_a, **_kw: None)

    class Client:
        def __init__(self, **_kwargs):
            pass

        def get(self, *_args, **_kwargs):
            return {"ready": True, "version": "8.2.1", "install_id": "other",
                    "runtime_source_sha256": fingerprint}

        def close(self):
            pass

    monkeypatch.setattr(update_install, "HubClient", Client)
    with pytest.raises(RuntimeError, match="readiness"):
        update_install.start_service(tmp_path, tmp_path / "python", "8.2.1")


@pytest.mark.parametrize("grace,expected_timeout", [(120, 160.0), (180, 220.0), (999, 340.0)])
@pytest.mark.parametrize("ready", [True, False])
def test_activation_allows_configured_cold_start_and_closes_client(tmp_path, monkeypatch, grace, expected_timeout, ready):
    from types import SimpleNamespace
    monkeypatch.setattr(update_install, "read_install_identity", lambda _: SimpleNamespace(install_id="expected"))
    fingerprint = _test_runtime_fingerprint(tmp_path)
    config = {"headless": {"startup_grace_seconds": grace}, "server": {"port": 29876}}
    original_config = f"[headless]\nstartup_grace_seconds = {grace}\n[server]\nport = 29876\n"
    config_path = tmp_path / "config.toml"
    config_path.write_text(original_config, encoding="utf-8")
    probe_paths = []
    calls, closed = [], []

    def load_config(path, **kwargs):
        probe_path = Path(path)
        assert probe_path != config_path
        migrated = tomllib.loads(probe_path.read_text(encoding="utf-8"))
        assert migrated["local_ai_hub"]["config_schema_version"] == 1
        assert migrated["headless"]["startup_grace_seconds"] == grace
        probe_paths.append(probe_path)
        return config

    monkeypatch.setattr(update_install, "load_config", load_config)
    monkeypatch.setattr(update_install, "_wait_for_rebind", lambda *args, **kwargs: None)
    monkeypatch.setattr(update_install, "run", lambda cmd, **kwargs: calls.append((cmd, kwargs)))

    class Client:
        def __init__(self, *, config_path, auto_start):
            assert config_path == str(probe_paths[-1])
            assert auto_start is False

        def get(self, path, **kwargs):
            assert path == "/ready"
            return {"ready": ready, "version": "8.2.1", "install_id": "expected", "runtime_source_sha256": fingerprint}

        def close(self):
            closed.append(True)

    monkeypatch.setattr(update_install, "HubClient", Client)
    if ready:
        update_install.start_service(tmp_path, tmp_path / "python", "8.2.1")
    else:
        with pytest.raises(RuntimeError, match="did not report readiness"):
            update_install.start_service(tmp_path, tmp_path / "python", "8.2.1")
    assert calls[0][1]["timeout"] == expected_timeout
    assert calls[0][1]["env"]["LOCAL_AI_CONFIG"] == str(tmp_path / "config.toml")
    assert closed == [True]
    assert config_path.read_text(encoding="utf-8") == original_config


@pytest.mark.parametrize(
    ("service_success", "headless", "desktop_error"),
    [(True, False, None), (True, True, None), (False, False, None), (True, False, "release unavailable")],
)
@pytest.mark.parametrize("report_failure", [False, True])
def test_update_main_installs_desktop_only_after_service_success(
    tmp_path, monkeypatch, capsys, service_success, headless, desktop_error, report_failure
):
    from tools import install_desktop

    install = tmp_path / "install"
    install.mkdir()
    wheel = tmp_path / "release.whl"
    wheel.write_bytes(b"verified wheel")
    report = tmp_path / "install-report.json"
    revision, version, previous = "a" * 40, "8.2.3", "8.2.2"
    if headless:
        (install / ".desktop-disabled").touch()

    events, reports, desktop_calls = [], [], []
    monkeypatch.setattr(update_install, "managed_target", lambda _: None)
    monkeypatch.setattr(update_install, "verify_source_revision", lambda revision, **_kw: revision)
    monkeypatch.setattr(update_install, "installed_version", lambda _: version)
    monkeypatch.setattr(update_install, "_has_link_component", lambda _: False)
    monkeypatch.setattr(update_install, "configured_state", lambda _: install / "state")

    def install_candidate(*args, **kwargs):
        assert kwargs["verified_source_revision"] == revision
        events.append("service")
        return {"success": service_success}

    def install_release(*args):
        desktop_calls.append(args)
        events.append("desktop")
        if desktop_error:
            raise RuntimeError(desktop_error)
        return install / "bin" / "desktop" / version / "local-ai-hub-desktop"

    monkeypatch.setattr(update_install, "install_candidate", install_candidate)
    monkeypatch.setattr(install_desktop, "install_release", install_release)
    def publish(path, result):
        reports.append((path, dict(result)))
        if report_failure:
            raise OSError("report disk unavailable")

    monkeypatch.setattr(update_install, "write_install_report", publish)
    monkeypatch.setattr("sys.argv", [
        "update_install.py", str(install), str(wheel),
        hashlib.sha256(wheel.read_bytes()).hexdigest(), revision, version, previous, str(report),
    ])

    exit_code = update_install.main()
    printed = json.loads(capsys.readouterr().out)
    if report_failure:
        assert printed["report_error"] == "report disk unavailable"
        assert printed["report_path"] == str(report)
        assert printed["retryable"] is False
        assert printed["success"] is service_success
        assert reports[0][1] == {key: value for key, value in printed.items() if key not in {
            "report_error", "report_path", "retryable",
        }}
    else:
        assert reports == [(report, printed)]
    assert events == ["service"] + (["desktop"] if service_success and not headless else [])
    assert desktop_calls == ([(install, version, revision)] if service_success and not headless else [])
    assert exit_code == (0 if service_success and not report_failure else 1)
    if not service_success:
        assert "desktop" not in printed
    if headless:
        assert printed["desktop"] == {"skipped": True, "reason": "headless installation preference"}
    elif desktop_error:
        assert printed["desktop"] == {"success": False, "error": desktop_error}
        assert printed["success"] is True


def test_recovery_journal_failure_does_not_leave_stale_update_marker(tmp_path, monkeypatch):
    install, source, state = tmp_path / "install", tmp_path / "source", tmp_path / "state"
    recovery = update_install.update_recovery_path(install)
    install.mkdir()
    from tools.install_ownership import write_install_manifest

    write_install_manifest(install, [])
    (install / "config.toml").write_text("# existing config\n", encoding="utf-8")

    def fail_report(*_args):
        raise OSError("no space for journal")

    monkeypatch.setattr(update_install, "write_install_report", fail_report)
    monkeypatch.setattr(update_install, "replace_install_payload", lambda *_args, **_kwargs: pytest.fail("no live swap"))
    with pytest.raises(OSError, match="no space for journal"):
        update_install._activate(
            source, install, state, tmp_path / "wheel.whl", tmp_path / "wheelhouse",
            "8.2.3", "8.2.2", 23, recovery,
        )

    assert not recovery.exists()
    assert (install / "config.toml").read_text() == "# existing config\n"


@pytest.mark.parametrize("fail_runtime", [False, True])
@pytest.mark.parametrize("linked_temporary_root", [False, True])
def test_update_migrates_both_configs_only_after_stop_and_restores_them_with_runtime(
    tmp_path, monkeypatch, fail_runtime, linked_temporary_root,
):
    install, source = tmp_path / "install", tmp_path / "source"
    layout(install, "8.2.1")
    layout(source, "8.2.2")
    state = install / "state"
    state.mkdir()
    state_migrations.run_state_migrations(state)
    mark_state_owned(state, install)
    (state / "service.managed").touch()
    venv = install / ".venv"
    venv.mkdir()
    (venv / "runtime.txt").write_text("old", encoding="utf-8")
    original = (
        f'[setup]\ninstall_dir = "{install.as_posix()}"\n'
        'backup_existing_configs = true\n'
        f'[server]\nstate_dir = "{state.as_posix()}"\n'
        '[observability.debug_traces]\nenabled = true\n'
    ).encode()
    runtime_original = b'[observability.debug_traces]\nenabled = false\n'
    config, runtime_config = install / "config.toml", install / "config.runtime.toml"
    config.write_bytes(original)
    runtime_config.write_bytes(runtime_original)
    events = []

    def prepare(*_args):
        assert config.read_bytes() == original
        assert runtime_config.read_bytes() == runtime_original
        events.append("prepare")

    def stop(*_args, **_kwargs):
        assert config.read_bytes() == original
        assert runtime_config.read_bytes() == runtime_original
        events.append("stop")
        return True, "stopped"

    def install_runtime(*_args):
        assert tomllib.loads(config.read_text())["telemetry"]["mode"] == "full"
        assert tomllib.loads(runtime_config.read_text())["telemetry"]["mode"] == "minimal"
        (venv / "runtime.txt").write_text("new", encoding="utf-8")
        events.append("install")
        if fail_runtime:
            raise RuntimeError("injected dependency failure")

    def start(_install, _python, _version, *, restoring=False):
        events.append("restore" if restoring else "start")
        if restoring:
            assert config.read_bytes() == original
            assert runtime_config.read_bytes() == runtime_original

    monkeypatch.setattr(update_install, "prepare_dependencies", prepare)
    monkeypatch.setattr(update_install, "stop_existing_runtime", stop)
    monkeypatch.setattr(update_install, "install_runtime", install_runtime)
    monkeypatch.setattr(update_install, "start_service", start)
    if linked_temporary_root:
        real_temp, alias = tmp_path / "temporary-files", tmp_path / "temp-alias"
        real_temp.mkdir()
        try:
            if os.name == "nt":
                import _winapi

                _winapi.CreateJunction(str(real_temp), str(alias))
            else:
                alias.symlink_to(real_temp, target_is_directory=True)
        except OSError as exc:
            pytest.skip(f"temporary directory links unavailable: {exc}")
        monkeypatch.setattr(update_install.tempfile, "tempdir", str(alias))

    try:
        result = update_install.install_candidate(
            source, install, state, tmp_path / "wheel.whl", "8.2.2", "8.2.1",
        )
    finally:
        if linked_temporary_root:
            if os.name == "nt":
                alias.rmdir()
            else:
                alias.unlink()

    assert result["success"] is not fail_runtime
    expected_events = ["prepare", "stop", "install"]
    if not fail_runtime:
        expected_events.append("start")
    assert events == expected_events
    if fail_runtime:
        assert result.get("restore_error") == (
            "previous service remains disabled until state ownership and rollback are verified"
        )
    if fail_runtime:
        assert "previous_install_restored" not in result
        assert config.read_bytes() == original
        assert runtime_config.read_bytes() == runtime_original
        assert (venv / "runtime.txt").read_text() == "old"
    else:
        for path in (config, runtime_config):
            migrated = tomllib.loads(path.read_text())
            assert migrated["local_ai_hub"]["config_schema_version"] == 1
            assert "debug_traces" not in migrated.get("observability", {})
        assert (venv / "runtime.txt").read_text() == "new"


@pytest.mark.parametrize("grace, expected_timeout", [(120, 160.0), (180, 220.0), (999, 340.0)])
@pytest.mark.parametrize("restoring", [False, True])
def test_service_start_allows_configured_cold_start(tmp_path, monkeypatch, grace, expected_timeout, restoring):
    from types import SimpleNamespace
    monkeypatch.setattr(update_install, "read_install_identity", lambda _root: SimpleNamespace(install_id="expected"))
    fingerprint = _test_runtime_fingerprint(tmp_path)
    (tmp_path / "config.toml").write_text(f"[headless]\nstartup_grace_seconds = {grace}\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(update_install, "run", lambda command, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(update_install, "_wait_for_rebind", lambda *_args, **_kwargs: None)

    class Client:
        def __init__(self, *, config_path, auto_start):
            assert config_path != str(tmp_path / "config.toml")
            assert auto_start is False

        def get(self, route, **kwargs):
            return {"ready": True, "version": "8.2.1", "install_id": "expected", "runtime_source_sha256": fingerprint}

        def close(self):
            pass

    monkeypatch.setattr(update_install, "HubClient", Client)
    update_install.start_service(tmp_path, tmp_path / "python", "8.2.1", restoring=restoring)
    assert calls[0]["timeout"] == expected_timeout
    assert calls[0]["env"]["LOCAL_AI_CONFIG"] == str(tmp_path / "config.toml")


@pytest.mark.parametrize("ready", [True, False])
def test_service_recovery_probes_migrated_copy_without_rewriting_original_config(
    tmp_path, monkeypatch, ready,
):
    from types import SimpleNamespace
    monkeypatch.setattr(update_install, "read_install_identity", lambda _root: SimpleNamespace(install_id="expected"))
    monkeypatch.setattr(update_install, "_restored_listener_owned", lambda *_args: True)
    install = tmp_path / "install"
    install.mkdir()
    original = '[observability.debug_traces]\nenabled = true\n'
    config = install / "config.toml"
    config.write_text(original, encoding="utf-8")
    events = []

    def run(command, **kwargs):
        assert kwargs["env"]["LOCAL_AI_CONFIG"] == str(config)
        assert config.read_text() == original
        events.append("start original")

    class Client:
        def __init__(self, *, config_path, auto_start):
            assert config_path != str(config)
            assert auto_start is False
            assert update_install.load_config(config_path, probe_hardware=False)["telemetry"]["mode"] == "full"

        def get(self, route, **kwargs):
            assert route == "/ready"
            return {"ready": ready, "version": "8.2.1", "install_id": "expected"}

        def close(self):
            events.append("client closed")

    monkeypatch.setattr(update_install, "run", run)
    monkeypatch.setattr(update_install, "HubClient", Client)
    monkeypatch.setattr(update_install, "_wait_for_rebind", lambda *_args, **_kwargs: None)
    if ready:
        update_install.start_service(install, install / "python", "8.2.1", restoring=True)
    else:
        with pytest.raises(RuntimeError, match="did not report readiness"):
            update_install.start_service(install, install / "python", "8.2.1", restoring=True)

    assert config.read_text() == original
    assert events == ["start original", "client closed"]


@pytest.mark.parametrize("owner_matches,listener_matches,process_state,accepted", [
    (True, True, "owned", True), (False, True, "owned", False),
    (True, False, "owned", False), (True, True, "unknown", False),
])
def test_restored_listener_requires_state_and_process_ownership(
    tmp_path, monkeypatch, owner_matches, listener_matches, process_state, accepted,
):
    from local_ai_hub import install_identity, process_utils

    identity = object()
    monkeypatch.setattr(update_install, "read_install_identity", lambda _: identity)
    monkeypatch.setattr(update_install, "read_state_owner_identity", lambda _: identity if owner_matches else None)
    monkeypatch.setattr(install_identity, "_read_regular_json", lambda _: {"pid": 42})
    monkeypatch.setattr(process_utils, "find_listening_pid", lambda _: 42 if listener_matches else 43)
    monkeypatch.setattr(process_utils, "process_owner_state", lambda *_: process_state)
    assert update_install._restored_listener_owned(
        tmp_path, {"server": {"state_dir": str(tmp_path / "state"), "port": 11435}},
    ) is accepted


@pytest.mark.parametrize("restoring,proof,accepted", [
    (True, True, True), (True, False, False), (False, True, False),
])
def test_missing_ready_identity_requires_rollback_listener_proof(
    tmp_path, monkeypatch, restoring, proof, accepted,
):
    from types import SimpleNamespace

    monkeypatch.setattr(update_install, "read_install_identity", lambda _: SimpleNamespace(install_id="expected"))
    _test_runtime_fingerprint(tmp_path)
    monkeypatch.setattr(update_install, "run", lambda *_a, **_kw: None)
    monkeypatch.setattr(update_install, "_wait_for_rebind", lambda *_a, **_kw: None)
    calls = []
    monkeypatch.setattr(update_install, "_restored_listener_owned", lambda *_a: calls.append(True) or proof)

    class Client:
        def __init__(self, **_kwargs):
            pass

        def get(self, *_a, **_kw):
            return {"ready": True, "version": "8.2.1"}

        def close(self):
            pass

    (tmp_path / "config.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr(update_install, "HubClient", Client)
    if accepted:
        update_install.start_service(tmp_path, tmp_path / "python", "8.2.1", restoring=restoring)
    else:
        with pytest.raises(RuntimeError, match="readiness"):
            update_install.start_service(tmp_path, tmp_path / "python", "8.2.1", restoring=restoring)
    assert bool(calls) is restoring


def test_dashboard_update_migration_selects_only_identified_legacy_manifests(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({
        "name": "local-ai-hub-frontend",
        "description": "Local AI Hub frontend TypeScript dashboard",
        "scripts": {"build": "node tools/build_dashboard.mjs"},
    }), encoding="utf-8")
    (tmp_path / "package-lock.json").write_text(json.dumps({
        "name": "local-ai-hub-frontend",
        "packages": {"": {
            "name": "local-ai-hub-frontend",
            "devDependencies": {"typescript": "5.7.2"},
        }},
    }), encoding="utf-8")
    (tmp_path / "tsconfig.json").write_text(json.dumps({
        "compilerOptions": {"rootDir": "src/local_ai_hub/ui_static"},
        "include": ["src/local_ai_hub/ui_static/**/*.ts"],
    }), encoding="utf-8")
    (tmp_path / "user-data.json").write_text('{"keep":true}', encoding="utf-8")

    retired, digests = update_install.legacy_dashboard_manifests(tmp_path)

    assert retired == ("package.json", "package-lock.json", "tsconfig.json")
    assert set(digests) == set(retired)
    assert (tmp_path / "user-data.json").exists()


def test_standard_update_retires_dashboard_once_and_preserves_operator_files(tmp_path, monkeypatch):
    install = tmp_path / "install"
    layout(install, "8.2.1")
    (install / ".venv").mkdir()
    state = install / "state"
    state.mkdir()
    state_migrations.run_state_migrations(state)
    mark_state_owned(state, install)
    (install / "config.toml").write_text(
        f'[setup]\ninstall_dir = "{install.as_posix()}"\nbackup_existing_configs = true\n'
        f'[server]\nstate_dir = "{state.as_posix()}"\n', encoding="utf-8",
    )
    retired = install / "auto-update-dashboard.json"
    retired.write_bytes(b'{"status":"complete"}\n')
    asset = install / "src/local_ai_hub/ui_static/dashboard.html"
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"old dashboard")
    package = install / "package.json"
    package.write_bytes(b'{"name":"local-ai-hub-frontend","description":"Hub dashboard",'
                        b'"scripts":{"build":"node tools/build_dashboard.mjs"}}')
    owned = {
        install / "package-lock.json": b'{"name":"operator","packages":{}}\r\n',
        install / "tsconfig.json": b'{"compilerOptions":{"rootDir":"custom"}}\n',
        state / "dashboard-notes.txt": b"operator notes\r\n",
    }
    for path, content in owned.items():
        path.write_bytes(content)
    monkeypatch.setattr(update_install, "prepare_dependencies", lambda *_args: None)
    monkeypatch.setattr(update_install, "install_runtime", lambda *_args: None)
    monkeypatch.setattr(update_install, "stop_existing_runtime", lambda *_args, **_kwargs: (True, "offline"))

    for previous, candidate in (("8.2.1", "8.2.2"), ("8.2.2", "8.2.3")):
        source = tmp_path / candidate
        layout(source, candidate)
        result = update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", candidate, previous)
        assert result["success"], result
        assert ("one-time dashboard cleanup" in result["message"]) is (candidate == "8.2.2")
        assert not retired.exists() and not asset.exists()
        assert {path: path.read_bytes() for path in owned} == owned
        if candidate == "8.2.2":
            assert not package.exists()
            # The operator reuses a retired filename before the next release.
            owned[package] = b'{"name":"operator","scripts":{"build":"vite build"}}\r\n'
            package.write_bytes(owned[package])


def test_dashboard_update_migration_preserves_unrelated_package_manifest(tmp_path):
    package = tmp_path / "package.json"
    package.write_text(json.dumps({"name": "user-project", "scripts": {"build": "vite build"}}), encoding="utf-8")

    retired, digests = update_install.legacy_dashboard_manifests(tmp_path)

    assert retired == ()
    assert digests == {}
    assert package.exists()


@pytest.mark.parametrize("fail_activation", [False, True])
def test_update_business_search_migration_and_rollback(tmp_path, monkeypatch, fail_activation):
    from local_ai_hub.business_search_revision import business_search_revisions_valid
    from local_ai_hub.preprocess_lexical import initialize_fts_rows

    install, source = tmp_path / "install", tmp_path / "source"
    layout(install, "8.2.1")
    layout(source, "8.2.2")
    (install / "config.toml").write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n[setup]\nbackup_existing_configs = true\n', encoding="utf-8")
    runtime = install / ".venv" / "runtime.txt"
    runtime.parent.mkdir()
    runtime.write_text("old", encoding="utf-8")
    state = install / "state"
    state.mkdir()
    state_migrations.run_state_migrations(state, target_version=23)
    mark_state_owned(state, install)
    (state / "service.managed").touch()
    database = state / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.executescript("""
            CREATE TABLE projects(root TEXT PRIMARY KEY, phase TEXT, last_error TEXT);
            CREATE TABLE project_business_logic_pages(root TEXT, path TEXT, input_digest TEXT,
                draft_json TEXT, updated_at REAL, PRIMARY KEY(root,path,input_digest));
            INSERT INTO project_business_logic_pages VALUES('repo','a.py','digest','preserved',1);
        """)
        initialize_fts_rows(con, allow_create=True)
    starts = []
    monkeypatch.setattr(update_install, "configured_state", lambda _root: state)
    monkeypatch.setattr(update_install, "prepare_dependencies", lambda *_args: None)
    monkeypatch.setattr(update_install, "install_runtime", lambda *_args: runtime.write_text("new", encoding="utf-8"))
    monkeypatch.setattr(update_install, "stop_existing_runtime", lambda *_args, **_kwargs: (True, "stopped"))

    def start(_root, _python, version, *, restoring=False):
        starts.append((version, restoring))
        if not restoring:
            with closing(sqlite3.connect(database)) as con:
                assert business_search_revisions_valid(con)
                assert con.execute("SELECT draft_json FROM project_business_logic_pages").fetchone() == ("preserved",)
            if fail_activation:
                raise RuntimeError("candidate health failed")

    monkeypatch.setattr(update_install, "start_service", start)
    result = update_install.install_candidate(source, install, state, tmp_path / "wheel.whl", "8.2.2", "8.2.1")
    assert result["success"] is not fail_activation, result["message"]
    assert read_state_version(state) == (23 if fail_activation else 24)
    with closing(sqlite3.connect(database)) as con:
        assert business_search_revisions_valid(con) is not fail_activation
        assert con.execute("SELECT draft_json FROM project_business_logic_pages").fetchone() == ("preserved",)
    assert starts == ([('8.2.2', False), ('8.2.1', True)] if fail_activation else [('8.2.2', False)])
    assert runtime.read_text() == ("old" if fail_activation else "new")
