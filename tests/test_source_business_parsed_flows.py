import hashlib
import json

import pytest

from local_ai_hub.preprocess_cards import _project_business_logic_evidence, _source_business_logic_candidates
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates
from local_ai_hub.repo_knowledge_graph import process_flow_findings
from local_ai_hub.source_business_sequences import describe_call_sequence, source_call_sequence_processes


@pytest.mark.parametrize("suffix,source", [
    (".js", "function status(paid) { return paid ? 'approved' : 'pending'; }"),
    (".ts", "function status(paid: boolean, blocked: boolean): string { return paid ? 'approved' : blocked ? 'denied' : 'pending'; }"),
    (".tsx", "const status = (paid: boolean) => (paid ? 'approved' : 'pending');"),
    (".js", "const status = function(paid) { return paid ? 'approved' : 'pending'; };"),
])
def test_conditional_returns_are_source_bound(tmp_path, suffix, source):
    path = tmp_path / ("policy" + suffix)
    data = source.encode()
    path.write_bytes(data)
    cards = source_call_sequence_processes(path, hashlib.sha256(data).hexdigest())
    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    assert {s["title"] for s in flow["steps"] if s["kind"] == "decision"} >= {"paid"}
    assert {s["title"] for s in flow["steps"]} >= {"return 'approved'", "return 'pending'"}
    assert cards[0]["evidence"][0]["quote"] in source
    assert "paid" in describe_call_sequence(flow)
    if "blocked" in source:
        assert "return 'denied'" in {s["title"] for s in flow["steps"]}
    assert source_call_sequence_processes(path, "0" * 64) == []


def test_unbounded_or_nonreturning_expressions_are_not_published(tmp_path):
    path = tmp_path / "policy.js"
    for source in (
        "function status(paid) { return paid ? '" + "x" * 170 + "' : 'pending'; }",
        "function status(paid) { const result = paid ? 'a' : 'b'; return result; }",
        "function status(paid) { return paid ? 'approved' : ; }",
    ):
        data = source.encode()
        path.write_bytes(data)
        assert source_call_sequence_processes(path, hashlib.sha256(data).hexdigest()) == []


@pytest.mark.parametrize("data", [
    b"function status(paid) { return paid ? 'approved' : 'pending'; }",
    b"function status(paid) { if (paid) return 'approved'; return 'pending'; }",
])
def test_conditional_flow_publishes_to_business_overview(tmp_path, data):
    root = tmp_path / "project"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    (root / "policy.js").write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    assert publish_source_business_candidates({"security": {"allowed_roots": [str(root)]}},
                                              str(root), "policy.js", digest) == "published"
    assert process_flow_findings(RepoKnowledgeStore(root).catalog()) == []
    projection = _project_business_logic_evidence(str(root), [{
        "path": "policy.js", "content_hash": digest, "card_key": None, "card_json": "{}", "model": "",
    }], total_files=1)
    assert _source_business_logic_candidates(projection)["processes"]


@pytest.mark.parametrize("suffix,source,conditions,returns", [
    (".js", "function status(paid) { if (paid) return 'approved'; return 'pending'; }",
     {"paid"}, {"return 'approved'", "return 'pending'"}),
    (".ts", "function status(paid: boolean, blocked: boolean) { if (paid) { return 'approved'; } "
     "else if (blocked) { return 'denied'; } else { return 'pending'; } }",
     {"paid", "blocked"}, {"return 'approved'", "return 'denied'", "return 'pending'"}),
    (".tsx", "const status = (paid: boolean, blocked: boolean) => { if (paid) { "
     "return blocked ? 'denied' : 'approved'; } return 'pending'; };",
     {"paid", "blocked"}, {"return 'approved'", "return 'denied'", "return 'pending'"}),
])
def test_explicit_if_returns_publish_control_flow(tmp_path, suffix, source, conditions, returns):
    path = tmp_path / ("policy" + suffix)
    data = source.encode()
    path.write_bytes(data)
    cards = source_call_sequence_processes(path, hashlib.sha256(data).hexdigest())
    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    assert {s["title"] for s in flow["steps"] if s["kind"] == "decision"} == conditions
    assert {s["title"] for s in flow["steps"] if s["kind"] == "action"} == returns
    assert cards[0]["evidence"][0]["quote"] in source
    assert all(condition in describe_call_sequence(flow) for condition in conditions)


@pytest.mark.parametrize("source", [
    "function status(paid) { if (paid) return 'approved'; }",
    "function status(paid) { if (paid) { log(); return 'approved'; } return 'pending'; }",
    "function status(paid) { if (paid) return 'approved'; else return 'denied'; return 'pending'; }",
])
def test_incomplete_or_unreachable_if_flows_are_not_published(tmp_path, source):
    path = tmp_path / "policy.js"
    data = source.encode()
    path.write_bytes(data)
    assert source_call_sequence_processes(path, hashlib.sha256(data).hexdigest()) == []
