import hashlib
import json

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_management import manage_repository_knowledge
from local_ai_hub.knowledge_private_chat import chat_page


def project(root):
    (root / ".local-ai-hub").mkdir(parents=True)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }), encoding="utf-8")
    (root / "orders.py").write_bytes(b"paid = True\n")
    digest = hashlib.sha256((root / "orders.py").read_bytes()).hexdigest()
    record = {"schema_version": 1, "project_id": project_id, "kind": "business_rule", "id": "paid-orders",
              "payload": {"title": "Paid orders", "statement": "Paid orders can ship", "layer": "intended"},
              "provenance": {"origin_kind": "manual"}, "relations": [],
              "evidence": [{"schema_version": 1, "path": "orders.py", "content_digest": digest,
                            "start_line": 1, "end_line": 1}]}
    assert RepoKnowledgeStore(root).save(record, expected_revision="", owner="operator",
                                         idempotency_key="create", authorize_write=lambda: True)["success"]


def test_private_chat_persists_scoped_cited_turns_and_deletes(tmp_path):
    root, clone, state = tmp_path / "project", tmp_path / "clone", tmp_path / "state"
    project(root)
    project(clone)
    config = {"server": {"state_dir": str(state)}, "security": {"allowed_roots": [str(root), str(clone)]}}

    def run(action, target=root, authorized=True, **fields):
        return manage_repository_knowledge(config, {"action": action, "root": str(target), **fields},
                                           authorize_operator_write=lambda: authorized)

    assert run("chat_list", authorized=False)["status_code"] == 403
    assert run("chat_list")["chats"] == []
    assert not state.exists()
    ask = {"chat_id": "chat-1", "expected_revision": 0, "operation_id": "ask-1",
           "apply": True, "question": "Paid orders", "follow_up": False}
    assert run("save_chat_ask", authorized=False, **ask)["status_code"] == 403
    result = run("save_chat_ask", **ask)
    assert result["success"]
    assert result["chat"]["revision"] == 1
    assert result["chat"]["turns"][0]["answer"]["statements"][0]["sources"][0]["path"] == "orders.py"
    assert run("save_chat_ask", **ask)["replayed"]
    assert run("chat_get", chat_id="chat-1", offset=-1)["chat"]["revision"] == 1
    assert run("chat_list", target=clone)["chats"] == []
    assert run("chat_get", target=clone, chat_id="chat-1", offset=-1)["chat"] is None
    assert run("save_chat_ask", **{**ask, "operation_id": "stale"})["status_code"] == 409
    assert run("save_chat_ask", **{**ask, "operation_id": "secret", "question": "password=secret123"})["status_code"] == 400
    deleted = run("save_chat_delete", chat_id="chat-1", expected_revision=1, operation_id="delete-1", apply=True)
    assert deleted["success"]
    assert run("chat_get", chat_id="chat-1", offset=-1)["chat"] is None
    assert run("save_chat_ask", **{**ask, "operation_id": "reuse"})["status_code"] == 409


def test_chat_pages_preserve_revision_and_navigation():
    chat = {"id": "chat", "revision": 9, "turns": [{"question": str(i)} for i in range(9)]}
    last = chat_page(chat)
    assert last["turn_offset"] == 8 and last["previous_offset"] == 4 and last["next_offset"] is None
    first = chat_page(chat, 0)
    assert first["next_offset"] == 4 and first["total_turns"] == 9
    assert len(first["turns"]) == 4 and first["revision"] == 9


def test_private_chat_includes_only_cited_provisional_drafts_without_declarations(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "security": {"allowed_roots": [str(root)]}}
    source = {"path": "orders.py", "content_digest": "a" * 64, "start_line": 1, "end_line": 2}
    draft = {"status": "available", "matches": [{"business_logic": {
        "evidence": [{"id": "e1", "source": source}],
        "rules": [
            {"title": "Shipping", "statement": "Paid orders can ship", "evidence_ids": ["e1"]},
            {"title": "Missing", "statement": "Uncited claim", "evidence_ids": ["missing"]},
            {"title": "Private", "statement": "password=secret123", "evidence_ids": ["e1"]},
        ],
    }}]}
    class Preprocessor:
        def search_project_business_logic(self, path, query, limit, *, match_mode):
            assert (path, query, limit, match_mode) == (str(root), "Paid orders", 4, "relevant")
            return draft

    result = manage_repository_knowledge(config, {
        "action": "save_chat_ask", "root": str(root), "chat_id": "chat",
        "expected_revision": 0, "operation_id": "ask", "apply": True,
        "question": "Paid orders", "follow_up": False,
    }, authorize_operator_write=lambda: True, preprocessor=Preprocessor())
    assert result["success"], result
    statements = result["chat"]["turns"][0]["answer"]["statements"]
    assert len(statements) == 1
    assert statements[0]["origin_kind"] == "generated_draft"
    assert statements[0]["layer"] == "interpretation"
    assert statements[0]["sources"] == [{"schema_version": 1, **source}]


def test_generated_chat_candidates_drop_changed_source(tmp_path):
    from local_ai_hub.knowledge_chat_candidates import draft_chat_statements
    from local_ai_hub.preprocess_cards import _refresh_project_business_logic_freshness

    source_file = tmp_path / "orders.py"
    source_file.write_bytes(b"paid = True\n")
    source = {"path": "orders.py", "content_digest": hashlib.sha256(source_file.read_bytes()).hexdigest(),
              "start_line": 1, "end_line": 1, "quote": "paid = True"}
    draft = {"epistemic_class": "llm_draft", "evidence": [{"id": "e1", "source": source}],
             "rules": [{"title": "Payment", "statement": "Payment is enabled", "evidence_ids": ["e1"]}]}

    def candidates():
        fresh = _refresh_project_business_logic_freshness(str(tmp_path), draft)
        return draft_chat_statements({"status": "available", "matches": [{"business_logic": fresh}]}, 4) if fresh else []

    assert len(candidates()) == 1
    source_file.write_bytes(b"paid = False\n")
    assert candidates() == []


def test_business_logic_context_carries_complete_citations_within_context_budget():
    from local_ai_hub.knowledge_chat_candidates import append_business_logic_context

    search = {"status": "available", "truncated": False, "matches": [{"path": "orders.py", "business_logic": {
        "epistemic_class": "llm_draft", "evidence": [{"id": "e1", "source": {
            "path": "orders.py", "content_digest": "a" * 64, "start_line": 3, "end_line": 4,
        }}],
        "rules": [{"title": "Shipping", "statement": "Paid orders can ship.", "evidence_ids": ["e1"]}],
        "processes": [], "entities": [], "relationships": [],
    }}]}

    packed = append_business_logic_context(
        {"success": True, "context": "Relevant code context", "estimated_tokens": 30}, search, 1000,
    )

    assert packed["success"] is True
    assert "Paid orders can ship." in packed["context"]
    assert "orders.py:3-4" in packed["context"]
    assert "unverified AI draft" in packed["context"]
    assert packed["business_logic_context"]["included_count"] == 1
    assert packed["business_logic_context"]["coverage_complete"] is False


def test_business_logic_context_omits_whole_claim_when_source_citation_will_not_fit():
    from local_ai_hub.knowledge_chat_candidates import append_business_logic_context

    search = {"status": "available", "truncated": False, "matches": [{"path": "orders.py", "business_logic": {
        "epistemic_class": "llm_draft", "evidence": [{"id": "e1", "source": {
            "path": "orders.py", "content_digest": "b" * 64, "start_line": 3, "end_line": 4,
        }}],
        "rules": [{"title": "Shipping", "statement": "Paid orders can ship.", "evidence_ids": ["e1"]}],
        "processes": [], "entities": [], "relationships": [],
    }}]}

    packed = append_business_logic_context({"success": True, "context": "Base", "estimated_tokens": 2}, search, 3)

    assert packed["context"] == "Base"
    assert packed["business_logic_context"]["status"] == "budget_limited"
    assert packed["business_logic_context"]["included_count"] == 0
    assert packed["business_logic_context"]["omitted_count"] == 1


def test_repository_context_retrieves_project_drafts_with_bounded_query_terms():
    from types import SimpleNamespace
    from local_ai_hub.service_hybrid_context import _append_business_logic_context

    calls = []
    search = {"status": "available", "truncated": False, "matches": [{"path": "orders.py", "business_logic": {
        "epistemic_class": "llm_draft", "evidence": [{"id": "e1", "source": {
            "path": "orders.py", "content_digest": "c" * 64, "start_line": 3, "end_line": 4,
        }}],
        "rules": [{"title": "Shipping", "statement": "Paid orders can ship.", "evidence_ids": ["e1"]}],
        "processes": [], "entities": [], "relationships": [],
    }}]}

    class Preprocessor:
        def search_project_business_logic(self, root, query, limit, *, match_mode):
            calls.append((root, query, limit, match_mode))
            return search

    service = SimpleNamespace(
        preprocessor=Preprocessor(),
        repo_tools=SimpleNamespace(search_terms=lambda _query: ["paid", "orders", "shipping"]),
    )
    result = _append_business_logic_context(
        service, {"success": True, "context": "Relevant code", "estimated_tokens": 30},
        "C:/project", "Fix paid order shipping", 1000,
    )

    assert calls == [("C:/project", "paid orders shipping", 4, "relevant")]
    assert result["business_logic_context"]["included_count"] == 1
    assert "orders.py:3-4" in result["context"]


def test_private_desktop_dispatch_uses_local_operator_route(tmp_path):
    from tools.desktop_dispatch import dispatch

    class Bridge:
        def checked_desktop_post(self, control, route, payload, timeout):
            assert route == "/api/repo/knowledge/manage"
            return payload

    request = {"op": "operator_run", "args": {"name": "Private chat ask", "root": str(tmp_path),
               "confirmed": True, "fields": {"chat-id": "chat-1", "expected-revision": "0",
               "operation-id": "op-1", "question": "Paid orders", "follow-up": False}}}
    result = dispatch(Bridge(), None, request)
    assert result["action"] == "save_chat_ask"
    assert result["question"] == "Paid orders" and result["apply"] is True
    request["args"]["confirmed"] = False
    import pytest
    with pytest.raises(ValueError):
        dispatch(Bridge(), None, request)


def test_private_chat_real_desktop_http_round_trip(tmp_path):
    import threading
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    from tools import desktop
    from tools.desktop_dispatch import dispatch

    root = tmp_path / "project"
    project(root)
    config = tmp_path / "config.toml"
    config.write_text("\n".join([
        "[local_ai_hub]", "config_schema_version = 1", "[server]", 'bind = "127.0.0.1"',
        f'state_dir = "{(tmp_path / "state").as_posix()}"', "[security]",
        f'allowed_roots = ["{root.as_posix()}"]', "[prewarm]", "enabled = false", "",
    ]), encoding="utf-8")
    app = LocalAIApp(str(config))
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    class Client:
        _http_port = server.server_address[1]
        agent = "desktop"
        def _online(self, timeout):
            return True
        def close(self):
            pass

    class Control:
        def _client(self):
            return Client()

    def run(name, fields, confirmed=False):
        return dispatch(desktop, Control(), {"op": "operator_run", "args": {
            "name": name, "root": str(root), "fields": fields, "confirmed": confirmed,
        }})

    try:
        assert run("Private chat list", {})["chats"] == []
        result = run("Private chat ask", {"chat-id": "chat-http", "expected-revision": "0",
                     "operation-id": "ask-http", "question": "Paid orders", "follow-up": False}, True)
        assert result["chat"]["revision"] == 1
        assert result["chat"]["turns"][0]["answer"]["statements"]
        assert run("Private chat get", {"chat-id": "chat-http", "offset": "-1"})["chat"]["id"] == "chat-http"
        assert run("Private chat delete", {"chat-id": "chat-http", "expected-revision": "1",
                   "operation-id": "delete-http"}, True)["success"]
        assert run("Private chat list", {})["chats"] == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        http_server.APP = previous
        app.close()

def test_private_natural_question_recovers_canonical_drafts_with_exact_operator_scope(tmp_path):
    from test_business_relevance import fixture_store,add,QUERY
    root=tmp_path/"project";root.mkdir()
    (root/".local-ai-hub").mkdir()
    (root/".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version":1,"project_id":"41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb","mode":"shared"}))
    state=tmp_path/"private-state"
    cfg={"server":{"state_dir":str(state)},"security":{"allowed_roots":[str(root)]}}
    pre=fixture_store(tmp_path)
    add(pre,root,"payment.rules",["Payment refund requires captured invoice"])
    add(pre,root,"booking.rules",["Booking cancellation requires expired reservation"])
    add(pre,root,"ambiguous.rules",["Payment must be recorded","Booking may exist"])
    calls=[];search=pre.search_project_business_logic
    def counted(*args,**kw):
        calls.append((args,kw));return search(*args,**kw)
    pre.search_project_business_logic=counted
    request={"action":"save_chat_ask","root":str(root),"chat_id":"fixture-chat","expected_revision":0,
             "operation_id":"ask-1","apply":True,"question":QUERY,"follow_up":False}
    def run(payload,authorized=True):
        return manage_repository_knowledge(cfg,payload,authorize_operator_write=lambda:authorized,preprocessor=pre)
    assert run(request,False)["status_code"]==403 and calls==[] and not state.exists()
    result=run(request)
    assert result["success"] is True,result
    statements=result["chat"]["turns"][0]["answer"]["statements"]
    assert {row["sources"][0]["path"] for row in statements}=={"booking.rules","payment.rules"},statements
    assert all(row["origin_kind"]=="generated_draft" and row["layer"]=="interpretation" for row in statements)
    assert len(calls)==1 and calls[0][1]=={"match_mode":"relevant"}
    replay=run(request);assert replay["replayed"] and len(calls)==1
    assert run({**request,"operation_id":"stale"})["status_code"]==409 and len(calls)==1
    follow=run({**request,"expected_revision":1,"operation_id":"ask-2","question":"What about cancellation?","follow_up":True})
    assert follow["success"] is True and follow["chat"]["revision"]==2
    assert len(calls)==2 and calls[-1][0][1].startswith("What about cancellation?")
    assert QUERY in calls[-1][0][1]
    assert follow["chat"]["turns"][0]["question"]==QUERY and follow["chat"]["turns"][1]["question"]=="What about cancellation?"
    assert any(row["sources"][0]["path"]=="booking.rules" for row in follow["chat"]["turns"][1]["answer"]["statements"])
    # The next request is not an explicit follow-up: never silently use the
    # previous question even though it would have supplied another anchor.
    plain=run({**request,"expected_revision":2,"operation_id":"ask-3","question":"What about cancellation?","follow_up":False})
    assert plain["success"] is True and plain["chat"]["revision"]==3
    assert calls[-1][0][1]=="What about cancellation?"
    assert plain["chat"]["turns"][2]["answer"]["statements"]==[]
    (root/"booking.rules").write_text("changed source after index\n")
    stale=run({**request,"expected_revision":3,"operation_id":"ask-4","question":"Booking cancellation","follow_up":False})
    assert stale["success"] is True and stale["chat"]["revision"]==4
    assert all(row["sources"][0]["path"]!="booking.rules" for row in stale["chat"]["turns"][3]["answer"]["statements"])
