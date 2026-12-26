import pytest

from local_ai_hub import registered_plan_catalog as catalog
from local_ai_hub.registered_project_snapshot import RegisteredProjectRow, RegisteredProjectSnapshot


@pytest.mark.parametrize("plan_offset", [0, 1])
def test_deferred_first_root_does_not_return_same_cursor(tmp_path, monkeypatch, plan_offset):
    revision = "a" * 64
    snapshot = RegisteredProjectSnapshot(1, (RegisteredProjectRow(str(tmp_path), 1.0),), True, revision)
    monkeypatch.setattr(catalog, "registered_project_roots", lambda *a, **k: snapshot)
    monkeypatch.setattr(catalog, "authorized_repository_root", lambda _config, root: root)
    monkeypatch.setattr(catalog, "_root_catalog", lambda *a, **k: ({
        "state": "unknown", "partial": True, "budget_deferred": True,
    }, 0))
    status, result = catalog.build_plan_catalog(
        {}, object(), registry_revision=revision if plan_offset else None,
        plan_offset=plan_offset, plan_revision=revision if plan_offset else None,
    )
    assert status == 503
    assert result["error_code"] == "catalog_observation_unavailable"


def test_deferred_later_root_returns_advanced_cursor(tmp_path, monkeypatch):
    roots = (str(tmp_path / "a"), str(tmp_path / "b"))
    snapshot = RegisteredProjectSnapshot(2, tuple(RegisteredProjectRow(root, 1.0) for root in roots), True, "a" * 64)
    monkeypatch.setattr(catalog, "registered_project_roots", lambda *a, **k: snapshot)
    monkeypatch.setattr(catalog, "authorized_repository_root", lambda _config, root: root)
    rows = iter([({"state": "loaded", "partial": False}, 1),
                 ({"state": "unknown", "partial": True, "budget_deferred": True}, 0)])
    monkeypatch.setattr(catalog, "_root_catalog", lambda *a, **k: next(rows))
    status, result = catalog.build_plan_catalog({}, object())
    assert status == 200 and result["next_root_offset"] == 1
