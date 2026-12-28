"""Generated business rules must survive multi-topic natural task retrieval."""
import asyncio
import hashlib
import json
import threading
import time
from contextlib import closing
from types import SimpleNamespace
import pytest
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_cards import (_business_logic_page_digest, _business_logic_draft_terms, _project_business_logic_evidence,
                                           _validated_project_business_logic, _source_business_logic_candidates)
from local_ai_hub.service_hybrid_context import _append_business_logic_context
from local_ai_hub.repo_tools_search_backend import RepoToolsSearchBackendMixin

QUERY = "Implement payment refund and booking cancellation after expired reservation"
RELEVANT = {"payment.rules", "booking.rules"}

def fixture_store(state):
    p=ProjectPreprocessor.__new__(ProjectPreprocessor)
    p.db_path=state/"preprocess.sqlite3"
    p._sqlite_busy_seconds=.1
    p._db_lock=threading.RLock()
    p._init_db()
    return p

def add(p,root,path,statements,*,generated_count=None,generated=None):
    file=root/path
    file.write_text("\n".join(statements)+"\n",encoding="utf-8")
    sha=hashlib.sha256(file.read_bytes()).hexdigest()
    card={"business_rules":statements,"evidence":[{"field":"business_rules","value":s,"quote":s} for s in statements]}
    card_key=hashlib.sha256(str(file).encode()).hexdigest()
    scope=p._root(str(root))
    with closing(p._connect()) as con:
        con.execute("INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at) VALUES(?,?,?,?,?,?,?)",(card_key,sha,"fixture-card","fixture",json.dumps(card),0,0))
        con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",(scope,path,sha,file.stat().st_size,1,card_key,0))
        row=con.execute("SELECT f.path,f.content_hash,f.card_key,c.card_json,c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=? AND f.path=?",(scope,path)).fetchone()
        inventory=_project_business_logic_evidence(scope,[row],total_files=1,max_evidence=64,per_file_limit=64)
        assert len(inventory["evidence"])==len(statements),inventory
        digest=_business_logic_page_digest(inventory)
        if generated is None:
            count=len(statements) if generated_count is None else generated_count
            generated={"rules":[{"statement":s,"evidence_ids":[f"E{i+1}"]} for i,s in enumerate(statements[:count])]}
        draft=_validated_project_business_logic(generated,inventory)
        assert draft["status"]=="generated_draft",draft
        assert all("title" not in rule for rule in draft["rules"])
        draft=_source_business_logic_candidates(draft,per_kind_limit=64)
        con.execute("INSERT INTO project_business_logic_pages VALUES(?,?,?,?,?)",(scope,path,digest,json.dumps(draft),0))
        con.executemany("INSERT INTO project_business_logic_terms VALUES(?,?,?,?)",((scope,t,path,digest) for t in _business_logic_draft_terms(path,draft)))
        con.commit()

@pytest.fixture
def prepared(tmp_path):
    root=tmp_path/"fixture-root";root.mkdir()
    other=tmp_path/"other-root";other.mkdir()
    p=fixture_store(tmp_path)
    add(p,root,"payment.rules",["Payment refund requires captured invoice", "Tax code must exist"])
    add(p,root,"booking.rules",["Booking cancellation requires expired reservation", "Identity check must pass"])
    add(p,root,"ambiguous.rules",["Payment must be recorded", "Booking may exist"])
    add(p,root,"noise.rules",["Implement unrelated feature"])
    add(p,other,"foreign.rules",["Payment refund booking cancellation expired reservation"])
    scope=p._root(str(root))
    with closing(p._connect()) as con:
        con.execute("INSERT INTO project_cards VALUES(?,?,?,?)",(scope,"fixture",json.dumps({"business_logic_page_scan":{"status":"complete"}}),0))
        con.commit()
    # The real lexical term extractor, with the same normal configured term cap.
    class Tools(RepoToolsSearchBackendMixin):
        max_search_terms=8
    return SimpleNamespace(root=str(root),preprocessor=p,repo_tools=Tools())

def test_ordinary_context_recovers_both_topics_not_ambiguous_or_foreign(prepared):
    f=prepared
    start=time.perf_counter()
    packed=_append_business_logic_context(f,{"success":True,"context":"Source context","estimated_tokens":2},f.root,QUERY,4096)
    elapsed=time.perf_counter()-start
    meta=packed["business_logic_context"]
    assert meta["included_count"]==2,(meta,elapsed)
    assert {s["sources"][0]["path"] for s in meta["included"]}==RELEVANT
    assert all(len(s["sources"][0]["content_digest"])==64 for s in meta["included"])
    assert "Tax code" not in packed["context"] and "Identity check" not in packed["context"]
    assert meta["coverage_complete"] is False

def test_explicit_all_terms_stays_exact(prepared):
    f=prepared
    assert f.preprocessor.search_project_business_logic(f.root,"payment refund booking cancellation")["matches"]==[]
    found=f.preprocessor.search_project_business_logic(f.root,"payment refund")
    assert [m["path"] for m in found["matches"]]==["payment.rules"]

def test_relevant_mode_preserves_stale_and_root_fences(prepared):
    from pathlib import Path
    f=prepared
    (Path(f.root)/"booking.rules").write_text("Cancelled fixture changed after index\n")
    result=f.preprocessor.search_project_business_logic(f.root,QUERY,match_mode="relevant")
    assert result["status"]=="available" and result["stale_candidates"]==1
    assert [r["path"] for r in result["matches"]]==["payment.rules"]
    assert result["pagination_status"]=="not_requested" and "next_query" not in result
    assert result["minimum_claim_overlap"]==2
    assert "Tax code" not in json.dumps(result)

def test_ranked_exact_overlap_first_and_stable_tie(prepared):
    from pathlib import Path
    f=prepared
    add(f.preprocessor,Path(f.root),"z-exact.rules",["Payment refund booking cancellation"])
    add(f.preprocessor,Path(f.root),"a-tie.rules",["Payment refund may be pending"])
    add(f.preprocessor,Path(f.root),"zz-tie.rules",["Payment refund final requirement"])
    result=f.preprocessor.search_project_business_logic(f.root,"payment refund booking cancellation",match_mode="relevant")
    assert [m["path"] for m in result["matches"]]==["z-exact.rules","a-tie.rules","booking.rules","payment.rules"]
    assert result["truncated"] is True and "next_query" not in result
    assert all(len(m["business_logic"]["rules"])==1 for m in result["matches"])

def test_compound_normalization_is_bounded_and_one_term_only_when_requested(prepared):
    f=prepared
    compound="payment/refund/extra-one/two/three/four/five/six/seven"
    assert f.preprocessor.search_project_business_logic(f.root,compound)["status"]=="invalid_query"
    ranked=f.preprocessor.search_project_business_logic(f.root,compound,match_mode="relevant")
    assert ranked["status"]=="available" and ranked["query_term_count"]==8
    assert [m["path"] for m in ranked["matches"]]==["payment.rules"]
    assert f.preprocessor.search_project_business_logic(f.root,"payment missing",match_mode="relevant")["matches"]==[]
    assert [m["path"] for m in f.preprocessor.search_project_business_logic(f.root,"refund",match_mode="relevant")["matches"]]==["payment.rules"]

def test_budget_does_not_inject_partial_claim(prepared):
    f=prepared
    out=_append_business_logic_context(f,{"success":True,"context":"Source context"},f.root,QUERY,20)
    assert out["context"]=="Source context"
    assert out["business_logic_context"]["status"]=="budget_limited"
    assert out["business_logic_context"]["included_count"]==0

def test_explicit_revision_and_paging_unchanged(prepared):
    from pathlib import Path
    from local_ai_hub.business_logic_commands import business_logic_command
    f=prepared
    add(f.preprocessor,Path(f.root),"other.rules",["Payment refund has another requirement"])
    first=f.preprocessor.search_project_business_logic(f.root,"payment refund",limit=1)
    assert [m["path"] for m in first["matches"]]==["other.rules"] and first["truncated"] is True
    cmd,(offset,revision,terms)=business_logic_command(first["next_query"])
    assert cmd=="search_page"
    second=f.preprocessor.search_project_business_logic(f.root,terms,limit=1,offset=offset,expected_revision=revision)
    assert [m["path"] for m in second["matches"]]==["payment.rules"] and second["truncated"] is False
    add(f.preprocessor,Path(f.root),"new.rules",["Payment refund current replacement"])
    changed=f.preprocessor.search_project_business_logic(f.root,terms,limit=1,offset=offset,expected_revision=revision)
    assert changed["status"]=="search_changed" and changed["matches"]==[]
    assert f.preprocessor.search_project_business_logic(f.root,terms,limit=1,offset=offset,expected_revision=revision,match_mode="relevant")["status"]=="invalid_query"

def test_candidate_and_query_limits_no_unbounded_source_scan(prepared,monkeypatch):
    from pathlib import Path
    from local_ai_hub import preprocess_cards
    f=prepared
    # Twenty stale candidates sort before the valid one. The one-shot context
    # probes at most sixteen and explicitly declares remaining candidates.
    for i in range(20):
        path=f"a-{i:02}.rules"
        add(f.preprocessor,Path(f.root),path,["Payment refund booking cancellation"])
        (Path(f.root)/path).write_text("changed after index\n")
    calls=[];original=preprocess_cards._project_business_logic_evidence
    def counted(*args,**kwargs):
        calls.append(args[1][0]["path"]);return original(*args,**kwargs)
    monkeypatch.setattr(preprocess_cards,"_project_business_logic_evidence",counted)
    result=f.preprocessor.search_project_business_logic(f.root,"payment refund booking cancellation",match_mode="relevant")
    assert len(calls)==16 and result["stale_candidates"]==16
    assert result["truncated"] is True and result["matches"]==[]

def test_sdk_explicit_exact_uses_current_database(prepared,tmp_path,monkeypatch):
    from local_ai_hub import mcp_server,http_server,inprocess_transport
    from local_ai_hub.config import load_config
    from local_ai_hub.client import HubClient
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.mcp_client_adapter import _MCPHubClientAdapter
    from local_ai_hub.operational_mode import set_operational_mode
    f=prepared
    state=tmp_path/"sdk-state";state.mkdir()
    cfgpath=tmp_path/"config.toml";cfgpath.write_text('[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir='+json.dumps(str(state))
        +'\n[hardware]\nprofile="cpu"\nauto_tune=false\n[security]\nallowed_roots='+json.dumps([f.root])+'\n[telemetry]\nmode="off"\n')
    cfg=load_config(cfgpath,probe_hardware=False,include_capability_evidence=False);set_operational_mode(state,"active")
    from local_ai_hub.service_hybrid_context import _hybrid_context
    from types import MethodType
    service=SimpleNamespace(config=cfg,preprocessor=f.preprocessor,repo_tools=f.repo_tools,
                            deterministic=None,rag=None,
                            _repo_cached=lambda _kind,_root,_key,compute:compute(),
                            _hybrid_context_uncached=lambda root,query,**kw:{
                                "success":True,"context":"Synthetic lexical source context","root":root,
                                "query":query,"evidence":[],"estimated_tokens":10})
    service._hybrid_context=MethodType(_hybrid_context,service)
    monkeypatch.setattr(http_server,"APP",SimpleNamespace(config=cfg,preprocessor=f.preprocessor,services=service,telemetry=None))
    monkeypatch.setattr(inprocess_transport,"load_config",lambda *a,**kw:cfg)
    transport=inprocess_transport.InProcessTransport(str(cfgpath));client=HubClient(auto_start=False,inprocess_transport=transport,_loaded_config=cfg)
    monkeypatch.setattr(mcp_server,"CFG",cfg);monkeypatch.setattr(mcp_server,"CLIENT",_MCPHubClientAdapter(client))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER,"record",lambda _event:None)
    old=mcp_server.FEATURES;monkeypatch.setattr(mcp_server,"FEATURES",old);mcp_server._reconcile_feature_catalog(FeatureSet(cfg))
    try:
        for query,expected in [("business logic search payment refund booking cancellation",[]),("business logic search payment refund",["payment.rules"])]:
            args={"action":"knowledge_query","root":f.root,"query":query,"limit":4,"max_response_tokens":8192}
            content,out=asyncio.run(mcp_server.mcp.call_tool("local_ai_repo",args))
            assert out["success"] is True,out
            assert [m["path"] for m in out["business_logic_search"]["matches"]]==expected
            for match in out["business_logic_search"]["matches"]:
                assert match["business_logic"]["evidence"]
        args={"action":"context","root":f.root,"query":QUERY,"mode":"adaptive","max_tokens":4096,
              "max_response_tokens":8192}
        _content,out=asyncio.run(mcp_server.mcp.call_tool("local_ai_repo",args))
        assert out["success"] is True,out
        visible=json.dumps(out,ensure_ascii=False)
        assert "Payment refund requires captured invoice" in visible,out
        assert "Booking cancellation requires expired reservation" in visible,out
        assert "Tax code" not in visible and "Identity check" not in visible
        assert "foreign.rules" not in visible
        assert "payment.rules" in visible and "booking.rules" in visible
    finally:
        mcp_server._reconcile_feature_catalog(old);client.close()

def test_selected_source_generation_receives_matching_drafts_only(prepared):
    from local_ai_hub.service_code_assist import generate_tests
    f=prepared
    prompts=[]
    def fake_generate(model,prompt,*args,**kw):
        prompts.append(prompt)
        return {"success":True,"text":"def test_fixture():\n    assert True\n","done":True,"finish_reason":"stop"}
    service=SimpleNamespace(config={"models":{"primary":"fixture-test-provider"}},preprocessor=f.preprocessor,
                            repo_tools=f.repo_tools,_generate=fake_generate)
    result=generate_tests(service,{"root":f.root,"symbol":"payment_refund","path":"booking_cancellation.py",
                                  "code":"# expired reservation\ndef fixture(): return True","framework":"pytest"})
    assert result["success"] is True,result
    assert len(prompts)==1 and "Payment refund requires captured invoice" in prompts[0]
    assert "Booking cancellation requires expired reservation" in prompts[0]
    assert "Tax code" not in prompts[0] and "Identity check" not in prompts[0] and "foreign.rules" not in prompts[0]
    assert result["business_logic_context"]["included_count"]==2

def test_incomplete_index_never_claims_no_match(prepared):
    f=prepared
    scope=f.preprocessor._root(f.root)
    with closing(f.preprocessor._connect()) as con:
        con.execute("UPDATE project_cards SET card_json=? WHERE root=?",(json.dumps({"business_logic_page_scan":{"status":"in_progress"}}),scope))
        con.commit()
    result=_append_business_logic_context(f,{"success":True,"context":"Source context"},f.root,"unsupported fictitious topic",4096)
    assert result["business_logic_context"]["status"]=="search_incomplete"
    assert result["business_logic_context"]["coverage_complete"] is False

def test_titleless_generated_rule_and_source_candidate_keep_distinct_citations(prepared):
    from pathlib import Path
    from local_ai_hub.knowledge_chat_candidates import draft_chat_statements
    f=prepared
    add(f.preprocessor,Path(f.root),"settlement.rules",[
        "Settlement refund requires provider receipt",
        "Settlement refund requires verified balance",
    ],generated_count=1)
    result=f.preprocessor.search_project_business_logic(f.root,"settlement refund",match_mode="relevant")
    assert result["status"]=="available" and len(result["matches"])==1
    raw=result["matches"][0]["business_logic"]["rules"]
    assert len(raw)==2 and all("title" not in rule for rule in raw)
    projected=draft_chat_statements(result,8)
    assert len(projected)==2
    assert {row["origin_kind"] for row in projected}=={"generated_draft","source_candidate"}
    assert all(row["statement"]==row["title"] and row["sources"][0]["path"]=="settlement.rules" for row in projected)
    packed=_append_business_logic_context(f,{"success":True,"context":"Source context"},f.root,"settlement refund",4096)
    assert "source candidate" in packed["context"].lower()
    assert packed["business_logic_context"]["included_count"]==2
    assert {row["origin_kind"] for row in packed["business_logic_context"]["included"]}=={"generated_draft","source_candidate"}
    assert packed["context"].count("Settlement refund requires provider receipt")==1
    assert packed["context"].count("Settlement refund requires verified balance")==1

def test_titleless_relationship_preserves_exact_endpoints_and_current_citation(prepared):
    from pathlib import Path
    from local_ai_hub.knowledge_chat_candidates import draft_chat_statements
    f=prepared
    statement="Payment account links Refund ledger under settlement"
    generated={"entities":[{"title":"Payment account","statement":"Payment account links Refund ledger","evidence_ids":["E1"]},
                            {"title":"Refund ledger","statement":"Refund ledger links Payment account","evidence_ids":["E1"]}],
               "relationships":[{"source_entity":"Payment account","target_entity":"Refund ledger",
                                 "statement":statement,"evidence_ids":["E1"]}]}
    add(f.preprocessor,Path(f.root),"relation.rules",[statement],generated=generated)
    result=f.preprocessor.search_project_business_logic(f.root,"payment refund",match_mode="relevant")
    relationships=[row for page in result["matches"] for row in page["business_logic"]["relationships"]]
    assert len(relationships)==1 and "title" not in relationships[0]
    projected=[row for row in draft_chat_statements(result,8) if row["kind"]=="relationship"]
    assert len(projected)==1 and projected[0]["title"]=="Payment account → Refund ledger"
    assert projected[0]["statement"]==statement and projected[0]["origin_kind"]=="generated_draft"
    assert projected[0]["sources"][0]["path"]=="relation.rules"
    # Same indexed metadata cannot authorize changed source content.
    (Path(f.root)/"relation.rules").write_text("changed relation fixture\n")
    stale=f.preprocessor.search_project_business_logic(f.root,"payment refund",match_mode="relevant")
    assert not any(row["kind"]=="relationship" for row in draft_chat_statements(stale,8))

def test_title_derivation_never_waives_source_or_privacy_contract():
    from local_ai_hub.knowledge_chat_candidates import draft_chat_statements
    source={"path":"fixture.rules","content_digest":"a"*64,"start_line":1,"end_line":1}
    draft={"rules":[{"statement":"Valid source candidate", "evidence_ids":["E1"], "source_candidate":True},
                    {"statement":"No reference rule", "evidence_ids":["missing"]},
                    {"statement":"password=synthetic-secret-credential", "evidence_ids":["E1"]},
                    {"statement":"Invalid explicit title", "title":False, "evidence_ids":["E1"]},
                    {"statement":"Invalid source digest", "evidence_ids":["E2"]}],
           "relationships":[{"statement":"Missing endpoint", "source_entity":"Present", "evidence_ids":["E1"]}],
           "evidence":[{"id":"E1","source":source},{"id":"E2","source":{**source,"content_digest":"bad"}}]}
    projected=draft_chat_statements({"status":"available","matches":[{"business_logic":draft}]},8)
    assert [row["statement"] for row in projected]==["Valid source candidate"]
    assert projected[0]["origin_kind"]=="source_candidate" and projected[0]["source_candidate"] is True

