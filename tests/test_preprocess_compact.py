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


@pytest.mark.parametrize("valid,warm", [(True, "disabled"), (False, "disabled"), (True, "cold"),
                                        (True, "ready"), (False, "ready"), (True, "race"),
                                        (False, "unknown"), (True, "cpu")])
def test_compact_worker_retains_parser_facts_and_stores_only_grounded_cards(tmp_path, monkeypatch, valid, warm):
    root, state = tmp_path / "project", tmp_path / "state"
    root.mkdir()
    raw = b"def can_book(limit, used):\n    return used < limit\n"
    (root / "slot.py").write_bytes(raw)
    set_operational_mode(state, "active")
    model = "qwen3.5:4b-q4_K_M"
    cfg = {"server": {"state_dir": str(state)}, "preprocessing": {
        "enabled": True, "model": model, "cascade_enabled": False, "compact_semantic": True,
        "disable_llm_card_synthesis": False, "prefer_deterministic_cards": True,
    }}
    alias = "basalt:fixture"
    if warm != "disabled":
        cfg["preprocessing"]["warm_basalt_model"] = alias
        cfg["basalt"] = {"enabled": warm != "cpu", "model": alias, "pack": "fixture.basalt",
                         "alias": "fixture", "executable": "fixture.exe", "python": "fixture.py"}
    requests = []
    warm_requests = []
    def generate_many(tasks, **_kwargs):
        requests.extend(tasks)
        return [{"success": True, "model": model, "data": {
            "purpose": PURPOSE if valid else {**PURPOSE, "end_line": 99},
            "business_rules": [RULE]}} for task in tasks]
    gpu = SimpleNamespace(enabled=True, ready=lambda: True, model=model, generate_many=generate_many, cpu_fallback_enabled=False)
    def generate(prompt, system, schema, max_tokens, source, **_kwargs):
        requests.append({"prompt": prompt, "system": system, "schema": schema})
        return {"success": True, "model": model, "data": {"purpose": PURPOSE, "business_rules": [RULE]}}
    gpu.generate = generate
    def generate_warm(logical, prompt, system, max_tokens, temperature, **kwargs):
        assert logical == alias and kwargs["resident_basalt_only"] is True
        assert kwargs["source"] == "preprocess:file-card" and kwargs["allow_model_fallback"] is False
        warm_requests.append({"prompt": prompt, "system": system, "schema": kwargs["format"]})
        if warm == "race":
            return {"success": False, "error_code": "resident_basalt_unavailable", "operation_not_started": True,
                    "request_not_sent": True, "terminal": True, "retryable": False}
        if warm == "unknown":
            return {"success": False, "outcome_unknown": True, "error_code": "gpu_outcome_unknown"}
        return {"success": True, "model": alias, "text": json.dumps({
            "purpose": PURPOSE if valid else {**PURPOSE, "end_line": 99}, "business_rules": [RULE]})}
    services = SimpleNamespace(_battery_context_budget_factor=lambda: 1.0, _generate=generate_warm)
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False,
                                resident_basalt_context_hint=lambda _model: 32768 if warm in {"ready", "race", "unknown"} else None)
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
        assert len(requests) == (0 if warm in {"ready", "unknown"} else 1)
        assert len(warm_requests) == (1 if warm in {"ready", "race", "unknown"} else 0)
        request = (warm_requests or requests)[0]
        assert set(request["schema"]["properties"]) == {"purpose", "business_rules", "process_flow"}
        assert "2:     return used < limit" in request["prompt"]
        assert "DETERMINISTIC BASELINE" not in request["prompt"]
        with closing(prep._connect()) as con:
            row = con.execute("SELECT c.model,c.card_json FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=?", (resolved,)).fetchone()
            status = con.execute("SELECT status FROM file_card_enrichment").fetchone()[0]
        if warm == "unknown":
            assert status == "outcome_unknown"
        elif warm == "ready" and not valid:
            assert status == "terminal_failure"
        elif valid:
            assert status == "complete"
        data = json.loads(row[1])
        assert data["symbols"] == ["can_book"] and "capacity" in data["keywords"]
        if valid:
            assert row[0] == (alias if warm == "ready" else model) and data["epistemic_class"] == "llm_draft"
            assert data["business_rules"] == [RULE["text"]]
            assert data["evidence"][0]["quote"] == "def can_book(limit, used):\n    return used < limit"
            assert "confidence" not in data
        else:
            assert row[0] == "deterministic" and data["purpose"] == baseline["purpose"]
    finally:
        prep.close()


