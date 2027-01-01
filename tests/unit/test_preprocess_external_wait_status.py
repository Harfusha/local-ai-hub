import json
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor


@pytest.fixture
def registration(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    prep = ProjectPreprocessor(
        {"server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
         "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}},
        None, SimpleNamespace(workspace_id=lambda _root: "fixture"),
        SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False), None, None,
    )
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        yield prep, str(root)
    finally:
        prep.close()


@pytest.mark.parametrize(("phase", "status", "code", "paused", "expected"), [
    ("serena_optional", "waiting", "external_index_background_deferred", False, True),
    ("files", "waiting", "external_index_background_deferred", False, False),
    ("serena_optional", "running", "external_index_background_deferred", False, False),
    ("serena_optional", "waiting", "operation_timeout", False, False),
    ("serena_optional", "waiting", "external_index_background_deferred", True, False),
])
def test_external_wait_status_projects_only_current_safe_reason(registration, phase, status, code, paused, expected):
    prep, root = registration
    prep._set_project(
        root, status=status, phase=phase, paused=paused,
        last_error="private diagnostic and provider response", retry_after=time.time() + 60,
        stats_json=json.dumps({"last_error_code": code, "last_error_class": "RuntimeError",
                               "last_error_at": time.time()}),
    )
    project = prep.status(root=root)["projects"][0]
    message = "Serena indexing deferred by background scheduler"
    for field in ("waiting_reason", "active_detail"):
        if expected:
            assert project[field] == message
        else:
            assert message not in project[field]
        if paused:
            assert "paus" in project[field].lower()
    assert "private diagnostic" not in str(project)
    assert "provider response" not in str(project)


@pytest.mark.parametrize("done", [1, 2056])
@pytest.mark.parametrize("phase", ["hash", "code_index", "deterministic", "lexical", "rag", "files"])
def test_public_phase_keeps_partial_counts_between_endpoints(registration, monkeypatch, phase, done):
    from local_ai_hub import preprocess_status as status

    prep, root = registration
    prep._set_project(root, status="running", phase=phase)
    monkeypatch.setattr(status, "fetch_file_and_external_counts", lambda **kw: (
        {root: (2057, done, done, done)}, {}, {}, {}, {}, {},
    ))
    monkeypatch.setattr(status, "fetch_derived_index_counts", lambda *a, **kw: ({root: done}, {}, {}))
    monkeypatch.setattr(status, "_index_file_count_snapshot", lambda *a: ({root: done}, True))
    project = prep.status(root=root)["projects"][0]
    assert project["phase_progress_measured"] is True
    assert project["phase_progress_pct"] == pytest.approx(100 * done / 2057)
    assert project["phase_progress_counts"]["completed"] == done
    assert ("<0.1%" if done == 1 else ">99.9%") in project["active_detail"]


def test_completion_does_not_assert_watcher_or_freshness(registration):
    prep, root = registration
    prep._set_project(root, status="complete", phase="complete")
    project = prep.status(root=root)["projects"][0]
    assert project["status"] == "complete"
    assert project["active_detail"] == project["waiting_reason"] == "Index complete"
