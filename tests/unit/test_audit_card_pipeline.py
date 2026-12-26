import sqlite3
from contextlib import closing

from tools import audit_card_pipeline as audit_module


def test_audit_separates_current_valid_cards_from_unknown_and_old_pipeline(tmp_path, monkeypatch):
    database = tmp_path / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript("""
            CREATE TABLE file_card_enrichment(content_hash, model, pipeline_version, status, last_error);
            CREATE TABLE content_cards(card_key PRIMARY KEY, model);
            INSERT INTO file_card_enrichment VALUES
                ('good','primary','current','complete',NULL),
                ('missing','primary','current','complete',NULL),
                ('unknown','primary','current','outcome_unknown','private source text'),
                ('bad','primary','current','terminal_failure','compact card failed source line or schema validation'),
                ('old','primary','old','outcome_unknown',NULL);
            INSERT INTO content_cards VALUES ('good','warm');
        """)
        connection.commit()

    class Inspector:
        def _configured_preprocessing_model(self): return "primary"
        def _file_card_pipeline_version(self): return "current"
        def _file_card_fallbacks(self, model): return ()
        def _warm_file_card_model(self): return "warm"
        def _content_card_key(self, content_hash): return content_hash
        def _reusable_file_card(self, card, models): return card["model"] in models

    monkeypatch.setattr(audit_module, "_CardInspector", Inspector)
    monkeypatch.setattr(audit_module, "load_config", lambda *a, **kw: {"preprocessing": {}})
    result = audit_module.audit(database, tmp_path / "config.toml")
    assert result["claims"] == {"current:complete": 2, "current:outcome_unknown": 1,
                                 "current:terminal_failure": 1, "other_pipeline:outcome_unknown": 1}
    assert result["validated_cached_cards"] == {"warm": 1, "invalid_or_missing": 1}
    assert result["current_failure_categories"] == {"outcome_unknown:other_or_unknown": 1,
                                                     "terminal_failure:compact_source_or_schema": 1}
    assert "private source text" not in str(result)
