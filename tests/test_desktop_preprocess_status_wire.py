"""Verify preprocessing evidence survives HTTP and the desktop bridge."""

from contextlib import closing
from pathlib import Path
import time
from urllib.parse import urlsplit

from local_ai_hub.client import HubClient
from tools.desktop import HubControl
from tests.test_http_route_operation_acceptance import running_http_hub


def test_project_failure_evidence_reaches_desktop(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    root = tmp_path / "project"
    root.mkdir()
    prep = app.preprocessor
    prep.enabled = True
    monkeypatch.setattr(prep, "_is_ephemeral_root", lambda _: False)
    (root / "pyproject.toml").write_text("[project]\nname = 'fixture'\n", encoding="utf-8")
    registration = prep.register(str(root))
    assert registration["success"] and not registration.get("ignored")
    monkeypatch.setattr(prep, "_file_card_enrichment_enabled", lambda: True)
    monkeypatch.setattr(prep, "_configured_preprocessing_model", lambda: "model")
    monkeypatch.setattr(prep, "_file_card_pipeline_version", lambda: "v")
    with closing(prep._connect()) as con, con:
        con.execute("INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) "
                    "VALUES ('card','hash','deterministic-stub','fixture','{}',0,0,0)")
        con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) "
                    "VALUES (?,'file.py','hash',10,1,'card',0)", (str(root.resolve()),))
        con.execute("INSERT INTO file_card_enrichment(content_hash,model,pipeline_version,status,attempts,retry_after,lease_until,last_error,updated_at) "
                    "VALUES ('hash','model','v','outcome_unknown',1,0,0,'private error',0)")
    prep._invalidate_status_cache()

    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    endpoint = urlsplit(base_url)
    client.base_url = base_url
    client._http_host = endpoint.hostname
    client._http_port = endpoint.port
    control = HubControl()
    monkeypatch.setattr(control, "_client", lambda: client)
    result = control.read("Project and diagnostics archives", str(root))
    assert result["projects"], result
    project = next(item for item in result["projects"] if Path(item["root"]) == root.resolve())
    assert project["file_card_failure_reasons"] == {"outcome_unknown": 1}
    assert project["recovery_action"] == "inspect_unknown_outcome"
    assert "private error" not in repr(project)
    assert result["desktop_project_scope"]["resolved_root"] == str(root.resolve())

    # Project status is projected from the same real store through HTTP and
    # the desktop bridge. Seed measured work, then a waiting state.
    with closing(prep._connect()) as con, con:
        con.execute("UPDATE projects SET status='running',phase='hash',paused=0,last_error=NULL WHERE root=?",
                    (str(root.resolve()),))
        con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,needs_hash,updated_at) "
                    "VALUES (?,'pending.py','',10,1,1,0)", (str(root.resolve()),))
    now = time.monotonic()
    prep._speed_tracker[str(root.resolve())] = ("hash", [(now - 1.0, 1), (now - 0.1, 1)])
    prep._invalidate_status_cache()
    result = control.read("Project and diagnostics archives", str(root))
    project = next(item for item in result["projects"] if Path(item["root"]) == root.resolve())
    assert project["phase"] == "hash" and project["phase_progress_measured"] is True
    assert project["phase_progress_counts"] == {
        "completed": 1, "total": 2, "unit": "files", "scope": "registered_files", "basis": "hashed",
    }
    assert project["speed_str"].endswith("files/s") and project["eta_str"].startswith("~")
    with closing(prep._connect()) as con, con:
        con.execute("UPDATE projects SET status='waiting',phase='hash',retry_after=? WHERE root=?",
                    (time.time() + 120, str(root.resolve())))
    prep._invalidate_status_cache()
    result = control.read("Project and diagnostics archives", str(root))
    project = next(item for item in result["projects"] if Path(item["root"]) == root.resolve())
    assert project["waiting"] is True and project["eta_str"] == "—"

    # A failed purge must remain actionable through the desktop HTTP bridge.
    monkeypatch.setattr(prep, "_purge_project_secondary_indexes", lambda *_args: False)
    assert not prep.unregister(str(root), purge_data=True)["success"]
    result = control.read("Project and diagnostics archives", str(root))
    project = next(item for item in result["projects"] if Path(item["root"]) == root.resolve())
    assert project["status"] == "error"
    assert project["error_code"] == "project_cleanup_pending"
    assert project["recovery_action"] == "inspect_cleanup_pending"
    client.close()
