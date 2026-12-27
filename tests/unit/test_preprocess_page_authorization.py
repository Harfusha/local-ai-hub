from types import SimpleNamespace

from local_ai_hub import preprocess_status
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_project_page import preprocessing_projects_page, public_preprocess_status
from local_ai_hub.repo_tools import RepositoryTools


def test_project_page_projects_only_authorized_registrations(tmp_path, monkeypatch):
    allowed = tmp_path / "allowed"
    denied = tmp_path / "denied"
    allowed.mkdir()
    denied.mkdir()
    visible, missing, hidden = allowed / "visible", allowed / "missing", denied / "hidden"
    for root in (visible, missing, hidden):
        root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                                "require_project_markers": False, "reject_temp_projects": False}}
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    pre.enabled = True
    try:
        for root in (visible, missing, hidden):
            assert pre.register(str(root))["success"]
        missing.rmdir()
        projected = []
        original = preprocess_status._derive_preprocess_status

        def derive(*args, **kwargs):
            projected.extend(kwargs.get("selected_roots") or ())
            return original(*args, **kwargs)

        monkeypatch.setattr(preprocess_status, "_derive_preprocess_status", derive)
        scope = {"security": {"allowed_roots": [str(allowed)]}}
        status, first = preprocessing_projects_page(pre, config=scope, offset=0, limit=1, revision=None)
        assert status == 200 and first["total_projects"] == first["registered_count"] == 2
        status, second = preprocessing_projects_page(pre, config=scope, offset=1, limit=1,
                                                      revision=first["inventory_revision"])
        assert status == 200 and second["next_offset"] is None
        assert set(projected) == {str(visible), str(missing)}
        assert str(hidden) not in str(first) + str(second)
        status, denied = public_preprocess_status(pre, scope, str(hidden))
        assert status == 403 and denied["error_code"] == "root_not_allowed"
        status, missing_status = public_preprocess_status(pre, scope, str(missing))
        assert status == 200 and missing_status["projects"][0]["root"] == str(missing)
        status, all_status = public_preprocess_status(pre, scope)
        assert status == 200 and str(hidden) not in str(all_status)
        status, _ = preprocessing_projects_page(pre, config={"security": {"allowed_roots": []}},
                                               offset=1, limit=1, revision=first["inventory_revision"])
        assert status == 409
    finally:
        pre.close()
