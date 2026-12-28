import pytest

from local_ai_hub import project_config


def test_changed_config_is_rejected_without_caching_defaults(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    config = root / ".local-ai.toml"
    config.write_text("# original policy\n", encoding="utf-8")
    resolve = project_config._resolve_project_config

    def change_during_resolution(*args, **kwargs):
        result = resolve(*args, **kwargs)
        config.write_text("# changed policy with different size\n", encoding="utf-8")
        return result

    monkeypatch.setattr(project_config, "_resolve_project_config", change_during_resolution)
    with pytest.raises(project_config.ProjectConfigError, match="config_changed"):
        project_config.resolve_project_context(root, state)
    monkeypatch.setattr(project_config, "_resolve_project_config", resolve)
    context = project_config.resolve_project_context(root, state)
    assert context.config_is_current()


def test_patch_rejects_external_change_before_publish(tmp_path, monkeypatch):
    config = tmp_path / ".local-ai.toml"
    config.write_text('model_profile = "low"\n', encoding="utf-8")
    revision = project_config.project_config_file_revision(tmp_path)
    fsync = project_config.os.fsync
    changed = False

    def change_during_flush(fd):
        nonlocal changed
        fsync(fd)
        if not changed:
            changed = True
            config.write_text('model_profile = "max"\n', encoding="utf-8")

    monkeypatch.setattr(project_config.os, "fsync", change_during_flush)
    with pytest.raises(project_config.ProjectConfigError, match="revision_conflict"):
        project_config.patch_project_config(
            tmp_path, expected_revision=revision, patch={"model_profile": "high"},
        )
    assert config.read_text(encoding="utf-8") == 'model_profile = "max"\n'
    assert not list(tmp_path.glob(".local-ai.toml.*"))


def test_context_http_reports_changed_project_policy(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import http_post_context, http_server, state_paths

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}, debug_traces=None))
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path)

    def unstable(*args, **kwargs):
        raise project_config.ProjectConfigError("config_changed")

    monkeypatch.setattr(project_config, "resolve_project_context", unstable)
    responses = []
    handler = SimpleNamespace(
        _context_retrieval_mode=lambda payload: "adaptive",
        _send=lambda status, body: responses.append((status, body)),
    )
    http_post_context.handle_context_pack(handler, "/api/context-pack", {
        "root": str(tmp_path), "query": "test", "exclude_paths": [],
    })
    assert responses[0][0] == 409
    assert responses[0][1]["project_config_error"] == "config_changed"


def test_affected_tests_rejects_unstable_policy(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import service_affected_tests

    monkeypatch.setattr(service_affected_tests, "configured_state_dir", lambda config: tmp_path)

    def unstable(*args, **kwargs):
        raise project_config.ProjectConfigError("config_changed")

    monkeypatch.setattr(service_affected_tests, "resolve_project_context", unstable)
    result = service_affected_tests.affected_tests(SimpleNamespace(config={}), str(tmp_path))
    assert result["success"] is False
    assert result["project_config_error"] == "config_changed"
