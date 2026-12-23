import json
import sqlite3
from contextlib import closing

from local_ai_hub.business_logic_commands import business_logic_command
from local_ai_hub.business_search_revision import business_search_revisions_valid, ensure_business_search_revisions
from local_ai_hub.http_routes_post import attach_project_business_logic_draft
from local_ai_hub.preprocess_cards import _business_logic_query_terms
from local_ai_hub.preprocess_storage import PreprocessStorageMixin, _business_search_revision


class Catalog(PreprocessStorageMixin):
    def __init__(self, database):
        self.database = database

    def _root(self, root):
        return root

    def _read_connection(self, **kwargs):
        con = sqlite3.connect(self.database)
        con.row_factory = sqlite3.Row
        return con


def test_search_continues_past_stale_candidates_and_rejects_changed_results(tmp_path, monkeypatch):
    database = tmp_path / "catalog.db"
    root = str(tmp_path)
    draft = {"rules": [{"statement": "Paid orders can ship", "evidence_ids": ["E1"]}],
             "evidence": [{"id": "E1"}], "entities": [], "processes": [], "relationships": []}
    with closing(sqlite3.connect(database)) as con, con:
        con.executescript("""
            CREATE TABLE file_refs(root,path,content_hash,card_key,generation);
            CREATE TABLE content_cards(card_key,card_json,model);
            CREATE TABLE project_cards(root,card_json);
            CREATE TABLE project_business_logic_pages(root,path,input_digest,draft_json);
            CREATE TABLE project_business_logic_terms(root,term,path,input_digest);
        """)
        con.execute("INSERT INTO project_cards VALUES(?, '{}')", (root,))
        con.execute("INSERT INTO content_cards VALUES('card', '{}', 'model')")
        for i in range(70):
            path = f"src/{i:03}.py"
            digest = "stale" if i < 64 else "current"
            con.execute("INSERT INTO file_refs VALUES(?,?, 'hash','card',1)", (root, path))
            con.execute("INSERT INTO project_business_logic_pages VALUES(?,?,?,?)",
                        (root, path, digest, json.dumps(draft)))
            for term in _business_logic_query_terms("paid orders"):
                con.execute("INSERT INTO project_business_logic_terms VALUES(?,?,?,?)", (root, term, path, digest))
        ensure_business_search_revisions(con, allow_create=True)
    monkeypatch.setattr("local_ai_hub.preprocess_cards._project_business_logic_evidence",
                        lambda *a, **k: {"digest": "current"})
    monkeypatch.setattr("local_ai_hub.preprocess_cards._business_logic_page_digest", lambda value: value["digest"])
    monkeypatch.setattr("local_ai_hub.preprocess_cards._refresh_project_business_logic_freshness", lambda root, value: value)
    catalog = Catalog(database)
    first = catalog.search_project_business_logic(root, "paid orders", 2)
    assert first["matches"] == [] and first["stale_candidates"] == 64
    assert business_logic_command(first["next_query"])[0] == "search_page"
    result = attach_project_business_logic_draft(root, first["next_query"],
        {"success": True, "query_mode": "business_logic_overview"}, catalog, limit=2)["business_logic_search"]
    assert [item["path"] for item in result["matches"]] == ["src/064.py", "src/065.py"]
    assert result["next_query"]
    with monkeypatch.context() as scoped:
        def exhausted(*args):
            raise TimeoutError("search scan budget")
        scoped.setattr("local_ai_hub.preprocess_storage._business_search_revision", exhausted)
        limited = catalog.search_project_business_logic(root, "paid orders", 2)
        assert limited["pagination_status"] == "unavailable" and "next_query" not in limited
        _, (offset, revision, terms) = business_logic_command(first["next_query"])
        continued = catalog.search_project_business_logic(root, terms, 2, offset=offset, expected_revision=revision)
        assert continued["status"] == "search_scan_budget_exceeded" and continued["restart_query"]
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("UPDATE project_business_logic_pages SET draft_json=? WHERE path='src/069.py'", ("{}",))
    _, (offset, revision, terms) = business_logic_command(result["next_query"])
    assert catalog.search_project_business_logic(root, terms, 2, offset=offset,
        expected_revision=revision)["status"] == "search_changed"


def test_search_revision_tracks_index_inputs_and_rolls_back():
    with closing(sqlite3.connect(":memory:")) as con:
        con.executescript("""
            CREATE TABLE file_refs(root,path,content_hash,card_key);
            CREATE TABLE content_cards(card_key PRIMARY KEY,card_json,model,hits);
            CREATE TABLE project_business_logic_pages(root,path,input_digest,draft_json);
            CREATE TABLE project_business_logic_terms(root,term,path,input_digest);
            INSERT INTO file_refs VALUES('root','a.py','hash','card');
            INSERT INTO content_cards VALUES('card','{}','model',0);
            INSERT INTO project_business_logic_pages VALUES('root','a.py','digest','{}');
        """)
        ensure_business_search_revisions(con, allow_create=True)
        revision = lambda root="root": _business_search_revision(con, root, {"orders"})
        original = revision()
        other = revision("other")
        ensure_business_search_revisions(con)
        assert revision() == original
        for statement in (
            "UPDATE project_business_logic_pages SET draft_json='{\"changed\":true}'",
            "INSERT INTO project_business_logic_terms VALUES('root','orders','a.py','digest')",
            "UPDATE file_refs SET content_hash='new'",
            "UPDATE file_refs SET card_key='new-card'",
            "INSERT INTO content_cards VALUES('new-card','{}','model',0)",
            "UPDATE content_cards SET card_json='{\"changed\":true}' WHERE card_key='new-card'",
            "DELETE FROM content_cards WHERE card_key='new-card'",
            "DELETE FROM project_business_logic_terms",
            "DELETE FROM project_business_logic_pages",
        ):
            before = revision()
            con.execute(statement)
            assert revision() != before, statement
            assert revision("other") == other
        before = revision()
        con.execute("UPDATE content_cards SET hits=hits+1")
        assert revision() == before
        con.commit()
        con.execute("UPDATE file_refs SET root='other'")
        assert revision() != before and revision("other") != other
        con.rollback()
        assert revision() == before and revision("other") == other
        con.execute("DROP TRIGGER business_search_project_business_logic_pages_update")
        con.execute("""CREATE TRIGGER business_search_project_business_logic_pages_update
                       AFTER UPDATE ON project_business_logic_pages BEGIN SELECT 1; END""")
        assert not business_search_revisions_valid(con)
