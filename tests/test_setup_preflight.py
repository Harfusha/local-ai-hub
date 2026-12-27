from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import setup_wizard
from tools.setup_preflight import expand_directory, validate_install_paths


def test_in_place_install_preserves_reserved_state_boundaries(tmp_path):
    source = tmp_path / "hub"
    validate_install_paths(source, source / "state", source_root=source)
    with pytest.raises(ValueError):
        validate_install_paths(source, source / "src" / "state", source_root=source)
    with pytest.raises(ValueError):
        validate_install_paths(source / "nested", source / "state", source_root=source)


@pytest.fixture
def locations(tmp_path, monkeypatch):
    home = tmp_path / "home"
    source = tmp_path / "source"
    home.mkdir()
    source.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    return home, source, home / "hub"


@pytest.mark.parametrize("state_name", ["state", "custom-data"])
def test_valid_managed_layout(locations, state_name):
    _home, source, install = locations
    validate_install_paths(install, install / state_name, source_root=source)
    assert not install.exists()


def test_separate_data_disk_is_supported(locations, tmp_path):
    _home, source, install = locations
    validate_install_paths(install, tmp_path / "data-disk" / "hub-state", source_root=source)


@pytest.mark.parametrize("reserved", ["src", "tools", "plugins", "desktop", "browser_bridge", "docs", ".venv", "tool-envs", "models", "config.toml"])
def test_state_cannot_overlap_replaceable_payload(locations, reserved):
    _home, source, install = locations
    with pytest.raises(ValueError, match="overlaps managed installation files"):
        validate_install_paths(install, install / reserved / "state", source_root=source)
    assert not install.exists()


@pytest.mark.parametrize("kind", ["home", "source", "source-child", "install", "parent"])
def test_state_cannot_replace_user_source_or_installation(locations, kind):
    home, source, install = locations
    state = {"home": home, "source": source, "source-child": source / "state", "install": install, "parent": home.parent}[kind]
    with pytest.raises(ValueError):
        validate_install_paths(install, state, source_root=source)


def test_existing_file_in_path_is_rejected_before_creating_directories(locations):
    _home, source, install = locations
    install.write_text("user-owned file")
    with pytest.raises(ValueError, match="file in its path"):
        validate_install_paths(install / "nested", install.parent / "state", source_root=source)
    assert install.read_text() == "user-owned file"


def test_expansion_does_not_hide_symlink_ancestors(locations, tmp_path):
    _home, source, install = locations
    external = tmp_path / "external"
    external.mkdir()
    try:
        install.symlink_to(external, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation not available")
    expanded = expand_directory(str(install / "state"))
    assert expanded == install / "state"
    with pytest.raises(ValueError, match="symlink or junction"):
        validate_install_paths(install, expanded, source_root=source)
    assert list(external.iterdir()) == []


@pytest.mark.parametrize("value", ["", "  ", "bad\x00path", None, 123])
def test_invalid_directory_never_becomes_the_source_checkout(value):
    with pytest.raises(ValueError):
        expand_directory(value)


def test_repair_does_not_replace_current_policy_with_older_saved_defaults():
    config = {"hardware": {"profile": "auto"}, "_hardware": {"profile": "high"},
              "models": {"allow_hf_downloads": False}, "agents": {"codex": False}}
    saved = {"profile": "max", "download_hf_models": True, "agent_codex": True,
             "profiling": True, "agent_claude_hooks": False}
    choices = setup_wizard.remembered_choices(config, saved, preserve_config=True)
    assert choices["profile"] == "auto"
    assert choices["download_hf_models"] is False
    assert choices["agent_codex"] is False
    assert choices["profiling"] is True
    assert choices["agent_claude_hooks"] is False
    assert setup_wizard.remembered_choices(config, saved, preserve_config=False)["profile"] == "max"


def test_explicit_profile_and_transient_skip_have_distinct_persistence(tmp_path, monkeypatch):
    monkeypatch.setattr(setup_wizard, "load_preferences", lambda: {})
    args = SimpleNamespace(
        profile="cpu", config=None, interactive=None, non_interactive=True,
        full_reinstall=False, setup_choices=None,
        **dict.fromkeys(("skip_model_pull", "skip_tools", "skip_token_economy", "skip_agent_config",
                         "skip_companion_skills", "skip_laya_runtime", "skip_ast_index",
                         "skip_performance", "skip_profiling")), skip_service=True,
    )
    choices = setup_wizard.configure(args, {"setup": {"install_service": True}}, tmp_path, argv=["--profile", "cpu"])
    assert choices["profile"] == args.persisted_setup_choices["profile"] == "cpu"
    assert choices["service"] is False
    assert args.persisted_setup_choices["service"] is True
