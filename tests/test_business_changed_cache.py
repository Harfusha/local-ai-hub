"""Confirmed new file digest retires only stale derived page/term identities."""
from contextlib import closing
import hashlib
import json

import pytest

from test_business_relevance import add, fixture_store


def test_confirmed_edits_do_not_starve_bounded_ranked_business_search(tmp_path, monkeypatch):
    from local_ai_hub import preprocess_cards

    root = tmp_path / "source"
    root.mkdir()
    p = fixture_store(tmp_path)
    p.deterministic = p.code_index = None
    p._sqlite_write_retries = 1
    original = "Payment refund requires captured invoice"
    for i in range(20):
        add(p, root, f"a-{i:02}.rules", [original])
    add(p, root, "z-current.rules", ["Payment refund has another requirement"])
    with closing(p._connect()) as con, con:
        con.execute("INSERT INTO project_cards VALUES(?,?,?,?)", (str(root), "fixture",
            json.dumps({"business_logic_page_scan": {"status": "complete"}}), 0))
    before = p.search_project_business_logic(str(root), "payment refund", match_mode="relevant")
    assert len(before["matches"]) == 4
    for i in range(20):
        relative = f"a-{i:02}.rules"
        (root / relative).write_text("Superseded synthetic source\n", encoding="utf-8")
        assert p.fast_update_file(str(root), relative)["success"]
    observed = []
    actual = preprocess_cards._project_business_logic_evidence
    def counted(*args, **kwargs):
        observed.append(args[1][0]["path"])
        return actual(*args, **kwargs)
    monkeypatch.setattr(preprocess_cards, "_project_business_logic_evidence", counted)
    result = p.search_project_business_logic(str(root), "payment refund", match_mode="relevant")
    with closing(p._connect()) as con:
        pages = [row[0] for row in con.execute("SELECT path FROM project_business_logic_pages ORDER BY path")]
        terms = {row[0] for row in con.execute("SELECT DISTINCT path FROM project_business_logic_terms")}
    assert [row["path"] for row in result["matches"]] == ["z-current.rules"], (result, observed, pages, terms)
    assert observed == pages == ["z-current.rules"]
    assert terms == {"z-current.rules"}


def _pages(p, root, path):
    with closing(p._connect()) as con:
        return {row[0]:row[1] for row in con.execute(
            "SELECT input_digest,draft_json FROM project_business_logic_pages WHERE root=? AND path=?",(str(root),path))}


def _terms(p, root, path):
    with closing(p._connect()) as con:
        return {tuple(row) for row in con.execute(
            "SELECT input_digest,term FROM project_business_logic_terms WHERE root=? AND path=?",(str(root),path))}


def test_only_canonical_old_unmixed_drafts_retired_and_aba_current_preserved(tmp_path):
    from copy import deepcopy
    from local_ai_hub.preprocess_cards import _business_logic_page_digest
    from local_ai_hub.business_search_revision import delete_superseded_business_pages
    root = tmp_path / "source"; root.mkdir()
    other = tmp_path / "other"; other.mkdir()
    p=fixture_store(tmp_path); p.deterministic=p.code_index=None; p._sqlite_write_retries=1
    relative="payment.rules"
    add(p,root,relative,["Payment refund old requirement"])
    add(p,other,relative,["Payment refund old requirement"])
    old_id,raw=next(iter(_pages(p,root,relative).items()))
    old=json.loads(raw)
    other_pages,other_terms=_pages(p,other,relative),_terms(p,other,relative)
    current_bytes=b"Payment refund restored requirement\n"
    current=hashlib.sha256(current_bytes).hexdigest()
    new=deepcopy(old)
    new["evidence"][0]["source"]["content_digest"]=current
    new_id=_business_logic_page_digest(new)
    mixed=deepcopy(old)
    mixed["evidence"].append(deepcopy(new["evidence"][0]))
    mixed_id=_business_logic_page_digest(mixed)
    foreign=deepcopy(old)
    foreign["evidence"][0]["source"]["path"]="elsewhere.rules"
    foreign_id=_business_logic_page_digest(foreign)
    unknown=deepcopy(old)
    unknown["evidence"][0]["source"]["content_digest"]="unknown"
    unknown_id=_business_logic_page_digest(unknown)
    reviewed=deepcopy(old)
    reviewed["epistemic_class"]="manual_reviewed"
    reviewed["evidence"][0]["source"]["quote"]="private synthetic evidence"
    reviewed_id=_business_logic_page_digest(reviewed)
    duplicate=raw.replace('"evidence":', '"evidence": [], "evidence":',1)
    preserved={new_id:json.dumps(new),mixed_id:json.dumps(mixed),foreign_id:json.dumps(foreign),
               unknown_id:json.dumps(unknown),reviewed_id:json.dumps(reviewed),
               "bad-sha":raw,"malformed":"{invalid","duplicate":duplicate}
    with closing(p._connect()) as con,con:
        for digest,text in preserved.items():
            con.execute("INSERT INTO project_business_logic_pages VALUES(?,?,?,?,0)",(str(root),relative,digest,text))
            con.execute("INSERT INTO project_business_logic_terms VALUES(?,?,?,?)",(str(root),"valid-term",relative,digest))
        # Stale ownership is ignored even given an otherwise valid expected digest.
        delete_superseded_business_pages(con,str(root),{relative:current})
    assert _pages(p,root,relative)=={old_id:raw,**preserved}
    (root/relative).write_bytes(current_bytes)
    assert p.fast_update_file(str(root),relative)["success"]
    assert _pages(p,root,relative)==preserved
    assert {row[0] for row in _terms(p,root,relative)} == set(preserved)
    assert _pages(p,other,relative)==other_pages and _terms(p,other,relative)==other_terms


def test_same_content_and_unpersisted_editor_buffer_preserve_cached_page(tmp_path, monkeypatch):
    from local_ai_hub import preprocess_cards
    root=tmp_path/"source"; root.mkdir(); relative="payment.rules"
    p=fixture_store(tmp_path); p.deterministic=p.code_index=None; p._sqlite_write_retries=1
    add(p,root,relative,["Payment refund requires captured invoice"])
    pages,terms=_pages(p,root,relative),_terms(p,root,relative)
    def unexpected(*a,**kw):
        pytest.fail("unchanged or unverified buffer must not revalidate page digest")
    monkeypatch.setattr(preprocess_cards,"_business_logic_page_digest",unexpected)
    assert p.fast_update_file(str(root),relative)["success"]
    assert p.fast_update_file(str(root),relative,"unsaved synthetic editor buffer")["success"]
    assert _pages(p,root,relative)==pages and _terms(p,root,relative)==terms


@pytest.mark.parametrize("mode",["watcher","hash","hash_stale_owner"])
def test_actual_hash_and_watcher_retire_changed_canonical_page(tmp_path, mode, monkeypatch):
    from unittest.mock import MagicMock
    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub.preprocess_cards import _business_logic_page_digest, _project_business_logic_evidence
    from local_ai_hub.repo_tools import RepositoryTools

    root=tmp_path/"source";root.mkdir();path=root/"public.py"
    path.write_text("def refund(amount):\n    if amount < 0:\n        raise ValueError('invalid payment refund')\n",encoding="utf-8")
    config={"server":{"state_dir":str(tmp_path/"state")},"preprocessing":{"enabled":False,"fs_watcher_enabled":False}}
    rag=MagicMock();rag.workspace_id.return_value="workspace"
    p=ProjectPreprocessor(config,services=MagicMock(),rag=rag,scheduler=MagicMock(),runtime=MagicMock(),repo_tools=RepositoryTools(config))
    def row():
        with closing(p._connect()) as con:
            return dict(con.execute("SELECT * FROM projects WHERE root=?",(str(root),)).fetchone())
    try:
        p.enabled=True;p._yield=lambda:False
        assert p.register(str(root))["success"]
        assert p._step_inventory(row())
        assert p._step_hash(row())
        with closing(p._connect()) as con,con:
            selected=con.execute("""SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model
                   FROM file_refs f LEFT JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=? AND f.path=?""",
                (str(root),path.name)).fetchone()
            original=selected["content_hash"]
            inventory=_project_business_logic_evidence(str(root),[selected],total_files=1,max_evidence=64,per_file_limit=64)
            assert inventory["evidence"]
            digest=_business_logic_page_digest(inventory)
            draft={**inventory,"status":"generated_draft"}
            con.execute("INSERT INTO project_business_logic_pages VALUES(?,?,?,?,0)",(str(root),path.name,digest,json.dumps(draft)))
            con.execute("INSERT INTO project_business_logic_terms VALUES(?,?,?,?)",(str(root),"refund",path.name,digest))
        path.write_text("def refund(amount):\n    return amount\n",encoding="utf-8")
        if mode=="watcher":
            assert p._step_incremental_inventory(row(),{path.name})
        else:
            assert p._step_inventory(row())
            # The full inventory has only stat evidence, not an accepted digest yet.
            assert len(_pages(p,root,path.name))==1
            if mode=="hash_stale_owner":
                pool=p._hash_pool()
                class Handoff:
                    def map(self, fn, items):
                        results=list(pool.map(fn,items))
                        with closing(p._connect()) as con,con:
                            con.execute("UPDATE file_refs SET generation=generation+1,updated_at=updated_at+1 WHERE root=? AND path=?",(str(root),path.name))
                        return results
                monkeypatch.setattr(p,"_hash_pool",lambda:Handoff())
                assert not p._step_hash(row())
                assert len(_pages(p,root,path.name))==1
                assert len(_terms(p,root,path.name))==1
                monkeypatch.setattr(p,"_hash_pool",lambda:pool)
            assert p._step_hash(row())
        with closing(p._connect()) as con:
            identity=con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path=?",(str(root),path.name)).fetchone()[0]
        assert identity == hashlib.sha256(path.read_bytes()).hexdigest() != original
        assert _pages(p,root,path.name)=={} and not _terms(p,root,path.name)
    finally:
        p.close()


def test_writer_rollback_keeps_previous_ref_and_draft(tmp_path):
    import sqlite3
    root=tmp_path/"source";root.mkdir();relative="payment.rules"
    p=fixture_store(tmp_path);p.deterministic=p.code_index=None;p._sqlite_write_retries=1
    add(p,root,relative,["Payment refund requires captured invoice"])
    pages,terms=_pages(p,root,relative),_terms(p,root,relative)
    with closing(p._connect()) as con,con:
        before=con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path=?",(str(root),relative)).fetchone()[0]
        con.execute("CREATE TRIGGER reject_cache_prune BEFORE DELETE ON project_business_logic_pages BEGIN SELECT RAISE(ABORT,'synthetic prune failure'); END")
    (root/relative).write_text("synthetic confirmed change",encoding="utf-8")
    with pytest.raises(sqlite3.IntegrityError,match="synthetic prune failure"):
        p.fast_update_file(str(root),relative)
    with closing(p._connect()) as con:
        assert con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path=?",(str(root),relative)).fetchone()[0] == before
    assert _pages(p,root,relative)==pages and _terms(p,root,relative)==terms
