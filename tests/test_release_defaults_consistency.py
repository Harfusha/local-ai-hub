from __future__ import annotations

import tomllib
import ast
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_runtime_version_matches_installable_package_and_release_metadata():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    runtime = ast.parse((ROOT / "src" / "local_ai_hub" / "__init__.py").read_text(encoding="utf-8"))
    assignment = next(
        node for node in runtime.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "__version__" for target in node.targets)
    )
    release = json.loads((ROOT / "RELEASE.json").read_text(encoding="utf-8"))
    provider_manifests = {
        "antigravity": "plugin.json",
        "claude": ".claude-plugin/plugin.json",
        "codex": "plugin.json",
        "copilot": "plugin.json",
        "cursor": ".cursor-plugin/plugin.json",
        "devin": "plugin.json",
        "gemini": "gemini-extension.json",
    }

    assert ast.literal_eval(assignment.value) == project["project"]["version"]
    assert release["version"] == project["project"]["version"]
    for provider, manifest_path in provider_manifests.items():
        manifest = json.loads(
            (ROOT / "plugins" / provider / "local-ai-hub" / manifest_path).read_text(encoding="utf-8")
        )
        assert manifest["version"] == project["project"]["version"], provider


def test_packaged_defaults_match_repository_defaults_and_enable_concise_local_output():
    repository_defaults = tomllib.loads((ROOT / "defaults.toml").read_text(encoding="utf-8"))
    packaged_defaults = tomllib.loads(
        (ROOT / "src" / "local_ai_hub" / "defaults.toml").read_text(encoding="utf-8")
    )

    assert packaged_defaults == repository_defaults
    assert repository_defaults["token_saving"]["concise_local_output"] is True
    # Background preprocessing is enabled by policy; physical admission and
    # the supported accelerator/CPU fallback decide where each task can run.
    assert repository_defaults["background_gpu"]["enabled"] is True
    assert repository_defaults["background_gpu"]["cpu_fallback_enabled"] is True
    assert repository_defaults["models"]["allow_hf_downloads"] is False
    assert repository_defaults["laya"]["enabled"] is True
    assert repository_defaults["laya"]["idle_unload_seconds"] == 600
    assert "mode" not in repository_defaults["laya"]
    assert repository_defaults["agents"]["antigravity"] is True
    assert repository_defaults["agents"]["opencode_plugin_route"] is True
    retired_models = {"qwen3.5:4b-q4_K_M", "gemma4:12b", "qwen2.5-coder:14b"}
    assert retired_models.isdisjoint(repository_defaults["models"].values())


def test_example_config_shows_active_laya_and_cache_only_checkpoint_downloads():
    example = tomllib.loads((ROOT / "config.toml.example").read_text(encoding="utf-8"))

    assert example["laya"]["enabled"] is True
    assert "mode" not in example["laya"]
    assert example["laya"]["idle_unload_seconds"] == 600
    assert example["models"]["allow_hf_downloads"] is False


def test_mismatched_defaults_stop_before_managed_runtime_or_full_reinstall(tmp_path, monkeypatch):
    from argparse import Namespace
    from tools import setup

    source = tmp_path / "source"
    package = source / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    (source / "defaults.toml").write_bytes(b"[models]\n")
    packaged = package / "defaults.toml"
    packaged.write_bytes(b"[models]\r\n")
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(setup, "install_phase", lambda *_: None)
    messages = []
    monkeypatch.setattr(setup, "log", messages.append)

    def unexpected(*args, **kwargs):
        raise AssertionError("Mismatched defaults must fail before service or payload changes")

    for name in ("perform_full_reinstall", "stop_existing_runtime", "copy_install_tree"):
        monkeypatch.setattr(setup, name, unexpected)
    target = tmp_path / "target"
    for full in (False, True):
        args = Namespace(skip_companion_skills=True, full_reinstall=full)
        assert setup.install_managed_runtime(args, source / "config.toml", {}, target, {}) == 1
        assert "defaults.toml differ" in messages[-1]
    assert not target.exists()
    assert packaged.read_bytes() == b"[models]\r\n"
    packaged.write_bytes(b"[models]\n")
    assert setup._verified_install_defaults(source) == b"[models]\n"


def test_matching_defaults_replaced_after_preflight_are_rejected(tmp_path):
    import pytest
    from tools import setup

    paths = (tmp_path / "defaults.toml", tmp_path / "src" / "local_ai_hub" / "defaults.toml")
    paths[1].parent.mkdir(parents=True)
    for path in paths:
        path.write_bytes(b"[models]\n")
    reviewed = setup._verified_install_defaults(tmp_path)
    for path in paths:
        path.write_bytes(b"[models]\n# changed\n")
    with pytest.raises(ValueError, match="changed after setup preflight"):
        setup._verified_install_defaults(tmp_path, expected=reviewed)


def test_managed_agent_generation_preserves_reviewed_defaults_after_start(tmp_path, monkeypatch):
    import pytest
    from tools import setup

    source = tmp_path / "source"
    source.mkdir()
    (source / "defaults.toml").write_bytes(b"[models]\n# changed in checkout\n")
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    install = tmp_path / "install"
    packaged = install / "src" / "local_ai_hub" / "defaults.toml"
    packaged.parent.mkdir(parents=True)
    reviewed = b"[models]\n"
    canonical = install / "defaults.toml"
    for path in (canonical, packaged):
        path.write_bytes(reviewed)

    calls = []
    monkeypatch.setattr(setup, "_write_current_generated", lambda *args, **kwargs: calls.append(True))
    args = (install, tmp_path / "python", None, {"agents": {"codex": False}})
    setup.write_generated_agent_manifests(*args, reviewed_defaults=reviewed, verified_portable_root=source)
    assert calls == [True]
    assert canonical.read_bytes() == packaged.read_bytes() == reviewed

    for path in (canonical, packaged):
        path.write_bytes(b"[models]\n# replaced after startup\n")
    monkeypatch.setattr(setup, "build_codex_mcp_entries", lambda *args: {})
    monkeypatch.setattr(setup, "write_install_manifest", lambda *args: None)
    for generate in (setup.write_generated_agent_manifests, setup.configure_agents):
        with pytest.raises(ValueError, match="changed after setup preflight"):
            generate(*args, reviewed_defaults=reviewed)
    assert calls == [True]
    assert packaged.read_bytes() == canonical.read_bytes() == b"[models]\n# replaced after startup\n"


def test_setup_generation_syncs_repository_defaults_into_packaged_copy(tmp_path, monkeypatch):
    from tools import setup

    package_dir = tmp_path / "src" / "local_ai_hub"
    package_dir.mkdir(parents=True)
    repository_defaults = tmp_path / "defaults.toml"
    packaged_defaults = package_dir / "defaults.toml"
    repository_defaults.write_text("[scheduler]\nmax_loaded_models = 1\n", encoding="utf-8")
    packaged_defaults.write_text("[scheduler]\nmax_loaded_models = 2\n", encoding="utf-8")
    monkeypatch.setattr(setup, "SOURCE_ROOT", tmp_path)

    sync = getattr(setup, "sync_packaged_defaults", None)
    assert callable(sync), "setup generation must synchronize packaged defaults"
    assert sync(tmp_path) is True
    assert packaged_defaults.read_bytes() == repository_defaults.read_bytes()
    assert sync(tmp_path) is False
