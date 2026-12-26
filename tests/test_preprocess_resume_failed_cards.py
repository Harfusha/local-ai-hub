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


def test_scoped_resume_preserves_an_active_step(tmp_path):
    with closing(sqlite3.connect(':memory:')) as con:
        con.executescript('''
            CREATE TABLE projects(root, paused, status, phase, retry_after, next_check_at,
                                  last_requested_at, updated_at);
            CREATE TABLE file_refs(root, content_hash);
            CREATE TABLE file_card_enrichment(content_hash, status, attempts, retry_after,
                                              lease_until, updated_at);
            INSERT INTO projects VALUES ('a',0,'running','rag',12,34,56,78);
            INSERT INTO projects VALUES ('b',1,'paused','complete',12,34,56,78);
        ''')
        con.execute("ALTER TABLE projects ADD COLUMN inventory_request_generation INTEGER DEFAULT 0")
        con.execute("ALTER TABLE projects ADD COLUMN force_refresh INTEGER DEFAULT 0")
        registry = Registry(con, tmp_path)
        registry.resume('a')
        assert con.execute("SELECT paused,status,phase,retry_after,next_check_at,last_requested_at FROM projects WHERE root='a'").fetchone() == (0,'running','rag',12,34,56)
        registry.resume('b')
        assert con.execute("SELECT paused,status,phase,retry_after FROM projects WHERE root='b'").fetchone() == (0,'queued','inventory',0)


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
        con.execute("ALTER TABLE projects ADD COLUMN inventory_request_generation INTEGER DEFAULT 0")
        con.execute("ALTER TABLE projects ADD COLUMN force_refresh INTEGER DEFAULT 0")
        registry = Registry(con, tmp_path)
        registry.resume('a', source='battery')
        assert con.execute("SELECT attempts FROM file_card_enrichment WHERE content_hash='failed'").fetchone() == (3,)
        registry.resume('a')
        rows = dict(con.execute('SELECT content_hash, attempts FROM file_card_enrichment'))
        assert rows == {'failed': 0, 'unknown': 3, 'active': 3, 'complete': 3, 'other': 3}
        registry.resume()
        assert con.execute("SELECT attempts FROM file_card_enrichment WHERE content_hash='other'").fetchone() == (0,)


def test_battery_recovery_preserves_individual_project_pauses(tmp_path):
    with closing(sqlite3.connect(':memory:')) as con:
        con.executescript('''
            CREATE TABLE projects(root, paused, status, phase, retry_after, next_check_at,
                                  last_requested_at, updated_at);
            INSERT INTO projects VALUES ('manual',1,'paused','inventory',0,0,0,0);
            INSERT INTO projects VALUES ('active',0,'queued','inventory',0,0,0,0);
        ''')
        registry = Registry(con, tmp_path)
        registry.pause(source='battery')
        assert registry._paused.is_set() and registry.battery_pause_marker.exists()
        assert dict(con.execute('SELECT root, paused FROM projects')) == {'manual': 1, 'active': 0}
        # A restarted process restores the global pause from the marker.
        restarted = Registry(con, tmp_path)
        restarted._paused.set()
        restarted.resume(source='battery')
        assert not restarted._paused.is_set() and not restarted.battery_pause_marker.exists()
        assert dict(con.execute('SELECT root, paused FROM projects')) == {'manual': 1, 'active': 0}
        assert dict(con.execute('SELECT root, status FROM projects')) == {'manual': 'paused', 'active': 'queued'}
