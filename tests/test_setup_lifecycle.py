"""Source setup transactions with real temporary payloads and no host installs."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.config import load_config
from tools import setup
from tools.update_transaction import update_recovery_path

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def lifecycle(tmp_path: Path, monkeypatch):
    home, source, install = (tmp_path / name for name in ("private home", "source", "installed hub"))
    for directory in (home, source, install):
        directory.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "OPENCODE_HOME", "COPILOT_HOME", "CODEX_HOME"):
        monkeypatch.delenv(name, raising=False)
    preferences = home / "preferences.json"
    monkeypatch.setattr(setup._setup_wizard_module, "preferences_path", lambda: preferences)
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "UPDATE_SOURCE_ROOT", source)
    monkeypatch.setattr(
        setup,
        "load_hub_config",
        lambda path, **_kwargs: load_config(path, probe_hardware=False),
    )
    for name in ("src", "skills", "tools", "plugins"):
        for root, label in ((source, "candidate"), (install, "previous")):
            (root / name).mkdir()
            # Lifecycle tests do not model managed generated assets. Keep shared
            # skills/plugins entries identical so the payload ownership guard
            # can distinguish this fixture's package baseline from user edits.
            payload_label = "baseline" if name in {"skills", "plugins"} else label
            (root / name / "payload.txt").write_text(f"{payload_label} {name}\n", encoding="utf-8")
    for root, version in ((source, "8.2.1"), (install, "8.2.0")):
        (root / "pyproject.toml").write_text(f'[project]\nversion = "{version}"\n', encoding="utf-8")
        (root / "requirements-core.txt").write_text(f"# dependencies {version}\n", encoding="utf-8")
        (root / "tools/service.py").write_text(f"# service {version}\n", encoding="utf-8")
        # Setup binds the canonical and packaged defaults before any transaction.
        # Keep the miniature distribution internally consistent on both sides.
        packaged_defaults = root / "src" / "local_ai_hub" / "defaults.toml"
        packaged_defaults.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "src" / "local_ai_hub" / "defaults.toml", packaged_defaults)
        shutil.copyfile(packaged_defaults, root / "defaults.toml")
    # A source update validates the complete distribution even when optional
    # dependency installation is skipped. Keep the specific inputs above.
    for name in setup._update_transaction_module.PAYLOAD_FILES:
        payload = source / name
        if not payload.exists():
            payload.write_text("{}" if name.endswith(".json") else "# fixture\n", encoding="utf-8")
    state = install / "state"
    state.mkdir()
    (state / "state_version.json").write_text('{"version": 23}\n', encoding="utf-8")
    (state / "user-data.txt").write_text("keep user history\n", encoding="utf-8")
    config = install / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[setup]\ninstall_dir = {json.dumps(install.as_posix())}\n'
        'install_agent_configs = true\ninstall_optional_tools = true\ninstall_service = true\n'
        'install_companion_skills = true\n'
        f'[server]\nstate_dir = {json.dumps(state.as_posix())}\nauto_start_ollama = true\n'
        '[hardware]\nprofile = "auto"\n'
        '[features]\nrag = false\npull_models_during_setup = true\n'
        'install_local_nlp_dependencies = false\ninstall_openvino_dependencies = false\n'
        '[models]\nallow_hf_downloads = false\nallow_laya_downloads = false\n'
        '[ollama]\nenabled = true\n'
        '[llama_cpp]\nmode = "off"\nfallback_to_ollama = true\n'
        '[laya]\nenabled = false\n',
        encoding="utf-8",
    )
    runtime_config = install / "config.runtime.toml"
    runtime_config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n[telemetry]\nmode = "off"\n', encoding="utf-8", newline="\n",
    )
    runtime = install / ".venv"
    python = setup.venv_python(runtime)
    python.parent.mkdir(parents=True)
    python.write_text("previous interpreter\n", encoding="utf-8")
    python.chmod(0o755)
    (runtime / "pyvenv.cfg").write_text(
        f"version = {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}\n",
        encoding="utf-8",
    )
    (runtime / "dependency.py").write_text("previous dependency\n", encoding="utf-8")
    def ensure_candidate_venv(venv):
        candidate_python = setup.venv_python(venv)
        candidate_python.parent.mkdir(parents=True, exist_ok=True)
        candidate_python.write_text("candidate interpreter\n", encoding="utf-8")
        (venv / "pyvenv.cfg").write_text(
            f"version = {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}\n",
            encoding="utf-8",
        )
        site_packages = (
            venv / "Lib" / "site-packages" if sys.platform == "win32"
            else venv / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
        )
        site_packages.mkdir(parents=True, exist_ok=True)
        return candidate_python

    monkeypatch.setattr(setup, "ensure_venv", ensure_candidate_venv)
    setup.write_install_manifest(install)
    with setup.state_directory_lease(state) as lease:
        setup.transfer_state_owner(
            lease,
            expected_owner=None,
            new_owner=setup.read_install_identity(install),
            legacy_adoption_owner=setup.read_install_identity(install),
        )
    commands, migrations, provisions, installed_configs, service_starts = [], [], [], [], []
    faults: dict[str, BaseException] = {}

    def run(command, **kwargs):
        commands.append([str(item) for item in command])
        if len(command) > 2 and Path(command[-2]).name == "service.py" and command[-1] == "start":
            service_starts.append({
                "payload": (install / "src/payload.txt").read_bytes(),
                "dependency": (runtime / "dependency.py").read_bytes(),
                "config": config.read_bytes(),
            })
        if command[1:4] == ["-m", "pip", "check"] and "pip_check" in faults:
            raise faults["pip_check"]
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    def install_requirements(python_path, requirement, **kwargs):
        assert Path(requirement).name == "requirements-core.txt", "test unexpectedly selected optional dependencies"
        assert Path(python_path) == python
        installed_configs.append(tomllib.loads(config.read_text()))
        (runtime / "dependency.py").write_text("candidate dependency\n", encoding="utf-8")
        if "requirements" in faults:
            raise faults["requirements"]
        return True

    def migrate(state_dir, **kwargs):
        assert Path(state_dir) == state
        migrations.append(kwargs["config"])
        if "migration" in faults:
            raise faults["migration"]
        backups = []
        if kwargs.get("create_backup"):
            backups.append(str(setup._state_migrations_module._make_backup(Path(state_dir), 23)))
        return {"status": "current", "version": 23, "backups": backups}

    def ensure_ollama(*args, **kwargs):
        provisions.append("ollama")
        return True

    monkeypatch.setattr(setup, "run", run)
    monkeypatch.setattr(setup, "install_requirements", install_requirements)
    # This fixture uses a text file as its interpreter.
    monkeypatch.setattr(setup, "verify_installed_runtime", lambda *_args: None)
    # This fixture has a stub service and a text interpreter. Readiness identity
    # is covered by the dedicated service readiness tests.
    monkeypatch.setattr(setup, "verify_service_ready", lambda _install: None)
    # Migration schema acceptance has its own database suites; this fixture
    # models an accepted current store while keeping its files real for rollback.
    monkeypatch.setattr(setup, "inspect_state_migration_path", lambda state: {"status": "current", "version": 23, "backups": []})
    monkeypatch.setattr(setup, "migrate_release_state", migrate)
    monkeypatch.setattr(setup, "ensure_ollama_for_setup", ensure_ollama)
    monkeypatch.setattr(setup, "pull_ollama_models", lambda cfg: {"status": "not_selected", "unavailable": []})
    monkeypatch.setattr(setup, "ensure_llama_cpp_for_setup", lambda cfg: True)
    monkeypatch.setattr(setup, "write_generated_agent_manifests", lambda *args, **kwargs: None)
    add_runtime_site_packages = setup._add_runtime_site_packages
    monkeypatch.setattr(setup, "_add_runtime_site_packages", lambda python: None)
    from local_ai_hub import trained_models
    monkeypatch.setattr(trained_models, "download_trained_model", lambda *args, **kwargs: None)
    snapshot_paths = [
        config, runtime_config, runtime / "dependency.py", runtime / "pyvenv.cfg", python,
        install / setup.INSTALL_MANIFEST_NAME,
        install / "pyproject.toml", install / "requirements-core.txt", install / "tools/service.py",
        *(install / name / "payload.txt" for name in ("src", "skills", "tools", "plugins")),
        state / "state_version.json", state / "user-data.txt",
        state / setup._install_ownership_module.STATE_OWNER_MANIFEST_NAME,
    ]
    original = {path: path.read_bytes() for path in snapshot_paths}
    default_flags = [
        "--non-interactive", "--skip-desktop", "--skip-service", "--skip-model-pull",
        "--skip-tools", "--skip-agent-config", "--skip-ollama-install", "--skip-local-nlp-preload",
        "--skip-token-economy", "--skip-companion-skills", "--skip-laya-runtime",
        "--skip-ast-index", "--skip-performance", "--skip-profiling",
    ]

    def invoke(*extra: str, omit: tuple[str, ...] = ()) -> int:
        monkeypatch.setattr(sys, "argv", [
            "setup.py", "--config", str(config),
            *(flag for flag in default_flags if flag not in omit), *extra,
        ])
        return setup.main()

    return SimpleNamespace(
        source=source, install=install, state=state, config=config, runtime_config=runtime_config,
        runtime=runtime, preferences=preferences, commands=commands, migrations=migrations,
        provisions=provisions, installed_configs=installed_configs, service_starts=service_starts,
        faults=faults, original=original, invoke=invoke, add_runtime_site_packages=add_runtime_site_packages,
    )


def assert_previous_install_restored(lifecycle):
    for path, content in lifecycle.original.items():
        assert path.read_bytes() == content, f"previous content not restored: {path}"
    assert not update_recovery_path(lifecycle.install).exists()
    assert not list(lifecycle.install.parent.glob(f".{lifecycle.install.name}.update-stage-*"))


def test_clean_install_upgrade_uninstall_roundtrip(lifecycle, monkeypatch):
    """Run source transactions against a private tree with host services stubbed."""
    from tools import install_desktop, uninstall

    install = lifecycle.install
    config_bytes = lifecycle.config.read_bytes()
    # The shared fixture starts with an old installation. Preserve it privately
    # and reuse its isolated path with only the operator's input configuration.
    install.rename(install.with_name("unused previous fixture"))
    install.mkdir()
    lifecycle.config.write_bytes(config_bytes)
    assert not (install / setup.INSTALL_MANIFEST_NAME).exists()
    assert not (install / "src").exists()
    assert lifecycle.invoke("--profile", "cpu") == 0
    first_identity = setup.read_install_identity(install)
    assert (install / "src/payload.txt").read_text(encoding="utf-8") == "candidate src\n"
    lifecycle.state.mkdir(parents=True, exist_ok=True)
    user_data = lifecycle.state / "user-data.txt"
    user_data.write_text("retained history\n", encoding="utf-8")

    (lifecycle.source / "pyproject.toml").write_text(
        '[project]\nversion = "8.2.2"\n', encoding="utf-8",
    )
    (lifecycle.source / "requirements-core.txt").write_text("# upgrade\n", encoding="utf-8")
    (lifecycle.source / "src/payload.txt").write_text("upgraded src\n", encoding="utf-8")
    assert lifecycle.invoke() == 0
    assert setup.read_install_identity(install).install_id == first_identity.install_id
    assert (install / "src/payload.txt").read_text(encoding="utf-8") == "upgraded src\n"
    assert user_data.read_text(encoding="utf-8") == "retained history\n"
    assert not update_recovery_path(install).exists()

    monkeypatch.setattr(uninstall, "configured_install_dir", lambda: install)
    monkeypatch.setattr(uninstall, "stop_hub", lambda _path: uninstall.StopResult("stopped"))
    monkeypatch.setattr(uninstall, "get_user_homes", lambda: [])
    monkeypatch.setattr(install_desktop, "remove_platform_launcher", lambda _path: None)
    monkeypatch.setattr(
        uninstall.subprocess, "run",
        lambda command, **_kwargs: subprocess.CompletedProcess(command, 0, stdout="", stderr=""),
    )
    monkeypatch.setattr(sys, "argv", ["uninstall.py"])
    assert uninstall.main() == 0
    assert not install.exists()
    assert lifecycle.source.is_dir()


@pytest.mark.parametrize("stage, failure", [
    ("requirements", subprocess.CalledProcessError(1, ["pip", "install"])),
    ("pip_check", subprocess.CalledProcessError(1, ["pip", "check"])),
    ("requirements", KeyboardInterrupt()),
])
def test_core_install_failure_restores_payload_config_and_environment_before_state_migration(lifecycle, stage, failure):
    lifecycle.faults[stage] = failure

    result = lifecycle.invoke("--profile", "cpu")

    assert result != 0
    assert_previous_install_restored(lifecycle)
    assert lifecycle.migrations == []
    assert lifecycle.provisions == []
    assert lifecycle.installed_configs[0]["hardware"]["profile"] == "cpu"
    assert any(command[-1] == "stop" for command in lifecycle.commands)
    report = json.loads((lifecycle.install / "setup-report.json").read_text())
    assert report["status"] == "failed"
    assert report["failure"]["stage"] == "core_runtime"
    assert report["install_dir"] == str(lifecycle.install)
    assert report["state_dir"] == str(lifecycle.state)


@pytest.mark.parametrize("stage", ["requirements", "pip_check"])
def test_core_failure_without_backups_restores_unchanged_state_and_runtime(lifecycle, stage):
    lifecycle.faults[stage] = subprocess.CalledProcessError(1, ["pip", stage])

    assert lifecycle.invoke("--no-backup-existing-state") == 1

    assert_previous_install_restored(lifecycle)
    assert lifecycle.migrations == []
    assert lifecycle.provisions == []
    report = json.loads((lifecycle.install / "setup-report.json").read_text(encoding="utf-8"))
    assert report["failure"]["stage"] == "core_runtime"


def test_rejected_state_migration_restores_the_pre_upgrade_environment(lifecycle):
    config_text = lifecycle.config.read_text(encoding="utf-8")
    lifecycle.config.write_text(
        config_text.replace(
            "install_companion_skills = true\n",
            "install_companion_skills = true\nbackup_existing_configs = true\n",
        ),
        encoding="utf-8",
    )
    lifecycle.original[lifecycle.config] = lifecycle.config.read_bytes()
    lifecycle.faults["migration"] = RuntimeError("unsupported state history")

    assert lifecycle.invoke() == 1

    assert_previous_install_restored(lifecycle)
    assert len(lifecycle.migrations) == 1
    assert lifecycle.provisions == []
    report = json.loads((lifecycle.install / "setup-report.json").read_text())
    assert report["status"] == "requires_manual_migration"
    assert report["migration"]["error"] == "unsupported state history"


def test_state_migration_imports_dependencies_installed_only_in_candidate_runtime(lifecycle, monkeypatch):
    dependency_name = "_hub_candidate_migration_dependency"
    assert importlib.util.find_spec(dependency_name) is None
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(setup, "_add_runtime_site_packages", lifecycle.add_runtime_site_packages)
    install_requirements = setup.install_requirements
    migrate = setup.migrate_release_state
    site_packages = lifecycle.runtime / (
        "Lib/site-packages" if sys.platform == "win32"
        else f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
    )
    dependency_file = site_packages / f"{dependency_name}.py"

    def install_candidate_dependency(python, requirement, **kwargs):
        result = install_requirements(python, requirement, **kwargs)
        site_packages.mkdir(parents=True, exist_ok=True)
        dependency_file.write_text('MIGRATION_VALUE = "candidate dependency available"\n', encoding="utf-8")
        assert importlib.util.find_spec(dependency_name) is None
        return result

    def migration_requiring_candidate_dependency(state_dir, **kwargs):
        dependency = importlib.import_module(dependency_name)
        assert Path(dependency.__file__) == dependency_file
        assert dependency.MIGRATION_VALUE == "candidate dependency available"
        return migrate(state_dir, **kwargs)

    monkeypatch.setattr(setup, "install_requirements", install_candidate_dependency)
    monkeypatch.setattr(setup, "migrate_release_state", migration_requiring_candidate_dependency)
    try:
        assert lifecycle.invoke() == 0
        assert len(lifecycle.migrations) == 1
        assert (lifecycle.state / "user-data.txt").read_bytes() == lifecycle.original[lifecycle.state / "user-data.txt"]
        assert not update_recovery_path(lifecycle.install).exists()
    finally:
        sys.modules.pop(dependency_name, None)


def test_no_backup_opt_out_upgrades_existing_owned_state_without_state_backup(
    lifecycle, monkeypatch, capsys,
):
    owner = setup.read_install_identity(lifecycle.install)

    migration_options = []
    migrate = setup.migrate_release_state

    def observe_migration(state_dir, **kwargs):
        migration_options.append(kwargs)
        return migrate(state_dir, **kwargs)

    monkeypatch.setattr(setup, "migrate_release_state", observe_migration)

    assert lifecycle.invoke("--no-backup-existing-state") == 0

    assert migration_options
    assert migration_options[0]["create_backup"] is False
    assert setup.read_install_identity(lifecycle.install) == owner
    assert setup.read_state_owner_identity(lifecycle.state) == owner
    assert not list(lifecycle.state.parent.glob("state.backup-*"))
    assert load_config(lifecycle.config, probe_hardware=False)["setup"]["backup_existing_configs"] is False
    assert "rollback of existing state is not guaranteed" in capsys.readouterr().out


def test_no_backup_migration_failure_reports_unverified_state_rollback(lifecycle, monkeypatch):
    owner = setup.read_install_identity(lifecycle.install)
    lifecycle.faults["migration"] = RuntimeError("injected partial migration")
    migrate = setup.migrate_release_state

    def mutate_then_fail(state_dir, **kwargs):
        (Path(state_dir) / "user-data.txt").write_text("partially migrated\n", encoding="utf-8")
        return migrate(state_dir, **kwargs)

    monkeypatch.setattr(setup, "migrate_release_state", mutate_then_fail)

    assert lifecycle.invoke("--no-backup-existing-state") == 1

    assert (lifecycle.state / "user-data.txt").read_text(encoding="utf-8") == "partially migrated\n"
    assert setup.read_state_owner_identity(lifecycle.state) == owner
    assert not list(lifecycle.state.parent.glob("state.backup-*"))
    report = json.loads((lifecycle.install / "setup-report.json").read_text(encoding="utf-8"))
    assert report["status"] == "requires_manual_migration"
    assert "existing state rollback is not guaranteed because backups were disabled" in report["migration"]["error"]
    assert "injected partial migration" in report["migration"]["error"]


@pytest.mark.parametrize("backup_exists", [True, False])
def test_unconfirmed_same_version_state_restore_retains_all_recovery_and_does_not_restart(
    lifecycle, monkeypatch, backup_exists,
):
    (lifecycle.state / "service.managed").write_text("managed", encoding="utf-8")
    backup_path = lifecycle.state.with_name("state.backup-v23-test")
    if backup_exists:
        shutil.copytree(lifecycle.state, backup_path)

    def failed_conversion(state_dir, **kwargs):
        (state_dir / "user-data.txt").write_text("partially converted data\n", encoding="utf-8")
        if not backup_exists:
            raise setup.UnverifiedSetupStateRollbackError("previous state recovery cannot be verified without a backup")
        error = setup._state_migrations_module.StateMigrationError(backup_path, RuntimeError("restore failed"))
        error.original_state_restored = False
        raise error

    monkeypatch.setattr(setup, "migrate_release_state", failed_conversion)

    assert lifecycle.invoke(omit=("--skip-service",)) == 1

    assert setup._state_migrations_module.read_state_version(lifecycle.state) == 23
    assert (lifecycle.state / "user-data.txt").read_text() == "partially converted data\n"
    if backup_exists:
        assert (backup_path / "user-data.txt").read_bytes() == lifecycle.original[lifecycle.state / "user-data.txt"]
    assert (lifecycle.install / "src/payload.txt").read_text() == "candidate src\n"
    assert (lifecycle.runtime / "dependency.py").read_text() == "candidate dependency\n"
    recovery = update_recovery_path(lifecycle.install)
    assert (recovery / ".venv/dependency.py").read_bytes() == lifecycle.original[lifecycle.runtime / "dependency.py"]
    stage, = lifecycle.install.parent.glob(f".{lifecycle.install.name}.update-stage-*")
    assert (stage / "backup/src/payload.txt").read_bytes() == lifecycle.original[lifecycle.install / "src/payload.txt"]
    assert lifecycle.service_starts == []
    report = json.loads((lifecycle.install / "setup-report.json").read_text())
    assert report["status"] == "requires_manual_migration"
    expected_error = str(backup_path) if backup_exists else "previous state recovery cannot be verified"
    assert expected_error in report["migration"]["error"]


@pytest.mark.parametrize("backup_flags", [(), ("--no-backup-existing-state",)])
def test_existing_service_restarts_only_after_its_original_payload_and_runtime_are_restored(lifecycle, backup_flags):
    (lifecycle.state / "service.managed").write_text("managed", encoding="utf-8")
    lifecycle.faults["requirements"] = RuntimeError("dependency failure")

    assert lifecycle.invoke("--profile", "cpu", *backup_flags, omit=("--skip-service",)) == 1

    assert_previous_install_restored(lifecycle)
    assert lifecycle.service_starts == [{
        "payload": lifecycle.original[lifecycle.install / "src/payload.txt"],
        "dependency": lifecycle.original[lifecycle.runtime / "dependency.py"],
        "config": lifecycle.original[lifecycle.config],
    }]
    assert [command[-1] for command in lifecycle.commands if Path(command[-2]).name == "service.py"] == ["stop", "start"]


@pytest.mark.parametrize(
    ("leave_ollama", "expected_action"),
    [(False, "restart"), (True, "start")],
)
def test_candidate_activation_preserves_ollama_stop_policy(lifecycle, monkeypatch, leave_ollama, expected_action):
    monkeypatch.setattr(setup, "install_persistent_service", lambda *_args: True)
    stops = []

    def stop_runtime(*_args, **kwargs):
        stops.append(kwargs["leave_managed_ollama_running"])
        return True, "stopped"

    monkeypatch.setattr(setup, "stop_existing_runtime", stop_runtime)
    flags = ["--leave-managed-ollama-running"] if leave_ollama else []
    assert lifecycle.invoke(*flags, omit=("--skip-service",)) == 0
    assert stops == [leave_ollama]
    actions = [command[-1] for command in lifecycle.commands if len(command) >= 2 and Path(command[-2]).name == "hubctl.py"]
    assert actions == [expected_action]


def test_failed_new_service_registration_is_removed_even_without_state_backup(lifecycle, monkeypatch):
    monkeypatch.setattr(setup, "install_persistent_service", lambda *_args: False)

    assert lifecycle.invoke("--no-backup-existing-state", omit=("--skip-service",)) == 1

    service_actions = [
        command[-1] for command in lifecycle.commands if Path(command[-2]).name == "service.py"
    ]
    assert service_actions == ["stop", "stop", "uninstall"]
    # State rollback is still unconfirmed, so recovery copies remain available.
    assert update_recovery_path(lifecycle.install).exists()


def test_explicit_unknown_model_is_rejected_before_stop_copy_or_dependencies(lifecycle, capsys):
    result = lifecycle.invoke("--ollama-model", "not-configured:1b", omit=("--skip-model-pull",))

    assert result == 1
    assert "selection differs from the configured models" in capsys.readouterr().out
    assert lifecycle.commands == []
    assert lifecycle.migrations == []
    assert lifecycle.provisions == []
    assert_previous_install_restored(lifecycle)


def test_runtime_override_conflict_is_rejected_before_touching_managed_runtime(lifecycle, capsys):
    with lifecycle.runtime_config.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write('[hardware]\nprofile = "high"\n')
    lifecycle.original[lifecycle.runtime_config] = lifecycle.runtime_config.read_bytes()

    assert lifecycle.invoke("--profile", "cpu") == 1

    assert "runtime override controls hardware.profile" in capsys.readouterr().out
    assert lifecycle.commands == []
    assert_previous_install_restored(lifecycle)


def test_ordinary_repair_preserves_config_bytes_and_agent_policies_despite_one_run_skips(lifecycle):
    with lifecycle.config.open("a", encoding="utf-8") as stream:
        stream.write(
            '\n# Operator policy retained during repair.\n'
            '[agents]\ncodex = false\nopencode = false\nopencode_plugin_route = true\n'
            '[tool_policy]\ninstall_global_instructions = true\n'
        )
    original = lifecycle.config.read_bytes()

    assert lifecycle.invoke() == 0

    assert lifecycle.config.read_bytes() == original
    assert lifecycle.runtime_config.read_bytes() == lifecycle.original[lifecycle.runtime_config]
    assert (lifecycle.state / "user-data.txt").read_bytes() == lifecycle.original[lifecycle.state / "user-data.txt"]


@pytest.mark.parametrize("requested, cli_args, changed_line", [
    pytest.param({}, (), None, id="empty"),
    pytest.param({"profile": "cpu"}, (), ('profile = "auto"', 'profile = "cpu"'), id="profile"),
    pytest.param({"service": False}, (), ("install_service = true", "install_service = false"), id="service"),
    pytest.param({}, ("--profile", "cpu"), ('profile = "auto"', 'profile = "cpu"'), id="cli-profile"),
    pytest.param(
        {"profile": "high"}, ("--profile", "cpu"), ('profile = "auto"', 'profile = "cpu"'),
        id="cli-profile-overrides-json",
    ),
    pytest.param(
        {"agent_opencode_plugin": False}, (), ("opencode_plugin_route = true", "opencode_plugin_route = false"),
        id="explicit-plugin-policy",
    ),
    pytest.param(
        {"agent_codex_instructions": False}, (),
        ("install_global_instructions = true", "install_global_instructions = false"),
        id="explicit-instruction-policy",
    ),
])
def test_partial_json_changes_only_selected_config_fields(lifecycle, tmp_path, requested, cli_args, changed_line):
    original = lifecycle.config.read_text().replace("install_agent_configs = true", "install_agent_configs = false")
    original += (
        '\n# Keep dormant agent policies and this operator comment.\n'
        '[agents]\ncodex = false\nclaude = false\ngemini = false\nantigravity = false\n'
        'opencode = false\ncursor = false\nwindsurf = false\ncopilot = false\ndevin = false\n'
        'opencode_plugin_route = true\n'
        '[tool_policy]\ninstall_global_instructions = true\n'
    )
    lifecycle.config.write_text(original, encoding="utf-8")
    choices = tmp_path / "partial choices.json"
    choices.write_text(json.dumps(requested), encoding="utf-8")

    assert lifecycle.invoke("--setup-choices", str(choices), *cli_args) == 0

    expected = original if changed_line is None else original.replace(*changed_line)
    assert lifecycle.config.read_text() == expected
    assert lifecycle.runtime_config.read_bytes() == lifecycle.original[lifecycle.runtime_config]
    assert (lifecycle.state / "user-data.txt").read_bytes() == lifecycle.original[lifecycle.state / "user-data.txt"]
    assert (lifecycle.state / "state_version.json").read_bytes() == lifecycle.original[lifecycle.state / "state_version.json"]
    assert not update_recovery_path(lifecycle.install).exists()


def test_persistent_profile_and_choices_survive_one_run_skips(lifecycle, tmp_path):
    setup._setup_wizard_module.save_preferences({"profile": "auto", "service": True, "agent_config": True})
    choices = tmp_path / "reviewed choices.json"
    choices.write_text(json.dumps({
        "profile": "cpu", "service": True, "agent_config": True, "serena": True,
        "companion_skills": True, "pull_ollama_models": True, "download_hf_models": False,
    }), encoding="utf-8")

    assert lifecycle.invoke("--setup-choices", str(choices)) == 0

    persisted = tomllib.loads(lifecycle.config.read_text())
    assert persisted["hardware"]["profile"] == "cpu"
    assert persisted["setup"]["install_service"] is True
    assert persisted["setup"]["install_agent_configs"] is True
    assert persisted["setup"]["install_optional_tools"] is True
    assert persisted["setup"]["install_companion_skills"] is True
    assert persisted["features"]["pull_models_during_setup"] is True
    saved = json.loads(lifecycle.preferences.read_text())["choices"]
    assert saved["profile"] == "cpu"
    assert saved["service"] is True
    assert saved["agent_config"] is True
    assert saved["ast_index"] is True
    assert saved["pull_ollama_models"] is True
    assert lifecycle.runtime_config.read_bytes() == lifecycle.original[lifecycle.runtime_config]
    assert (lifecycle.install / "src/payload.txt").read_text() == "candidate src\n"
    assert (lifecycle.runtime / "dependency.py").read_text() == "candidate dependency\n"
    assert not update_recovery_path(lifecycle.install).exists()
    assert not any(command[-1] in {"start", "restart"} for command in lifecycle.commands)
    report = json.loads((lifecycle.install / "setup-report.json").read_text())
    assert report["profile"] == "cpu"
    assert report["needs_repair"] is False
    assert report["selected"]["service"] is False
    assert report["selected"]["agent_config"] is False
    assert report["installed"]["service"] == "not_selected"
    assert report["installed"]["agent_config"] == "not_selected"


def test_final_report_failure_is_visible_without_reverting_accepted_install(lifecycle, monkeypatch, capsys):
    prior_report = lifecycle.install / "setup-report.json"
    prior_report.write_text('{"previous_attempt": true}\n', encoding="utf-8")

    def fail_report(*args, **kwargs):
        raise PermissionError("setup report is read-only")

    monkeypatch.setattr(setup, "write_setup_report", fail_report)

    assert lifecycle.invoke() == 1

    output = capsys.readouterr().out
    assert "result could not be saved" in output
    assert "Setup complete." not in output
    assert (lifecycle.install / "src/payload.txt").read_text() == "candidate src\n"
    assert (lifecycle.runtime / "dependency.py").read_text() == "candidate dependency\n"
    assert json.loads(prior_report.read_text()) == {"previous_attempt": True}
    assert not update_recovery_path(lifecycle.install).exists()
    assert (lifecycle.state / "user-data.txt").read_bytes() == lifecycle.original[lifecycle.state / "user-data.txt"]


def test_failure_report_write_error_does_not_hide_core_failure_or_damage_restoration(lifecycle, monkeypatch, capsys):
    lifecycle.faults["requirements"] = RuntimeError("core dependency install failed")

    def fail_report(*args, **kwargs):
        raise PermissionError("cannot save report")

    monkeypatch.setattr(setup, "write_setup_report", fail_report)

    assert lifecycle.invoke() == 1

    assert_previous_install_restored(lifecycle)
    output = capsys.readouterr().out
    assert "core dependency install failed" in output
    assert "could not write setup failure report" in output
    assert lifecycle.migrations == []
