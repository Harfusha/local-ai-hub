"""Ordinary adaptive context must not repeat an already attached reviewed claim."""
import asyncio
import json
from pathlib import Path
from types import MethodType,SimpleNamespace
import pytest
from local_ai_hub.service_context import ServiceContextMixin
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from test_business_relevance import prepared
from test_reviewed_generation_context import init_manifest,record

QUERY="payment refund booking cancellation"
RULE="Payment refund requires captured invoice"

def service(f,base="Synthetic lexical source context",cfg=None):
    cfg=cfg or {"security":{"allowed_roots":[f.root]}}
    instance=SimpleNamespace(config=cfg,preprocessor=f.preprocessor,repo_tools=f.repo_tools,
                             deterministic=None,rag=None,
                             _repo_cached=lambda _kind,_root,_key,compute:compute(),
                             _hybrid_context_uncached=lambda root,query,**kw:{
                                 "success":True,"context":base,"root":root,"query":query,"evidence":[],"estimated_tokens":10})
    instance._hybrid_context=MethodType(ServiceContextMixin._hybrid_context,instance)
    return instance

def pack(f,instance=None,max_tokens=4096,quality_first=True):
    return (instance or service(f))._hybrid_context(f.root,QUERY,workspace=None,max_tokens=max_tokens,quality_first=quality_first,
                                                  context_identity={"project_config_digest":""})

def test_ordinary_actual_wrapper_dedups_exact_current_review_without_extra_authority_reads(prepared,monkeypatch):
    f=prepared;root=Path(f.root);init_manifest(root);record(root,"refund-review",RULE,"payment.rules")
    from local_ai_hub import repo_knowledge
    catalog=RepoKnowledgeStore.catalog;status=repo_knowledge.EvidenceStore.portable_source_status
    catalogs=[];source_checks=[]
    def counted_catalog(self,*a,**kw):
        catalogs.append(kw);return catalog(self,*a,**kw)
    def counted_status(*a,**kw):
        source_checks.append(a[0]);return status(*a,**kw)
    monkeypatch.setattr(RepoKnowledgeStore,"catalog",counted_catalog)
    monkeypatch.setattr(repo_knowledge.EvidenceStore,"portable_source_status",staticmethod(counted_status))
    out=pack(f)
    assert out["success"] is True and out["knowledge_context_digest"]
    assert out["context"].count(RULE)==1,out["context"]
    assert "Booking cancellation requires expired reservation" in out["context"]
    assert out["business_logic_context"]["reviewed_duplicate_count"]==1
    assert out["business_logic_context"]["included_count"]==1
    assert catalogs==[{"verify_sources":False,"max_records":48}] and len(source_checks)==1
    assert "_business_logic_context_pending" not in out

def test_same_words_different_source_not_suppressed(prepared):
    f=prepared;root=Path(f.root);init_manifest(root);record(root,"refund-review",RULE,"other.rules",write=True)
    out=pack(f)
    assert out["context"].count(RULE)==2
    assert out["business_logic_context"]["reviewed_duplicate_count"]==0
    assert out["business_logic_context"]["included_count"]==2

def test_conflicting_review_cannot_suppress_draft(prepared):
    f=prepared;root=Path(f.root);init_manifest(root)
    record(root,"review-intended",RULE,"payment.rules",claim=("refund",True))
    record(root,"review-observed","Payment refund does not require captured invoice","conflict.rules",layer="observed",
           claim=("refund",False),write=True)
    out=pack(f)
    assert RULE in out["context"] and out["business_logic_context"]["included_count"]==2
    assert out["business_logic_context"].get("reviewed_duplicate_count",0)==0

def test_unattached_review_never_claims_duplicate_suppression(prepared):
    f=prepared;root=Path(f.root);init_manifest(root);record(root,"refund-review",RULE,"payment.rules")
    out=pack(f,service(f,"large lexical fixture " * 5000))
    assert out["retrieval"]["knowledge_context_status"]=="budget_omitted"
    assert out["business_logic_context"].get("reviewed_duplicate_count",0)==0
    assert "knowledge_context_digest" not in out
    assert "_business_logic_context_pending" not in out

def test_deterministic_early_return_still_does_not_search_generated_drafts(prepared,monkeypatch):
    f=prepared;root=Path(f.root);init_manifest(root);record(root,"refund-review",RULE,"payment.rules")
    instance=service(f)
    instance.deterministic=SimpleNamespace(context_pack=lambda *a,**kw:{"success":True,"context":"Deterministic fixture","evidence":[]})
    instance.deterministic_query=lambda *a,**kw:{"success":True,"confidence":.95,"facts":["fixture"]}
    monkeypatch.setattr(f.preprocessor,"search_project_business_logic",lambda *a,**kw:pytest.fail("deterministic early path must not search drafts"))
    out=pack(f,instance,quality_first=False)
    assert out["context_source"]=="deterministic" and RULE in out["context"]
    assert "business_logic_context" not in out and "_business_logic_context_pending" not in out

def test_actual_sdk_reviewed_dedup_preserves_source_claim_and_budget(prepared,tmp_path,monkeypatch):
    from local_ai_hub import mcp_server,http_server,inprocess_transport
    from local_ai_hub.config import load_config
    from local_ai_hub.client import HubClient
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.mcp_client_adapter import _MCPHubClientAdapter
    from local_ai_hub.operational_mode import set_operational_mode
    from local_ai_hub.budget import estimate_tokens
    f=prepared;root=Path(f.root);init_manifest(root);record(root,"refund-review",RULE,"payment.rules")
    state=tmp_path/"sdk-state";state.mkdir()
    cfgpath=tmp_path/"config.toml";cfgpath.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='+json.dumps(str(state))
        +'\n[hardware]\nprofile="cpu"\nauto_tune=false\n[security]\nallowed_roots='+json.dumps([f.root])+'\n[telemetry]\nmode="off"\n')
    cfg=load_config(cfgpath,probe_hardware=False,include_capability_evidence=False);set_operational_mode(state,"active")
    monkeypatch.setattr(http_server,"APP",SimpleNamespace(config=cfg,preprocessor=f.preprocessor,services=service(f,cfg=cfg),telemetry=None))
    monkeypatch.setattr(inprocess_transport,"load_config",lambda *a,**kw:cfg)
    transport=inprocess_transport.InProcessTransport(str(cfgpath));client=HubClient(auto_start=False,inprocess_transport=transport,_loaded_config=cfg)
    monkeypatch.setattr(mcp_server,"CFG",cfg);monkeypatch.setattr(mcp_server,"CLIENT",_MCPHubClientAdapter(client))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER,"record",lambda _event:None)
    old=mcp_server.FEATURES;monkeypatch.setattr(mcp_server,"FEATURES",old);mcp_server._reconcile_feature_catalog(FeatureSet(cfg))
    try:
        args={"action":"context","root":f.root,"query":QUERY,"mode":"adaptive","max_tokens":4096,"max_response_tokens":8192}
        _content,out=asyncio.run(mcp_server.mcp.call_tool("local_ai_repo",args))
        assert out["success"] is True,out
        assert out["context"].count(RULE)==1 and "Booking cancellation requires expired reservation" in out["context"]
        assert estimate_tokens(out["context"])<=4096
        assert out["business_logic_context"]["reviewed_duplicate_count"]==1
        assert out["business_logic_context"]["included_count"]==1
        assert "_business_logic_context_pending" not in out
    finally:
        mcp_server._reconcile_feature_catalog(old);client.close()
