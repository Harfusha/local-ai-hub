import hashlib
import json
import time

import pytest

from local_ai_hub.business_logic_python_graph import project_python_graph
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates
from local_ai_hub.repo_knowledge_graph import process_flow_findings, validate_process_flow
from local_ai_hub.source_business_sequences import source_call_sequence_processes
from test_business_logic_python_graph import graph_store


def test_guard_chain_preserves_early_exits_and_fallthrough(tmp_path):
    source = tmp_path / "checkout.py"
    data = b"""async def checkout(order):
    price = quote(order)
    if price < 0:
        raise ValueError(price)
    if order.blocked:
        audit(order)
        return False
    await charge(price)
    return receipt(order)
"""
    source.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    card, = source_call_sequence_processes(source, digest)
    flow = card["process_flow"]
    validate_process_flow(flow)
    assert card["evidence"][0]["quote"] == data.decode().split("\n", 1)[1].strip()
    titles = {step["id"]: step["title"] for step in flow["steps"]}
    assert titles[flow["entry"]] == "price = quote(order)"
    edges = {(titles[e["from"]], e["condition"]): titles[e["to"]] for e in flow["transitions"]}
    assert edges["price < 0", "price < 0"] == "raise ValueError(price)"
    assert edges["raise ValueError(price)", ""] == titles["end"]
    assert edges["price < 0", "not (price < 0)"] == "order.blocked"
    assert edges["order.blocked", "order.blocked"] == "audit(order)"
    assert edges["audit(order)", ""] == "return False"
    assert edges["return False", ""] == titles["end"]
    assert edges["order.blocked", "not (order.blocked)"] == "await charge(price)"
    assert edges["await charge(price)", ""] == "return receipt(order)"
    metadata = tmp_path / ".local-ai-hub"
    metadata.mkdir()
    (metadata / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    config = {"security": {"allowed_roots": [str(tmp_path)]}}
    assert publish_source_business_candidates(config, str(tmp_path), source.name, digest) == "published"
    catalog = RepoKnowledgeStore(tmp_path).catalog()
    assert not process_flow_findings(catalog)
    record, = (item["record"] for item in catalog["records"] if item["record"]["kind"] == "process")
    assert record["payload"]["flow"] == flow
    source.write_bytes(data + b"# changed")
    assert source_call_sequence_processes(source, digest) == []


@pytest.mark.parametrize("body", [
    "if blocked:\n        raise ValueError()",
    "if blocked:\n        audit()\n    return accept()",
    "if blocked:\n        return False\n    return True\n    return accept()",
    "".join(f"if flag{i}:\n        return False\n    " for i in range(5)) + "return True",
])
def test_no_fabricated_guard_fallthrough(tmp_path, body):
    source = tmp_path / "flow.py"
    data = f"def decide():\n    {body}\n".encode()
    source.write_bytes(data)
    assert source_call_sequence_processes(source, hashlib.sha256(data).hexdigest()) == []


def test_invalid_python_encoding_reserves_module_alias_and_keeps_other_edges(tmp_path):
    root, con = graph_store(tmp_path, {
        "shop/rules.py": "# coding: nonexistent-codec\n",
        "src/shop/rules.py": "def eligible(): return True\n",
        "shop/pay.py": "def capture(): return True\n",
        "shop/orders.py": (
            "from shop.rules import eligible\nfrom shop.pay import capture\n"
            "def checkout(): return eligible() and capture()\n"
        ),
    })
    try:
        graph = project_python_graph(con, str(root), deadline=time.monotonic() + 5)
        assert graph["status"] == "available"
        assert graph["unparsed_files"] == 1
        edge, = graph["relationships"]
        assert edge["target_entity"] == "shop/pay.py:capture"
        assert set(edge["evidence_ids"]) == {item["id"] for item in graph["evidence"]}
    finally:
        con.close()
