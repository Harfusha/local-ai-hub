"""A provenance route must belong to live evidence and its current insertion."""
from contextlib import closing
import hashlib
import sqlite3

import pytest
from local_ai_hub.evidence import EvidenceStore


def _item(root, text):
    root.mkdir(exist_ok=True)
    source=root/"sample.py"
    content=(text+"\n").encode()
    source.write_bytes(content)
    return {"path":source.name,"file_sha256":hashlib.sha256(content).hexdigest(),
            "start_line":1,"end_line":1,"text":text}


def _routes(store):
    with closing(sqlite3.connect(store.db_path)) as con:
        return {(row[0],row[1],row[2]) for row in con.execute(
            "SELECT evidence_id,root,source_code FROM evidence_source_provenance")}


def test_explicit_clear_removes_related_provenance_and_cannot_reuse_old_route(tmp_path):
    root=tmp_path/"first"
    other=tmp_path/"other"
    store=EvidenceStore(tmp_path/"state")
    item=_item(root,"value = 1")
    foreign=_item(other,"value = 2")
    eid=store.put_many(str(root),[item],source_code="indexed")[0]["evidence_id"]
    assert store.record_source_provenance(eid,root=str(root),source_code="artifact")
    other_id=store.put_many(str(other),[foreign],source_code="rag")[0]["evidence_id"]
    assert store.validate_source_provenance([eid],["indexed"],root=str(root))
    assert store.validate_source_provenance([eid],["artifact"],root=str(root))
    assert store.validate_source_provenance([other_id],["rag"],root=str(other))
    assert len(_routes(store))==3
    store.clear()
    assert store.count()==0
    assert not _routes(store)
    assert not store.validate_source_provenance([eid],["indexed"],root=str(root))
    assert not store.validate_source_provenance([other_id],["rag"],root=str(other))
    assert store.put(str(root),item)==eid
    assert not store.validate_source_provenance([eid],["indexed"],root=str(root))
    assert not store.validate_source_provenance([eid],["artifact"],root=str(root))
    assert store.record_source_provenance(eid,root=str(root),source_code="rag")
    assert _routes(store)=={(eid,str(root),"rag")}


@pytest.mark.parametrize("batch",[False,True])
def test_legacy_orphan_cannot_resurrect_authority_on_exact_reinsert(tmp_path,batch):
    root=tmp_path/"repo"
    root.mkdir()
    source=root/"orders.py"
    lines=["order = 1","order = 2"]
    data=("\n".join(lines)+"\n").encode(); source.write_bytes(data)
    digest=hashlib.sha256(data).hexdigest()
    items=[{"path":source.name,"file_sha256":digest,"start_line":i+1,"end_line":i+1,"text":line}
           for i,line in enumerate(lines)]
    store=EvidenceStore(tmp_path/"state")
    first,existing=[x["evidence_id"] for x in store.put_many(str(root),items,source_code="indexed")]
    for eid in (first,existing):
        assert store.record_source_provenance(eid,root=str(root),source_code="artifact")
    with closing(sqlite3.connect(store.db_path)) as con,con:
        # Legacy clear/interrupted retention left provider rows for an absent ID.
        con.execute("DELETE FROM evidence WHERE id=?",(first,))
    assert not store.has(first)
    assert not store.validate_source_provenance([first],["indexed"],root=str(root))
    assert store.validate_source_provenance([existing],["artifact"],root=str(root))
    if batch:
        assert [x["evidence_id"] for x in store.put_many(str(root),items,source_code="rag")]==[first,existing]
        assert store.validate_source_provenance([first],["rag"],root=str(root))
        assert store.validate_source_provenance([existing],["rag"],root=str(root))
    else:
        assert store.put(str(root),items[0])==first
        assert not store.validate_source_provenance([first],["rag"],root=str(root))
    assert not store.validate_source_provenance([first],["indexed"],root=str(root))
    assert not store.validate_source_provenance([first],["artifact"],root=str(root))
    assert store.validate_source_provenance([existing],["indexed"],root=str(root))
    assert store.validate_source_provenance([existing],["artifact"],root=str(root))
    assert (first,str(root),"indexed") not in _routes(store)


def test_clear_rolls_back_both_evidence_and_provenance_when_related_delete_fails(tmp_path):
    root=tmp_path/"repo"
    item=_item(root,"value = 1")
    store=EvidenceStore(tmp_path/"state")
    eid=store.put_many(str(root),[item],source_code="indexed")[0]["evidence_id"]
    with closing(sqlite3.connect(store.db_path)) as con,con:
        con.execute("CREATE TRIGGER reject_related_clear BEFORE DELETE ON evidence_source_provenance "
                    "BEGIN SELECT RAISE(ABORT,'synthetic clear failure'); END")
    store.clear()
    assert store.has(eid)
    assert store.validate_source_provenance([eid],["indexed"],root=str(root))
    with closing(sqlite3.connect(store.db_path)) as con,con:
        con.execute("DROP TRIGGER reject_related_clear")
    store.clear()
    assert not store.has(eid) and not _routes(store)


@pytest.mark.parametrize("batch",[False,True])
def test_failed_exact_orphan_scrub_rolls_back_reinsert_and_never_advertises_id(tmp_path,batch):
    root=tmp_path/"repo"
    item=_item(root,"value = 1")
    store=EvidenceStore(tmp_path/"state")
    eid=store.put_many(str(root),[item],source_code="indexed")[0]["evidence_id"]
    with closing(sqlite3.connect(store.db_path)) as con,con:
        con.execute("DELETE FROM evidence WHERE id=?",(eid,))
        con.execute("CREATE TRIGGER reject_orphan_scrub BEFORE DELETE ON evidence_source_provenance "
                    "BEGIN SELECT RAISE(ABORT,'synthetic scrub failure'); END")
    if batch:
        returned=store.put_many(str(root),[item],source_code="rag")
        assert "evidence_id" not in returned[0]
    else:
        assert store.put(str(root),item) is None
    assert not store.has(eid)
    assert _routes(store)=={(eid,str(root),"indexed")}
    assert not store.validate_source_provenance([eid],["indexed"],root=str(root))
    with closing(sqlite3.connect(store.db_path)) as con,con:
        con.execute("DROP TRIGGER reject_orphan_scrub")
    assert store.put_many(str(root),[item],source_code="rag")[0]["evidence_id"]==eid
    assert _routes(store)=={(eid,str(root),"rag")}


def test_batch_scrub_is_bounded_to_requested_ids_not_unrelated_orphans(tmp_path,monkeypatch):
    root=tmp_path/"repo"
    root.mkdir()
    source=root/"orders.py"
    lines=[f"order_{i} = {i}" for i in range(252)]
    data=("\n".join(lines)+"\n").encode(); source.write_bytes(data)
    digest=hashlib.sha256(data).hexdigest()
    items=[{"path":source.name,"file_sha256":digest,"start_line":i+1,"end_line":i+1,"text":line}
           for i,line in enumerate(lines)]
    store=EvidenceStore(tmp_path/"state")
    requested,untouched=[x["evidence_id"] for x in store.put_many(str(root),[items[0],items[-1]],source_code="artifact")]
    with closing(sqlite3.connect(store.db_path)) as con,con:
        con.execute("DELETE FROM evidence WHERE id IN (?,?)",(requested,untouched))
    observed=[]
    original=store._connect
    def connect():
        con=original()
        con.set_trace_callback(observed.append)
        return con
    monkeypatch.setattr(store,"_connect",connect)
    result=store.put_many(str(root),items[:251])
    assert len(result)==251 and all(x.get("evidence_id") for x in result)
    assert not store.validate_source_provenance([requested],["artifact"],root=str(root))
    assert not store.validate_source_provenance([untouched],["artifact"],root=str(root))
    assert _routes(store)=={(untouched,str(root),"artifact")}
    # 250 exact IDs per bounded SQLite statement, not a catalog-wide purge or
    # one round trip per individual receipt.
    deletes=[stmt for stmt in observed if stmt.startswith("DELETE FROM evidence_source_provenance")]
    assert len(deletes)==2
    assert all("root=" in stmt and "evidence_id IN (" in stmt and "NOT EXISTS" in stmt for stmt in deletes)
    assert all(untouched not in stmt for stmt in deletes)


def test_provenance_join_requires_the_same_current_root(tmp_path):
    root=tmp_path/"repo"
    item=_item(root,"value = 1")
    store=EvidenceStore(tmp_path/"state")
    eid=store.put_many(str(root),[item],source_code="indexed")[0]["evidence_id"]
    foreign=str(tmp_path/"foreign")
    with closing(sqlite3.connect(store.db_path)) as con,con:
        con.execute("INSERT INTO evidence_source_provenance VALUES(?,?,?,0)",(eid,foreign,"indexed"))
    assert store.validate_source_provenance([eid],["indexed"],root=str(root))
    assert not store.validate_source_provenance([eid],["indexed"],root=foreign)
    assert len(_routes(store))==2  # validation is read-only, not a cleanup action
