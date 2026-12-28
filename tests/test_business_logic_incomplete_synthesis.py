"""Known incomplete business generation cannot become a completed draft."""
from threading import RLock
import json
from types import SimpleNamespace

import pytest

from local_ai_hub import preprocess_cards as cards, repo_knowledge_discovery
from local_ai_hub.preprocess import _NonRetryablePreprocessingError, _RetryablePreprocessingError
from test_business_logic_adaptive_page_retry import _Page, _response


_FLAGS = [
    {"partial":True},{"complete":False},{"final_response_produced":False},
    {"final_response_status":"incomplete"},{"timed_out":True},
    {"operation_not_started":True},{"done":False},{"terminal":False},
    {"_business_response_complete":False},{"_business_response_complete":None},
    {"error":"incomplete"},{"_lah_repetition_loop_detected":True},
    {"success":1},{"success":"yes"},
]


@pytest.mark.parametrize("flag",_FLAGS+[
    {"output_truncated":True},{"stop_reason":"length"},{"cancelled":True},
    {"prompt_budget":{"truncated":True}},
])
def test_known_incomplete_page_response_does_not_merge_or_retry(monkeypatch,flag):
    page = _Page(monkeypatch,lambda evidence,_:{
        **_response(evidence),"model":"selected","retryable":True,**flag},count=4)
    try:
        draft,progress = page.run()
        assert draft["status"] == "evidence_only"
        assert not draft["summary"] and not draft["rules"]
        assert draft["uncited_evidence_count"] == 4
        assert draft["failed_evidence_count"] == 4
        assert draft["synthesis_stop_reason"] == "backend_generation_failed"
        assert draft["generation_failure_code"] == "backend_output_incomplete"
        assert "synthesis_receipt" not in draft
        assert progress["status"] == "partial"
        assert len(page.calls) == 1
        page.reset_scan()
        assert page.run()[0] == draft
        assert len(page.calls) == 1
    finally:
        page.finish()


def test_incomplete_later_batch_retains_confirmed_claims_and_receipt(monkeypatch):
    def respond(evidence,n):
        return {**_response(evidence),"model":"selected",
                **({"complete":False,"retryable":True} if n>1 else {})}
    page = _Page(monkeypatch,respond,count=8)
    try:
        assert page.once()
        prior = page.draft()
        assert prior["status"] == "in_progress" and len(prior["rules"]) == 4
        page.model = "not-credited"
        draft,progress = page.run()
        assert draft["status"] == "partial_evidence"
        assert draft["rules"] == prior["rules"]
        assert draft["summary"] == prior["summary"]
        assert draft["summary_evidence_ids"] == prior["summary_evidence_ids"]
        assert draft["uncited_evidence_count"] == 4
        assert draft["synthesis_receipt"] == prior["synthesis_receipt"]
        assert progress["status"] == "partial"
        assert len(page.calls) == 2
    finally:
        page.finish()


def _overview(monkeypatch,respond):
    monkeypatch.setattr(repo_knowledge_discovery,"source_business_scan_enabled",lambda *a:False)
    page = _Page(monkeypatch,respond,count=4)
    page.con.execute("DELETE FROM project_cards")
    page.con.execute("CREATE TABLE module_cards(root TEXT,module TEXT,revision_hash TEXT,card_json TEXT)")
    page.con.commit()
    page.config = {}
    page.services = SimpleNamespace(repo_profile=lambda *_:{},repo_map=lambda *a:{})
    page.deterministic = SimpleNamespace(project_card=lambda *a:{
        "success":True,"confidence":1,"card":{"summary":"overview"}})
    page.background_gpu = SimpleNamespace(ready=lambda:True)
    page._stats_lock = RLock()
    page._stats = {"deterministic_project_hits":0,"project_generations":0}
    page._obsolete_module_names = lambda *a:set()
    page._project_business_inventory_with_links = lambda *a:page.inventory
    page._project_profile = lambda *a:{}
    page._derived_epistemic_class = lambda *a:"llm_draft"
    page._set_project = lambda *a,**k:None
    page._finish_project_card_step = lambda *a:None

    def generate(model,prompt,system,schema,output,source):
        assert (model,output,source) == ("configured",1400,"preprocess:project")
        evidence = json.loads(prompt)["business_logic_evidence"]
        page.calls.append(len(evidence))
        return page.respond(evidence,len(page.calls))

    page._run_background_generate = generate
    row = {"root":page.root,"phase":"file_card_enrichment","structural_hash":"fixed"}
    return page,row


@pytest.mark.parametrize("flag",_FLAGS)
def test_known_incomplete_project_response_only_publishes_deterministic_fallback(monkeypatch,flag):
    page,row = _overview(monkeypatch,lambda evidence,_:{
        **_response(evidence),"model":"selected","retryable":True,**flag})
    try:
        assert cards.PreprocessCardsMixin._step_project(page,row)
        _,stored = page.observe()
        assert stored["summary"] == "overview"
        draft = stored["business_logic"]
        assert draft["status"] == "source_candidates"
        assert draft["synthesis_error"] == "backend_output_incomplete"
        assert draft["rules"] and all(item.get("source_candidate") is True for item in draft["rules"])
        assert "synthesis_receipt" not in draft
        assert len(page.calls) == 1
        assert cards.PreprocessCardsMixin._step_project(page,row)
        assert len(page.calls) == 1
        assert page.observe()[1] == stored
    finally:
        page.finish()


@pytest.mark.parametrize("flag,code",[
    ({"outcome_unknown":True},"backend_outcome_unknown"),
    ({"output_truncated":True},"backend_output_truncated"),
    ({"stop_reason":"length"},"backend_output_truncated"),
])
def test_project_existing_unknown_and_truncated_outcomes_remain_nonretryable(monkeypatch,flag,code):
    page,row = _overview(monkeypatch,lambda evidence,_:{**_response(evidence),**flag})
    try:
        with pytest.raises(_NonRetryablePreprocessingError) as err:
            cards.PreprocessCardsMixin._step_project(page,row)
        assert err.value.error_code == code
        assert page.con.execute("SELECT COUNT(*) FROM project_cards").fetchone()[0] == 0
        assert len(page.calls) == 1
    finally:
        page.finish()


def test_project_preempted_response_does_not_publish_or_reclassify(monkeypatch):
    page,row = _overview(monkeypatch,lambda evidence,_:{
        **_response(evidence),"preempted":True,"operation_not_started":True})
    try:
        assert cards.PreprocessCardsMixin._step_project(page,row) is False
        assert page.con.execute("SELECT COUNT(*) FROM project_cards").fetchone()[0] == 0
        assert len(page.calls) == 1
    finally:
        page.finish()

def test_confirmed_unstarted_resource_deferral_is_not_a_semantic_retry(monkeypatch):
    page = _Page(monkeypatch,lambda *_:{
        "success":False,"terminal":True,"retryable":False,"operation_not_started":True,
        "last_admission_state":"rejected","last_admission_reason":"system_memory_pressure",
    },count=4)
    try:
        with pytest.raises(_RetryablePreprocessingError) as err:
            page.once()
        assert err.value.retry_after_seconds == 60
        assert page.draft() is None
        assert len(page.calls) == 1
    finally:
        page.finish()


def test_incomplete_project_response_with_no_deterministic_candidate_cannot_publish_navigation(monkeypatch):
    page,row = _overview(monkeypatch,lambda *_:{})
    page.deterministic = None
    def generate(model,prompt,system,schema,output,source):
        assert (model,output,source) == ("configured",2050,"preprocess:project")
        page.calls.append(1)
        return {"success":True,"model":"selected","complete":False,
                "data":{"architecture":"plausible but incomplete navigation",
                        "business_logic":_response(json.loads(prompt)["business_logic_evidence"])["data"]["business_logic"]}}
    page._run_background_generate = generate
    try:
        with pytest.raises(_NonRetryablePreprocessingError) as err:
            cards.PreprocessCardsMixin._step_project(page,row)
        assert err.value.error_code == "backend_generation_failed"
        assert page.con.execute("SELECT COUNT(*) FROM project_cards").fetchone()[0] == 0
        assert len(page.calls) == 1
    finally:
        page.finish()
