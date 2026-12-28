"""Deterministic bounded local evidence retention on real synthetic SQLite."""
from contextlib import closing
import hashlib
import sqlite3
from types import SimpleNamespace

import pytest

from local_ai_hub import evidence
from local_ai_hub.evidence import EvidenceStore


@pytest.fixture
def retention(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "source.py"
    lines = [f"value_{i:04} = {i}" for i in range(1200)]
    data = ("\n".join(lines) + "\n").encode()
    source.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    now = [1000.001]
    assert int(now[0]*1000)%32 != 0
    monkeypatch.setattr(evidence,"time",SimpleNamespace(time=lambda: now[0]))
    state = tmp_path / "state"
    store = EvidenceStore(state,max_entries=1000)
    statements = []
    connect = store._connect
    def monitored_connect():
        con=connect()
        con.set_trace_callback(statements.append)
        return con
    monkeypatch.setattr(store,"_connect",monitored_connect)
    items = [{"path":source.name,"file_sha256":digest,"start_line":i+1,"end_line":i+1,"text":line}
             for i,line in enumerate(lines)]
    return store, str(root), items, now, statements


def _rows(store):
    with closing(sqlite3.connect(store.db_path)) as con:
        return con.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]


def _counts(statements):
    return sum("SELECT COUNT(*) FROM EVIDENCE" in sql.upper() for sql in statements)


def test_fixed_clock_single_writes_cannot_bypass_configured_retention(retention):
    store, root, items, _, statements = retention
    peak = 0
    returned = []
    for item in items[:1120]:
        eid = store.put(root,item)
        assert eid
        returned.append(eid)
        peak = max(peak,_rows(store))
    assert peak <= store.max_entries
    assert _rows(store) <= store.max_entries
    assert store.has(returned[-1])
    assert not store.has(returned[0])
    assert 1 <= _counts(statements) <= 40


def test_duplicate_batch_and_single_writes_do_not_count_the_table_repeatedly(retention):
    store, root, items, _, statements = retention
    stored = store.put_many(root,items[:20],source_code="indexed")
    assert all(item.get("evidence_id") for item in stored)
    statements.clear()
    for _ in range(40):
        repeated = store.put_many(root,items[:20],source_code="indexed")
        assert [x["evidence_id"] for x in repeated] == [x["evidence_id"] for x in stored]
        assert store.put(root,items[0]) == stored[0]["evidence_id"]
    assert _counts(statements)==0
    assert _rows(store)==20
    assert store.validate_source_provenance([stored[0]["evidence_id"]],["indexed"],root=root)


def test_two_store_instances_reconcile_external_inserts_with_bounded_stride(retention):
    store, root, items, _, statements = retention
    assert len(store.put_many(root,items[:990])) == 990
    second = EvidenceStore(store.db_path.parent,max_entries=1000)
    observed = []
    connect = second._connect
    def monitored_connect():
        con=connect()
        con.set_trace_callback(observed.append)
        return con
    second._connect=monitored_connect
    assert second.put(root,items[990])
    peak = _rows(store)
    for i in range(991,1011,2):
        assert store.put(root,items[i])
        peak = max(peak,_rows(store))
        assert second.put(root,items[i+1])
        peak = max(peak,_rows(store))
    # The per-instance estimate is not a global transactional row counter.
    # Between reconciliations external inserts can consume a bounded stride.
    assert peak <= store.max_entries + 31
    assert _rows(store) <= store.max_entries
    assert _counts(observed)>=2  # initial observation and predicted cap crossing


def test_prune_preserves_recent_evidence_and_removes_only_evicted_provenance(retention):
    store, root, items, now, statements = retention
    stored = store.put_many(root,items[:1000],source_code="indexed")
    ids = {x["evidence_id"] for x in stored}
    hot = stored[0]["evidence_id"]
    assert len(ids)==1000
    now[0]+=10.0
    assert store.get(hot,verify=False,root=root)["success"]
    now[0]+=1.0
    added = store.put_many(root,[items[1000]],source_code="rag")[0]["evidence_id"]
    assert _rows(store)==968  # retained original slack32
    with closing(sqlite3.connect(store.db_path)) as con:
        live={row[0] for row in con.execute("SELECT id FROM evidence")}
        provenance={row[0] for row in con.execute("SELECT evidence_id FROM evidence_source_provenance")}
    assert provenance==live
    assert hot in live and added in live
    evicted=ids-live
    assert len(evicted)==33
    assert store.validate_source_provenance([hot],["indexed"],root=root)
    assert store.validate_source_provenance([added],["rag"],root=root)
    assert not store.validate_source_provenance([min(evicted)],["indexed"],root=root)
    assert _counts(statements)==2


def test_first_writer_repairs_oversized_legacy_state_without_read_only_count(retention, monkeypatch):
    store, root, items, now, _ = retention
    assert len(store.put_many(root,items[:1000],source_code="indexed"))==1000
    # Simulate previously unbounded persisted rows with exact synthetic source IDs.
    with closing(sqlite3.connect(store.db_path)) as con, con:
        for item in items[1000:1005]:
            eid=store._id(root,item["path"],item["file_sha256"],item["start_line"],item["end_line"],item["text"])
            con.execute("INSERT INTO evidence VALUES(?,?,?,?,?,?,?,?,?,0)",
                        (eid,root,item["path"],item["file_sha256"],item["start_line"],item["end_line"],item["text"],1001.0,1001.0))
    observed=[]
    connect=EvidenceStore._connect
    def monitored_connect(self):
        con=connect(self)
        con.set_trace_callback(observed.append)
        return con
    monkeypatch.setattr(EvidenceStore,"_connect",monitored_connect)
    reopened=EvidenceStore(store.db_path.parent,max_entries=1000)
    assert _rows(reopened)==1005
    assert _counts(observed)==0
    target=reopened._id(root,items[1004]["path"],items[1004]["file_sha256"],items[1004]["start_line"],items[1004]["end_line"],items[1004]["text"])
    assert reopened.has(target)
    assert _counts(observed)==0 and _rows(reopened)==1005
    # A duplicate is still an authorized writer, and establishes the first count.
    now[0] = 1002.0
    assert reopened.put(root,items[1004])==target
    assert _counts(observed)==1 and _rows(reopened)==968
    assert reopened.has(target)
    for _ in range(8):
        assert reopened.put(root,items[1004])==target
    assert _counts(observed)==1


def test_failed_prune_rolls_back_insert_and_retention_estimate(retention):
    store,root,items,_,statements=retention
    stored=store.put_many(root,items[:1000],source_code="indexed")
    assert _rows(store)==1000 and _counts(statements)==1
    old=stored[0]["evidence_id"]
    with closing(sqlite3.connect(store.db_path)) as con, con:
        con.execute("CREATE TRIGGER reject_retention BEFORE DELETE ON evidence "
                    "BEGIN SELECT RAISE(ABORT,'synthetic retention failure'); END")
    assert store.put(root,items[1000]) is None
    assert _rows(store)==1000
    assert store.validate_source_provenance([old],["indexed"],root=root)
    assert _counts(statements)==2
    with closing(sqlite3.connect(store.db_path)) as con, con:
        con.execute("DROP TRIGGER reject_retention")
    added=store.put(root,items[1000])
    assert added and store.has(added)
    assert _rows(store)==968
    assert _counts(statements)==3
