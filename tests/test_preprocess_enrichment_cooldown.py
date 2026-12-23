import sqlite3
import time
from contextlib import closing

from local_ai_hub.preprocess_card_store import FILE_CARD_ENRICHMENT_BLOCKED, PreprocessCardStoreMixin


def test_failed_enrichment_can_resume_after_cooldown_but_unknown_stays_fenced():
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("""CREATE TABLE file_card_enrichment (
            content_hash TEXT, model TEXT, pipeline_version TEXT, status TEXT,
            attempts INTEGER, retry_after REAL, lease_until REAL, claim_id TEXT,
            last_error TEXT, updated_at REAL
        )""")
        con.execute("INSERT INTO file_card_enrichment VALUES ('hash','model','v','running',3,0,0,'claim',NULL,0)")
        claim = ("hash", "model", "v", "claim")
        assert PreprocessCardStoreMixin._finish_file_card_claim(con, claim, success=False, error="invalid card")
        now = time.time()
        assert con.execute(f"SELECT {FILE_CARD_ENRICHMENT_BLOCKED} FROM file_card_enrichment e", (now, now)).fetchone()[0]
        later = now + 901
        assert not con.execute(f"SELECT {FILE_CARD_ENRICHMENT_BLOCKED} FROM file_card_enrichment e", (later, later)).fetchone()[0]
        con.execute("UPDATE file_card_enrichment SET status='running', claim_id='claim'")
        assert PreprocessCardStoreMixin._finish_file_card_claim(con, claim, success=False, outcome_unknown=True)
        assert con.execute(f"SELECT {FILE_CARD_ENRICHMENT_BLOCKED} FROM file_card_enrichment e", (later, later)).fetchone()[0]


def test_terminal_failure_requires_explicit_scoped_resume_but_unknown_stays_fenced():
    from local_ai_hub.preprocess_registry import PreprocessRegistryMixin

    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("""CREATE TABLE file_card_enrichment (
            content_hash TEXT, model TEXT, pipeline_version TEXT, status TEXT,
            attempts INTEGER, retry_after REAL, lease_until REAL, claim_id TEXT,
            last_error TEXT, updated_at REAL
        )""")
        con.execute("CREATE TABLE file_refs(root TEXT, content_hash TEXT)")
        con.executemany("INSERT INTO file_refs VALUES (?, ?)", [("a", "one"), ("b", "two")])
        for digest in ("one", "two", "unknown"):
            con.execute(
                "INSERT INTO file_card_enrichment VALUES (?, 'm', 'v', 'running', 1, 0, 0, 'c', NULL, 0)",
                (digest,),
            )
            assert PreprocessCardStoreMixin._finish_file_card_claim(
                con, (digest, "m", "v", "c"), success=False,
                terminal_failure=True, outcome_unknown=digest == "unknown",
            )
        now = time.time() + 10000
        assert all(row[0] for row in con.execute(
            f"SELECT {FILE_CARD_ENRICHMENT_BLOCKED} FROM file_card_enrichment e", (now, now)
        ))
        PreprocessRegistryMixin._retry_exhausted_card_failures(con, now, "a")
        states = dict(con.execute("SELECT content_hash,status FROM file_card_enrichment"))
        assert states == {"one": "failed", "two": "terminal_failure", "unknown": "outcome_unknown"}
        blocked = dict(con.execute(
            f"SELECT content_hash,{FILE_CARD_ENRICHMENT_BLOCKED} FROM file_card_enrichment e", (now, now)
        ))
        assert blocked == {"one": 0, "two": 1, "unknown": 1}
