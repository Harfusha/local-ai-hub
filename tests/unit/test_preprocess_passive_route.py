import time
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_project_page import bounded_live_preprocessing_status
from local_ai_hub.repo_tools import RepositoryTools


def test_bounded_live_status_uses_only_recorded_route(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False}}
    pre = ProjectPreprocessor(config, None, None,
                              SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                              None, RepositoryTools(config))
    calls = []

    def forbidden(*_args, **_kwargs):
        calls.append("forbidden")
        raise AssertionError("bounded status must not probe runtime readiness or routes")

    def recorded():
        calls.append("recorded")
        return "registered_preprocessing_cpu_route_unavailable"

    pre.background_gpu = SimpleNamespace(enabled=False, cpu_fallback_enabled=True,
                                         ready=forbidden, preprocessing_route_error=forbidden,
                                         recorded_preprocessing_route_error=recorded)
    monkeypatch.setattr(pre, "_file_card_enrichment_enabled", lambda: True)
    try:
        now = time.time()
        with closing(pre._connect()) as con:
            con.execute("""INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,
                registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (str(root), "workspace", "running", "files", 0, 0, now, now, now, 0, 0, "test"))
            con.execute("""INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,
                card_json,created_at,accessed_at) VALUES(?,?,?,?,?,?,?)""",
                        ("stub-key", "content-hash", "deterministic-stub", "v1", "{}", now, now))
            con.execute("""INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,
                card_key,updated_at) VALUES(?,?,?,?,?,?,?,?)""",
                        (str(root), "module.py", "content-hash", 10, 0, 1, "stub-key", now))
            con.commit()
        code, result = bounded_live_preprocessing_status(pre, {}, deadline=time.monotonic() + 5)
        assert code == 200
        assert calls == ["recorded"]
        assert result["projects"][0]["pending_stub_cards"] == 1
        assert result["preprocessing_route_error"] == "registered_preprocessing_cpu_route_unavailable"
    finally:
        pre.close()
