from __future__ import annotations

import json
import sqlite3
import uuid

import pytest

from local_ai_hub import debug_traces
from local_ai_hub.debug_traces import DebugTraceStore


@pytest.fixture
def store(monkeypatch):
    # Exercise the actual trace-store schema, update and bounded detail/content
    # readers with a private per-test SQLite memory database, never a project.
    uri = f"file:trace-business-{uuid.uuid4().hex}?mode=memory&cache=shared"
    keeper = sqlite3.connect(uri, uri=True)

    class MemoryPath:
        def resolve(self):
            return self

        def __truediv__(self, _name):
            return self

        @property
        def parent(self):
            return self

        def mkdir(self, **_kwargs):
            pass

        def exists(self):
            return False

    monkeypatch.setattr(debug_traces, "Path", lambda _path: MemoryPath())
    monkeypatch.setattr(DebugTraceStore, "_connect", lambda _self: debug_traces.connect_sqlite(
        uri, uri=True, timeout_seconds=0.25, wal=False,
    ))
    trace_store = DebugTraceStore({"server":{"state_dir":"synthetic-memory-only"},
                                   "telemetry":{"mode":"full"}})
    try:
        yield trace_store
    finally:
        keeper.close()


def metadata():
    return {
        "status":"budget_limited","included_count":2,"omitted_count":1,
        "search_truncated":True,"coverage_complete":False,"page_scan_status":"partial",
        "included":[
            {"origin_kind":"source_candidate","source_candidate":True,
             "statement":"Synthetic private claim","sources":[{"path":"private.py"}]},
            {"origin_kind":"generated_draft","statement":"Synthetic private draft"},
        ],
    }


def raw_response(action, *, long=True, value=None):
    raw = {"success":True,"context":"x" * (12_000 if long else 10)}
    value = metadata() if value is None else value
    if action in {"/api/solve/repo","/api/delegate/repo"}:
        raw["repo_context"] = {"business_logic_context":value}
    else:
        raw["business_logic_context"] = value
    return raw


@pytest.mark.parametrize("action", ["/api/context/pack","/api/generate_tests",
                                    "/api/solve/repo","/api/delegate/repo"])
def test_long_context_response_preserves_only_summary_and_exact_retained_bytes(store, action):
    trace_id = store.start(kind="api_request", action=action, source="http")
    raw = raw_response(action)
    assert store.update(trace_id, response=raw)
    assert store.finish(trace_id, state="done")
    detail = store.detail(trace_id)
    preview = detail["session"]["response"]
    assert preview["truncated"] is True
    assert len(preview["preview"]) == store.CONTENT_PREVIEW_CHARS
    assert "business_logic_context" not in preview["preview"]
    summary = preview["business_logic_context_summary"]
    assert summary == {
        "status":"budget_limited","included_count":2,"omitted_count":1,
        "search_truncated":True,"coverage_complete":False,"page_scan_status":"partial",
        "origin_counts":{"source_candidate":1,"generated_draft":1},
    }
    assert len(json.dumps(summary)) < 512
    assert not any(term in json.dumps(summary) for term in ("Synthetic", "private.py", "statement", "sources"))
    page = store.detail(trace_id, full_payload=True, content_field="response")
    assert page["success"] is True
    content = page["content_page"]
    assert content["has_more"] is False
    assert content["text"] == store._encode(raw)
    assert json.loads(content["text"]) == raw


def test_short_response_is_unchanged_and_old_preview_does_not_invent_receipt(store):
    trace_id = store.start(kind="api_request", action="/api/context/pack", source="http")
    raw = raw_response("/api/context/pack", long=False)
    assert store.update(trace_id, response=raw)
    assert store.detail(trace_id)["session"]["response"] == raw
    # A new current response without metadata cannot retain the old receipt.
    assert store.update(trace_id, response=raw_response("/api/context/pack"))
    assert "business_logic_context_summary" in store.detail(trace_id)["session"]["response"]
    missing = {"success":True,"context":"z"*12_000}
    assert store.update(trace_id, response=missing)
    assert "business_logic_context_summary" not in store.detail(trace_id)["session"]["response"]


@pytest.mark.parametrize("kind,action,raw", [
    ("tool","/api/context/pack",raw_response("/api/context/pack")),
    ("api_request","/api/rag/search",raw_response("/api/context/pack")),
    ("api_request","/api/solve/repo",raw_response("/api/context/pack")),
    ("api_request","/api/context/pack",raw_response("/api/solve/repo")),
    ("api_request","/api/context/pack/extra",raw_response("/api/context/pack")),
])
def test_foreign_trace_or_wrong_metadata_location_never_gets_summary(store, kind, action, raw):
    trace_id = store.start(kind=kind, action=action, source="http")
    assert store.update(trace_id, response=raw)
    assert "business_logic_context_summary" not in store.detail(trace_id)["session"]["response"]


def test_malformed_and_partial_metadata_cannot_invent_origins_or_zero_counts(store):
    trace_id = store.start(kind="api_request", action="/api/generate_tests", source="http")
    raw = raw_response("/api/generate_tests", value={
        "status":"private arbitrary status","included_count":2,"omitted_count":False,
        "search_truncated":"false","coverage_complete":False,"page_scan_status":"private path",
        "included":[{"origin_kind":"source_candidate","source_candidate":True}],
    })
    assert store.update(trace_id, response=raw)
    summary = store.detail(trace_id)["session"]["response"]["business_logic_context_summary"]
    assert summary == {"status":"unknown","included_count":2,"coverage_complete":False}
    raw = raw_response("/api/generate_tests", value={
        "status":"no_match","included_count":0,"omitted_count":0,"included":[],
    })
    assert store.update(trace_id, response=raw)
    summary = store.detail(trace_id)["session"]["response"]["business_logic_context_summary"]
    assert summary == {"status":"no_match","included_count":0,"omitted_count":0,
                       "origin_counts":{"source_candidate":0,"generated_draft":0}}
    raw = raw_response("/api/generate_tests", value={
        "status":"available","included_count":1,"included":[{"origin_kind":"source_candidate"}],
    })
    assert store.update(trace_id, response=raw)
    assert "origin_counts" not in store.detail(trace_id)["session"]["response"]["business_logic_context_summary"]


def test_optional_summary_does_not_make_previous_detail_budget_unreadable(store):
    trace_id = store.start(kind="api_request", action="/api/context/pack", source="http")
    assert store.update(trace_id, response=raw_response("/api/context/pack"))
    result = store.detail(trace_id)
    preview = result["session"]["response"]
    summary_bytes = len(store._encode({"business_logic_context_summary":preview["business_logic_context_summary"]}))
    budget = result["response_bytes"] - summary_bytes // 2
    constrained = store.detail(trace_id, max_bytes=budget)
    assert constrained["success"] is True
    assert constrained["response_bytes"] <= budget
    assert "business_logic_context_summary" not in constrained["session"]["response"]


def test_actual_generated_tests_reviewed_receipt_survives_trace_without_claim_content(store, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import repo_knowledge, repository_scope, model_retirement
    from local_ai_hub.service_code_assist import generate_tests

    root = "synthetic-root"
    reviewed_statement = "Synthetic reviewed requirement"
    provisional_statement = "Synthetic source observation"
    source = {"schema_version":1,"path":"synthetic.py","content_digest":"a"*64,"start_line":1,"end_line":2}
    source2 = {"schema_version":1,"path":"other.py","content_digest":"b"*64,"start_line":3,"end_line":4}
    reviewed = {"kind":"business_rule","statement":reviewed_statement,"source_refs":[source],
                "review_status":"reviewed_current"}
    calls = []

    def authorize(_config, requested):
        assert requested == root
        return root

    def declaration_context(scope, _query, *, token_budget, prioritize_reviewed):
        calls.append(("declarations", scope, token_budget, prioritize_reviewed))
        return {"status":"partial","text":"Repository business declarations: " + reviewed_statement,
                "context_records":[reviewed],"excluded_stale":2,
                "declared_conflict_candidate_count":1,"needs_revalidation":True}

    def generated_search(scope, _query, limit, *, match_mode):
        calls.append(("drafts", scope, limit, match_mode))
        return {"status":"available","match_mode":"relevant","page_scan_status":"complete",
                "truncated":False,"matches":[{"business_logic":{
                    "rules":[{"statement":reviewed_statement,"evidence_ids":["E1"]},
                             {"statement":provisional_statement,"source_candidate":True,"evidence_ids":["E2"]}],
                    "evidence":[{"id":"E1","source":source},{"id":"E2","source":source2}],
                }}]}

    monkeypatch.setattr(repository_scope, "authorized_repository_root", authorize)
    monkeypatch.setattr(repo_knowledge, "build_knowledge_context", declaration_context)
    monkeypatch.setattr(model_retirement, "is_retired_model_on_host", lambda _model: False)
    service = SimpleNamespace(
        config={"models":{"primary":"synthetic-model"}},
        preprocessor=SimpleNamespace(search_project_business_logic=generated_search),
        repo_tools=SimpleNamespace(search_terms=lambda _query:["synthetic", "requirement"]),
        _generate=lambda *_args, **_kwargs: {
            "success":True,"text":"# synthetic test line\n"*900 + "def test_fixture():\n    assert True\n",
            "done":True,"finish_reason":"stop",
        },
    )
    result = generate_tests(service, {"root":root,"symbol":"fixture","path":"synthetic.py",
                                      "code":"def fixture(): return True","framework":"pytest"})
    assert result["success"] is True
    assert calls == [("declarations",root,398,True),("drafts",root,4,"relevant")]
    meta = result["business_logic_context"]
    assert meta["included_count"] == 1 and meta["reviewed_duplicate_count"] == 1
    assert meta["declaration_context"] == {
        "status":"partial","included_count":1,"reviewed_current_count":1,
        "excluded_stale_count":2,"declared_conflict_candidate_count":1,"needs_revalidation":True,
    }
    trace_id = store.start(kind="api_request", action="/api/generate_tests", source="http")
    assert store.finish(trace_id, state="done", response=result)
    summary = store.detail(trace_id)["session"]["response"]["business_logic_context_summary"]
    assert summary["declaration_context"] == meta["declaration_context"]
    assert summary["reviewed_duplicate_count"] == 1
    assert summary["origin_counts"] == {"source_candidate":1,"generated_draft":0}
    assert len(json.dumps(summary)) < 768
    assert not any(term in json.dumps(summary) for term in (reviewed_statement, provisional_statement,
                                                            "synthetic.py", "other.py", "source_refs"))
    page = store.detail(trace_id, full_payload=True, content_field="response")
    assert page["content_page"]["text"] == store._encode(result)


def test_reviewed_receipt_is_route_scoped_and_inconsistent_counts_remain_unknown(store):
    declaration = {"status":"partial","included_count":1,"reviewed_current_count":2,
                   "excluded_stale_count":"3","declared_conflict_candidate_count":1,
                   "needs_revalidation":True,"statement":"Do not copy this declaration"}
    meta = {"status":"reviewed_duplicates_only","included_count":0,"omitted_count":0,
            "included":[],"declaration_context":declaration,"reviewed_duplicate_count":1}
    trace_id = store.start(kind="api_request", action="/api/generate_tests", source="http")
    assert store.update(trace_id, response=raw_response("/api/generate_tests", value=meta))
    summary = store.detail(trace_id)["session"]["response"]["business_logic_context_summary"]
    assert summary["status"] == "reviewed_duplicates_only"
    assert summary["declaration_context"] == {
        "status":"partial","included_count":1,"declared_conflict_candidate_count":1,
        "needs_revalidation":True,
    }
    assert "reviewed_duplicate_count" not in summary
    trace_id = store.start(kind="api_request", action="/api/context/pack", source="http")
    assert store.update(trace_id, response=raw_response("/api/context/pack", value=meta))
    summary = store.detail(trace_id)["session"]["response"]["business_logic_context_summary"]
    assert summary["status"] == "unknown"
    assert "declaration_context" not in summary and "reviewed_duplicate_count" not in summary
