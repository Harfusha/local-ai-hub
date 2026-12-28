import pytest

from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
from local_ai_hub.repo_plan.workspace import DEFAULT_README_CONTENT, RepoPlanWorkspace


def test_workspace_init_rejects_invalid_or_changed_configuration_before_writing(tmp_path):
    workspace = RepoPlanWorkspace(tmp_path)
    config = tmp_path / ".local-ai.toml"
    config.write_text("[broken", encoding="utf-8")
    with pytest.raises(RepoPlanValidationError, match="configuration unavailable"):
        workspace.init_workspace()
    assert not (tmp_path / ".local-ai-hub").exists()
    config.write_text('model_profile = "high"\n', encoding="utf-8")
    with pytest.raises(RepoPlanValidationError, match="configuration changed"):
        workspace.init_workspace()
    assert not (tmp_path / ".local-ai-hub").exists()
    assert RepoPlanWorkspace(tmp_path).init_workspace()["success"] is True


def test_workspace_init_rejects_nonregular_readme(tmp_path):
    directory = tmp_path / ".local-ai-hub"
    (directory / "README.md").mkdir(parents=True)
    with pytest.raises(RepoPlanValidationError, match="regular file"):
        RepoPlanWorkspace(tmp_path).init_workspace(force=True)
    assert (directory / "README.md").is_dir()
    assert not (directory / "project.json").exists()


def test_workspace_init_rejects_redirected_readme(tmp_path, monkeypatch):
    directory = tmp_path / ".local-ai-hub"
    directory.mkdir()
    readme = directory / "README.md"
    victim = tmp_path / "other.md"
    victim.write_text("preserved", encoding="utf-8")
    try:
        readme.symlink_to(victim)
    except OSError:
        # Exercise the rejection branch even on Windows without symlink privileges.
        original = type(readme).is_symlink
        monkeypatch.setattr(type(readme), "is_symlink", lambda path: path == readme or original(path))
    with pytest.raises(RepoPlanValidationError, match="link or junction"):
        RepoPlanWorkspace(tmp_path).init_workspace(force=True)
    assert victim.read_text(encoding="utf-8") == "preserved"


def test_workspace_reinitialization_preserves_identity_and_readme(tmp_path):
    workspace = RepoPlanWorkspace(tmp_path)
    workspace.init_workspace()
    directory = tmp_path / ".local-ai-hub"
    manifest = (directory / "project.json").read_bytes()
    assert (directory / "README.md").read_text(encoding="utf-8") == DEFAULT_README_CONTENT
    (directory / "README.md").write_text("custom", encoding="utf-8")
    RepoPlanWorkspace(tmp_path).init_workspace()
    assert (directory / "project.json").read_bytes() == manifest
    assert (directory / "README.md").read_text(encoding="utf-8") == "custom"
