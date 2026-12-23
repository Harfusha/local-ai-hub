import sqlite3
import time
from contextlib import closing, nullcontext

from local_ai_hub.preprocess_controls import PreprocessControlsMixin


def test_pending_cards_match_scheduler_backoff(tmp_path):
    db = tmp_path / "cards.sqlite"
    now = time.time()
    with closing(sqlite3.connect(db)) as con:
        con.executescript("""
            CREATE TABLE file_refs(root, path, content_hash, size, card_key);
            CREATE TABLE content_cards(card_key, model);
            CREATE TABLE file_card_enrichment(content_hash, model, pipeline_version,
                status, attempts, retry_after, lease_until, last_error);
        """)
        for key, status, retry, lease in (
            ("expired", "failed", now - 60, 0),
            ("cooldown", "failed", now + 60, 0),
            ("unknown", "outcome_unknown", 0, 0),
            ("running", "running", 0, now + 60),
            ("pending", "pending", 0, 0),
        ):
            con.execute("INSERT INTO file_refs VALUES(?,?,?,?,?)", (key, key, key, 1, key))
            con.execute("INSERT INTO content_cards VALUES(?,?)", (key, "deterministic-stub"))
            con.execute("INSERT INTO file_card_enrichment VALUES(?,?,?,?,?,?,?,?)",
                        (key, "model", "v", status, 3, retry, lease, "failure"))

        con.commit()

    class Controls(PreprocessControlsMixin):
        cfg = {}
        _db_lock = nullcontext()

        def _connect(self):
            return sqlite3.connect(db)

        def _file_card_enrichment_enabled(self):
            return True

        def _configured_preprocessing_model(self):
            return "model"

        def _file_card_pipeline_version(self):
            return "v"

    controls = Controls()
    for key, expected in (("expired", 1), ("cooldown", 0), ("unknown", 0),
                          ("running", 0), ("pending", 1)):
        assert controls._pending_stub_cards(key) == expected
