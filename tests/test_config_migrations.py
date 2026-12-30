from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from local_ai_hub.config import ConfigError, load_config
from tools.config_migrations import ConfigMigrationError, _toml_value, run_config_migrations


@pytest.mark.parametrize("version", [0, 1])
@pytest.mark.parametrize("empty_models", ["", "models = {}\n", "[basalt.models]\n"])
def test_updater_migrates_single_basalt_route_without_losing_settings(tmp_path, empty_models, version):
    path = tmp_path / "config.toml"
    original = (f'[local_ai_hub]\nconfig_schema_version = {version}\n'
                '[basalt]\nenabled = true\nmodel = "basalt:example"\n'
                'pack = "C:/AI/models/example.basalt"\nalias = "example"\n'
                'executable = "engine.exe"\npython = "python.exe"\n' + empty_models)
    path.write_text(original, encoding="utf-8")
    outcome = run_config_migrations(path)
    assert outcome["status"] == "migrated"
    assert Path(outcome["backups"][0]).read_text(encoding="utf-8") == original
    config = tomllib.loads(path.read_text(encoding="utf-8"))
    from local_ai_hub.basalt_routes import configured_basalt_routes
    routes = configured_basalt_routes(config)
    assert set(routes) == {"basalt:example"}
    assert routes["basalt:example"]["pack"] == "C:/AI/models/example.basalt"
    assert routes["basalt:example"]["alias"] == "example"
    assert run_config_migrations(path)["status"] == "current"


def test_legacy_basalt_prefill_moves_to_explicit_route(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[basalt]\nenabled = true\nmodel = "basalt:example"\n'
                    'prefill_chunk_tokens = 1024\npack = "example.basalt"\n'
                    'alias = "example"\nexecutable = "engine.exe"\npython = "python.exe"\n', encoding="utf-8")
    assert run_config_migrations(path)["status"] == "migrated"
    config = tomllib.loads(path.read_text(encoding="utf-8"))
    basalt = config["basalt"]
    assert "model" not in basalt and "prefill_chunk_tokens" not in basalt
    assert basalt["models"]["basalt:example"]["prefill_chunk_tokens"] == 1024
    from local_ai_hub.basalt_routes import configured_basalt_routes
    assert configured_basalt_routes(config)["basalt:example"]["prefill_chunk_tokens"] == 1024
    assert run_config_migrations(path)["status"] == "current"


def test_conflicting_legacy_basalt_model_leaves_config_unchanged(tmp_path):
    path = tmp_path / "config.toml"
    original = '[basalt]\nenabled = true\nmodel = "basalt:old"\nmodels = { "basalt:new" = {} }\n'
    path.write_text(original, encoding="utf-8")
    with pytest.raises(ConfigMigrationError, match="conflicting legacy Basalt"):
        run_config_migrations(path)
    assert path.read_text(encoding="utf-8") == original


@pytest.mark.parametrize(("settings", "message"), [
    ('model = "basalt:old"', "basalt.model is retired"),
    ('prefill_chunk_tokens = 1024', "must be explicit per model"),
])
def test_config_rejects_retired_global_basalt_settings(tmp_path, settings, message):
    path = tmp_path / "config.toml"
    path.write_text("[local_ai_hub]\nconfig_schema_version = 1\n[basalt]\n" + settings + "\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        load_config(path, probe_hardware=False)


@pytest.mark.parametrize(("basalt", "message"), [
    ("invalid", "basalt.*TOML table"),
    ({"enabled": "true"}, "basalt.enabled"),
    ({"models": []}, "basalt.models must be a table"),
    ({"models": {"fixture": 3}}, "basalt.models must map"),
    ({"models": {"": {}}}, "basalt.models must map"),
    ({"models": {"fixture": {"enabled": "yes"}}}, "basalt model enabled"),
    ({"models": {"fixture": {"model": "other"}}}, "basalt model identity"),
])
def test_config_rejects_malformed_basalt_routes(basalt, message):
    from local_ai_hub.config import validate_config

    with pytest.raises(ConfigError, match=message):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, "basalt": basalt})


def test_inline_toml_value_quotes_non_bare_keys_and_roundtrips_nested_values():
    source = (
        'value = { bare_key = "kept bare", "literal.dot" = '
        '{ "space key" = 7, "colon:key" = ["žluťoučký", { "nested.name" = true }] }, '
        '"ümlaut key" = [{ "value:label" = { "inner key" = 1.25 } }] }\n'
    )
    value = tomllib.loads(source)["value"]

    rendered = _toml_value(value)

    assert rendered.startswith("{ bare_key = ")
    assert tomllib.loads(f"value = {rendered}\n")["value"] == value


def test_config_migration_moves_legacy_trace_settings_and_keeps_recovery_copy(tmp_path):
    path = tmp_path / "config.toml"
    original = (
        "# operator note\n[server]\nstate_dir = \"state\"\n\n"
        "[features]\ndashboard = true\nvision = false\n\n"
        "[telemetry]\nmode = \"minimal\"\n\n"
        "[monitoring]\ndashboard_enabled = true\n\n"
        "[debug_traces]\nenabled = true\nmax_sessions = 17\nmax_bytes = 4096\n"
    )
    path.write_text(original, encoding="utf-8")

    result = run_config_migrations(path)

    migrated = tomllib.loads(path.read_text(encoding="utf-8"))
    assert result["status"] == "migrated"
    backup, = result["backups"]
    assert Path(backup).read_text(encoding="utf-8") == original
    assert migrated["telemetry"]["mode"] == "full"
    assert migrated["telemetry"]["max_sessions"] == 17
    assert migrated["telemetry"]["max_bytes"] == 4096
    assert migrated["local_ai_hub"]["config_schema_version"] == 1
    assert migrated["features"] == {"vision": False}
    assert "dashboard_enabled" not in migrated["monitoring"]
    assert "debug_traces" not in migrated
    assert "operator note" in path.read_text(encoding="utf-8")
    assert run_config_migrations(path)["status"] == "current"


def test_update_migration_removes_retired_dashboard_feature_once_from_both_configs(tmp_path):
    path = tmp_path / "config.toml"
    runtime = tmp_path / "config.runtime.toml"
    original = (
        "[local_ai_hub]\nconfig_schema_version = 1\n\n"
        "[features]\ndashboard = true\nvision = false\n\n"
        "[monitoring]\ndashboard_enabled = true\n"
    )
    runtime_original = (
        "[local_ai_hub]\nconfig_schema_version = 1\n\n"
        "[features]\ndashboard = true\n\n"
        "[monitoring]\ndashboard_enabled = true\n"
    )
    path.write_text(original, encoding="utf-8")
    runtime.write_text(runtime_original, encoding="utf-8")

    result = run_config_migrations(path)

    assert result["status"] == "migrated"
    assert [Path(backup).read_text(encoding="utf-8") for backup in result["backups"]] == [
        original,
        runtime_original,
    ]
    assert tomllib.loads(path.read_text(encoding="utf-8"))["features"] == {"vision": False}
    assert "dashboard" not in tomllib.loads(runtime.read_text(encoding="utf-8"))["features"]
    assert "dashboard_enabled" not in tomllib.loads(path.read_text(encoding="utf-8"))["monitoring"]
    assert "dashboard_enabled" not in tomllib.loads(runtime.read_text(encoding="utf-8"))["monitoring"]
    assert run_config_migrations(path)["status"] == "current"


def test_updater_removes_only_known_retired_reranker_keys_from_both_configs(tmp_path):
    base = tmp_path / "config.toml"
    runtime = tmp_path / "config.runtime.toml"
    original = (
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[features]\nreranker = true\nrag = true\n'
        '[models]\nreranker = "legacy-reranker"\nreranker_device = "NPU"\n'
        'embedding = "legacy-embedding"\nembedding_sha256 = "keep-me"\n'
        '[custom]\nreranker = "unrelated"\n'
    )
    override = (
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[features]\nreranker = false\n'
        '[models]\nreranker_device = "CPU"\nembedding_device = "GPU"\n'
    )
    base.write_text(original, encoding="utf-8")
    runtime.write_text(override, encoding="utf-8")
    result = run_config_migrations(base)
    assert result["status"] == "migrated"
    assert [Path(backup).read_text(encoding="utf-8") for backup in result["backups"]] == [
        original, override,
    ]
    assert base.read_text(encoding="utf-8") == original.replace(
        'reranker = true\n', '').replace(
        'reranker = "legacy-reranker"\n', '').replace('reranker_device = "NPU"\n', '')
    assert runtime.read_text(encoding="utf-8") == override.replace(
        'reranker = false\n', '').replace('reranker_device = "CPU"\n', '')
    assert run_config_migrations(base)["status"] == "current"


def test_updater_refuses_unrewritable_retired_reranker_setting_atomically(tmp_path):
    base = tmp_path / "config.toml"
    runtime = tmp_path / "config.runtime.toml"
    original = '[local_ai_hub]\nconfig_schema_version = 1\n[features]\nreranker = true\n'
    override = '[local_ai_hub]\nconfig_schema_version = 1\n[models]\n"reranker_device" = "CPU"\n'
    base.write_text(original, encoding="utf-8")
    runtime.write_text(override, encoding="utf-8")
    with pytest.raises(ConfigMigrationError, match="retired reranker"):
        run_config_migrations(base)
    assert base.read_text(encoding="utf-8") == original
    assert runtime.read_text(encoding="utf-8") == override


def test_runtime_rejects_retired_dashboard_feature_until_update_migrates_it(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n\n"
        "[features]\ndashboard = true\n",
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match=r"features\.dashboard.*retired"):
        load_config(path, probe_hardware=False)


def test_runtime_rejects_retired_dashboard_monitoring_toggle_until_update_migrates_it(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[local_ai_hub]\nconfig_schema_version = 1\n\n"
        "[monitoring]\ndashboard_enabled = true\n",
        encoding="utf-8",
    )

    with pytest.raises(ConfigError, match=r"monitoring\.dashboard_enabled.*retired"):
        load_config(path, probe_hardware=False)


@pytest.mark.parametrize("versioned", [False, True])
def test_update_canonicalizes_embedding_provenance_in_both_configs(tmp_path, versioned):
    base = tmp_path / "config.toml"
    runtime = tmp_path / "config.runtime.toml"
    marker = "[local_ai_hub]\nconfig_schema_version = 1\n\n" if versioned else ""
    base_source = marker + '[models]\nmodel_digest = "sha256:example"\nembedding = "local"\n'
    runtime_source = marker + '[models]\nmodel_revision = "pinned"\n'
    base.write_text(base_source, encoding="utf-8")
    runtime.write_text(runtime_source, encoding="utf-8")

    if versioned:
        with pytest.raises(ConfigError, match=r"models\.model_digest.*retired"):
            load_config(base, probe_hardware=False)

    update = run_config_migrations(base)
    assert update["status"] == "migrated"
    assert [Path(path).read_text(encoding="utf-8") for path in update["backups"]] == [base_source, runtime_source]
    models = load_config(base, probe_hardware=False)["models"]
    assert models["embedding"] == "local"
    assert models["embedding_digest"] == "sha256:example"
    assert models["embedding_revision"] == "pinned"
    assert "model_digest" not in models and "model_revision" not in models
    assert run_config_migrations(base)["status"] == "current"


def test_update_refuses_conflicting_embedding_provenance(tmp_path):
    path = tmp_path / "config.toml"
    source = (
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[models]\nmodel_revision = "old"\nembedding_revision = "current"\n'
    )
    path.write_text(source, encoding="utf-8")

    with pytest.raises(ConfigMigrationError, match="conflicting embedding provenance"):
        run_config_migrations(path)

    assert path.read_text(encoding="utf-8") == source


def test_update_preflights_runtime_override_before_rewriting_base(tmp_path):
    base = tmp_path / "config.toml"
    runtime = tmp_path / "config.runtime.toml"
    marker = "[local_ai_hub]\nconfig_schema_version = 1\n"
    base_source = marker + '[models]\nmodel_revision = "old"\n'
    runtime_source = marker + '[models]\nmodel_digest = "old"\nembedding_digest = "current"\n'
    base.write_text(base_source, encoding="utf-8")
    runtime.write_text(runtime_source, encoding="utf-8")

    with pytest.raises(ConfigMigrationError, match="conflicting embedding provenance") as failure:
        run_config_migrations(base)

    assert base.read_text(encoding="utf-8") == base_source
    assert runtime.read_text(encoding="utf-8") == runtime_source
    assert failure.value.backups == []


@pytest.mark.parametrize(("base_settings", "runtime_settings", "base_enabled", "effective"), [
    ("[coordination]\nenabled = false\n", "[coord]\nenabled = true\n", False, True),
    ("[coord]\nenabled = false\n", "[coordination]\nenabled = true\n", False, False),
    ("[coord]\nenabled = true\n", "[coordination]\nenabled = false\n", True, True),
    ("[features]\ncoord = false\n", "[coordination]\nenabled = true\n", False, False),
    ("[features]\ncoord = false\n[coord]\nenabled = true\n",
     "[features]\ncoord = true\n[coordination]\nenabled = false\n", False, True),
])
def test_update_preserves_coordination_in_base_and_effective_config(
    tmp_path, base_settings, runtime_settings, base_enabled, effective,
):
    base = tmp_path / "config.toml"
    runtime = tmp_path / "config.runtime.toml"
    marker = "[local_ai_hub]\nconfig_schema_version = 1\n"
    base_source, runtime_source = marker + base_settings, marker + runtime_settings
    base.write_text(base_source, encoding="utf-8")
    runtime.write_text(runtime_source, encoding="utf-8")

    with pytest.raises(ConfigError, match="coord.*retired"):
        load_config(base, probe_hardware=False)

    update = run_config_migrations(base)

    assert update["status"] == "migrated"
    changed_originals = [
        source for path, source in ((base, base_source), (runtime, runtime_source))
        if path.read_text(encoding="utf-8") != source
    ]
    assert [Path(path).read_text(encoding="utf-8") for path in update["backups"]] == changed_originals
    merged = load_config(base, probe_hardware=False)
    assert merged["features"]["coord"] is effective
    assert "coord" not in merged and "coordination" not in merged
    assert run_config_migrations(base)["status"] == "current"
    runtime.unlink()
    assert load_config(base, probe_hardware=False)["features"]["coord"] is base_enabled


def test_update_resumes_after_writing_coordination_override(tmp_path, monkeypatch):
    from tools import config_migrations

    base = tmp_path / "config.toml"
    runtime = tmp_path / "config.runtime.toml"
    marker = "[local_ai_hub]\nconfig_schema_version = 1\n"
    base.write_text(marker + "[coord]\nenabled = false\n", encoding="utf-8")
    runtime_source = marker + "[coord]\nenabled = true\n"
    runtime.write_text(runtime_source, encoding="utf-8")
    write = config_migrations._write_config_migration

    def interrupt_before_base(path, rewrite, backup):
        if path == base:
            raise ConfigMigrationError("update interrupted before replacing base")
        return write(path, rewrite, backup)

    with monkeypatch.context() as patch:
        patch.setattr(config_migrations, "_write_config_migration", interrupt_before_base)
        with pytest.raises(ConfigMigrationError, match="update interrupted") as failure:
            run_config_migrations(base)

    assert [path.read_text(encoding="utf-8") for path in failure.value.backups] == [runtime_source]
    assert run_config_migrations(base)["status"] == "migrated"
    assert load_config(base, probe_hardware=False)["features"]["coord"] is True
    runtime.unlink()
    assert load_config(base, probe_hardware=False)["features"]["coord"] is False


def test_update_retains_only_the_original_backup_when_replace_is_denied(tmp_path, monkeypatch):
    from tools import config_migrations

    config = tmp_path / "config.toml"
    source = "[local_ai_hub]\nconfig_schema_version = 1\n[coord]\nenabled = false\n"
    config.write_text(source, encoding="utf-8")

    def deny_replace(_source, _destination):
        raise PermissionError("replacement denied")

    with monkeypatch.context() as patch:
        patch.setattr(config_migrations.os, "replace", deny_replace)
        with pytest.raises(ConfigMigrationError, match="replacement denied") as failure:
            run_config_migrations(config)

    backup, = failure.value.backups
    assert backup.read_text(encoding="utf-8") == config.read_text(encoding="utf-8") == source
    assert set(tmp_path.iterdir()) == {config, backup}


def test_default_configs_do_not_reintroduce_retired_dashboard_feature():
    root = Path(__file__).resolve().parents[1]
    for path in (
        root / "defaults.toml",
        root / "src/local_ai_hub/defaults.toml",
        root / "config.toml.example",
    ):
        config = tomllib.loads(path.read_text(encoding="utf-8"))
        assert "dashboard" not in config["features"]
        assert "dashboard_enabled" not in config.get("monitoring", {})


def test_config_migration_maps_nested_trace_table_and_respects_explicit_storage_limits(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[telemetry]\nmode = \"off\"\nmax_bytes = 2048\n\n"
        "[observability.debug_traces]\nenabled = true\nmax_bytes = 8192\nmax_sessions = 22\n",
        encoding="utf-8",
    )

    run_config_migrations(path)

    migrated = tomllib.loads(path.read_text(encoding="utf-8"))
    assert migrated["telemetry"]["mode"] == "full"
    assert migrated["telemetry"]["max_bytes"] == 2048
    assert "max_sessions" not in migrated["telemetry"]
    assert "debug_traces" not in migrated.get("observability", {})


@pytest.mark.parametrize("source", [
    "[debug_traces]\nenabled = true\nunknown_limit = 1\n",
    "[local_ai_hub]\nconfig_schema_version = 2\n",
    "[local_ai_hub]\nconfig_schema_version = 1\n[debug_traces]\nenabled = true\n",
])
def test_config_migration_fails_closed_without_changing_ambiguous_or_future_config(tmp_path, source):
    path = tmp_path / "config.toml"
    path.write_text(source, encoding="utf-8")

    with pytest.raises(ConfigMigrationError):
        run_config_migrations(path)

    assert path.read_text(encoding="utf-8") == source


def test_current_unversioned_config_is_stamped_with_schema_version(tmp_path):
    path = tmp_path / "config.toml"
    original = '[telemetry]\nmode = "minimal"\n'
    path.write_text(original, encoding="utf-8")

    result = run_config_migrations(path)

    assert result["status"] == "migrated"
    backup, = result["backups"]
    assert Path(backup).read_text(encoding="utf-8") == original
    assert tomllib.loads(path.read_text(encoding="utf-8"))["local_ai_hub"]["config_schema_version"] == 1


def test_config_migration_converts_runtime_override_alongside_base_config(tmp_path):
    path = tmp_path / "config.toml"
    runtime = tmp_path / "config.runtime.toml"
    path.write_text('[server]\nstate_dir = "state"\n', encoding="utf-8")
    runtime.write_text('[debug_traces]\nenabled = true\n', encoding="utf-8")

    result = run_config_migrations(path)

    assert result["status"] == "migrated"
    assert len(result["backups"]) == 2
    assert all(Path(backup).exists() for backup in result["backups"])
    migrated = tomllib.loads(runtime.read_text(encoding="utf-8"))
    assert migrated["telemetry"]["mode"] == "full"
    assert "debug_traces" not in migrated


def test_setup_does_not_migrate_legacy_config_for_fresh_install(tmp_path):
    from tools.setup import select_config_source

    path = tmp_path / "config.toml"
    install = tmp_path / "installed-hub"
    path.write_text(
        f'[setup]\ninstall_dir = "{install.as_posix()}"\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        '[debug_traces]\nenabled = true\n',
        encoding="utf-8",
    )

    original = path.read_text(encoding="utf-8")

    with pytest.raises(ConfigError, match="config_schema_version.*updater"):
        select_config_source(path)

    assert path.read_text(encoding="utf-8") == original
    assert not list(tmp_path.glob("config.toml.backup-config-v0-*"))


def test_setup_does_not_treat_a_config_file_as_an_existing_install(tmp_path):
    from tools import setup

    path = tmp_path / "config.toml"
    install = tmp_path / "installed-hub"
    install.mkdir()
    (install / "config.toml").write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n[setup]\ninstall_dir = "{install.as_posix()}"\n',
        encoding="utf-8",
    )
    path.write_text(
        f'[setup]\ninstall_dir = "{install.as_posix()}"\n'
        '[debug_traces]\nenabled = true\n',
        encoding="utf-8",
    )
    original = path.read_text(encoding="utf-8")

    with pytest.raises(ConfigError, match="config_schema_version.*updater"):
        setup.select_config_source(path)

    assert path.read_text(encoding="utf-8") == original
    assert not list(tmp_path.glob("config.toml.backup-config-v0-*"))


def test_setup_config_source_migrates_only_for_an_existing_install(tmp_path):
    from tools.setup import select_config_source

    path = tmp_path / "config.toml"
    install = tmp_path / "installed-hub"
    install.mkdir()
    (install / "config.toml").write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n[setup]\ninstall_dir = "{install.as_posix()}"\n',
        encoding="utf-8",
    )
    (install / "tools").mkdir()
    (install / "tools" / "service.py").write_text("# existing Hub entrypoint\n", encoding="utf-8")
    path.write_text(
        f'[setup]\ninstall_dir = "{install.as_posix()}"\n'
        f'[server]\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        '[debug_traces]\nenabled = true\n',
        encoding="utf-8",
    )

    original = path.read_bytes()
    source, config, resolved_install = select_config_source(path)

    assert source == path
    assert resolved_install == install
    assert config["telemetry"]["mode"] == "full"
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("config.toml.backup-config-v0-*"))


def test_setup_does_not_migrate_when_install_target_config_is_invalid(tmp_path, monkeypatch):
    from tools import setup

    path = tmp_path / "config.toml"
    install = tmp_path / "installed-hub"
    install.mkdir()
    (install / "config.toml").write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n[setup]\ninstall_dir = "{install.as_posix()}"\n',
        encoding="utf-8",
    )
    path.write_text('setup = "invalid"\n[debug_traces]\nenabled = true\n', encoding="utf-8")
    original = path.read_text(encoding="utf-8")
    monkeypatch.setattr(setup, "expand", lambda _value: install)

    with pytest.raises(ValueError, match="setup.*table"):
        setup.select_config_source(path)

    assert path.read_text(encoding="utf-8") == original
    assert not list(tmp_path.glob("config.toml.backup-config-v0-*"))


def test_managed_updater_previews_migration_without_changing_live_config(tmp_path):
    from tools.update_install import configured_state

    install = tmp_path / "installed-hub"
    install.mkdir()
    config = install / "config.toml"
    state = tmp_path / "state"
    config.write_text(
        f'[setup]\ninstall_dir = "{install.as_posix()}"\n'
        f'[server]\nstate_dir = "{state.as_posix()}"\n'
        '[observability.debug_traces]\nenabled = true\n',
        encoding="utf-8",
    )

    original = config.read_bytes()
    assert configured_state(install) == state
    assert config.read_bytes() == original
    assert not list(install.glob("*.backup-config-*"))


def test_runtime_rejects_retired_config_table_in_current_schema(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n[debug_traces]\nenabled = true\n', encoding="utf-8"
    )

    with pytest.raises(ConfigError, match="is retired"):
        load_config(path, probe_hardware=False)


@pytest.mark.parametrize("unversioned_file", ["config.toml", "config.runtime.toml"])
def test_runtime_rejects_unmigrated_config_sources(tmp_path, unversioned_file):
    path = tmp_path / "config.toml"
    path.write_text('[local_ai_hub]\nconfig_schema_version = 1\n[server]\nport = 11435\n', encoding="utf-8")
    if unversioned_file == "config.toml":
        path.write_text('[server]\nport = 11435\n', encoding="utf-8")
    else:
        path.with_name("config.runtime.toml").write_text('[hardware]\nprofile = "cpu"\n', encoding="utf-8")

    with pytest.raises(ConfigError, match="config_schema_version.*updater"):
        load_config(path, probe_hardware=False)

    migrated = run_config_migrations(path)
    assert migrated["status"] == "migrated"
    assert load_config(path, probe_hardware=False)["server"]["port"] == 11435
