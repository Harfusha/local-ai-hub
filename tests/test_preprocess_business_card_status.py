"""Scoped cached business progress receipt without global card parsing."""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
import sqlite3

import pytest

from local_ai_hub.compact import compact_result
from local_ai_hub.preprocess_status import (
    _business_progress_for_project,
    _scoped_business_card_status_query,
    fetch_derived_index_counts,
)
from local_ai_hub.projection import AgentProjector


@contextmanager
def _db():
    with closing(sqlite3.connect(":memory:")) as con, con:
        con.executescript("""
        CREATE TABLE source_index(root TEXT);
        CREATE TABLE module_cards(root TEXT);
        CREATE TABLE project_cards(root TEXT PRIMARY KEY, revision_hash TEXT NOT NULL,
                                   card_json TEXT NOT NULL, updated_at REAL NOT NULL);
        """)
        yield con


def _store(con, root, value):
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    con.execute("INSERT INTO project_cards VALUES (?,?,?,?)", (root, "revision", raw, 123.0))


def _receipt(con, root):
    observations = {}
    counts = fetch_derived_index_counts(con, [root], business_card_observations=observations)
    assert counts[2] == ({root:1} if root in observations else {})
    return _business_progress_for_project(root, observations, root_available=True, metadata_only=False)


def test_scoped_business_card_progress_reuses_count_query_and_never_returns_content():
    with _db() as con:
        root = "/synthetic-project-a"
        con.execute("INSERT INTO source_index VALUES (?)", (root,))
        con.execute("INSERT INTO module_cards VALUES (?)", (root,))
        _store(con, root, {"business_logic":{
            "summary":"synthetic private statement",
            "source_scan":{"status":"pending","scanned_files":0,"skipped_files":0,"limited_files":1,
                           "current_file_observations_processed":32,"last_failure_code":"source_read_error"},
            "page_scan":{"status":"partial","processed_files":5,"generated_pages":2,"failed_pages":1,
                         "truncated_files":1,"uncited_evidence":3},
            "coverage":{"source_files":10,"files_with_current_cards":9,"files_with_business_evidence":3,
                        "truncated":True,"complete":False},
            "synthesis_pending":True,"evidence":[{"path":"private.py","quote":"private quote"}],
        }})
        _store(con, "/synthetic-project-b", {"business_logic":{"source_scan":{"status":"complete","scanned_files":999}}})
        sql = []
        con.set_trace_callback(sql.append)
        observations = {"foreign":{"state":"should not survive"}}
        counts = fetch_derived_index_counts(con, [root], business_card_observations=observations)
        assert counts == ({root:1},{root:1},{root:1})
        assert list(observations) == [root]
        assert len(sql) == 3 and sum("project_cards" in item for item in sql) == 1
        assert "root='/synthetic-project-a'" in sql[-1] and "synthetic-project-b" not in sql[-1]
        receipt = observations[root]
        assert receipt == {
            "scope":"selected_project_cached_card_metadata","state":"partial","card_updated_at":123.0,
            "source_freshness_checked":False,"synthesis_pending":True,
            "source_scan":{"status":"pending","scanned_files":0,"skipped_files":0,"limited_files":1,
                           "current_file_observations_processed":32,"last_failure_code":"source_read_error"},
            "page_scan":{"status":"partial","processed_files":5,"generated_pages":2,"failed_pages":1,
                         "truncated_files":1,"uncited_evidence":3},
            "coverage":{"source_files":10,"files_with_current_cards":9,"files_with_business_evidence":3,
                        "truncated":True,"complete":False},
        }
        projection = con.execute(_scoped_business_card_status_query(), (root,)).fetchone()
        assert all(not isinstance(value, (dict,list)) for value in projection)
        for private in ("synthetic private statement","private.py","private quote","999"):
            assert private not in repr(projection) and private not in repr(receipt)
        # Existing deterministic agent compaction retains observed zero and
        # cached/source-freshness distinctions in the scoped project row.
        agent = AgentProjector().project({"projects":[{"root":root,"business_logic_progress":receipt}]},
                                         agent="codex",task_kind="status")
        wire = compact_result(agent)
        projected = wire["projects"][0]["business_logic_progress"]
        assert projected == receipt
        assert _business_progress_for_project(root, observations, root_available=None,
                                               metadata_only=False)["state"]=="unavailable"
        assert _business_progress_for_project(root, observations, root_available=True,
                                               metadata_only=True)["state"]=="unavailable"


def test_global_paged_card_count_keeps_covering_index_and_no_card_json_read():
    with _db() as con:
        roots = [f"/synthetic-{index}" for index in range(8)]
        for root in roots:
            _store(con, root, "not json")
        queries = []
        reads = []
        con.set_trace_callback(queries.append)
        def authorizer(action, table, column, *_args):
            if action == sqlite3.SQLITE_READ:
                reads.append((table,column))
            return sqlite3.SQLITE_OK
        con.set_authorizer(authorizer)
        counts = fetch_derived_index_counts(con, roots)
        assert counts[2] == dict.fromkeys(roots,1)
        assert len(queries) == 3 and "SELECT root, COUNT(*) FROM project_cards" in queries[-1]
        assert not any(table=="project_cards" and column=="card_json" for table,column in reads)
        plan = con.execute("EXPLAIN QUERY PLAN SELECT root, COUNT(*) FROM project_cards WHERE root IN (?) GROUP BY root",
                           (roots[0],)).fetchall()
        assert any("COVERING INDEX" in row[3] for row in plan)
        with pytest.raises(ValueError):
            fetch_derived_index_counts(con, roots, business_card_observations={})


def test_scoped_bound_checks_bytes_before_json_validation_and_distinguishes_states():
    with _db() as con, closing(sqlite3.connect(":memory:")) as validator, validator:
        maximum = 1_048_576
        prefix='{"business_logic":{"source_scan":{"status":"pending","scanned_files":0}},"pad":"'
        suffix='"}'
        exact=prefix + "x"*(maximum-len((prefix+suffix).encode())) + suffix
        assert len(exact.encode())==maximum
        oversized='{"pad":"' + "ě"*524_289 + '"}'
        assert len(oversized)<maximum<len(oversized.encode())
        _store(con,"/exact",exact)
        _store(con,"/oversized",oversized)
        _store(con,"/invalid","{")
        _store(con,"/wrong_type","[]")
        _store(con,"/wrong_business",{"business_logic":["not a draft"]})
        _store(con,"/no_draft",{"other":"synthetic"})
        _store(con,"/empty",{"business_logic":{}})
        validated=[]
        def checked_valid(value):
            if value is not None:
                size=len(value.encode())
                assert size <= maximum
                validated.append(size)
            return validator.execute("SELECT json_valid(?)",(value,)).fetchone()[0]
        con.create_function("json_valid",1,checked_valid)
        assert _receipt(con,"/oversized")["state"]=="card_too_large"
        assert validated==[]
        receipt=_receipt(con,"/exact")
        assert receipt["state"]=="recorded" and receipt["source_scan"]=={"status":"pending","scanned_files":0}
        assert validated==[maximum]
        for root,state in [("/invalid","invalid_card"),("/wrong_type","invalid_card"),
                           ("/wrong_business","invalid_card"),("/no_draft","not_reported"),
                           ("/empty","not_reported"),("/missing","no_project_card")]:
            result=_receipt(con,root)
            assert result["state"]==state and result["source_scan"] is None
            assert result["source_freshness_checked"] is False


def test_partial_metadata_preserves_observed_fields_without_malformed_or_fake_zero_counts():
    with _db() as con:
        _store(con, "/partial", {"business_logic":{
            "source_scan":{"status":"arbitrary private status","scanned_files":True,
                           "current_file_observations_processed":16,"last_failure_code":"private error"},
            "page_scan":{"status":"disabled"},
            "coverage":{"source_files":1,"files_with_current_cards":2,"files_with_business_evidence":2,
                        "complete":False,"truncated":"true"},
            "synthesis_pending":"true",
        }})
        receipt = _receipt(con,"/partial")
        assert receipt["state"]=="partial"
        assert receipt["source_scan"]=={"current_file_observations_processed":16}
        assert receipt["page_scan"]=={"status":"disabled"}
        assert receipt["coverage"]=={"source_files":1,"complete":False}
        assert receipt["synthesis_pending"] is None
        assert "private" not in repr(receipt)
