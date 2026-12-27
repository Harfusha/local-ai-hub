from types import SimpleNamespace
from urllib.parse import urlsplit

from local_ai_hub import client as client_module
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from tests.test_http_route_operation_acceptance import running_http_hub
from tools.desktop_project_pages import desktop_project_pages


def test_desktop_inventory_aggregates_real_http_pages(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    config = {
        "server": {"state_dir": str(tmp_path / "pre-state")},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
    }
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    pre.enabled = True
    monkeypatch.setattr(app, "preprocessor", pre)
    monkeypatch.setattr(app.services, "preprocessor", pre)
    monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {
        "server": {"port": urlsplit(base_url).port},
    })
    client = client_module.HubClient(auto_start=False)
    try:
        roots = [tmp_path / f"project-{index:03}" for index in range(101)]
        for root in roots:
            root.mkdir()
            assert pre.register(str(root))["success"]
        result = desktop_project_pages(client)
        assert {row["root"] for row in result["projects"]} == {str(root) for root in roots}
        assert result["total_projects"] == 101 and result["next_offset"] is None
        summary = result["registered_content_summary"]
        assert summary["scope"] == "all_registered" and summary["registered_projects"] == 101
        assert summary["checkout_candidates"] + summary["metadata_only_projects"] + summary["missing_projects"] + summary["uninspectable_projects"] == 101
        assert summary["content_ready_projects"] is None
        assert result["snapshot_at"] is None
    finally:
        client.close()
        pre.close()
