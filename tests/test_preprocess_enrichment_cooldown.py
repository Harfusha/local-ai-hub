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
