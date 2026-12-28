"""Actual SQLite write receipts for repeated business-page checkpoints."""
import json
import sqlite3

import pytest

from local_ai_hub.business_logic_commands import business_logic_command
from local_ai_hub.business_search_revision import ensure_business_search_revisions
from local_ai_hub.preprocess_cards import _business_logic_draft_terms
from local_ai_hub.preprocess_storage import PreprocessStorageMixin, _business_search_revision
from test_business_logic_adaptive_page_retry import _Page, _response


class _Search(PreprocessStorageMixin):
    def __init__(self, con):
        self.con = con

    def _root(self, root):
        return root

    def _read_connection(self, **kwargs):
        return self.con


@pytest.fixture
def indexed_page(monkeypatch):
    page = _Page(monkeypatch, lambda evidence, _: _response(evidence), count=4)
    con = page.con
    try:
        # Keep the actual synthetic page checkpoint, with the canonical term
        # key and production search revision trigger contract installed.
        con.executescript("""
            ALTER TABLE file_refs ADD COLUMN generation INTEGER NOT NULL DEFAULT 1;
            CREATE UNIQUE INDEX uq_page_terms
              ON project_business_logic_terms(root,term,path,input_digest);
            CREATE INDEX idx_business_logic_terms_path ON project_business_logic_terms(root,path);
            CREATE TABLE writes(event TEXT);
            CREATE TRIGGER page_insert AFTER INSERT ON project_business_logic_pages
              BEGIN INSERT INTO writes VALUES('page_insert'); END;
            CREATE TRIGGER page_update AFTER UPDATE ON project_business_logic_pages
              BEGIN INSERT INTO writes VALUES('page_update'); END;
            CREATE TRIGGER page_delete AFTER DELETE ON project_business_logic_pages
              BEGIN INSERT INTO writes VALUES('page_delete'); END;
            CREATE TRIGGER term_insert AFTER INSERT ON project_business_logic_terms
              BEGIN INSERT INTO writes VALUES('term_insert'); END;
            CREATE TRIGGER term_delete AFTER DELETE ON project_business_logic_terms
              BEGIN INSERT INTO writes VALUES('term_delete'); END;
        """)
        ensure_business_search_revisions(con, allow_create=True)
        for i, item in enumerate(page.evidence):
            # Valid source-grounded synthetic statements give enough distinct
            # terms to measure write amplification rather than one toy word.
            statement = "Order rule " + " ".join(f"feat{chr(97+i)}{chr(97+j)}" for j in range(24))
            item.update(statement=statement)
            item["source"]["quote"] = statement
        draft, progress = page.run()
        assert draft["status"] == "generated_draft"
        assert progress["status"] == "complete"
        assert len(page.calls) == 1
        stored = con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone()
        terms = _business_logic_draft_terms(page.path, draft)
        assert len(terms) >= 96
        # A second existing page makes the actual search issue a continuation.
        sibling = "z_order.py"
        con.execute("INSERT INTO file_refs(root,path,content_hash,card_key) VALUES(?,?,?,?)",
                    (page.root, sibling, "digest", "card"))
        con.execute("INSERT INTO project_business_logic_pages VALUES(?,?,?,?,?)",
                    (page.root, sibling, stored["input_digest"], stored["draft_json"], stored["updated_at"]))
        con.executemany("INSERT INTO project_business_logic_terms VALUES(?,?,?,?)",
                        ((page.root, term, sibling, stored["input_digest"]) for term in terms))
        con.execute("DELETE FROM writes")
        con.commit()
        monkeypatch.setattr("local_ai_hub.preprocess_cards._refresh_project_business_logic_freshness",
                            lambda root, value: value)
        yield page, _Search(con), terms, sibling
    finally:
        page.finish()


def _events(con):
    return [row[0] for row in con.execute("SELECT event FROM writes ORDER BY rowid")]


def _revision(con, root):
    return _business_search_revision(con, root, {"order"})


def test_identical_cached_checkpoint_keeps_search_cursor_and_writes_no_index_rows(indexed_page):
    page, search, terms, sibling = indexed_page
    con = page.con
    first = search.search_project_business_logic(page.root, "order", 1)
    assert [row["path"] for row in first["matches"]] == [page.path]
    _, (offset, search_revision, query) = business_logic_command(first["next_query"])
    revision = _revision(con, page.root)
    old = tuple(con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone())
    page.reset_scan()
    assert page.once()
    assert len(page.calls) == 1
    assert page.observe()[1]["business_logic_page_scan"]["after_path"] == page.path
    events = _events(con)
    following = search.search_project_business_logic(page.root, query, 1, offset=offset, expected_revision=search_revision)
    assert not events
    assert _revision(con, page.root) == revision
    assert tuple(con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone()) == old
    assert following["status"] == "available"
    assert [row["path"] for row in following["matches"]] == [sibling]


def test_unchanged_draft_repairs_only_missing_or_obsolete_terms(indexed_page):
    page, search, terms, sibling = indexed_page
    con = page.con
    digest = con.execute("SELECT input_digest FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone()[0]
    missing = min(terms - {"order"})
    con.execute("DELETE FROM project_business_logic_terms WHERE root=? AND path=? AND term=?",
                (page.root, page.path, missing))
    con.executemany("INSERT INTO project_business_logic_terms VALUES(?,?,?,?)",
                    [(page.root, "obsolete", page.path, digest), (page.root, "orphan", page.path, "older_digest")])
    con.execute("DELETE FROM writes")
    con.commit()
    old = tuple(con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone())
    revision = _revision(con, page.root)
    other = _revision(con, "different-project")
    first = search.search_project_business_logic(page.root, "order", 1)
    _, (offset, search_revision, query) = business_logic_command(first["next_query"])
    page.reset_scan()
    assert page.once()
    assert len(page.calls) == 1
    assert tuple(con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone()) == old
    actual = {(row[0], row[1]) for row in con.execute(
        "SELECT term,input_digest FROM project_business_logic_terms WHERE root=? AND path=?", (page.root, page.path))}
    assert actual == {(term, digest) for term in terms}
    assert sorted(_events(con)) == ["term_delete", "term_delete", "term_insert"]
    assert _revision(con, page.root) != revision and _revision(con, "different-project") == other
    following = search.search_project_business_logic(page.root, query, 1, offset=offset, expected_revision=search_revision)
    assert following["status"] == "search_changed"
    assert {row[0] for row in con.execute("SELECT term FROM project_business_logic_terms WHERE path=?", (sibling,))} == terms


def test_changed_source_replaces_only_affected_page_and_term_generation(indexed_page):
    page, search, terms, sibling = indexed_page
    con = page.con
    first = search.search_project_business_logic(page.root, "order", 1)
    _, (offset, search_revision, query) = business_logic_command(first["next_query"])
    old = tuple(con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone())
    sibling_before = tuple(con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (sibling,)).fetchone())
    # Actual indexed source/card identity changes. The model stand-in produces
    # the fresh supported claim once; never reuse old source evidence.
    page.evidence[0]["statement"] = "Order revision changes delivery scope"
    page.evidence[0]["source"]["quote"] = page.evidence[0]["statement"]
    con.execute("UPDATE file_refs SET content_hash='new_digest' WHERE root=? AND path=?", (page.root, page.path))
    con.execute("DELETE FROM writes")
    con.commit()
    before_checkpoint = _revision(con, page.root)
    page.reset_scan()
    assert page.once()
    assert len(page.calls) == 2
    new = con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone()
    assert new["input_digest"] != old[2]
    assert json.loads(new["draft_json"])["rules"][0]["statement"] == page.evidence[0]["statement"]
    desired = _business_logic_draft_terms(page.path, json.loads(new["draft_json"]))
    assert {(row[0],row[1]) for row in con.execute("SELECT term,input_digest FROM project_business_logic_terms WHERE path=?", (page.path,))} == {(term,new["input_digest"]) for term in desired}
    assert tuple(con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (sibling,)).fetchone()) == sibling_before
    assert sorted(_events(con)) == sorted(["page_delete", "page_insert"] + ["term_delete"] * len(terms) + ["term_insert"] * len(desired))
    assert _revision(con, page.root) != before_checkpoint
    following = search.search_project_business_logic(page.root, query, 1, offset=offset, expected_revision=search_revision)
    assert following["status"] == "search_changed"


def test_failed_index_repair_rolls_back_page_progress_and_search_revision(indexed_page):
    page, _, terms, _ = indexed_page
    con = page.con
    missing = min(terms - {"order"})
    con.execute("DELETE FROM project_business_logic_terms WHERE root=? AND path=? AND term=?",
                (page.root,page.path,missing))
    digest = con.execute("SELECT input_digest FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone()[0]
    con.execute("INSERT INTO project_business_logic_terms VALUES(?,?,?,?)",
                (page.root,"obsolete",page.path,digest))
    con.execute("DELETE FROM writes")
    con.commit()
    page.reset_scan()
    before = tuple(con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone())
    revision = _revision(con,page.root)
    terms_before = [(row[0],row[1]) for row in con.execute(
        "SELECT term,input_digest FROM project_business_logic_terms WHERE path=? ORDER BY term,input_digest", (page.path,))]
    card_before = tuple(page.observe()[0])
    # The current writer runs one transaction. Fail precisely at term insert.
    con.execute("CREATE TRIGGER reject_repair BEFORE INSERT ON project_business_logic_terms "
                "BEGIN SELECT RAISE(ABORT,'synthetic write failure'); END")
    con.commit()
    def transaction(callback):
        with con:
            return callback(con)
    page._write_retry = transaction
    with pytest.raises(sqlite3.IntegrityError, match="synthetic write failure"):
        page.once()
    assert tuple(con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone()) == before
    assert tuple(page.observe()[0]) == card_before
    assert [(row[0],row[1]) for row in con.execute(
        "SELECT term,input_digest FROM project_business_logic_terms WHERE path=? ORDER BY term,input_digest", (page.path,))] == terms_before
    assert _revision(con,page.root) == revision
    assert not _events(con)


def test_resumed_draft_content_change_with_same_digest_updates_page_not_terms(indexed_page):
    page, search, terms, _ = indexed_page
    con = page.con
    row = con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone()
    draft = json.loads(row["draft_json"])
    draft["status"] = "in_progress"
    draft["_processed_ids"] = []
    con.execute("UPDATE project_business_logic_pages SET draft_json=? WHERE path=?", (json.dumps(draft),page.path))
    con.execute("DELETE FROM writes")
    con.commit()
    revision = _revision(con,page.root)
    first = search.search_project_business_logic(page.root,"order",1)
    _, (offset, search_revision, query) = business_logic_command(first["next_query"])
    page.reset_scan()
    assert page.once()
    assert len(page.calls) == 2
    new = con.execute("SELECT * FROM project_business_logic_pages WHERE path=?", (page.path,)).fetchone()
    assert new["input_digest"] == row["input_digest"]
    assert json.loads(new["draft_json"])["status"] == "generated_draft"
    assert _events(con) == ["page_update"]
    assert _revision(con,page.root) != revision
    following = search.search_project_business_logic(page.root, query, 1, offset=offset, expected_revision=search_revision)
    assert following["status"] == "search_changed"
    assert {row[0] for row in con.execute("SELECT term FROM project_business_logic_terms WHERE path=?", (page.path,))} == terms
