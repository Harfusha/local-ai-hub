import hashlib

from local_ai_hub import project_config


def test_committed_project_config_reports_directory_sync_failure(monkeypatch, tmp_path):
    def fail_directory_sync(root):
        raise OSError("directory sync unavailable")

    monkeypatch.setattr(project_config, "_sync_project_config_directory", fail_directory_sync)
    result = project_config.patch_project_config(
        tmp_path, expected_revision="missing", patch={"model_profile": "high"}
    )
    data = (tmp_path / ".local-ai.toml").read_bytes()
    assert result["success"] is True
    assert result["changed"] is True
    assert result["revision"] == hashlib.sha256(data).hexdigest()
    assert result["durability_warning"] == "directory_sync_failed"
    assert project_config.resolve_project_config(tmp_path).settings.model_profile == "high"
