"""Canonical advisory context inherits caller deadlines without weakening its final fence."""
from copy import deepcopy
import hashlib
from pathlib import Path
from unittest.mock import patch

from local_ai_hub import repo_knowledge as knowledge, evidence as evidence_module, repository_scope
from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope


_ROOT="/synthetic"
_BYTES={"orders.py":b"payment = True\n","refund.py":b"refund = True\n"}
_DEADLINE={"status":"request_deadline_exceeded","text":"","needs_revalidation":True}


def _row(id,path):
    record={"kind":"business_rule","id":id,"project_id":"synthetic-project",
            "payload":{"title":"Business rule","statement":f"Statement {id}","layer":"intended"},
            "provenance":{"origin_kind":"human_review"},"relations":[],
            "evidence":[{"schema_version":1,"path":path,"content_digest":hashlib.sha256(_BYTES[path]).hexdigest(),
                         "start_line":1,"end_line":1}]}
    return {"record":record,"revision":hashlib.sha256(id.encode()).hexdigest(),"freshness":"unknown"}


def _build(stop_at=None, *, with_parent=True):
    from contextlib import nullcontext
    rows=[_row("orders","orders.py"),_row("refund","refund.py")]
    parent=MonotonicDeadline(60)
    events=[]
    seen={}
    def observe(name):
        events.append(name)
        if name==stop_at:
            parent.shorten_to(MonotonicDeadline(0))
    class Store:
        def __init__(self,root):
            assert root==_ROOT
            self.root=root
            observe("store")
        def read_epoch(self):
            observe("epoch")
            return "epoch"
        def require_read_epoch(self,epoch):
            assert epoch=="epoch"
            observe("epoch-fence")
        def manifest(self):
            seen["manifest"]=seen.get("manifest",0)+1
            observe(f"manifest-{seen['manifest']}")
            return {"project_id":"synthetic-project"},"manifest"
        def catalog(self,**kwargs):
            assert kwargs=={"verify_sources":False,"max_records":48}
            observe("catalog")
            return {"project_id":"synthetic-project","complete":True,"issues":[],"graph_issues":[],"records":rows}
        def get(self,kind,id,**kwargs):
            assert kwargs=={"verify_sources":False}
            seen[id]=seen.get(id,0)+1
            observe(f"get-{id}-{seen[id]}")
            return next(row for row in rows if row["record"]["id"]==id)
    def digest(source):
        observe(f"hash-{source.name}")
        return hashlib.sha256(_BYTES[source.name]).hexdigest()
    def locate(root,path,strict=True):
        assert root==_ROOT and strict
        return Path(root)/path
    scope=deadline_scope(parent) if with_parent else nullcontext()
    with scope,patch.object(knowledge,"RepoKnowledgeStore",Store),patch.object(
            Path,"is_file",side_effect=lambda:observe("manifest-stat") or True),patch.object(
            evidence_module,"_evidence_path_under_root",side_effect=locate),patch.object(
            evidence_module.EvidenceStore,"_hash_source_file",side_effect=digest),patch.object(
            evidence_module.EvidenceStore,"_git_line_ending_checkout_match",return_value=False):
        result=knowledge.build_knowledge_context(_ROOT,"business rules",token_budget=800)
    return result,events


def test_expired_parent_never_starts_root_authorization_or_manifest_stat():
    with deadline_scope(MonotonicDeadline(0)),patch.object(
            repository_scope,"authorized_repository_root",side_effect=AssertionError("must not authorize root")),patch.object(
            Path,"is_file",side_effect=AssertionError("must not stat manifest")):
        result,budget=knowledge.reserve_knowledge_context({},_ROOT,"business rules",token_budget=1000)
        assert result==_DEADLINE and budget==1000
        assert knowledge.build_knowledge_context(_ROOT,"business rules",token_budget=800)==_DEADLINE


def test_expired_after_root_authorization_does_not_read_manifest():
    parent=MonotonicDeadline(60)
    def authorize(*args):
        parent.shorten_to(MonotonicDeadline(0))
        return _ROOT
    with deadline_scope(parent),patch.object(repository_scope,"authorized_repository_root",side_effect=authorize),patch.object(
            Path,"is_file",side_effect=AssertionError("must not stat manifest")):
        result,budget=knowledge.reserve_knowledge_context({},_ROOT,"business rules",token_budget=1000)
    assert result==_DEADLINE and budget==1000


def test_catalog_or_source_expiry_stops_next_observation_and_never_exposes_unfenced_text():
    result,events=_build("catalog")
    assert result==_DEADLINE and events==["manifest-stat","store","epoch","manifest-1","catalog"]
    result,events=_build("hash-orders.py")
    assert result==_DEADLINE and events[-2:]==["get-orders-1","hash-orders.py"]
    assert "get-refund-1" not in events and "manifest-2" not in events
    result,events=_build("hash-refund.py")
    assert result==_DEADLINE and events[-1]=="hash-refund.py"
    assert "hash-orders.py" in events and "manifest-2" not in events


def test_deadline_during_existing_final_fence_never_returns_prior_statements():
    result,events=_build("manifest-2")
    assert result==_DEADLINE and events[-1]=="manifest-2"
    assert "hash-orders.py" in events and "hash-refund.py" in events
    assert "get-orders-2" not in events
    result,events=_build("get-orders-2")
    assert result==_DEADLINE and events[-1]=="get-orders-2"
    assert "get-refund-2" not in events and "epoch-fence" not in events
    result,events=_build("epoch-fence")
    assert result==_DEADLINE and events[-1]=="epoch-fence"


def test_no_parent_and_valid_current_parent_keep_normal_exact_fence_and_text():
    first,reads=_build(with_parent=False)
    second,reads2=_build()
    assert first==second and reads==reads2
    assert first["records"]==2 and first["status"]=="available" and not first["needs_revalidation"]
    assert reads==["manifest-stat","store","epoch","manifest-1","catalog",
                   "get-orders-1","hash-orders.py","get-refund-1","hash-refund.py",
                   "manifest-2","get-orders-2","get-refund-2","epoch-fence"]
    packed=knowledge.attach_knowledge_context({"success":True,"context":"tech","retrieval":{}},_DEADLINE,token_budget=1000)
    assert packed["context"]=="tech" and packed["success"] is True
    assert packed["retrieval"]["knowledge_context_status"]=="request_deadline_exceeded"
    assert packed["retrieval"]["knowledge_needs_revalidation"] is True
