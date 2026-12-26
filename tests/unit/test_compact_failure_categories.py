import pytest
import sqlite3
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess_status import _CARD_FAILURE_REASONS, fetch_card_failure_reasons
from tools.audit_card_pipeline import _failure_category
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize(("message", "category"), [
    ("compact card expansion failed", "compact_expansion_failed"),
    ("expanded compact card failed schema validation", "card_schema_failed"),
])
def test_new_failure_categories_are_visible_in_status_and_audit(message, category):
    assert _CARD_FAILURE_REASONS[message] == category
    assert _failure_category(message) == category
    assert _failure_category("private source content") == "other_or_unknown"


def test_status_includes_retryable_failures_without_exposing_raw_errors():
    with closing(sqlite3.connect(":memory:")) as con:
        con.executescript("""
            CREATE TABLE file_refs(root,card_key,content_hash,size);
            CREATE TABLE content_cards(card_key,model);
            CREATE TABLE file_card_enrichment(content_hash,model,pipeline_version,status,last_error);
            INSERT INTO content_cards VALUES ('a','deterministic'),('b','deterministic'),('c','deterministic');
            INSERT INTO file_refs VALUES ('root','a','a',10),('root','b','b',10),('root','c','c',10);
            INSERT INTO file_card_enrichment VALUES
                ('a','model','current','failed','compact card expansion failed'),
                ('b','model','current','outcome_unknown','private text'),
                ('c','model','old','terminal_failure','expanded compact card failed schema validation');
        """)
        reasons = fetch_card_failure_reasons(con, ["root"], "model", "current", 100)
    assert reasons == {"root": {"compact_expansion_failed": 1, "outcome_unknown": 1}}


def test_retryable_card_failure_reaches_project_status(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    prep = ProjectPreprocessor(config, SimpleNamespace(), SimpleNamespace(workspace_id=lambda _: "fixture"),
                               SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                               None, RepositoryTools(config))
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        monkeypatch.setattr(prep, "_file_card_enrichment_enabled", lambda: True)
        monkeypatch.setattr(prep, "_configured_preprocessing_model", lambda: "model")
        monkeypatch.setattr(prep, "_file_card_pipeline_version", lambda: "v")
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) "
                        "VALUES ('card','hash','deterministic-stub','fixture','{}',0,0,0)")
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) "
                        "VALUES (?,'file.py','hash',10,1,'card',0)", (str(root.resolve()),))
            con.execute("INSERT INTO file_card_enrichment(content_hash,model,pipeline_version,status,attempts,retry_after,lease_until,last_error,updated_at) "
                        "VALUES ('hash','model','v','failed',1,0,0,'compact card expansion failed',0)")
        prep._invalidate_status_cache()
        project = prep.status(str(root))["projects"][0]
        assert project["failed_file_card_enrichment"] == 1
        assert project["file_card_failure_reasons"] == {"compact_expansion_failed": 1}
    finally:
        prep.close()
