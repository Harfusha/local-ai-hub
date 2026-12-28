"""Explicit non-business context requests never pay for discarded business catalog reads."""
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub import agent_context as context, repo_knowledge as knowledge


def _row(kind, id, *, freshness="matching_sources"):
    payload={"title":"Synthetic rule","statement":f"Statement {id}","layer":"interpretation"}
    if kind=="process":
        payload["flow"]={"entry":"step","steps":[{"id":"step","title":"Step","kind":"terminal"}],"transitions":[]}
    return {"record":{"kind":kind,"id":id,"project_id":"synthetic-project","payload":payload,
                      "provenance":{"origin_kind":"human_review"},
                      "evidence":[{"path":"orders.py"}]}, "freshness":freshness}


def _compile(include_kinds=(), *, unavailable=False):
    catalog_calls=[]
    rows=[_row("business_rule","current"),_row("observation","observation"),
          _row("process","process"),_row("business_rule","stale",freshness="stale")]
    class Store:
        def __init__(self,root,*,read_only):
            assert root=="/synthetic-project" and read_only is True
        def manifest(self):
            return {"project_id":"synthetic-project"},"revision"
        def catalog(self,**kwargs):
            catalog_calls.append(kwargs)
            if unavailable:
                raise ValueError("synthetic catalog unavailable")
            return {"complete":True,"records":rows}
    compiler=context.ContextCompiler(SimpleNamespace(enabled=False))
    request=context.ContextRequest(task_id="task",root="/synthetic-project",include_kinds=include_kinds,token_budget=4000)
    # All other compiler sources are disabled or synthetic. Actual compile
    # and canonical business projection execute, with no repository I/O.
    with patch.object(knowledge,"RepoKnowledgeStore",Store),patch.object(
            context,"_canonical_project_memory_records",return_value=[]):
        result=compiler.compile(request)
    return result,catalog_calls


def test_explicit_nonbusiness_kinds_skip_the_discarded_full_catalog():
    for kinds in (("execution_source",),("git_change_snapshot",),("repository_knowledge",),
                  ("repository_context",),("   ",),(" TASK_GOAL ",)):
        result,calls=_compile(kinds)
        assert calls==[],kinds
        assert not any(e.source_kind.startswith("business_") for e in result.elements)
        if kinds==("repository_context",):
            assert [e.source_kind for e in result.elements]==["repository_context"]


def test_unrequested_unavailable_catalog_does_not_add_warning():
    result,calls=_compile(("repository_context",),unavailable=True)
    assert calls==[]
    assert not any(w["code"]=="business_interpretation_unavailable" for w in result.warnings)
    requested,calls=_compile(("business_rule",),unavailable=True)
    assert calls==[{"verify_sources":True,"max_records":128}]
    assert any(w["code"]=="business_interpretation_unavailable" for w in requested.warnings)


def test_default_and_each_normalized_business_kind_preserve_actual_selection():
    result,calls=_compile()
    assert calls==[{"verify_sources":True,"max_records":128}]
    kinds={e.source_kind for e in result.elements}
    assert {"business_rule","business_process","business_observation","repository_context"}<=kinds
    assert "Statement stale" not in result.text()
    for requested,kind in ((" BUSINESS_RULE ","business_rule"),("Business_Process","business_process"),
                           ("business_observation","business_observation")):
        result,calls=_compile((requested,))
        assert calls==[{"verify_sources":True,"max_records":128}]
        assert [e.source_kind for e in result.elements]==[kind]
        assert "Statement stale" not in result.text()
    result,calls=_compile(("BUSINESS_RULE","repository_context"))
    assert calls==[{"verify_sources":True,"max_records":128}]
    assert {e.source_kind for e in result.elements}=={"business_rule","repository_context"}


def test_explicit_repository_knowledge_still_uses_existing_git_change_path():
    compiler=context.ContextCompiler(SimpleNamespace(enabled=False))
    request=context.ContextRequest(task_id="task",root="/synthetic-project",phase="plan",
                                   include_kinds=("repository_knowledge",),token_budget=4000)
    snapshot=context.ContextElement(element_id="snapshot",source_kind="git_change_snapshot",
        content="synthetic change",estimated_tokens=4,reason="synthetic",
        provenance={"changed_paths":("orders.py",),"snapshot_fingerprint":"scope"})
    with patch.object(compiler,"_git_change_context_element",return_value=snapshot),patch.object(
            context,"_canonical_project_memory_records",return_value=[]),patch.object(
            context,"_canonical_project_business_interpretations") as discarded,patch.object(
            knowledge,"build_knowledge_context",return_value={"status":"available","text":"Current declaration.",
                                                               "needs_revalidation":False}) as selected:
        result=compiler.compile(request)
    assert discarded.call_count==0
    assert selected.call_count==1 and selected.call_args.kwargs["changed_paths"]==("orders.py",)
    assert [element.source_kind for element in result.elements]==["repository_knowledge"]
    assert result.text()=="Current declaration."
