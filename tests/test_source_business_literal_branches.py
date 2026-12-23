import hashlib
import json

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates
from local_ai_hub.repo_knowledge_graph import process_flow_findings
from local_ai_hub.preprocess_cards import _project_business_logic_evidence, _source_business_logic_candidates
from local_ai_hub.source_business_sequences import source_call_sequence_processes


def cards(tmp_path, text):
    source = tmp_path / "policy.py"
    source.write_bytes(text.encode("utf-8"))
    return source_call_sequence_processes(source, hashlib.sha256(source.read_bytes()).hexdigest())


def test_literal_returns_and_fallthrough_are_cited(tmp_path):
    text = (
        "def decision(paid):\n"
        "    if paid:\n"
        "        return 'approved'\n"
        "    return 'pending'\n"
    )
    result = cards(tmp_path, text)
    assert len(result) == 1
    flow = result[0]["process_flow"]
    assert {step["title"] for step in flow["steps"]} >= {"paid", "return 'approved'", "return 'pending'"}
    assert {edge["condition"] for edge in flow["transitions"]} >= {"paid", "not (paid)"}
    assert result[0]["evidence"][0]["quote"] in text


def test_explicit_branches_keep_named_return_values(tmp_path):
    result = cards(tmp_path, "def choose(ok, left, right):\n    if ok:\n        return left\n    else:\n        return right\n")
    assert len(result) == 1
    assert {step["title"] for step in result[0]["process_flow"]["steps"]} >= {"return left", "return right"}


def test_nonterminating_if_does_not_move_fallthrough_into_else(tmp_path):
    result = cards(tmp_path, "def choose(ok):\n    if ok:\n        record()\n    return 'pending'\n")
    assert result == []


def test_changed_digest_rejects_source(tmp_path):
    source = tmp_path / "policy.py"
    source.write_text("def choose(ok):\n    if ok:\n        return 1\n    return 0\n", encoding="utf-8")
    assert source_call_sequence_processes(source, "0" * 64) == []


def test_literal_branch_publishes_to_project_business_logic(tmp_path):
    root = tmp_path / "project"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    source = b"def decide(paid):\n    if paid:\n        return 'approved'\n    return 'pending'\n"
    (root / "policy.py").write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_business_candidates(config, str(root), "policy.py", digest) == "published"
    store = RepoKnowledgeStore(root)
    assert process_flow_findings(store.catalog()) == []
    records = [row["record"] for row in store.catalog()["records"] if row["record"]["kind"] == "process"]
    assert len(records) == 1
    assert "return 'pending'" in {step["title"] for step in records[0]["payload"]["flow"]["steps"]}
    rows = [{"path": "policy.py", "content_hash": digest, "card_key": None, "card_json": "{}", "model": ""}]
    projection = _project_business_logic_evidence(str(root), rows, total_files=1)
    assert any(item.get("source_kind") == "python_call_sequence" for item in projection["evidence"])
    assert _source_business_logic_candidates(projection)["processes"]
