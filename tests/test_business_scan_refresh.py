import json
import sqlite3
import threading
from contextlib import closing

import pytest

from local_ai_hub.preprocess_cards import (
    BUSINESS_SOURCE_SCAN_VERSION, PROJECT_PROMPT_VERSION, PreprocessCardsMixin,
    _public_business_source_scan,
)


@pytest.mark.parametrize("status", ["pending", "complete", "partial"])
@pytest.mark.parametrize("inventory", ["same", "changed"])
def test_new_business_scan_version_restarts_at_first_path(tmp_path, monkeypatch, status, inventory):
    database = tmp_path / "cards.sqlite"
    old_card = {
        "project_prompt_version": PROJECT_PROMPT_VERSION,
        "business_source_scan": {
            "version": BUSINESS_SOURCE_SCAN_VERSION - 1, "status": status,
            "inventory_hash": "same", "after_path": "z.py", "scanned_files": 42,
        },
    }

    def connect():
        con = sqlite3.connect(database)
        con.row_factory = sqlite3.Row
        return con

    with closing(connect()) as con:
        con.execute("CREATE TABLE project_cards(root TEXT, revision_hash TEXT, card_json TEXT)")
        con.execute("INSERT INTO project_cards VALUES(?,?,?)", ("root", "rev", json.dumps(old_card)))
        con.commit()
    worker = PreprocessCardsMixin()
    worker._db_lock = threading.RLock()
    worker._connect = connect
    worker.config = object()
    worker.cfg = {}
    worker._configured_preprocessing_model = lambda: ""
    seen = []
    worker._step_business_source_scan = lambda root, current, card: seen.append(card["business_source_scan"]) or True
    monkeypatch.setattr("local_ai_hub.repo_knowledge_discovery.source_business_scan_enabled", lambda *_: True)
    assert worker._step_project({"root": "root", "phase": "project", "inventory_hash": inventory})
    assert seen == [{
        "version": BUSINESS_SOURCE_SCAN_VERSION, "status": "pending", "inventory_hash": inventory,
        "after_path": "", "scanned_files": 0,
    }]


@pytest.mark.parametrize("failure_code", [
    "analysis_limited", "source_unavailable", "source_changed", "source_read_error", "writer_unavailable",
])
def test_public_business_scan_preserves_allowlisted_failure_code(failure_code):
    result = _public_business_source_scan({
        "status": "publication_unavailable",
        "last_publication_failure_code": failure_code,
    })

    assert result["status"] == "publication_unavailable"
    assert result["last_failure_code"] == failure_code


def test_source_scan_resumes_file_after_worker_restart_and_digest_change(tmp_path, monkeypatch):
    database = tmp_path / "scan.sqlite"
    card = {"business_source_scan": {"version": BUSINESS_SOURCE_SCAN_VERSION, "status": "pending",
                                     "after_path": "", "scanned_files": 0}}
    def connect():
        con = sqlite3.connect(database)
        con.row_factory = sqlite3.Row
        return con
    with closing(connect()) as con:
        con.execute("CREATE TABLE project_cards(root TEXT, revision_hash TEXT, card_json TEXT, updated_at REAL)")
        con.execute("CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT)")
        con.execute("INSERT INTO project_cards VALUES(?,?,?,0)", ("root", "rev", json.dumps(card)))
        con.execute("INSERT INTO file_refs VALUES(?,?,?)", ("root", "rules.py", "a" * 64))
        con.commit()
    offsets = []
    def page(config, root, path, digest, *, offset):
        offsets.append((digest, offset))
        return {"status": "published", "next_offset": 16 if offset == 0 else None}
    monkeypatch.setattr("local_ai_hub.repo_knowledge_discovery.source_business_scan_enabled", lambda *a: True)
    monkeypatch.setattr("local_ai_hub.repo_knowledge_discovery.publish_source_business_page", page)
    def step():
        worker = PreprocessCardsMixin()
        worker._db_lock = threading.RLock()
        worker._connect = connect
        worker._yield = lambda: False
        worker._write_retry = lambda fn: write(fn)
        worker.config = {}
        with closing(connect()) as con:
            row = con.execute("SELECT revision_hash,card_json FROM project_cards WHERE root='root'").fetchone()
        return worker._step_business_source_scan("root", row, json.loads(row["card_json"]))
    def write(fn):
        with closing(connect()) as con:
            result = fn(con)
            con.commit()
            return result
    assert step()
    with closing(connect()) as con:
        con.execute("UPDATE file_refs SET content_hash=?", ("b" * 64,))
        con.commit()
    assert step()
    assert step()
    assert step()
    assert offsets == [("a" * 64, 0), ("b" * 64, 0), ("b" * 64, 16)]
    with closing(connect()) as con:
        scan = json.loads(con.execute("SELECT card_json FROM project_cards").fetchone()[0])["business_source_scan"]
    assert scan["status"] == "complete" and scan["scanned_files"] == 1
    assert "publication_offset" not in scan
