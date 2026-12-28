import hashlib
import json
import sqlite3
from threading import RLock

import pytest

from local_ai_hub import repo_knowledge_discovery, source_business_guards
from local_ai_hub.preprocess_cards import _business_logic_failure_code


def _publish(root, source, monkeypatch):
    path = root / "billing.py"
    path.write_bytes(source)
    monkeypatch.setattr(repo_knowledge_discovery, "auto_publish_authorized", lambda *_: True)
    return repo_knowledge_discovery.publish_source_business_candidates(
        {}, str(root), "billing.py", hashlib.sha256(source).hexdigest(),
    )


def test_oversized_source_is_an_analysis_limit_not_publication_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(source_business_guards, "BUSINESS_SOURCE_MAX_BYTES", 1)

    outcome = _publish(tmp_path, b"def charge(): return True\n", monkeypatch)

    assert outcome == "analysis_limited"


def test_unavailable_business_parser_is_an_analysis_limit(tmp_path, monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise source_business_guards._BusinessParserUnavailable

    monkeypatch.setattr(source_business_guards, "source_business_rule_evidence", unavailable)

    outcome = _publish(tmp_path, b"def charge(): return True\n", monkeypatch)

    assert outcome == "analysis_limited"


def test_generation_failure_diagnostic_keeps_only_safe_code():
    assert _business_logic_failure_code({"error_code": "invalid_source_span"}) == "invalid_source_span"
    assert _business_logic_failure_code({"error": "provider text with sensitive details"}) == "unspecified"


@pytest.mark.parametrize("extra", [0, 1])
def test_source_publication_matches_actual_portable_evidence_byte_limit(tmp_path, monkeypatch, extra):
    from local_ai_hub import source_slice
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_page

    root = tmp_path / "repo"
    knowledge = root / ".local-ai-hub"
    knowledge.mkdir(parents=True)
    (knowledge / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    source = root / "orders.py"
    body = b"def fulfill(order):\n    if not order.paid:\n        raise PaymentRequired()\n    return order.ship()\n"
    byte_limit = source_slice.MAX_SOURCE_BYTES
    assert byte_limit < source_business_guards.BUSINESS_SOURCE_MAX_BYTES
    data = body + b"#" + b"x" * (byte_limit + extra - len(body) - 2) + b"\n"
    assert len(data) == byte_limit + extra
    source.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    extracted = []
    writes = []
    extract = source_business_guards.source_business_rule_evidence
    save = RepoKnowledgeStore.save

    def counted_extract(*args, **kwargs):
        extracted.append(args[0])
        return extract(*args, **kwargs)

    def counted_save(self, record, **kwargs):
        writes.append(record["id"])
        return save(self, record, **kwargs)

    monkeypatch.setattr(source_business_guards, "source_business_rule_evidence", counted_extract)
    monkeypatch.setattr(RepoKnowledgeStore, "save", counted_save)
    result = publish_source_business_page(config, str(root), source.name, digest)
    assert result["next_offset"] is None
    if extra:
        assert result["status"] == "analysis_limited"
        assert not extracted and not writes
        assert not RepoKnowledgeStore(root).catalog()["records"]
    else:
        assert result["status"] == "published"
        assert extracted and writes
        rules = [item for item in RepoKnowledgeStore(root).catalog()["records"]
                 if item["record"]["kind"] == "business_rule"]
        assert len(rules) == 1 and rules[0]["freshness"] == "matching_sources"
        assert rules[0]["record"]["evidence"][0]["content_digest"] == digest


def test_publication_analysis_limit_keeps_background_scan_partial(tmp_path, monkeypatch):
    from local_ai_hub import source_slice
    from local_ai_hub.preprocess_cards import PreprocessCardsMixin
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from test_business_logic_adaptive_page_retry import _MemoryConnection

    root = tmp_path / "repo"
    knowledge = root / ".local-ai-hub"
    knowledge.mkdir(parents=True)
    (knowledge / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    source = root / "orders.py"
    data = b"def fulfill(order):\n    if not order.paid:\n        raise PaymentRequired()\n    return order.ship()\n"
    source.write_bytes(data)
    monkeypatch.setattr(source_slice, "MAX_SOURCE_BYTES", len(data) - 1)
    monkeypatch.setattr(source_business_guards, "source_business_rule_evidence",
                        lambda *_args, **_kwargs: pytest.fail("over-limit parser ran"))

    class Scan:
        _step = PreprocessCardsMixin._step_business_source_scan
        config = {"security": {"allowed_roots": [str(root)]}}
        _db_lock = RLock()

        def __init__(self):
            self.con = sqlite3.connect(":memory:", factory=_MemoryConnection)
            self.con.row_factory = sqlite3.Row
            self.con.executescript("""
                CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT);
                CREATE TABLE project_cards(root TEXT,revision_hash TEXT,card_json TEXT,updated_at REAL);
            """)
            self.con.execute("INSERT INTO file_refs VALUES(?,?,?)", (str(root),source.name,hashlib.sha256(data).hexdigest()))
            card = {"business_logic": {}, "business_source_scan": {"status": "pending", "after_path": "", "scanned_files": 0}}
            self.con.execute("INSERT INTO project_cards VALUES(?,?,?,0)", (str(root),"revision",json.dumps(card)))
            self.con.commit()

        def _connect(self):
            return self.con

        def _write_retry(self, callback):
            with self.con:
                return callback(self.con)

        def _yield(self):
            return False

        def card(self):
            current = self.con.execute("SELECT revision_hash,card_json FROM project_cards").fetchone()
            return current, json.loads(current["card_json"])

    scan = Scan()
    try:
        for _ in range(2):
            current,card = scan.card()
            assert scan._step(str(root),current,card)
        _, card = scan.card()
        assert card["business_source_scan"]["status"] == "partial"
        assert card["business_source_scan"]["scanned_files"] == 1
        assert card["business_source_scan"]["limited_files"] == 1
        assert card["business_logic"]["source_scan"]["status"] == "partial"
        assert card["business_logic"]["source_scan"]["limited_files"] == 1
        assert not RepoKnowledgeStore(root).catalog()["records"]
    finally:
        sqlite3.Connection.close(scan.con)
