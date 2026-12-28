"""Generated test prompts prioritize current source-cited reviewed declarations."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from local_ai_hub.repo_knowledge import RepoKnowledgeStore,build_knowledge_context
from local_ai_hub.service_code_assist import generate_tests
from test_business_relevance import prepared

PROJECT="41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"

def init_manifest(root):
    (root/".local-ai-hub").mkdir()
    (root/".local-ai-hub/project.json").write_text(json.dumps({"schema_version":1,"project_id":PROJECT,"mode":"shared"}))

def record(root,name,statement,path,*,origin="human_review",layer="intended",claim=None,write=False):
    source=root/path
    if write: source.write_text(statement+"\n")
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    payload={"title":name.replace("-"," "),"statement":statement,"layer":layer}
    if claim is not None: payload.update(claim_key=claim[0],claim_value=claim[1])
    row={"schema_version":1,"project_id":PROJECT,"kind":"business_rule","id":name,
         "payload":payload,"provenance":{"origin_kind":origin},"relations":[],
         "evidence":[{"schema_version":1,"path":path,"content_digest":digest,"start_line":1,"end_line":1}]}
    result=RepoKnowledgeStore(root).save(row,expected_revision="",owner="fixture-operator",idempotency_key=name,authorize_write=lambda:True)
    assert result["success"],result
    return row

def generate(f):
    prompts=[]
    def fake_generate(model,prompt,*args,**kw):
        prompts.append(prompt)
        return {"success":True,"text":"def test_fixture():\n    assert True\n","done":True,"finish_reason":"stop"}
    service=SimpleNamespace(config={"models":{"primary":"fixture-test-provider"},"security":{"allowed_roots":[f.root]}},
                            preprocessor=f.preprocessor,repo_tools=f.repo_tools,_generate=fake_generate)
    result=generate_tests(service,{"root":f.root,"symbol":"payment_refund","path":"booking_cancellation.py",
                                  "code":"# expired reservation\ndef fixture(): return True","framework":"pytest"})
    assert result["success"] is True,result
    assert len(prompts)==1
    return result,prompts[0]

def test_current_reviewed_duplicate_not_repeated_and_other_draft_remains(prepared):
    f=prepared;root=Path(f.root);init_manifest(root)
    statement="Payment refund requires captured invoice"
    row=record(root,"refund-review",statement,"payment.rules")
    # Prove the existing authority selects the exact reviewed record with a
    # matching source at this query/budget before examining generated tests.
    knowledge=build_knowledge_context(f.root,"payment refund booking cancellation",token_budget=400)
    assert knowledge["records"]==1 and statement in knowledge["text"],knowledge
    result,prompt=generate(f)
    assert "Repository business declarations" in prompt,prompt
    assert '"origin_kind":"human_review"' in prompt,prompt
    assert prompt.count(statement)==1,prompt
    assert "Booking cancellation requires expired reservation" in prompt,prompt
    assert prompt.index("Repository business declarations") < prompt.index("Project business logic")
    assert result["business_logic_context"]["included_count"]==1
    assert result["business_logic_context"]["reviewed_duplicate_count"]==1

def test_stale_reviewed_record_cannot_suppress_current_source_draft(prepared):
    f=prepared;root=Path(f.root);init_manifest(root)
    statement="Payment refund requires captured invoice"
    record(root,"stale-refund-review","Payment refund requires legacy manual approval","legacy.rules",write=True)
    (root/"legacy.rules").write_text("current source after obsolete review\n")
    result,prompt=generate(f)
    assert "legacy manual approval" not in prompt
    assert statement in prompt
    assert "Booking cancellation requires expired reservation" in prompt
    assert result["business_logic_context"]["included_count"]==2

def test_conflicting_declared_values_explicitly_need_revalidation_and_do_not_dedup(prepared):
    f=prepared;root=Path(f.root);init_manifest(root)
    statement="Payment refund requires captured invoice"
    record(root,"review-intended",statement,"payment.rules",claim=("refund",True))
    record(root,"review-observed","Payment refund does not require captured invoice","conflict.rules",
           layer="observed",claim=("refund",False),write=True)
    result,prompt=generate(f)
    meta=result["business_logic_context"]["declaration_context"]
    assert meta["declared_conflict_candidate_count"]==1 and meta["needs_revalidation"] is True
    assert meta["reviewed_current_count"]==0
    assert "declared_conflict_candidate_needs_revalidation" in prompt
    assert "reviewed_needs_revalidation" in prompt
    assert result["business_logic_context"].get("reviewed_duplicate_count",0)==0
    assert "Project business logic (unverified AI draft)" in prompt

def test_same_words_different_source_never_suppress_draft(prepared):
    f=prepared;root=Path(f.root);init_manifest(root)
    statement="Payment refund requires captured invoice"
    record(root,"review-other-source",statement,"different.rules",write=True)
    result,prompt=generate(f)
    assert prompt.count(statement)==2
    assert result["business_logic_context"]["reviewed_duplicate_count"]==0
    assert result["business_logic_context"]["included_count"]==2
    assert "different.rules" in prompt and "payment.rules" in prompt

def test_reviewed_context_survives_optional_generated_store_failure(prepared,monkeypatch):
    f=prepared;root=Path(f.root);init_manifest(root)
    record(root,"refund-review","Payment refund requires captured invoice","payment.rules")
    monkeypatch.setattr(f.preprocessor,"search_project_business_logic",lambda *a,**kw:(_ for _ in ()).throw(RuntimeError("fixture unavailable")))
    result,prompt=generate(f)
    assert "Repository business declarations" in prompt
    assert '"origin_kind":"human_review"' in prompt
    assert result["business_logic_context"]["status"]=="unavailable"
    assert result["business_logic_context"]["declaration_context"]["reviewed_current_count"]==1

def test_current_reviewed_first_before_unreviewed_or_uncertain_declarations(prepared):
    f=prepared;root=Path(f.root);init_manifest(root)
    record(root,"a-manual","Payment refund requires captured invoice plus manual settlement","manual.rules",origin="manual",write=True)
    record(root,"z-reviewed","Payment refund requires captured invoice","payment.rules")
    # Explicit reviewed status with no source evidence is uncertain, not
    # authority, even when it is lexically stronger than the matching review.
    src={"schema_version":1,"project_id":PROJECT,"kind":"business_rule","id":"a-uncertain",
         "payload":{"title":"Payment refund booking cancellation","statement":"Payment refund requires booking cancellation","layer":"intended"},
         "provenance":{"origin_kind":"human_review"},"relations":[],"evidence":[]}
    assert RepoKnowledgeStore(root).save(src,expected_revision="",owner="fixture-operator",idempotency_key="uncertain",authorize_write=lambda:True)["success"]
    result,prompt=generate(f)
    meta=result["business_logic_context"]["declaration_context"]
    assert meta["reviewed_current_count"]==1
    assert '"id":"z-reviewed"' in prompt
    if '"id":"a-manual"' in prompt:
        assert prompt.index('"id":"z-reviewed"') < prompt.index('"id":"a-manual"')
    if '"id":"a-uncertain"' in prompt:
        assert prompt.index('"id":"z-reviewed"') < prompt.index('"id":"a-uncertain"')
        assert "reviewed_needs_revalidation" in prompt

def test_declaration_lookup_runs_only_once_in_existing_bounded_share(prepared,monkeypatch):
    f=prepared;root=Path(f.root);init_manifest(root)
    record(root,"refund-review","Payment refund requires captured invoice","payment.rules")
    from local_ai_hub import repo_knowledge
    from local_ai_hub.budget import estimate_tokens
    catalog=RepoKnowledgeStore.catalog;status=repo_knowledge.EvidenceStore.portable_source_status
    catalogs=[];source_checks=[]
    def counted_catalog(self,*args,**kwargs):
        catalogs.append(kwargs.copy());return catalog(self,*args,**kwargs)
    def counted_status(*args,**kwargs):
        source_checks.append(args[0]);return status(*args,**kwargs)
    monkeypatch.setattr(RepoKnowledgeStore,"catalog",counted_catalog)
    monkeypatch.setattr(repo_knowledge.EvidenceStore,"portable_source_status",staticmethod(counted_status))
    result,prompt=generate(f)
    assert catalogs==[{"verify_sources":False,"max_records":48}]
    assert len(source_checks)==1
    assert result["business_logic_context"]["declaration_context"]["reviewed_current_count"]==1
    # The reviewed and generated additions never expand the existing 640
    # augmentation; source content is still the separate technical input.
    assert result["business_logic_context"]["reviewed_duplicate_count"]==1
    base = "File: booking_cancellation.py\nSymbol: payment_refund\n\n```\n# expired reservation\ndef fixture(): return True\n```\n\n"
    rendered=prompt.split("for this code:\n\n",1)[1].split("Requirements:\n",1)[0]
    assert estimate_tokens(rendered) <= estimate_tokens(base)+640

def test_excluded_root_never_reads_declarations_or_preprocessing(prepared,monkeypatch):
    f=prepared;root=Path(f.root);init_manifest(root)
    record(root,"refund-review","Payment refund requires captured invoice","payment.rules")
    from local_ai_hub import repo_knowledge
    monkeypatch.setattr(RepoKnowledgeStore,"catalog",lambda *a,**kw:pytest.fail("unauthorized catalog"))
    monkeypatch.setattr(f.preprocessor,"search_project_business_logic",lambda *a,**kw:pytest.fail("unauthorized draft search"))
    unrelated=root.parent/"other-allowed";unrelated.mkdir()
    prompts=[]
    service=SimpleNamespace(config={"models":{"primary":"fixture-test-provider"},"security":{"allowed_roots":[str(unrelated)]}},
                            preprocessor=f.preprocessor,repo_tools=f.repo_tools,
                            _generate=lambda model,prompt,*a,**kw:(prompts.append(prompt) or {"success":True,"text":"def test_fixture():\n    assert True\n","done":True,"finish_reason":"stop"}))
    result=generate_tests(service,{"root":f.root,"symbol":"payment_refund","code":"def fixture(): return True","framework":"pytest"})
    assert result["success"] is True
    assert "Repository business declarations" not in prompts[0] and "Project business logic" not in prompts[0]
