from contextlib import closing
import hashlib
import json
from types import SimpleNamespace

import pytest
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_cards import _compact_source_lines, _expand_compact_file_card
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.operational_mode import set_operational_mode

SOURCE = "1: def can_book(limit, used):\n2:     return used < limit"
PURPOSE = {"text": "Allow booking when capacity remains", "start_line": 1, "end_line": 2}
RULE = {"text": "Booking requires usage below the limit", "start_line": 2, "end_line": 2}


def test_compact_resolves_exact_raw_contiguous_source_and_individual_rules():
    data = _expand_compact_file_card({"purpose": PURPOSE, "business_rules": [
        RULE, {"text": "Fake rule", "start_line": 9, "end_line": 9}, RULE,
    ]}, _compact_source_lines(SOURCE))
    assert data["evidence"] == [
        {"field": "purpose", "value": PURPOSE["text"], "quote": "def can_book(limit, used):\n    return used < limit"},
        {"field": "business_rules", "value": RULE["text"], "quote": "    return used < limit"},
    ]
    assert data["business_rules"] == [RULE["text"]]
    assert "epistemic_class" not in data and "confidence" not in data


@pytest.mark.parametrize("bad", [
    {"text": "Meaningful", "start_line": 0, "end_line": 2},
    {"text": "Meaningful", "start_line": True, "end_line": 2},
    {"text": "Meaningful", "start_line": 2, "end_line": 1},
    {"text": "Meaningful", "start_line": 1, "end_line": 3},
    {"text": "return used < limit", "start_line": 2, "end_line": 2},
])
def test_bad_compact_purpose_retains_deterministic_card(bad):
    assert _expand_compact_file_card({"purpose": bad, "business_rules": []}, _compact_source_lines(SOURCE)) is None


def test_truncated_and_noncontiguous_source_not_accepted():
    assert _compact_source_lines("1: full\n2: parti\n[…slice truncated…]") == {1: "full"}
    assert _compact_source_lines("1: first\n3: gap") == {}
    assert _compact_source_lines("1: first\n1: duplicate") == {}


def test_optional_flow_validates_structure_without_upgrading_provenance():
    flow = {"entry": "check", "steps": [
        {"id": "check", "title": "Check availability", "kind": "action"},
        {"id": "end", "title": "Return result", "kind": "terminal"},
    ], "transitions": [{"from": "check", "to": "end", "condition": ""}]}
    item = {**PURPOSE, "flow": flow}
    data = _expand_compact_file_card({"purpose": PURPOSE, "business_rules": [], "process_flow": item}, _compact_source_lines(SOURCE))
    assert data["process_flow"] == flow and data["evidence"][-1]["field"] == "process_flow"
    flow["entry"] = "missing"
    data = _expand_compact_file_card({"purpose": PURPOSE, "business_rules": [], "process_flow": item}, _compact_source_lines(SOURCE))
    assert "process_flow" not in data and len(data["evidence"]) == 1


@pytest.mark.parametrize("valid", [True, False])
def test_compact_worker_retains_parser_facts_and_stores_only_grounded_cards(tmp_path, monkeypatch, valid):
    root, state = tmp_path / "project", tmp_path / "state"
    root.mkdir()
    raw = b"def can_book(limit, used):\n    return used < limit\n"
    (root / "slot.py").write_bytes(raw)
    set_operational_mode(state, "active")
    model = "qwen2.5-coder-prep-v4:3b"
    cfg = {"server": {"state_dir": str(state)}, "preprocessing": {
        "enabled": True, "model": model, "cascade_enabled": False, "compact_semantic": True,
        "disable_llm_card_synthesis": False, "prefer_deterministic_cards": True,
    }}
    requests = []
    def generate_many(tasks, **_kwargs):
        requests.extend(tasks)
        return [{"success": True, "model": model, "data": {
            "purpose": PURPOSE if valid else {**PURPOSE, "end_line": 99},
            "business_rules": [RULE]}} for task in tasks]
    gpu = SimpleNamespace(enabled=True, ready=lambda: True, model=model, generate_many=generate_many, cpu_fallback_enabled=False)
    services = SimpleNamespace(_battery_context_budget_factor=lambda: 1.0)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    rag = SimpleNamespace(workspace_id=lambda _root: "workspace")
    baseline = {"purpose": "Python source", "symbols": ["can_book"], "dependencies": [],
                "side_effects": [], "risks": [], "tests": [], "keywords": ["capacity"]}
    parser = SimpleNamespace(file_card=lambda *_: {"success": True, "card": baseline})
    prep = ProjectPreprocessor(cfg, services, rag, scheduler, None, RepositoryTools(cfg), background_gpu=gpu)
    try:
        monkeypatch.setattr(prep, "_yield", lambda: False)
        assert prep.register(str(root))["success"]
        prep.deterministic = parser
        resolved = prep._root(str(root))
        with closing(prep._connect()) as con, con:
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?)",
                        (resolved, "slot.py", hashlib.sha256(raw).hexdigest(), len(raw), 1, None, 0))
        prep._step_file_card({"root": resolved, "phase": "file_card_enrichment"})
        assert len(requests) == 1
        assert set(requests[0]["schema"]["properties"]) == {"purpose", "business_rules", "process_flow"}
        assert "2:     return used < limit" in requests[0]["prompt"]
        assert "DETERMINISTIC BASELINE" not in requests[0]["prompt"]
        with closing(prep._connect()) as con:
            row = con.execute("SELECT c.model,c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?", (resolved,)).fetchone()
        data = json.loads(row[1])
        assert data["symbols"] == ["can_book"] and "capacity" in data["keywords"]
        if valid:
            assert row[0] == model and data["epistemic_class"] == "llm_draft"
            assert data["business_rules"] == [RULE["text"]]
            assert data["evidence"][0]["quote"] == "def can_book(limit, used):\n    return used < limit"
            assert "confidence" not in data
        else:
            assert row[0] == "deterministic" and data["purpose"] == baseline["purpose"]
    finally:
        prep.close()


