from local_ai_hub.repository_scope import authorized_missing_registration, authorized_repository_root, RepositoryScopeError

import pytest


def test_replaced_directory_is_visible_only_inside_allowed_parent(tmp_path, monkeypatch):
    parent = tmp_path / "allowed"
    parent.mkdir()
    replaced = parent / "project"
    replaced.write_text("unavailable", encoding="utf-8")
    config = {"security": {"allowed_roots": [str(parent)]}}
    assert authorized_missing_registration(config, str(replaced)) == str(replaced)
    with pytest.raises(RepositoryScopeError):
        authorized_repository_root(config, str(replaced))
    assert authorized_missing_registration({"security": {"allowed_roots": []}}, str(replaced)) is None
    monkeypatch.setattr("local_ai_hub.repository_scope._is_redirecting_link", lambda path: path == replaced)
    assert authorized_missing_registration(config, str(replaced)) is None
