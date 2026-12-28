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
            CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT,generation INTEGER);
            CREATE TABLE content_cards(card_key TEXT,card_json TEXT,model TEXT);
            CREATE TABLE project_cards(root TEXT,card_json TEXT);
            CREATE TABLE project_business_logic_pages(root TEXT,path TEXT,input_digest TEXT,draft_json TEXT);
            CREATE TABLE project_business_logic_terms(root TEXT,path TEXT,input_digest TEXT,term TEXT);
            CREATE TABLE business_search_identity(singleton INTEGER,epoch TEXT);
            CREATE TABLE business_search_revisions(root TEXT,revision INTEGER);
            INSERT INTO business_search_identity VALUES(1,\'synthetic\');
            INSERT INTO business_search_revisions VALUES(\'/synthetic\',1);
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
        self.con.execute("INSERT INTO file_refs VALUES(?,?,?,?,?)",("/synthetic","orders.py",self.sha,"key",1))
        self.con.execute("INSERT INTO content_cards VALUES(?,?,?)",("key","{}","fixture"))
        self.con.execute("INSERT INTO project_business_logic_pages VALUES(?,?,?,?)",
                         ("/synthetic","orders.py",self.digest,json.dumps(self.draft)))
        self.con.executemany("INSERT INTO project_business_logic_terms VALUES(?,?,?,?)",
                             (("/synthetic","orders.py",self.digest,t) for t in ("payment","refund")))
        self.con.commit()
        self.sql=[]
        self.deadlines=[]
        self.con.set_trace_callback(self.sql.append)
    def _read_connection(self,**kwargs):
        self.deadlines.append(kwargs["deadline"])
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


def _second_page(store):
    second=deepcopy(store.inventory)
    for item in second["evidence"]:
        item["source"]["path"]="second.py"
    digest=cards._business_logic_page_digest(second)
    draft={**deepcopy(store.draft),"evidence":second["evidence"]}
    store.con.execute("INSERT INTO file_refs VALUES(?,?,?,?,?)",("/synthetic","second.py",store.sha,"key",1))
    store.con.execute("INSERT INTO project_business_logic_pages VALUES(?,?,?,?)",
                      ("/synthetic","second.py",digest,json.dumps(draft)))
    store.con.executemany("INSERT INTO project_business_logic_terms VALUES(?,?,?,?)",
                          (("/synthetic","second.py",digest,t) for t in ("payment","refund")))
    store.con.commit()
    store.sql.clear()
    return second


def _deadline_search(stop_at=None, *, offset=0, expected_revision=None, with_parent=True):
    from contextlib import nullcontext
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
    store=_Store()
    second=_second_page(store)
    parent=MonotonicDeadline(60)
    inventory_calls, quote_calls=[],[]
    def expire():
        parent.shorten_to(MonotonicDeadline(0))
    def inventory(root, rows, **kwargs):
        path=rows[0]["path"]
        inventory_calls.append(path)
        if stop_at=="inventory" and path=="orders.py":
            expire()
        return deepcopy(store.inventory if path=="orders.py" else second)
    def locate(root,path,quotes,**kwargs):
        quote_calls.append(path)
        if stop_at=="second_quote" and path=="second.py":
            expire()
        return {"success":True,"relative_path":path,
                "matches":[{"start_line":1,"end_line":1},{"start_line":2,"end_line":2}]}
    scope=deadline_scope(parent) if with_parent else nullcontext()
    with scope,patch.object(cards,"_project_business_logic_evidence",side_effect=inventory),patch.object(
            source_slice,"locate_source_quotes",side_effect=locate):
        result=store.search_project_business_logic("/synthetic","payment refund",match_mode="all",
                                                   offset=offset,expected_revision=expected_revision)
    assert len(store.sql)==5  # existing candidate/state/revision/catalog SELECTs
    return result,inventory_calls,quote_calls


def test_expired_parent_never_starts_root_or_sql_read():
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
    store=_Store()
    with deadline_scope(MonotonicDeadline(0)),patch.object(store,"_root",side_effect=AssertionError(
            "must not resolve root")),patch.object(store,"_read_connection",side_effect=AssertionError("must not read")):
        result=store.search_project_business_logic("/synthetic","payment refund",match_mode="relevant")
    assert result=={"status":"request_deadline_exceeded","matches":[],"truncated":True,
                    "search_deadline_exceeded":True,"operation_not_started":True}
    assert store.sql==[]


def test_parent_expires_during_db_before_next_read():
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
    store=_Store()
    parent=MonotonicDeadline(0.5)
    initial_deadline=parent.deadline
    def trace(sql):
        store.sql.append(sql)
        if "WITH candidates" in sql:
            parent.shorten_to(MonotonicDeadline(0))
    store.con.set_trace_callback(trace)
    with deadline_scope(parent),patch.object(cards,"_project_business_logic_evidence",side_effect=AssertionError(
            "must not start inventory")):
        result=store.search_project_business_logic("/synthetic","payment refund",match_mode="relevant")
    assert result["status"]=="request_deadline_exceeded" and result["matches"]==[]
    assert result["search_deadline_exceeded"] is True and result["truncated"] is True
    assert len(store.sql)==1 and store.deadlines==[initial_deadline]


def test_parent_expiry_after_inventory_does_not_consume_or_revalidate_row():
    result,inventory,quotes=_deadline_search("inventory")
    assert result["status"]=="request_deadline_exceeded" and result["matches"]==[]
    assert result["truncated"] is True and result["search_deadline_exceeded"] is True
    assert inventory==["orders.py"] and quotes==[] and result["stale_candidates"]==0
    assert result["next_query"].startswith("business logic search page 0 ")
    packed=append_business_logic_context({"success":True,"context":"Technical context"},result,4096)
    assert packed["business_logic_context"]["status"]=="request_deadline_exceeded"
    assert packed["business_logic_context"]["search_deadline_exceeded"] is True


def test_partial_deadline_retains_previous_page_and_exact_unconsumed_cursor():
    result,inventory,quotes=_deadline_search("second_quote")
    assert result["status"]=="available" and [row["path"] for row in result["matches"]]==["orders.py"]
    assert result["truncated"] is True and result["search_deadline_exceeded"] is True
    assert inventory==quotes==["orders.py","second.py"] and result["stale_candidates"]==0
    # Exact continuation text: extract fields independently of the query spaces.
    fields=result["next_query"].split()
    assert fields[:5]==["business","logic","search","page","1"] and len(fields[5])==64
    resumed,inventory,quotes=_deadline_search(offset=1,expected_revision=fields[5],with_parent=False)
    assert resumed["status"]=="available" and [row["path"] for row in resumed["matches"]]==["second.py"]
    assert inventory==quotes==["second.py"] and not resumed["truncated"]
    packed=append_business_logic_context({"success":True,"context":"Technical context"},result,4096)
    assert packed["business_logic_context"]["search_deadline_exceeded"] is True
    assert packed["business_logic_context"]["included_count"]==2


def test_no_parent_preserves_existing_complete_search():
    result,inventory,quotes=_deadline_search(with_parent=False)
    assert result["status"]=="available" and len(result["matches"])==2 and not result["truncated"]
    assert inventory==quotes==["orders.py","second.py"]
    assert "search_deadline_exceeded" not in result and result["stale_candidates"]==0
