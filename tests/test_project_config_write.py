from __future__ import annotations

import hashlib

import pytest

from local_ai_hub.project_config import (
    ProjectConfigError,
    patch_project_config,
    project_config_file_revision,
    resolve_project_config,
)


def test_reset_table_backed_project_setting(tmp_path):
    path = tmp_path / ".local-ai.toml"
    path.write_text(
        '# project\n[file_limits]\nmax_file_size_bytes = 1234\n'
        '[custom_extensions]\ntext = [".abc"]\n',
        encoding="utf-8",
    )
    result = patch_project_config(
        tmp_path, expected_revision=project_config_file_revision(tmp_path),
        patch={"file_limits": None},
    )
    assert result["changed"] is True
    settings = resolve_project_config(tmp_path).settings
    assert settings.max_file_size_bytes is None
    assert settings.text_extensions == (".abc",)
    assert "# project" in path.read_text(encoding="utf-8")


def test_inline_table_patch_preserves_unedited_siblings(tmp_path):
    path = tmp_path / ".local-ai.toml"
    path.write_text('custom_extensions = { text = [".abc"], binary = [".blob"] }\n', encoding="utf-8")
    result = patch_project_config(
        tmp_path, expected_revision=project_config_file_revision(tmp_path),
        patch={"custom_extensions": {"text": [".xyz"]}},
    )
    assert result["changed"] is True
    settings = resolve_project_config(tmp_path).settings
    assert settings.text_extensions == (".xyz",)
    assert settings.binary_extensions == (".blob",)


def test_project_config_patch_preserves_other_fields_and_returns_new_revision(tmp_path):
    path = tmp_path / ".local-ai.toml"
    original = (
        '# project defaults\nmodel_profile = "balanced" # selected locally\n'
        'skip_phases = [] # selected locally\n'
        'entry_points = ["src/main.py"] # entry point note\n'
        'pinned_context = ["docs/start.md"] # pinned note\n'
        'exclude_paths = [\n  # generated paths\n  "build",\n]\n'
        '# explicit verification command\n[commands.test]\n'
        'argv = ["python", "-m", "pytest"]\n'
    )
    path.write_text(original, encoding="utf-8")
    raw = path.read_bytes()

    result = patch_project_config(
        tmp_path,
        expected_revision=hashlib.sha256(raw).hexdigest(),
        patch={
            "model_profile": "high",
            "exclude_paths": ["build"],
            "skip_phases": ["rag"],
            "entry_points": ["src/entry.py"],
            "pinned_context": ["docs/guide.md"],
        },
    )

    assert result["success"] is True
    assert result["revision"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert resolve_project_config(tmp_path).settings.model_profile == "high"
    assert resolve_project_config(tmp_path).settings.skip_phases == ("rag",)
    assert resolve_project_config(tmp_path).settings.entry_points == ("src/entry.py",)
    assert resolve_project_config(tmp_path).settings.pinned_context == ("docs/guide.md",)
    assert resolve_project_config(tmp_path).settings.exclude_paths == ("build",)
    assert resolve_project_config(tmp_path).settings.commands["test"].argv == (
        "python", "-m", "pytest"
    )
    updated = path.read_text(encoding="utf-8")
    assert "# project defaults" in updated
    assert "# selected locally" in updated
    assert "# entry point note" in updated
    assert "# pinned note" in updated
    assert "skip_phases = [\"rag\"]" in updated
    assert "# generated paths" in updated
    assert "# explicit verification command" in updated
    assert 'argv = ["python", "-m", "pytest"]' in updated


def test_project_config_patch_rejects_stale_revision_without_overwrite(tmp_path):
    path = tmp_path / ".local-ai.toml"
    path.write_text('model_profile = "balanced"\n', encoding="utf-8")

    with pytest.raises(ProjectConfigError, match="revision_conflict"):
        patch_project_config(
            tmp_path,
            expected_revision="0" * 64,
            patch={"model_profile": "high"},
        )

    assert path.read_text(encoding="utf-8") == 'model_profile = "balanced"\n'


def test_project_config_patch_updates_safe_nested_settings_and_preserves_comments(tmp_path):
    path = tmp_path / ".local-ai.toml"
    path.write_text(
        '# project note\n'
        '[custom_extensions]\n'
        'text = [".special"] # keep text note\n'
        'binary = [".blob"]\n'
        '[file_limits]\n'
        'max_file_size_bytes = 2048 # keep limit note\n'
        '[commands.test]\n'
        'argv = ["pytest"]\n',
        encoding="utf-8",
    )
    raw = path.read_bytes()

    result = patch_project_config(
        tmp_path,
        expected_revision=hashlib.sha256(raw).hexdigest(),
        patch={
            "custom_extensions": {"text": [".md"], "binary": [".asset"]},
            "file_limits": {"max_file_size_bytes": None},
        },
    )

    assert result["success"] is True
    settings = resolve_project_config(tmp_path).settings
    assert settings.text_extensions == (".md",)
    assert settings.binary_extensions == (".asset",)
    assert settings.max_file_size_bytes is None
    updated = path.read_text(encoding="utf-8")
    assert "# project note" in updated
    assert "# keep text note" in updated
    assert "# keep limit note" in updated
    assert 'argv = ["pytest"]' in updated


def test_project_config_patch_inserts_nested_settings_without_tables(tmp_path):
    path = tmp_path / ".local-ai.toml"
    path.write_text('[commands.test]\nargv = ["pytest"]\n', encoding="utf-8")

    patch_project_config(
        tmp_path,
        expected_revision=hashlib.sha256(path.read_bytes()).hexdigest(),
        patch={
            "custom_extensions": {"text": [".md"], "binary": []},
            "file_limits": {"max_file_size_bytes": 1024},
        },
    )

    settings = resolve_project_config(tmp_path).settings
    assert settings.text_extensions == (".md",)
    assert settings.binary_extensions == ()
    assert settings.max_file_size_bytes == 1024
    assert 'argv = ["pytest"]' in path.read_text(encoding="utf-8")


def test_project_config_patch_updates_inline_nested_settings_and_clears_limit(tmp_path):
    path = tmp_path / ".local-ai.toml"
    path.write_text(
        'custom_extensions = { text = [".special"], binary = [] }\n'
        'file_limits = { max_file_size_bytes = 2048 }\n',
        encoding="utf-8",
    )

    patch_project_config(
        tmp_path,
        expected_revision=hashlib.sha256(path.read_bytes()).hexdigest(),
        patch={
            "custom_extensions": {"text": [".md"], "binary": [".asset"]},
            "file_limits": {"max_file_size_bytes": None},
        },
    )

    settings = resolve_project_config(tmp_path).settings
    assert settings.text_extensions == (".md",)
    assert settings.binary_extensions == (".asset",)
    assert settings.max_file_size_bytes is None


def test_project_config_patch_rejects_executable_fields_and_invalid_settings(tmp_path):
    for patch in (
        {"commands": {"test": ["powershell", "-Command", "..." ]}},
        {"exclude_paths": ["../outside"]},
        {"skip_phases": ["unknown"]},
        {"entry_points": ["../outside.py"]},
        {"pinned_context": ["C:/private.md"]},
        {"pinned_context": ["docs/*.md"]},
    ):
        with pytest.raises(ProjectConfigError):
            patch_project_config(tmp_path, expected_revision="missing", patch=patch)
        assert not (tmp_path / ".local-ai.toml").exists()


def test_project_config_patch_creates_file_only_from_missing_revision(tmp_path):
    result = patch_project_config(
        tmp_path, expected_revision="missing", patch={"model_profile": "max"}
    )

    assert result["success"] is True
    assert resolve_project_config(tmp_path).settings.model_profile == "max"


def test_project_config_patch_inserts_root_setting_before_tables_and_keeps_comments(tmp_path):
    path = tmp_path / ".local-ai.toml"
    original = '# keep this note\n\n[commands.test]\nargv = ["pytest"]\n'
    path.write_text(original, encoding="utf-8")

    patch_project_config(
        tmp_path,
        expected_revision=hashlib.sha256(path.read_bytes()).hexdigest(),
        patch={"model_profile": "high"},
    )

    updated = path.read_text(encoding="utf-8")
    assert updated.startswith('# keep this note\n\nmodel_profile = "high"\n[commands.test]')
    assert 'argv = ["pytest"]' in updated


def test_project_config_empty_file_has_revision_distinct_from_missing(tmp_path):
    path = tmp_path / ".local-ai.toml"
    path.write_bytes(b"")

    with pytest.raises(ProjectConfigError, match="revision_conflict"):
        patch_project_config(
            tmp_path, expected_revision="missing", patch={"model_profile": "high"}
        )


def test_project_config_revision_tracks_exact_local_file_bytes(tmp_path):
    path = tmp_path / ".local-ai.toml"
    assert project_config_file_revision(tmp_path) == "missing"
    path.write_bytes(b"model_profile = \"high\"\r\n")
    assert project_config_file_revision(tmp_path) == hashlib.sha256(path.read_bytes()).hexdigest()
