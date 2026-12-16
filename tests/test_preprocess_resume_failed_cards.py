import sqlite3
import threading
from contextlib import closing

from local_ai_hub.preprocess_registry import PreprocessRegistryMixin


class Registry(PreprocessRegistryMixin):
    def __init__(self, connection, tmp_path):
        self.connection = connection
        self._paused = threading.Event()
        self.pause_marker = tmp_path / 'pause'
        self.battery_pause_marker = tmp_path / 'battery-pause'

    def _write_retry(self, callback, **kwargs):
        return callback(self.connection)

    def _root(self, root):
        return root

    def _rebalance_processing_slots(self, connection, **kwargs):
        pass

    def _wake_all(self):
        pass

    def status(self, root=None):
        return {'success': True}


def test_manual_resume_reopens_only_confirmed_exhausted_card_failures(tmp_path):
    with closing(sqlite3.connect(':memory:')) as con:
        con.executescript('''
            CREATE TABLE projects(root, paused, status, phase, retry_after, next_check_at,
                                  last_requested_at, updated_at);
            CREATE TABLE file_refs(root, content_hash);
            CREATE TABLE file_card_enrichment(content_hash, status, attempts, retry_after,
                                              lease_until, updated_at);
            INSERT INTO projects VALUES ('a',1,'paused','complete',0,0,0,0);
            INSERT INTO file_refs VALUES ('a','failed'), ('a','unknown'), ('a','active'),
                                         ('a','complete'), ('b','other');
            INSERT INTO file_card_enrichment VALUES
                ('failed','failed',3,100,0,0), ('unknown','outcome_unknown',3,100,0,0),
                ('active','running',3,100,9999999999,0), ('complete','complete',3,100,0,0),
                ('other','failed',3,100,0,0);
        ''')
        registry = Registry(con, tmp_path)
        registry.resume('a', source='battery')
        assert con.execute("SELECT attempts FROM file_card_enrichment WHERE content_hash='failed'").fetchone() == (3,)
        registry.resume('a')
        rows = dict(con.execute('SELECT content_hash, attempts FROM file_card_enrichment'))
        assert rows == {'failed': 0, 'unknown': 3, 'active': 3, 'complete': 3, 'other': 3}
        registry.resume()
        assert con.execute("SELECT attempts FROM file_card_enrichment WHERE content_hash='other'").fetchone() == (0,)
