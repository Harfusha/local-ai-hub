"""Synthetic page retry tests; no model, project checkout or host required."""
from __future__ import annotations

import json
import sqlite3
from threading import RLock
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub import preprocess_cards as cards
from local_ai_hub.budget import estimate_tokens
from local_ai_hub.preprocess_card_store import PreprocessCardStoreMixin


class _MemoryConnection(sqlite3.Connection):
    def close(self):
        # The real page step opens/closes several reader/writer observations.
        # Keep this synthetic in-memory database alive for the fixture.
        pass


class _Page:
    root = "synthetic-project"
    path = "order.py"

    def __init__(self, monkeypatch, respond, *, count=16, budget=20000):
        self.cfg = {}
        self._db_lock = RLock()
        self.con = sqlite3.connect(":memory:", factory=_MemoryConnection)
        self.con.row_factory = sqlite3.Row
        self.con.executescript("""
            CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT);
            CREATE TABLE content_cards(card_key TEXT,card_json TEXT,model TEXT);
            CREATE TABLE project_cards(root TEXT,revision_hash TEXT,card_json TEXT,updated_at REAL);
            CREATE TABLE project_business_logic_pages(root TEXT,path TEXT,input_digest TEXT,draft_json TEXT,updated_at REAL,
                UNIQUE(root,path,input_digest));
            CREATE TABLE project_business_logic_terms(root TEXT,term TEXT,path TEXT,input_digest TEXT);
        """)
        self.con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (self.root,self.path,"digest","card"))
        self.con.execute("INSERT INTO content_cards VALUES(?,?,?)", ("card","{}","configured"))
        self.evidence = [{"id": f"id-{i}", "kind": "business_rule",
                          "statement": f"Order rule {i}.",
                          "source": {"path": self.path, "quote": f"order rule {i} is checked"}}
                         for i in range(count)]
        self.inventory = {"status": "evidence_only", "coverage": {}, "evidence": self.evidence}
        monkeypatch.setattr(cards, "_project_business_logic_evidence", lambda *a, **k: self.inventory)
        monkeypatch.setattr(cards, "_background_prompt_policy", lambda *a: SimpleNamespace(
            profile=lambda *a, **k: SimpleNamespace(prompt_budget_tokens=budget)))
        self.respond = respond
        self.calls = []
        self.supplied_statements = []
        self.yielded = False
        self.step = cards.PreprocessCardsMixin._step_business_logic_pages.__get__(self)
        self.reset_scan()

    def reset_scan(self):
        card = {"business_logic": {}, "business_logic_page_scan": {"status": "pending", "after_path": ""}}
        self.con.execute("DELETE FROM project_cards WHERE root=?", (self.root,))
        self.con.execute("INSERT INTO project_cards VALUES(?,?,?,0)", (self.root, "revision", json.dumps(card)))
        self.con.commit()

    def _connect(self):
        return self.con

    def _write_retry(self, callback):
        result = callback(self.con)
        self.con.commit()
        return result

    def _gpu_yield(self):
        return self.yielded

    def _configured_preprocessing_model(self):
        return "configured"

    _generated_card_data = staticmethod(PreprocessCardStoreMixin._generated_card_data)
    _file_card_deferral_delay = staticmethod(PreprocessCardStoreMixin._file_card_deferral_delay)

    def _run_background_generate(self, model, prompt, system, schema, output, source):
        assert (model, output, source) == ("configured", 1400, "preprocess:project_business_page")
        evidence = json.loads(prompt)["business_logic_evidence"]
        aliases = [item["id"] for item in evidence]
        assert aliases == [f"E{i+1}" for i in range(len(evidence))]
        citations = schema["properties"]["business_logic"]["properties"]["rules"]["items"]["properties"]["evidence_ids"]
        assert citations["items"]["enum"] == aliases
        cost = sum(estimate_tokens(s) for s in (prompt,system,json.dumps(schema,ensure_ascii=False,separators=(",",":"))))
        self.calls.append((len(evidence),cost,"summary-only claim" in system))
        self.supplied_statements.append([item["statement"] for item in evidence])
        result = self.respond(evidence, len(self.calls))
        if isinstance(result.get("data"),dict):
            Draft202012Validator(schema).validate(result["data"])
        return result

    def observe(self):
        current = self.con.execute("SELECT revision_hash,card_json FROM project_cards WHERE root=?", (self.root,)).fetchone()
        return current,json.loads(current["card_json"])

    def once(self):
        current,card = self.observe()
        before = len(self.calls)
        result = self.step({"root": self.root}, current, card)
        assert len(self.calls) <= before + 1
        return result

    def run(self):
        for _ in range(50):
            _,card = self.observe()
            if card["business_logic_page_scan"]["status"] != "pending":
                return self.draft(),card["business_logic_page_scan"]
            assert self.once()
        raise AssertionError("unbounded page retry")

    def draft(self):
        row = self.con.execute("SELECT draft_json FROM project_business_logic_pages").fetchone()
        return json.loads(row["draft_json"]) if row else None

    def finish(self):
        sqlite3.Connection.close(self.con)


def _response(evidence, *, limit=4, reject=False):
    # A deterministic constrained-output stand-in, not a measured model.
    summary = evidence[0]["statement"] if limit and not reject else "Order rule 999."
    return {"success":True,"data":{"business_logic":{
        "summary":summary,"summary_evidence_ids":[evidence[0]["id"]],"processes":[],"entities":[],"relationships":[],
        "rules":[{"statement":"Order rule 999." if reject else item["statement"],"evidence_ids":[item["id"]]}
                 for item in evidence[:limit]],
    }}}


def test_complete_page_and_cached_page_do_not_retry(monkeypatch):
    page = _Page(monkeypatch,lambda evidence,_: _response(evidence), count=4)
    try:
        draft,progress = page.run()
        assert draft["status"] == "generated_draft"
        assert progress["status"] == "complete"
        assert [c[0] for c in page.calls] == [4]
        assert not page.calls[0][2]
        page.reset_scan()
        assert page.run()[0] == draft
        assert len(page.calls) == 1
    finally:
        page.finish()


def test_completed_semantic_failure_retries_uncited_evidence_in_smaller_batches(monkeypatch):
    page = _Page(monkeypatch,lambda evidence,n: _response(evidence,reject=(n == 1)))
    try:
        draft,progress = page.run()
        assert draft["status"] == "generated_draft"
        assert draft["uncited_evidence_count"] == 0
        assert draft["failed_evidence_count"] == 0
        assert draft["citation_retry_round"] == 2
        assert draft["validation_rejection_counts"] == {"unsupported_summary":1,"unsupported_claim":4}
        assert progress["status"] == "complete"
        assert [c[0] for c in page.calls] == [16,8,8,4,4]
        assert [c[2] for c in page.calls] == [False,True,True,True,True]
        assert {ref for claim in draft["rules"] for ref in claim["evidence_ids"]} == {item["id"] for item in page.evidence}
        assert len(draft["rules"]) == 16
    finally:
        page.finish()


def test_partial_claims_preserved_and_already_cited_sources_not_retried(monkeypatch):
    page = _Page(monkeypatch,lambda evidence,_: _response(evidence))
    try:
        draft,progress = page.run()
        assert draft["status"] == "generated_draft"
        assert progress["status"] == "complete"
        assert [c[0] for c in page.calls] == [16,8,4,4]
        assert page.supplied_statements[1:] == [[f"Order rule {i}." for i in range(4,12)],
                                               [f"Order rule {i}." for i in range(12,16)],
                                               [f"Order rule {i}." for i in range(8,12)]]
        assert len(draft["rules"]) == 16
        assert {ref for claim in draft["rules"] for ref in claim["evidence_ids"]} == {item["id"] for item in page.evidence}
    finally:
        page.finish()


def test_exhausted_semantic_retries_remain_evidence_only(monkeypatch):
    page = _Page(monkeypatch,lambda evidence,_: _response(evidence,limit=0))
    try:
        draft,progress = page.run()
        assert draft["status"] == "evidence_only"
        assert draft["uncited_evidence_count"] == 16
        assert draft["citation_retry_round"] == 2
        assert draft["synthesis_stop_reason"] == "citation_no_progress"
        assert progress["status"] == "partial"
        assert [c[0] for c in page.calls] == [16,8,4]
        assert len(draft["evidence"]) == 16
        page.reset_scan()
        page.run()
        assert len(page.calls) == 3
    finally:
        page.finish()


@pytest.mark.parametrize("failure",[
    {"success":False,"outcome_unknown":True},
    {"success":False,"terminal":True,"error_code":"timeout"},
    {"success":True,"output_truncated":True},
    {"success":True,"stop_reason":"length"},
    {"success":True,"cancelled":True},
    {"success":True,"incomplete":True},
    {"success":True,"prompt_budget":{"truncated":True}},
])
def test_transport_failure_never_gets_citation_retry(monkeypatch,failure):
    page = _Page(monkeypatch,lambda *_: failure)
    try:
        draft,progress = page.run()
        assert draft["status"] == "evidence_only"
        assert "citation_retry_round" not in draft
        assert draft["failed_evidence_count"] == 16
        assert progress["status"] == "partial"
        assert len(page.calls) == 1
        page.reset_scan()
        page.run()
        assert len(page.calls) == 1
    finally:
        page.finish()


def test_preemption_and_disabled_mode_do_not_start_semantic_retry(monkeypatch):
    page = _Page(monkeypatch,lambda *_: {"success":False,"preempted":True})
    try:
        page.yielded = True
        assert page.once() is False
        assert not page.calls and page.draft() is None
        page.yielded = False
        assert page.once() is False
        assert len(page.calls) == 1 and page.draft() is None
        page.cfg["disable_llm_card_synthesis"] = True
        assert page.once()
        assert page.observe()[1]["business_logic_page_scan"]["status"] == "disabled"
        assert len(page.calls) == 1
    finally:
        page.finish()


def test_context_failure_no_dispatch_and_no_cached_citation_retry(monkeypatch):
    page = _Page(monkeypatch,lambda *_: pytest.fail("unfit prompt dispatched"),budget=1)
    try:
        draft,progress = page.run()
        assert draft["status"] == "evidence_only"
        assert draft["synthesis_stop_reason"] == "context_budget_exceeded"
        assert not page.calls and progress["status"] == "partial"
        page.reset_scan()
        assert page.run()[0] == draft
        assert not page.calls
    finally:
        page.finish()

def test_source_identity_changes_before_persistence_are_not_published(monkeypatch):
    def respond(evidence,_):
        page.con.execute("UPDATE file_refs SET content_hash='changed' WHERE root=?",(page.root,))
        return _response(evidence)
    page = _Page(monkeypatch,respond,count=4)
    try:
        assert page.once() is False
        assert len(page.calls) == 1
        assert page.draft() is None
        assert page.observe()[1]["business_logic_page_scan"]["after_path"] == ""
    finally:
        page.finish()

def test_all_unsupported_larger_page_stops_after_three_calls_and_preserves_every_excerpt(monkeypatch):
    page = _Page(monkeypatch,lambda evidence,_: _response(evidence,limit=0),count=64)
    try:
        draft,progress = page.run()
        assert draft["status"] == "evidence_only"
        assert draft["uncited_evidence_count"] == 64
        assert draft["evidence"] == page.evidence
        assert draft["synthesis_stop_reason"] == "citation_no_progress"
        assert progress["status"] == "partial"
        assert [c[0] for c in page.calls] == [16,8,4]
    finally:
        page.finish()


def test_no_progress_preserves_prior_claims_and_does_not_stop_later_pages(monkeypatch):
    def respond(evidence,n):
        return _response(evidence,limit=4 if n == 1 or n >= 4 else 0)
    page = _Page(monkeypatch,respond)
    try:
        second_path = "z_order.py"
        second_evidence = [{"id":"second","kind":"business_rule","statement":"Payment rule 42.",
                            "source":{"path":second_path,"quote":"payment rule 42 is checked"}}]
        second_inventory = {"status":"evidence_only","coverage":{},"evidence":second_evidence}
        monkeypatch.setattr(cards,"_project_business_logic_evidence",
                            lambda root,rows,**k: second_inventory if rows[0]["path"] == second_path else page.inventory)
        page.con.execute("INSERT INTO file_refs VALUES(?,?,?,?)",(page.root,second_path,"two","card"))
        page.con.commit()
        for _ in range(3):
            assert page.once()
        first = page.draft()
        assert first["status"] == "partial_evidence"
        assert first["uncited_evidence_count"] == 12
        assert first["synthesis_stop_reason"] == "citation_no_progress"
        assert len(first["rules"]) == 4
        scan = page.observe()[1]["business_logic_page_scan"]
        assert scan["status"] == "pending" and scan["after_path"] == page.path
        assert page.once()
        second = json.loads(page.con.execute("SELECT draft_json FROM project_business_logic_pages WHERE path=?",
                                             (second_path,)).fetchone()["draft_json"])
        assert second["status"] == "generated_draft"
        assert second["uncited_evidence_count"] == 0
        assert [c[0] for c in page.calls] == [16,8,4,1]
    finally:
        page.finish()
