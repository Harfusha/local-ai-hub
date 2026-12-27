import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.evidence import EvidenceStore
from local_ai_hub.repo_tools import RepositoryTools


def _engine(root, store, count=12):
    root.mkdir(exist_ok=True)
    rows = []
    for i in range(count):
        path = f'file{i:02}.py'
        (root / path).write_text(f'value = {i}\n', encoding='utf-8')
        rows.append({'path': path, 'line': 1})
    engine = SimpleNamespace(evidence=store, max_evidence=count, repo_tools=RepositoryTools({}), code_index=None)
    engine.merge_overlapping_slices = lambda batch_root, slices: DeterministicEngine.merge_overlapping_slices(engine, batch_root, slices)
    return engine, rows


def _observe(store, monkeypatch):
    original = store._connect
    observations = {'opens': 0, 'statements': []}
    def connect():
        observations['opens'] += 1
        con = original()
        con.set_trace_callback(observations['statements'].append)
        return con
    monkeypatch.setattr(store, '_connect', connect)
    return observations


@pytest.mark.parametrize('count', [1, 12, 64])
def test_exact_indexed_batch_one_transaction_and_same_receipts(tmp_path, monkeypatch, count):
    root = tmp_path / 'repo'
    store = EvidenceStore(tmp_path / 'state')
    engine, rows = _engine(root, store, count)
    observations = _observe(store, monkeypatch)
    items = DeterministicEngine._exact_evidence(engine, str(root), rows)
    assert len(items) == count
    assert all('text' not in item and item.get('evidence_id') for item in items)
    ids = [item['evidence_id'] for item in items]
    assert len(set(ids)) == count
    assert observations['opens'] == 1
    assert sum(stmt.startswith('SELECT 1 FROM evidence WHERE id=') for stmt in observations['statements']) == 0
    assert sum(stmt.startswith('INSERT OR IGNORE INTO evidence_source_provenance') for stmt in observations['statements']) == count
    assert sum(stmt == 'COMMIT' for stmt in observations['statements']) == 1
    assert store.validate_source_provenance(ids, ['indexed'] * count, root=str(root)) is True
    assert store.validate_source_provenance(ids, ['rag'] * count, root=str(root)) is False
    assert store.validate_source_provenance(ids, ['indexed'] * count, root=str(tmp_path / 'other')) is False
    observations['opens'] = 0
    observations['statements'].clear()
    second = DeterministicEngine._exact_evidence(engine, str(root), rows)
    assert second == items
    assert observations['opens'] == 1
    with closing(sqlite3.connect(store.db_path)) as con:
        assert con.execute('SELECT COUNT(*) FROM evidence').fetchone()[0] == count
        assert con.execute('SELECT MIN(hits), MAX(hits) FROM evidence').fetchone() == (2, 2)
        assert con.execute('SELECT COUNT(*) FROM evidence_source_provenance').fetchone()[0] == count


def test_provenance_failure_rolls_back_new_evidence_and_never_advertises_ids(tmp_path):
    root = tmp_path / 'repo'
    store = EvidenceStore(tmp_path / 'state')
    engine, rows = _engine(root, store, 2)
    # Fail the second provenance write: both evidence/provenance rows must roll back.
    with closing(sqlite3.connect(store.db_path)) as con:
        con.execute('''CREATE TRIGGER reject_second_source BEFORE INSERT ON evidence_source_provenance
            WHEN EXISTS (SELECT 1 FROM evidence_source_provenance)
            BEGIN SELECT RAISE(ABORT, 'fixture rejection'); END''')
        con.commit()
    items = DeterministicEngine._exact_evidence(engine, str(root), rows)
    assert len(items) == 2
    assert all('evidence_id' not in item and 'text' not in item for item in items)
    with closing(sqlite3.connect(store.db_path)) as con:
        assert con.execute('SELECT COUNT(*) FROM evidence').fetchone() == (0,)
        assert con.execute('SELECT COUNT(*) FROM evidence_source_provenance').fetchone() == (0,)
        con.execute('DROP TRIGGER reject_second_source')
        con.commit()
    items = DeterministicEngine._exact_evidence(engine, str(root), rows)
    assert store.validate_source_provenance([item['evidence_id'] for item in items], ['indexed'] * 2, root=str(root))


def test_existing_known_source_provenance_is_not_rewritten(tmp_path):
    root = tmp_path / 'repo'
    store = EvidenceStore(tmp_path / 'state')
    engine, rows = _engine(root, store, 1)
    file = root / rows[0]['path']
    digest, lines = engine.repo_tools._read_snapshot(file)
    items = store.put_many(str(root), [{'path': file.name, 'text': lines[0], 'file_sha256': digest, 'start_line': 1, 'end_line': 1}], source_code='artifact')
    eid = items[0]['evidence_id']
    with closing(sqlite3.connect(store.db_path)) as con:
        before = con.execute('SELECT created_at FROM evidence_source_provenance WHERE evidence_id=? AND source_code=?', (eid, 'artifact')).fetchone()
    exact = DeterministicEngine._exact_evidence(engine, str(root), rows)
    assert exact[0]['evidence_id'] == eid
    with closing(sqlite3.connect(store.db_path)) as con:
        after = con.execute('SELECT created_at FROM evidence_source_provenance WHERE evidence_id=? AND source_code=?', (eid, 'artifact')).fetchone()
        assert before == after
        assert con.execute('SELECT source_code FROM evidence_source_provenance WHERE evidence_id=? ORDER BY source_code', (eid,)).fetchall() == [('artifact',), ('indexed',)]


def test_non_batch_fallback_and_empty_rows_keep_existing_behavior(tmp_path, monkeypatch):
    root = tmp_path / 'repo'
    store = EvidenceStore(tmp_path / 'state')
    fallback = SimpleNamespace(put=store.put, record_source_provenance=store.record_source_provenance)
    engine, rows = _engine(root, fallback, 1)
    items = DeterministicEngine._exact_evidence(engine, str(root), rows)
    assert store.validate_source_provenance([items[0]['evidence_id']], ['indexed'], root=str(root))
    engine.evidence = store
    observations = _observe(store, monkeypatch)
    assert DeterministicEngine._exact_evidence(engine, str(root), []) == []
    assert observations['opens'] == 0
