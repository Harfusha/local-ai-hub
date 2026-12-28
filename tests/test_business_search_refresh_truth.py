"""Quote revalidation after page admission cannot be reported as a true no-match."""
from copy import deepcopy
import hashlib
import json
import sqlite3
from unittest.mock import patch

from local_ai_hub import preprocess_cards as cards, source_slice
from local_ai_hub.knowledge_chat_candidates import append_business_logic_context
from local_ai_hub.preprocess_storage import PreprocessStorageMixin


class _MemoryConnection(sqlite3.Connection):
    def close(self):
        pass


class _Store:
    _root=staticmethod(lambda root:root)
    search_project_business_logic=PreprocessStorageMixin.search_project_business_logic

    def __init__(self):
        self.con=sqlite3.connect(":memory:",factory=_MemoryConnection)
        self.con.row_factory=sqlite3.Row
        self.con.executescript("""
            CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT);
            CREATE TABLE content_cards(card_key TEXT,card_json TEXT,model TEXT);
            CREATE TABLE project_cards(root TEXT,card_json TEXT);
            CREATE TABLE project_business_logic_pages(root TEXT,path TEXT,input_digest TEXT,draft_json TEXT);
            CREATE TABLE project_business_logic_terms(root TEXT,path TEXT,input_digest TEXT,term TEXT);
        """)
        self.con.execute("INSERT INTO project_cards VALUES(?,?)",("/synthetic",json.dumps({
            "business_logic_page_scan":{"status":"complete"}})))
        self.source = "Payment refund requires captured invoice.\nLate payment refund requires review.\n"
        self.sha=hashlib.sha256(self.source.encode()).hexdigest()
        evidence=[{"id":f"source-{i}","kind":"business_rule","statement":quote,
                   "source":{"path":"orders.py","content_digest":self.sha,"quote":quote,
                              "start_line":i+1,"end_line":i+1}}
                  for i,quote in enumerate(self.source.splitlines())]
        self.inventory={"status":"evidence_only","epistemic_class":"llm_draft","coverage":{},"evidence":evidence}
        self.digest=cards._business_logic_page_digest(self.inventory)
        self.draft={**self.inventory,"status":"generated_draft","summary":"","summary_evidence_ids":[],
                    "rules":[{"statement":item["statement"],"evidence_ids":[item["id"]]} for item in evidence],
                    "entities":[],"relationships":[],"processes":[]}
        self.con.execute("INSERT INTO file_refs VALUES(?,?,?,?)",("/synthetic","orders.py",self.sha,"key"))
        self.con.execute("INSERT INTO content_cards VALUES(?,?,?)",("key","{}","fixture"))
        self.con.execute("INSERT INTO project_business_logic_pages VALUES(?,?,?,?)",
                         ("/synthetic","orders.py",self.digest,json.dumps(self.draft)))
        self.con.executemany("INSERT INTO project_business_logic_terms VALUES(?,?,?,?)",
                             (("/synthetic","orders.py",self.digest,t) for t in ("payment","refund")))
        self.con.commit()
        self.sql=[]
        self.con.set_trace_callback(self.sql.append)
    def _read_connection(self,**kwargs):
        return self.con


def _search(*, observation="unavailable", drift=False):
    store = _Store()
    inventory_calls, quote_calls = [], []
    def inventory(root, rows, **kwargs):
        assert root=="/synthetic" and len(rows)==1
        inventory_calls.append(rows[0]["path"])
        observed=deepcopy(store.inventory)
        if drift:
            observed["evidence"][0]["source"]["content_digest"]="0"*64
        return observed
    def locate(root,path,quotes,**kwargs):
        assert root=="/synthetic" and path=="orders.py"
        assert kwargs["expected_file_sha256"]==store.sha
        quote_calls.append(tuple(quotes))
        if observation=="unavailable":
            return {"success":False}
        if observation=="partial":
            matches=[{"start_line":1,"end_line":1},None]
        else:
            matches=[{"start_line":1,"end_line":1},{"start_line":2,"end_line":2}]
        return {"success":True,"relative_path":path,"matches":matches}
    # Inventory admission and the subsequent quote revalidation are separate
    # actual product observations of synthetic fixtures; no real source IO.
    with patch.object(cards,"_project_business_logic_evidence",side_effect=inventory),patch.object(
            source_slice,"locate_source_quotes",side_effect=locate):
        found=store.search_project_business_logic("/synthetic","payment refund",match_mode="relevant")
    assert inventory_calls==["orders.py"]
    assert len(quote_calls)==(0 if drift else 1)
    assert len(store.sql)==2
    packed=append_business_logic_context({"success":True,"context":"Technical context"},found,4096)
    return found,packed


def test_all_cited_sources_unavailable_after_inventory_is_search_incomplete():
    found,packed=_search()
    assert found["status"]=="available" and found["page_scan_status"]=="complete"
    assert found["matches"]==[] and not found["truncated"]
    assert found["stale_candidates"]==1
    meta=packed["business_logic_context"]
    assert meta["status"]=="search_incomplete" and meta["stale_candidates"]==1
    assert meta["included_count"]==0 and packed["context"]=="Technical context"


def test_partial_current_claims_remain_usable_with_truthful_stale_candidate():
    found,packed=_search(observation="partial")
    assert found["stale_candidates"]==1 and len(found["matches"])==1
    draft=found["matches"][0]["business_logic"]
    assert draft["freshness"]=="stale_or_unavailable" and draft["status"]=="partial_evidence"
    assert len(draft["rules"])==1 and draft["rules"][0]["evidence_ids"]==["source-0"]
    meta=packed["business_logic_context"]
    assert meta["stale_candidates"]==1 and meta["included_count"]==1
    assert meta["coverage_complete"] is False
    assert "Payment refund requires captured invoice." in packed["context"]
    assert "Late payment refund requires review." not in packed["context"]


def test_matching_source_and_earlier_digest_mismatch_keep_existing_truth():
    fresh,packed=_search(observation="matching")
    assert fresh["stale_candidates"]==0 and len(fresh["matches"][0]["business_logic"]["rules"])==2
    assert packed["business_logic_context"]["included_count"]==2
    assert "stale_candidates" not in packed["business_logic_context"]
    stale,packed=_search(drift=True)
    assert stale["stale_candidates"]==1 and stale["matches"]==[]
    assert packed["business_logic_context"]["status"]=="search_incomplete"
    assert packed["business_logic_context"]["stale_candidates"]==1
