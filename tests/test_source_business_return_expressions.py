import hashlib
import json

import pytest

from local_ai_hub.preprocess_cards import _project_business_logic_evidence, _source_business_logic_candidates
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates
from local_ai_hub.repo_knowledge_graph import process_flow_findings
from local_ai_hub.source_business_sequences import source_call_sequence_processes


@pytest.mark.parametrize("source,decisions,returns", [
    ("def decide(paid):\n    return 'approved' if paid else 'pending'\n",
     {"paid"}, {"return 'approved'", "return 'pending'"}),
    ("def decide(paid, blocked):\n    \"\"\"Choose a state.\"\"\"\n"
     "    return ('approved' if paid else 'denied' if blocked else 'pending')\n",
     {"paid", "blocked"}, {"return 'approved'", "return 'denied'", "return 'pending'"}),
    ("def decide(ok, left, right):\n    return (\n        left if ok else right\n    )\n",
     {"ok"}, {"return left", "return right"}),
])
def test_conditional_returns_have_cited_process_branches(tmp_path, source, decisions, returns):
    path = tmp_path / "policy.py"
    data = source.encode()
    path.write_bytes(data)
    cards = source_call_sequence_processes(path, hashlib.sha256(data).hexdigest())
    assert len(cards) == 1
    steps = cards[0]["process_flow"]["steps"]
    assert decisions <= {s["title"] for s in steps if s["kind"] == "decision"}
    assert returns <= {s["title"] for s in steps}
    assert cards[0]["evidence"][0]["quote"] in source


def test_arithmetic_return_branches_preserve_expressions(tmp_path):
    path = tmp_path / "policy.py"
    data = b"def decide(ok, amount):\n    return amount + 1 if ok else amount - 1\n"
    path.write_bytes(data)
    cards = source_call_sequence_processes(path, hashlib.sha256(data).hexdigest())
    assert {s["title"] for s in cards[0]["process_flow"]["steps"]} >= {"return amount + 1", "return amount - 1"}


def test_calculated_prefix_and_branch_assignments_are_cited(tmp_path):
    path = tmp_path / "policy.py"
    data = (b"def quote(price, count, discount):\n"
            b"    subtotal = price * count\n"
            b"    if discount:\n"
            b"        amount = subtotal * 0.9\n"
            b"        return amount\n"
            b"    else:\n"
            b"        amount: float = subtotal\n"
            b"        return amount\n")
    path.write_bytes(data)
    cards = source_call_sequence_processes(path, hashlib.sha256(data).hexdigest())
    titles = {s["title"] for s in cards[0]["process_flow"]["steps"]}
    assert titles >= {"subtotal = price * count", "amount = subtotal * 0.9", "amount: float = subtotal", "return amount"}


def test_nested_return_expression_inside_if_keeps_all_branches(tmp_path):
    path = tmp_path / "policy.py"
    data = b"def decide(ok, paid):\n    if ok:\n        return 'paid' if paid else 'pending'\n    else:\n        return 'denied'\n"
    path.write_bytes(data)
    cards = source_call_sequence_processes(path, hashlib.sha256(data).hexdigest())
    steps = cards[0]["process_flow"]["steps"]
    assert {s["title"] for s in steps if s["kind"] == "decision"} == {"ok", "paid"}
    assert {s["title"] for s in steps} >= {"return 'paid'", "return 'pending'", "return 'denied'"}


def test_oversized_return_expression_is_not_published(tmp_path):
    path = tmp_path / "policy.py"
    data = ("def decide(ok):\n    return '" + "x" * 170 + "' if ok else 'pending'\n").encode()
    path.write_bytes(data)
    assert source_call_sequence_processes(path, hashlib.sha256(data).hexdigest()) == []


def test_return_expression_publishes_to_business_overview(tmp_path):
    root = tmp_path / "project"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    data = b"def decide(paid):\n    return 'approved' if paid else 'pending'\n"
    (root / "policy.py").write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    assert publish_source_business_candidates({"security": {"allowed_roots": [str(root)]}},
                                              str(root), "policy.py", digest) == "published"
    assert process_flow_findings(RepoKnowledgeStore(root).catalog()) == []
    projection = _project_business_logic_evidence(str(root), [{
        "path": "policy.py", "content_hash": digest, "card_key": None, "card_json": "{}", "model": "",
    }], total_files=1)
    assert _source_business_logic_candidates(projection)["processes"]
