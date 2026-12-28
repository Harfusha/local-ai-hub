from __future__ import annotations


def test_project_business_evidence_prioritizes_related_files(tmp_path):
    import hashlib
    import json

    from local_ai_hub.preprocess_card_store import path_file_card_key
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence, _validated_project_business_logic

    rows = []
    for index in range(32):
        path = f"a{index:02}.txt" if index < 30 else f"z{index}.txt"
        quote = f"marker{index} requires approval" if index < 30 else (
            "RefundLedger accepts settled entries" if index == 30 else "RefundLedger rejects reversed entries"
        )
        content = quote.encode()
        (tmp_path / path).write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        card = {"business_rules": [quote], "evidence": [
            {"field": "business_rules", "value": quote, "quote": quote},
        ]}
        rows.append({"path": path, "content_hash": digest, "model": "llm",
                     "card_key": path_file_card_key(digest, "llm", str(tmp_path), path),
                     "card_json": json.dumps(card)})
    result = _project_business_logic_evidence(str(tmp_path), rows, total_files=len(rows), max_evidence=6)
    paths = {item["source"]["path"] for item in result["evidence"]}
    assert {"z30.txt", "z31.txt"} <= paths
    assert {item["source"]["path"] for item in result["evidence"]
            if item.get("retrieval_hint") == "shared_identifier"} == {"z30.txt", "z31.txt"}
    assert result["coverage"]["truncated"] is True
    assert len(result["evidence"]) == 6
    aliases = [f"E{index}" for index, item in enumerate(result["evidence"], 1)
               if item["source"]["path"] in {"z30.txt", "z31.txt"}]
    draft = _validated_project_business_logic({
        "summary": "RefundLedger accepts settled entries and rejects reversed entries.",
        "summary_evidence_ids": aliases,
    }, result)
    assert draft["status"] == "generated_draft"
    assert len(draft["summary_evidence_ids"]) == 2


def test_related_business_evidence_ignores_common_identifiers():
    from local_ai_hub.preprocess_cards import _related_business_evidence_pairs

    candidates = {f"file{i}": [{"field": "business_rules", "quote": f"CommonIdentifier marker{i}"}]
                  for i in range(12)}
    assert _related_business_evidence_pairs(list(candidates), candidates, 8, 2) == []


def test_project_prompt_budget_preserves_related_sources_first():
    from types import SimpleNamespace

    from local_ai_hub.preprocess_cards import _fit_project_business_prompt

    policy = SimpleNamespace(profile=lambda *a, **k: SimpleNamespace(prompt_budget_tokens=400))
    inventory = {"coverage": {}, "evidence": [
        {"id": "A", "retrieval_hint": "shared_identifier", "source": {"quote": "Order requires payment"}},
        {"id": "B", "retrieval_hint": "shared_identifier", "source": {"quote": "Payment settles order"}},
        {"id": "C", "source": {"quote": "unrelated " * 400}},
    ]}
    fitted = _fit_project_business_prompt({}, {}, [], inventory, lambda n, _largest_group: {"type": "object"},
                                         policy, "model", "system", 100)
    assert fitted is not None
    assert fitted[1] == {"A", "B"}

from contextlib import contextmanager
import hashlib


def test_process_flow_coverage_detects_only_unmatched_source_decisions():
    from local_ai_hub.preprocess_cards import _decision_process_flow_omitted

    decision_quote = "switch (state) { case 1: return 1; }"
    decision = {
        "source_kind": "parsed_switch_decision", "quote": decision_quote,
        "process_quote": decision_quote,
    }
    assert _decision_process_flow_omitted([decision], []) is True
    assert _decision_process_flow_omitted(
        [decision], [{"source_kind": decision["source_kind"], "quote": decision_quote,
                      "flow": {"steps": [], "transitions": [{}]}}]
    ) is False
    second_decision = {"source_kind": decision["source_kind"], "quote": "case 2: return 0;"}
    whole_switch = decision_quote + " case 2: return 0; }"
    short_flow = {"source_kind": decision["source_kind"], "quote": whole_switch,
                  "flow": {"steps": [], "transitions": [{}]}}
    complete_flow = {**short_flow, "flow": {"steps": [], "transitions": [{}, {}]}}
    assert _decision_process_flow_omitted([decision, second_decision], [short_flow]) is True
    assert _decision_process_flow_omitted([decision, second_decision], [complete_flow]) is False
    assert _decision_process_flow_omitted(
        [{"source_kind": "python_guard", "quote": decision["quote"]}], []
    ) is False
    python_decision = {"source_kind": "python_match_decision", "line_start": 10}
    assert _decision_process_flow_omitted(
        [python_decision], [{"source_kind": "python_state_transition", "process_line_start": 9}]
    ) is True
    assert _decision_process_flow_omitted(
        [python_decision], [{"source_kind": "python_state_transition", "process_line_start": 10}]
    ) is False


def test_projected_process_flow_coverage_distinguishes_complete_and_capped_matches(tmp_path):
    import hashlib
    import json

    from local_ai_hub.preprocess_cards import _project_business_logic_evidence

    fixtures = {
        "complete.py": (
            "def route(value):\n"
            "    match value:\n"
            "        case 1:\n"
            "            return 'one'\n"
            "        case _:\n"
            "            return 'other'\n",
            0,
        ),
        "capped.py": (
            "def route(value):\n"
            "    match value:\n"
            + "".join(f"        case {index}:\n            return 'v{index}'\n" for index in range(17)),
            1,
        ),
    }
    rows = []
    for relative_path, (source, _expected_missing) in fixtures.items():
        file_path = tmp_path / relative_path
        file_path.write_text(source, encoding="utf-8")
        digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
        rows.append({
            "path": relative_path,
            "content_hash": digest,
            "card_key": "synthetic-card-key",
            "model": "synthetic-model",
            "card_json": json.dumps({"business_rules": [], "evidence": []}),
        })

    draft = _project_business_logic_evidence(str(tmp_path), rows, total_files=len(rows))
    assert draft["coverage"].get("decision_paths_without_process_flow", 0) == 1
    assert draft["coverage"]["truncated"] is True

    complete_draft = _project_business_logic_evidence(str(tmp_path), [rows[0]], total_files=1)
    assert complete_draft["coverage"].get("decision_paths_without_process_flow", 0) == 0


def test_projected_parsed_switch_and_match_coverage_distinguishes_complete_and_suppressed_flows(tmp_path):
    import pytest

    from local_ai_hub.preprocess_card_store import path_file_card_key
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence
    from local_ai_hub.source_business_guards import _BusinessParserUnavailable, source_business_rule_evidence

    fixtures = {
        "complete.rs": (
            "fn route(x: u8) -> bool { match x { 1 => true, _ => false } }", 0, True,
        ),
        "complete.ts": (
            "function route(x: number) { switch(x) { case 1: return true; default: return false; } }", 0, True,
        ),
        "suppressed.cs": (
            'class C { string Route(int x) { switch(x) { case 1: case 2: return "paid"; default: return "other"; } } }', 1, False,
        ),
        "partial.ts": (
            "function route(x: number) { switch(x) { case 1: return true; default: return false; } "
            "switch(x) { case 2: case 3: return false; default: return false; } }", 1, True,
        ),
    }
    for relative_path, (source_text, expected_missing, expected_has_flow) in fixtures.items():
        path = tmp_path / relative_path
        path.write_text(source_text, encoding="utf-8")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        try:
            decisions = [row for row in source_business_rule_evidence(path, digest, strict=True)
                         if row.get("source_kind") in {"parsed_match_decision", "parsed_switch_decision"}]
        except _BusinessParserUnavailable:
            pytest.skip(f"optional parsed business-language worker unavailable for {relative_path}")
        assert decisions, relative_path
        assert any(row.get("process_flow") for row in decisions) is expected_has_flow, relative_path
        root = str(tmp_path)
        card = {
            "path": relative_path,
            "content_hash": digest,
            "model": "deterministic-stub",
            "card_key": path_file_card_key(digest, "deterministic-stub", root, relative_path),
            "card_json": "{}",
        }
        projected = _project_business_logic_evidence(root, [card], total_files=1, max_evidence=64)
        assert projected["coverage"].get("decision_paths_without_process_flow", 0) == expected_missing, (
            relative_path, decisions, projected["coverage"], projected["evidence"],
        )


def test_literal_business_tables_are_source_bound_and_shadowing_is_excluded(tmp_path):
    from local_ai_hub.source_business_guards import source_business_rule_evidence

    path = tmp_path / "rates.py"
    source = (
        'RATES = {"gold": 0.15, "basic": 0.05}\n'
        'def rate(tier):\n    return RATES.get(tier, 0)\n'
        'def local_rate(tier):\n    rates = {"gold": 0.2}\n    return rates[tier]\n'
        'def shadow(RATES, tier):\n    return RATES[tier]\n'
    )
    path.write_text(source, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    rules = [item for item in source_business_rule_evidence(path, digest)
             if item.get("source_kind") == "python_lookup_table"]
    assert len(rules) == 2
    assert '"gold": 0.15' in rules[0]["quote"] and "RATES.get(tier, 0)" in rules[0]["quote"]
    assert "'gold': 0.15" in rules[0]["value"] and "'basic': 0.05" in rules[0]["value"]
    assert '"gold": 0.2' in rules[1]["quote"] and "rates[tier]" in rules[1]["quote"]
    assert all("shadow" not in item["value"] for item in rules)

    path.write_text(
        source + 'def alias_mutation():\n    alias = RATES\n    alias["gold"] = 0.9\n'
        'def external_mutation():\n    mutate(RATES)\n'
        'def default_alias(table=RATES):\n    table["gold"] = 0.8\n'
        'def expose():\n    return RATES\n',
        encoding="utf-8",
    )
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    rules = [item for item in source_business_rule_evidence(path, digest)
             if item.get("source_kind") == "python_lookup_table"]
    assert len(rules) == 1 and "local_rate" in rules[0]["value"]

    path.write_text(path.read_text(encoding="utf-8") + 'RATES["gold"] = 0.9\n', encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    rules = [item for item in source_business_rule_evidence(path, digest)
             if item.get("source_kind") == "python_lookup_table"]
    assert len(rules) == 1 and "local_rate" in rules[0]["value"]


def test_python_match_return_branches_project_a_cited_process_flow(tmp_path):
    from local_ai_hub.source_business_guards import source_state_transition_processes

    path = tmp_path / "order.py"
    path.write_text(
        "def next_state(state):\n"
        "    match state:\n"
        "        case 'draft':\n"
        "            return 'submitted'\n"
        "        case 'submitted':\n"
        "            next_state = 'paid'\n"
        "            record_transition(next_state)\n"
        "            return next_state\n"
        "        case _: \n"
        "            return 'cancelled'\n",
        encoding="utf-8",
    )
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    processes = source_state_transition_processes(path, digest)
    match_process = next(item for item in processes
                         if item["process_flow"]["steps"][0]["title"] == "Match state")
    assert [step["title"] for step in match_process["process_flow"]["steps"]] == [
        "Match state", "Return 'submitted'", "next_state = 'paid'",
        "record_transition(next_state)", "Return next_state", "Return 'cancelled'",
    ]
    assert [(edge["from"], edge["to"], edge["condition"])
            for edge in match_process["process_flow"]["transitions"]] == [
        ("check", "case0", "'draft'"),
        ("check", "case1_action0", "'submitted'"),
        ("case1_action0", "case1_action1", ""),
        ("case1_action1", "case1", ""),
        ("check", "case2", "_"),
    ]
    assert "match state" in match_process["evidence"][0]["quote"]


def test_python_match_process_flow_obeys_observation_size_limit(tmp_path):
    from local_ai_hub.source_business_guards import source_state_transition_processes

    path = tmp_path / "wide.py"
    cases = "".join(
        f"        case {index}:\n"
        f"            item = {index}\n"
        "            publish(item)\n"
        "            return item\n"
        for index in range(6)
    )
    path.write_text(f"def choose(value):\n    match value:\n{cases}", encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert not source_state_transition_processes(path, digest)


def test_python_match_process_shows_unmatched_inputs_when_no_catchall_exists(tmp_path):
    from local_ai_hub.source_business_guards import source_state_transition_processes

    path = tmp_path / "partial.py"
    path.write_text(
        "def route(state):\n"
        "    match state:\n"
        "        case 'draft':\n"
        "            return 'submit'\n"
        "        case 'paid':\n"
        "            return 'ship'\n",
        encoding="utf-8",
    )
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    process = source_state_transition_processes(path, digest)[0]["process_flow"]
    assert process["steps"][-1] == {
        "id": "unmatched", "title": "No case matches", "kind": "terminal",
    }
    assert process["transitions"][-1] == {
        "from": "check", "to": "unmatched", "condition": "otherwise",
    }


def test_python_match_guarded_catchall_keeps_unmatched_path(tmp_path):
    from local_ai_hub.source_business_guards import source_state_transition_processes

    path = tmp_path / "guarded.py"
    path.write_text(
        "def route(value):\n"
        "    match value:\n"
        "        case _ if value > 0:\n"
        "            return 'positive'\n"
        "        case 0:\n"
        "            return 'zero'\n",
        encoding="utf-8",
    )
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    process = source_state_transition_processes(path, digest)[0]["process_flow"]
    assert process["transitions"][-1] == {
        "from": "check", "to": "unmatched", "condition": "otherwise",
    }


def test_generated_business_claim_cannot_change_cited_numeric_threshold():
    from local_ai_hub.preprocess_cards import _validated_project_business_logic

    inventory = {"evidence": [{"id": "refund", "source": {"quote": "return days <= 10  # refunds allowed"}}]}
    generated = {
        "summary": "Refunds are allowed within 45 days.",
        "summary_evidence_ids": ["refund"],
        "processes": [
            {"title": "45 day refund", "statement": "Refunds are allowed.", "evidence_ids": ["refund"]},
            {"title": "10 day refund", "statement": "Refunds are allowed.", "evidence_ids": ["refund"]},
        ],
        "rules": [
            {"statement": "Refunds are allowed within 45 days.", "evidence_ids": ["refund"]},
            {"statement": "Refunds are allowed within 10 days.", "evidence_ids": ["refund"]},
        ],
    }
    result = _validated_project_business_logic(generated, inventory)
    assert result["summary"] == ""
    assert [process["title"] for process in result["processes"]] == ["10 day refund"]
    assert [rule["statement"] for rule in result["rules"]] == ["Refunds are allowed within 10 days."]


def test_mcp_business_logic_preserves_cited_sources_or_rejects_budget():
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_response_compact import _compact

    draft = {
        "epistemic_class": "llm_draft",
        "entities": [{"title": f"Order{i}", "evidence_ids": [f"e{i + 16}"]} for i in range(16)],
        "relationships": [],
        "evidence": [{"id": f"e{i}", "source": {"path": "src/order.py", "quote": "order"}}
                     for i in range(32)],
    }
    raw = {"success": True, "query_mode": "business_logic_overview", "business_logic_draft": draft}
    result = _compact(raw, "architecture", extra_fields=["business_logic_draft"])
    assert result["business_logic_draft"] == draft
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set({"max_response_tokens": 256})
    try:
        limited = _compact(raw, "architecture", extra_fields=["business_logic_draft"])
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)
    assert limited["success"] is False
    assert limited["status_code"] == 413

from local_ai_hub.http_routes_post import attach_project_business_logic_draft
from local_ai_hub.repo_knowledge import query_repository_knowledge


def _draft_for_source(path: str, source: bytes) -> dict:
    return {
        "status": "generated_draft",
        "epistemic_class": "llm_draft",
        "summary": "Paid orders can be shipped.",
        "summary_evidence_ids": ["evidence-order-paid"],
        "processes": [],
        "entities": [{"title": "Order", "statement": "An order can be shipped.",
                      "evidence_ids": ["evidence-order-paid"]},
                     {"title": "Shipment", "statement": "A shipment fulfills an order.",
                      "evidence_ids": ["evidence-order-paid"]}],
        "relationships": [{"source_entity": "Order", "target_entity": "Shipment",
                           "statement": "An order leads to shipment.",
                           "evidence_ids": ["evidence-order-paid"]}],
        "rules": [{
            "statement": "Paid orders can be shipped.",
            "evidence_ids": ["evidence-order-paid"],
        }],
        "coverage": {"complete": False, "source_files": 1, "files_with_business_evidence": 1},
        "evidence": [{
            "id": "evidence-order-paid",
            "kind": "business_rule",
            "statement": "Paid orders can be shipped.",
            "source": {
                "path": path,
                "content_digest": hashlib.sha256(source).hexdigest(),
                "start_line": 1,
                "end_line": 2,
                "quote": "if order.paid:\n    ship(order)",
            },
        }],
    }


def _wire_draft(draft, budget=2400):
    return _wire_business({"success": True, "query_mode": "business_logic_overview",
                           "business_logic_draft": draft}, budget)


def _wire_business(raw, budget=2400):
    from local_ai_hub import mcp_server as m
    from local_ai_hub.mcp_response_compact import _compact

    args = {"action": "knowledge_query", "max_response_tokens": budget}
    token = m._CURRENT_RESPONSE_OPTIONS.set({"tool": "local_ai_repo", **args})
    try:
        compact = _compact(raw, "architecture", extra_fields=list(raw))
        content, data = m._mcp_budget_payload("local_ai_repo", args, compact)
    finally:
        m._CURRENT_RESPONSE_OPTIONS.reset(token)
    wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in content],
            "structuredContent": data, "isError": False}
    assert m.json_tokens(wire) <= budget
    if "response_budget" in data:
        assert data["response_budget"]["returned_tokens"] == m.json_tokens(wire)
    return data


def test_observations_without_claims_survive_paging_and_source_changes(tmp_path):
    from types import SimpleNamespace

    source = b"assert can_refund(10)\n"
    path = tmp_path / "test_refund.py"
    path.write_bytes(source)
    evidence = [
        {"id": f"test-{index}", "kind": "business_rule", "source_kind": "test_observation",
         "statement": f"Test expectation {index}", "source": {
             "path": path.name, "content_digest": hashlib.sha256(source).hexdigest(),
             "quote": "assert can_refund(10)", "start_line": 1, "end_line": 1}}
        for index in range(3)
    ]
    draft = {"status": "evidence_only", "epistemic_class": "llm_draft", "evidence": evidence}
    provider = SimpleNamespace(project_business_logic_draft=lambda _: {"success": True, "business_logic": draft})

    def read(query):
        response = attach_project_business_logic_draft(
            str(tmp_path), query, {"success": True, "query_mode": "business_logic_overview"}, provider, limit=2,
        )
        return _wire_business(response)["business_logic_draft"]

    first = read("business logic")
    assert [item["id"] for item in first["evidence"]] == ["test-0", "test-1"]
    assert first["claim_page"]["kind"] == "observations"
    assert not first["rules"]
    last = read(first["next_query"])
    assert [item["id"] for item in last["evidence"]] == ["test-2"]
    assert "next_query" not in last
    assert read(last["previous_query"])["evidence"] == first["evidence"]
    path.write_bytes(b"assert not can_refund(10)\n")
    assert read(first["next_query"])["status"] == "catalog_changed"
    assert not read("business logic")["evidence"]


def test_observation_wire_budget_preserves_first_undelivered_offset():
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    observations = [{"id": f"test-{index}", "statement": "test " + "x" * 4900,
                     "source_kind": "test_observation", "source": {"quote": "assert paid"}}
                    for index in range(4)]
    draft = {"status": "evidence_only", "evidence": observations}
    revision = "b" * 64
    page = _limit_business_logic_draft(draft, 2, offset=1, revision=revision)
    assert len(page["evidence"]) == 2
    delivered = _wire_draft(page)["business_logic_draft"]
    assert delivered["evidence"] == observations[1:2]
    assert delivered["claim_page"]["count"] == 1
    assert delivered["omitted_counts"]["evidence"] == 3
    assert delivered["next_query"] == f"business logic draft page 2 {revision}"


def test_wire_preserves_record_page_and_cursor_together():
    raw = {"success": True, "query_mode": "business_logic_record_page",
           "business_logic_record_page": {"offset": 0, "total": 3, "next_query": "business logic records page 2"},
           "records": [{"record": {"id": str(i), "payload": {"statement": "x" * 2800}}} for i in range(2)]}
    result = _wire_business(raw)
    assert result["records"] == raw["records"]
    assert result["business_logic_record_page"] == raw["business_logic_record_page"]
    assert _wire_business(raw, 512)["success"] is False


def test_wire_drops_optional_summary_and_only_its_exclusive_citations():
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    source = _draft_for_source("src/order.py", b"order")
    source["summary"] = "x" * 9700
    source["summary_evidence_ids"].append("overview")
    source["evidence"].append({"id": "overview", "source": {"quote": "overview"}})
    draft = _limit_business_logic_draft(source, 1, revision="a" * 64)
    assert draft["summary"]
    page = _wire_draft(draft)["business_logic_draft"]
    assert page["summary_omitted"] and not page["summary_evidence_ids"]
    assert page["evidence"] == source["evidence"][:1]
    assert page["rules"] == draft["rules"]
    assert page["next_query"] == draft["next_query"]


def test_wire_preserves_complete_claim_when_duplicate_text_would_overflow():
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    source = _draft_for_source("src/order.py", b"order")
    source["rules"][0]["statement"] = "x" * 5500
    draft = _limit_business_logic_draft(source, 1, revision="a" * 64)
    result = _wire_draft(draft)
    assert result["business_logic_draft"] == draft
    assert _wire_draft(draft, 512)["success"] is False


def test_wire_preserves_allowlisted_source_failure_code_for_desktop_display():
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    source = _draft_for_source("src/order.py", b"order")
    source["source_scan"] = {
        "status": "publication_unavailable", "scanned_files": 1,
        "skipped_files": 0, "limited_files": 0, "last_failure_code": "writer_unavailable",
    }
    result = _wire_draft(_limit_business_logic_draft(source, 1))["business_logic_draft"]
    assert result["source_scan"]["last_failure_code"] == "writer_unavailable"


def test_wire_compares_filtered_scan_metadata_without_dropping_citations(monkeypatch):
    from local_ai_hub import mcp_server as m
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    monkeypatch.setattr(m, "agent_diagnostics_enabled", lambda *args: False)
    source = _draft_for_source("src/order.py", b"order")
    source["source_scan"] = {
        "status": "publication_unavailable", "scanned_paths": 41,
        "last_failure_code": "writer_unavailable",
    }
    source["rules"][0]["statement"] = "x" * 5500
    draft = _limit_business_logic_draft(source, 1, revision="a" * 64)
    result = _wire_draft(draft)["business_logic_draft"]
    assert result["source_scan"] == {
        "status": "publication_unavailable", "last_failure_code": "writer_unavailable",
    }
    assert result["rules"] == draft["rules"]
    assert result["evidence"] == draft["evidence"]


def test_wire_shortens_revision_page_without_losing_claims_or_sources():
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    source = _draft_for_source("src/order.py", b"order")
    source["rules"] = [{"statement": chr(65 + i) * 4900, "evidence_ids": [str(i)]} for i in range(3)]
    source["evidence"].extend({"id": str(i), "source": {"quote": str(i)}} for i in range(3))
    revision = "a" * 64
    draft = _limit_business_logic_draft(source, 2, offset=1, revision=revision)
    assert draft["claim_page"]["count"] == 2
    page = _wire_draft(draft)["business_logic_draft"]
    assert page["rules"] == source["rules"][1:2]
    assert page["evidence"] == [source["evidence"][2]]
    assert page["claim_page"] == {**draft["claim_page"], "count": 1}
    assert page["next_query"] == f"business logic draft page 2 {revision}"
    assert page["previous_query"] == draft["previous_query"]
    assert page["omitted_counts"]["rules"] == 2


def test_native_project_watcher_reconciles_directory_rename(tmp_path):
    import time
    from contextlib import closing
    from types import SimpleNamespace

    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub.repo_tools import RepositoryTools

    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub" / "project.json").write_text(
        '{"schema_version":1,"project_id":"41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb","mode":"shared"}',
        encoding="utf-8",
    )
    (root / ".local-ai.toml").write_text('skip_phases = ["rag", "call_graph"]\n', encoding="utf-8")
    (root / "src" / "rule.py").write_text("def rule(): return True\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": True, "disable_llm_card_synthesis": True,
                                "startup_delay_seconds": 0, "poll_seconds": 0.2,
                                "watcher_refresh_seconds": 1, "hot_queries_enabled": False,
                                "discover_worktrees": False, "exclusive": {"max_projects": 1}}}
    scheduler = SimpleNamespace(foreground_busy=lambda: False, background_allowed=lambda: True,
                                note_background_yield=lambda: None)
    worker = ProjectPreprocessor(config, SimpleNamespace(repo_profile=lambda *_: {}, repo_map=lambda *_: {}),
                                 SimpleNamespace(workspace_id=lambda _: "project"), scheduler, None,
                                 RepositoryTools(config))
    try:
        key = worker._root(str(root))
        assert worker.register(key)["success"]

        def wait_for_path(path, absent=()):
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                with closing(worker._connect()) as con:
                    paths = {r[0] for r in con.execute("SELECT path FROM file_refs WHERE root=?", (key,))}
                if path in paths and not any(old in paths for old in absent) and worker._watcher_covers(key):
                    return paths
                time.sleep(0.1)
            raise AssertionError((path, paths, dict(worker._project_row(key)), worker._watcher_covers(key)))

        wait_for_path("src/rule.py")
        (root / "src").rename(root / "lib")
        wait_for_path("lib/rule.py", absent=("src/rule.py",))
        (root / "lib" / "rule.py").rename(root / "lib" / "renamed.py")
        wait_for_path("lib/renamed.py", absent=("lib/rule.py",))
    finally:
        worker.close()


def test_registered_project_refreshes_business_rules_autonomously(tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace

    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub.repo_tools import RepositoryTools

    root = tmp_path / "returns"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(
        '{"schema_version":1,"project_id":"41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb","mode":"shared"}',
        encoding="utf-8",
    )
    (root / ".local-ai.toml").write_text('skip_phases = ["rag", "call_graph"]\n', encoding="utf-8")
    path = root / "refund.py"
    path.write_bytes(b"def can_refund(days):\n    return days <= 10\n")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": True, "disable_llm_card_synthesis": True,
                                "startup_delay_seconds": 0, "poll_seconds": 0.2,
                                "watcher_refresh_seconds": 1, "hot_queries_enabled": False,
                                "discover_worktrees": False, "exclusive": {"max_projects": 1}}}
    scheduler = SimpleNamespace(foreground_busy=lambda: False, background_allowed=lambda: True,
                                note_background_yield=lambda: None)
    def reject_generation(*args, **kwargs):
        raise AssertionError("Model synthesis is disabled")

    monkeypatch.setattr(ProjectPreprocessor, "_run_background_generate", reject_generation)
    worker = ProjectPreprocessor(config, SimpleNamespace(repo_profile=lambda *_: {}, repo_map=lambda *_: {}),
                                 SimpleNamespace(workspace_id=lambda _: "returns"), scheduler, None,
                                 RepositoryTools(config))
    try:
        key = worker._root(str(root))
        registration = worker.register(key)
        assert registration["success"] and not registration.get("ignored"), registration

        def wait_until_current():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                row = dict(worker._project_row(key))
                assert row["status"] != "error", (row["phase"], row["last_error"])
                if row["status"] == "complete" and worker._watcher_covers(key):
                    draft = worker.project_business_logic_draft(key).get("business_logic") or {}
                    if any(item["source"]["content_digest"] == digest for item in draft.get("evidence", [])):
                        return
                time.sleep(0.05)
            raise AssertionError((row["phase"], row["status"], row["last_error"], row["generation"],
                                  worker._watcher_covers(key), worker._stats.get("watcher_errors"),
                                  worker.project_business_logic_draft(key).get("status")))

        wait_until_current()
        with _business_reader(tmp_path, monkeypatch, root, worker) as read:
            first = read("business logic")
            assert "days <= 10" in first["rules"][0]["statement"]
            path.write_bytes(b"def can_refund(days):\n    return days <= 45\n")
            wait_until_current()
            second = read("business logic")
            assert "days <= 45" in second["rules"][0]["statement"]
            assert first["claim_page"]["revision"] != second["claim_page"]["revision"]
            assert second["evidence"][0]["source"]["content_digest"] == hashlib.sha256(path.read_bytes()).hexdigest()
            path.write_bytes(b"def can_refund(days):\n    if days <= 10:\n        return True\n    return False\n")
            wait_until_current()
            third = read("business logic")
            assert any("returns True and the other branch returns False" in rule["statement"]
                       for rule in third["rules"])
            assert any("return True" in item["source"]["quote"] and "return False" in item["source"]["quote"]
                       for item in third["evidence"])
            path.write_bytes(b'RATES = {"gold": 0.15, "basic": 0.05}\ndef rate(tier):\n    return RATES.get(tier, 0)\n')
            wait_until_current()
            fourth = read("business logic")
            assert any("RATES.get(tier, 0)" in rule["statement"] for rule in fourth["rules"])
            assert any("'gold': 0.15" in rule["statement"] for rule in fourth["rules"])
            assert any('"gold": 0.15' in item["source"]["quote"] and "RATES.get(tier, 0)" in item["source"]["quote"]
                       for item in fourth["evidence"])
            path.write_bytes(
                b"def next_state(state):\n"
                b"    match state:\n"
                b"        case 'draft':\n"
                b"            next_state = 'submitted'\n"
                b"            publish(next_state)\n"
                b"            return next_state\n"
                b"        case 'paid':\n"
                b"            return 'ship'\n"
            )
            wait_until_current()
            fifth = read("business logic")
            assert any(
                "publish(next_state)" in step["title"]
                for item in fifth["evidence"]
                for step in item.get("flow", {}).get("steps", [])
            )
            assert any("match state" in item["source"]["quote"] for item in fifth["evidence"])
            assert fifth["coverage"].get("decision_paths_without_process_flow", 0) == 0
            path.write_bytes(
                b"def route(value):\n"
                b"    match value:\n"
                + b"".join(
                    f"        case {index}:\n            return 'v{index}'\n".encode()
                    for index in range(17)
                )
            )
            wait_until_current()
            sixth = read("business logic")
            assert sixth["coverage"].get("decision_paths_without_process_flow", 0) == 1
            current_digest = hashlib.sha256(path.read_bytes()).hexdigest()
            assert any(item["source"]["content_digest"] == current_digest for item in sixth["evidence"])
    finally:
        worker.close()


def test_watchdog_edit_during_project_completion_requeues_inventory(tmp_path, monkeypatch):
    import threading
    import time
    from types import SimpleNamespace

    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub.repo_tools import RepositoryTools

    root = tmp_path / "orders"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(
        '{"schema_version":1,"project_id":"41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb","mode":"shared"}',
        encoding="utf-8",
    )
    path = root / "refund.py"
    path.write_bytes(b"def can_refund(days):\n    return days <= 10\n")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "disable_llm_card_synthesis": True}}
    worker = ProjectPreprocessor(config, SimpleNamespace(repo_profile=lambda *_: {}, repo_map=lambda *_: {}),
                                 None, SimpleNamespace(foreground_busy=lambda: False), None, RepositoryTools(config))
    try:
        key = worker._root(str(root))
        assert worker._write_retry(lambda con: con.execute(
            "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
            "VALUES(?, 'orders', 'running', 'diagnostics', 0, 0)", (key,),
        ))
        worker._fs_watcher_thread = threading.Thread(target=worker._fs_watcher_loop, daemon=True)
        worker._fs_watcher_thread.start()
        deadline = time.monotonic() + 5
        while not worker._watcher_covers(key) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert worker._watcher_covers(key)
        worker._cpu_wakeup.clear()
        path.write_bytes(b"def can_refund(days):\n    return days <= 30\n")
        assert worker._cpu_wakeup.wait(5)
        assert worker._dirty_paths_pending(key)
        assert worker._run_project_step(dict(worker._project_row(key)))
        selected = worker._next_cpu_project()
        assert selected is not None and selected["phase"] == "inventory"
        assert worker._run_project_step(dict(selected))
        assert worker._project_row(key)["phase"] == "hash"
        # A second edit hits a completed project while the queue writer is busy.
        worker._set_project(key, phase="complete", status="complete", next_check_at=10**11)
        assert worker._project_row(key)["status"] == "complete"
        original_write = worker._write_retry
        failed = threading.Event()

        def busy_queue(operation, **kwargs):
            if operation.__name__ == "_queue_changed":
                failed.set()
                raise TimeoutError("busy writer")
            return original_write(operation, **kwargs)

        monkeypatch.setattr(worker, "_write_retry", busy_queue)
        path.write_bytes(b"def can_refund(days):\n    return days <= 45\n")
        assert failed.wait(5)
        assert worker._dirty_paths_pending(key)
        worker._set_project(key, paused=True)
        assert worker._next_cpu_project() is None
        # _set_project cannot undo an operator pause. Simulate the explicit
        # resume boundary while retaining the completed phase for this fixture.
        worker._write_retry(lambda con: con.execute(
            "UPDATE projects SET paused=0,retry_after=? WHERE root=?", (10**11, key)))
        assert worker._next_cpu_project() is None
        assert worker._project_row(key)["phase"] == "complete"
        worker._set_project(key, retry_after=0)
        selected = worker._next_cpu_project()
        assert selected is not None and selected["phase"] == "inventory"
        assert worker._run_project_step(dict(selected))
        # Inventory detects the change; hashing must commit the new source
        # identity before a project card can cite it.
        assert worker._project_row(key)["phase"] == "hash"
        assert worker._run_project_step(dict(worker._project_row(key)))
        assert worker._step_project(dict(worker._project_row(key)))
        draft = worker.project_business_logic_draft(key)["business_logic"]
        assert "days <= 45" in draft["rules"][0]["statement"]
        with _business_reader(tmp_path, monkeypatch, root, worker) as read:
            page = read("business logic")
            assert page["rules"] == draft["rules"]
            assert page["evidence"][0]["source"]["content_digest"] == hashlib.sha256(path.read_bytes()).hexdigest()
    finally:
        worker.close()


@contextmanager
def _business_reader(tmp_path, monkeypatch, root, reader):
    import asyncio
    import json
    import threading
    from types import SimpleNamespace

    from local_ai_hub import http_server, mcp_server
    from local_ai_hub.client import HubClient

    with http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler) as server:
        config = tmp_path / "server.toml"
        config.write_text(
            "[local_ai_hub]\nconfig_schema_version = 1\n[server]\n"
            f"port = {server.server_port}\nstate_dir = {json.dumps(str(tmp_path / 'state'))}\n",
            encoding="utf-8",
        )
        client = HubClient(config_path=str(config), auto_start=False)
        app = SimpleNamespace(config=client.config, preprocessor=reader)
        monkeypatch.setattr(http_server, "APP", app)
        monkeypatch.setattr(mcp_server, "CLIENT", mcp_server._MCPHubClientAdapter(client))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def read(query):
            contents, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
                "root": str(root), "action": "knowledge_query", "query": query,
                "limit": 5, "max_response_tokens": 2400,
            }))
            wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in contents],
                    "structuredContent": result, "isError": False}
            assert mcp_server.json_tokens(wire) <= 2400
            assert result["success"], result
            return result["business_logic_draft"]

        try:
            yield read
        finally:
            client.close()
            server.shutdown()
            thread.join(timeout=5)


def test_registered_mcp_reads_cited_pages_through_http(tmp_path, monkeypatch, request):
    import json
    from types import SimpleNamespace

    from local_ai_hub.preprocess import ProjectPreprocessor

    root = tmp_path / "orders"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    rows = []
    for days in range(10, 20):
        source = f"def can_refund(total, days):\n    return total > 0 and days <= {days}\n".encode()
        path = f"refund_{days}.py"
        (root / path).write_bytes(source)
        rows.append((str(root), path, hashlib.sha256(source).hexdigest(), len(source)))
    graph_sources = {
        "complete.rs": "fn route(x: u8) -> bool { match x { 1 => true, _ => false } }",
        "suppressed.cs": 'class C { string Route(int x) { switch(x) { case 1: case 2: return "paid"; default: return "other"; } } }',
    }
    for path, source_text in graph_sources.items():
        source = source_text.encode()
        (root / path).write_bytes(source)
        rows.append((str(root), path, hashlib.sha256(source).hexdigest(), len(source)))

    def open_store():
        return ProjectPreprocessor(
                {"server": {"state_dir": str(tmp_path / "state")},
                 "preprocessing": {"enabled": False, "model": "fixture-model", "disable_llm_card_synthesis": True}},
            SimpleNamespace(repo_profile=lambda *_: {}, repo_map=lambda *_: {}),
            None, SimpleNamespace(foreground_busy=lambda: False), None, None,
        )

    writer = open_store()
    try:
        assert writer._write_retry(lambda con: con.execute(
            "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
            "VALUES(?, 'orders', 'queued', 'project', 0, 0)", (str(root),),
        ))
        assert writer._write_retry(lambda con: con.executemany(
            "INSERT INTO file_refs(root,path,content_hash,size,generation,updated_at) VALUES(?,?,?,?,1,0)", rows,
        ))
        monkeypatch.setattr(writer, "_gpu_yield", lambda: True)

        def run_project():
            # Drive the same selector and step lock as the CPU loop, without
            # starting competing background threads in the fixture.
            for _ in range(6):
                selected = writer._next_cpu_project()
                if selected is None and writer._project_row(str(root))["phase"] == "project":
                    # Selection can enqueue a completed project on a policy change.
                    continue
                assert selected is not None and selected["phase"] == "project"
                assert writer._run_project_step(dict(selected))
                if writer._project_row(str(root))["phase"] != "project":
                    return
            raise AssertionError("Project processing did not finish")

        run_project()
        # A watched project has no new filesystem event after a policy toggle.
        writer._watcher_active = True
        writer._watched_roots = frozenset({str(root)})
        for disabled in (False, True):
            writer._set_project(str(root), status="complete", phase="complete", paused=True, next_check_at=0)
            writer.cfg["disable_llm_card_synthesis"] = disabled
            assert writer._next_cpu_project() is None
            assert writer._project_row(str(root))["phase"] == "complete"
            writer._write_retry(lambda con: con.execute(
                "UPDATE projects SET paused=0,retry_after=? WHERE root=?", (10**11, str(root))))
            assert writer._next_cpu_project() is None
            assert writer._project_row(str(root))["phase"] == "complete"
            writer._set_project(str(root), retry_after=0)
            assert writer._next_cpu_project() is None
            run_project()
            current = writer.project_business_logic_draft(str(root))["business_logic"]
            assert bool(current.get("synthesis_pending")) == (not disabled)
    finally:
        writer.close()

    reader = open_store()
    request.addfinalizer(reader.close)
    draft = reader.project_business_logic_draft(str(root))["business_logic"]
    assert not draft.get("synthesis_pending")
    assert len(draft["rules"]) >= len(rows)
    evidence = {item["id"]: item for item in draft["evidence"]}
    graph_evidence = [item for item in draft["evidence"]
                      if item.get("source", {}).get("path") in graph_sources]
    complete_graphs = [item for item in graph_evidence
                       if item.get("source", {}).get("path") == "complete.rs" and item.get("flow")]
    assert complete_graphs, graph_evidence
    assert all(item["source"]["content_digest"] == hashlib.sha256(
        (root / item["source"]["path"]).read_bytes()).hexdigest() for item in graph_evidence)
    assert draft["coverage"].get("decision_paths_without_process_flow", 0) >= 1

    with _business_reader(tmp_path, monkeypatch, root, reader) as read:
        query = "business logic"
        seen = []
        delivered_evidence = []
        expected = [claim for group in ("rules", "processes", "entities", "relationships")
                    for claim in draft[group]]
        while query:
            page = read(query)
            assert page["claim_page"]["offset"] == len(seen) < len(expected)
            assert page["claim_page"]["count"] > 0
            assert page["generation_method"] == "source_candidates"
            cited = {ref for group in ("rules", "processes", "entities", "relationships")
                     for claim in page[group] for ref in claim["evidence_ids"]}
            assert {item["id"] for item in page["evidence"]} == cited
            delivered_evidence.extend(page["evidence"])
            for item in page["evidence"]:
                assert item == {**evidence[item["id"]], "freshness": "matching_source"}
            for group in ("rules", "processes", "entities", "relationships"):
                seen.extend(page[group])
            query = page.get("next_query")
        assert seen == expected
        assert any(item.get("source", {}).get("path") == "complete.rs" and item.get("flow")
                   for item in delivered_evidence)
        assert any(item.get("source", {}).get("path") == "suppressed.cs" and not item.get("flow")
                   for item in delivered_evidence)
        assert page["coverage"].get("decision_paths_without_process_flow", 0) >= 1
        (root / "refund_10.py").write_text("def can_refund():\n    return False\n", encoding="utf-8")
        assert read(page["previous_query"])["status"] == "catalog_changed"
        refreshed = read("business logic")
        assert refreshed["claim_page"]["total"] < len(expected)
        assert all(item["source"]["path"] != "refund_10.py" for item in refreshed["evidence"])


def test_large_metadata_does_not_skip_small_cited_claims():
    import json
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    draft = _draft_for_source("src/order.py", b"order")
    draft["diagnostics"] = "x" * 13000
    draft["page_scan"] = {"status": "partial", "failed_pages": 2, "details": "x" * 13000}
    draft["generation_method"] = "source_candidates"
    draft["synthesis_pending"] = True
    page = _limit_business_logic_draft(draft, 1, revision="a" * 64)
    assert page["rules"] == draft["rules"]
    assert page["evidence"] == draft["evidence"]
    assert page["coverage"] == draft["coverage"]
    assert page["metadata_omitted"] is True
    assert page["page_scan"] == {"status": "partial", "failed_pages": 2}
    assert page["generation_method"] == "source_candidates"
    assert page["synthesis_pending"] is True
    assert "skipped" not in page["claim_page"]
    assert len(json.dumps(page, separators=(",", ":"))) <= 12000


def test_business_logic_query_attaches_current_draft_and_suppresses_stale_claims(tmp_path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    path = "src/order.py"
    source = b"if order.paid:\n    ship(order)\n"
    (root / path).write_bytes(source)
    calls = []

    class Preprocessor:
        project = {"business_logic": _draft_for_source(path, source)}

        @classmethod
        def project_business_logic_draft(cls, requested_root):
            calls.append(requested_root)
            return {"success": True, "business_logic": cls.project["business_logic"]}

    result = {
        "success": True,
        "query_mode": "business_logic_overview",
        "answer_status": "declarations_only",
        "records": [],
    }
    attached = attach_project_business_logic_draft(
        str(root), "business logic", result, Preprocessor,
    )

    assert attached["business_logic_draft"]["freshness"] == "matching_sources"
    assert attached["business_logic_draft"]["rules"] == Preprocessor.project["business_logic"]["rules"]
    assert calls == [str(root)]

    (root / path).write_bytes(b"if order.paid:\n    archive(order)\n")
    stale = attach_project_business_logic_draft(
        str(root), "business logic", dict(result), Preprocessor,
    )["business_logic_draft"]
    assert stale["freshness"] == "stale_or_unavailable"
    assert stale["status"] == "stale_evidence"
    assert stale["summary"] == ""
    assert stale["rules"] == []


def test_generated_overview_does_not_require_a_declarations_store(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = b"if order.paid:\n    ship(order)\n"
    (root / "order.py").write_bytes(source)
    overview = query_repository_knowledge({}, {"root": str(root), "query": "business logic"})
    assert overview["success"] is True
    assert overview["complete"] is False
    assert overview["issues"] == ["knowledge_uninitialized"]
    assert overview["records"] == [] and overview["project_id"] is None

    class Preprocessor:
        @staticmethod
        def project_business_logic_draft(*_args, **_kwargs):
            return {"success": True, "business_logic": _draft_for_source("order.py", source)}

    attached = attach_project_business_logic_draft(str(root), "business logic", overview, Preprocessor)
    assert attached["business_logic_draft"]["freshness"] == "matching_sources"
    assert not (root / ".local-ai-hub" / "project.json").exists()
    ordinary = query_repository_knowledge({}, {"root": str(root), "query": "order paid"})
    assert ordinary["success"] is False and ordinary["status_code"] == 404
    manifest = root / ".local-ai-hub" / "project.json"
    manifest.parent.mkdir(exist_ok=True)
    manifest.write_text("{invalid", encoding="utf-8")
    invalid = query_repository_knowledge({}, {"root": str(root), "query": "business logic"})
    assert invalid["success"] is False


def test_desktop_overview_reaches_live_http_projection(tmp_path, monkeypatch):
    import json
    import threading
    import urllib.request

    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.install_identity import INSTALL_MANIFEST_NAME
    from tools import desktop
    from tools.desktop_dispatch import dispatch

    root = tmp_path / "project"
    root.mkdir()
    install = tmp_path / "install"
    install.mkdir()
    (install / INSTALL_MANIFEST_NAME).write_text(json.dumps({
        "schema_version": 2, "product": "local-ai-hub", "install_id": "test-install",
        "install_root": str(install.resolve()), "managed_paths": [],
    }), encoding="utf-8")
    monkeypatch.setenv("LOCAL_AI_INSTALL_ROOT", str(install))
    source = b"if order.paid:\n    ship(order)\n"
    (root / "order.py").write_bytes(source)
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nbind = "127.0.0.1"\nport = 11498\nstate_dir = "{(tmp_path / "state").as_posix()}"\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    monkeypatch.setattr(app.preprocessor, "project_business_logic_draft", lambda *_a, **_kw: {
        "success": True, "business_logic": _draft_for_source("order.py", source),
    })
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    class Client:
        def _online(self, **_kwargs):
            return True

        def post(self, route, payload, **_kwargs):
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_address[1]}{route}",
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.load(response)

        def close(self):
            pass

    class Control:
        def _client(self):
            return Client()

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/ready", timeout=5) as response:
            assert json.load(response)["install_id"] == "test-install"
        request = {"op": "operator_run", "args": {
            "name": "Knowledge query", "root": str(root),
            "fields": {"query": "business logic", "limit": "8"},
        }}
        result = dispatch(desktop, Control(), request)
        assert result["complete"] is False
        assert result["business_logic_draft"]["freshness"] == "matching_sources"
        assert result["business_logic_draft"]["rules"][0]["statement"] == "Paid orders can be shipped."
        assert result["business_logic_draft"]["entities"][0]["title"] == "Order"
        assert result["business_logic_draft"]["relationships"][0]["target_entity"] == "Shipment"
        (root / "order.py").write_text("archive(order)\n", encoding="utf-8")
        stale = dispatch(desktop, Control(), request)["business_logic_draft"]
        assert stale["status"] == "stale_evidence"
        assert stale["rules"] == [] and stale["entities"] == [] and stale["relationships"] == [] and stale["summary"] == ""
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        app.close()


def test_business_logic_projection_skips_non_overview_and_failed_results():
    calls = []

    class Preprocessor:
        @staticmethod
        def project_business_logic_draft(*_args, **_kwargs):
            calls.append(True)
            return {"success": False}

    for result in (
        {"success": True, "query_mode": "declarations"},
        {"success": False, "query_mode": "business_logic_overview"},
    ):
        assert attach_project_business_logic_draft("/repo", "other", result, Preprocessor) is result
    assert calls == []


def test_business_logic_keeps_only_claims_with_all_current_citations(tmp_path):
    from local_ai_hub.preprocess_cards import _refresh_project_business_logic_freshness

    source = b"if order.paid:\n    ship(order)\n"
    (tmp_path / "src").mkdir()
    (tmp_path / "src/order.py").write_bytes(source)
    draft = _draft_for_source("src/order.py", source)
    stale = dict(draft["evidence"][0], id="old", source={
        **draft["evidence"][0]["source"], "content_digest": "0" * 64,
    })
    # Use a separate path so each file's digest is independently checked.
    stale["source"]["path"] = "src/old.py"
    (tmp_path / "src/old.py").write_bytes(source)
    draft["evidence"].append(stale)
    draft["summary_evidence_ids"].append("old")
    draft["rules"].append({"statement": "Combined claim", "evidence_ids": ["evidence-order-paid", "old"]})
    result = _refresh_project_business_logic_freshness(str(tmp_path), draft)
    assert result["status"] == "partial_evidence"
    assert result["summary"] == ""
    assert result["rules"] == draft["rules"][:1]
    assert result["stale_evidence_count"] == 1
    assert [item["id"] for item in result["evidence"]] == ["evidence-order-paid"]


def test_source_page_query_uses_requested_page_and_rechecks_sources(tmp_path):
    from types import SimpleNamespace

    source = b"if order.paid:\n    ship(order)\n"
    (tmp_path / "order.py").write_bytes(source)
    calls = []

    revision = "a" * 64

    def page(root, number, expected_revision):
        calls.append((root, number, expected_revision))
        return {"success": True, "status": "source_page", "page": number,
                "total_files": 3, "path": "order.py", "next_page": 2,
                "catalog_revision": revision,
                "business_logic": _draft_for_source("order.py", source)}

    result = attach_project_business_logic_draft(
        str(tmp_path), f"business logic source page 1 {revision}",
        {"success": True, "query_mode": "business_logic_overview"},
        SimpleNamespace(project_business_logic_source_page=page),
    )
    assert calls == [(str(tmp_path), 1, revision)]
    assert result["business_logic_source_page"]["next_page"] == 2
    assert result["business_logic_source_page"]["catalog_revision"] == revision
    page_draft = result["business_logic_source_page"]["business_logic"]
    assert page_draft["freshness"] == "matching_sources"
    assert page_draft["rules"][0]["evidence_ids"] == ["evidence-order-paid"]
    assert "business_logic_draft" not in result


def test_business_logic_overview_limit_bounds_claims_without_orphaning_citations(tmp_path):
    from local_ai_hub import mcp_server
    from local_ai_hub.http_routes_post import _limit_business_logic_draft
    from local_ai_hub.mcp_response_compact import _compact

    source = b"if order.paid:\n    ship(order)\n"
    (tmp_path / "order.py").write_bytes(source)
    draft = _draft_for_source("order.py", source)
    draft["entities"].append({"title": "Unused", "evidence_ids": ["not-present"]})

    revision = "a" * 64
    projected = _limit_business_logic_draft(draft, 1, revision=revision)

    assert len(projected["rules"]) == 1
    assert projected["processes"] == []
    assert projected["entities"] == []
    assert projected["relationships"] == []
    assert [item["id"] for item in projected["evidence"]] == ["evidence-order-paid"]
    assert projected["response_truncated"] is True
    assert projected["next_query"] == f"business logic draft page 1 {revision}"
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set({"max_response_tokens": 1800})
    try:
        response = _compact(
            {"success": True, "query_mode": "business_logic_overview", "business_logic_draft": projected},
            "architecture", extra_fields=["business_logic_draft"],
        )
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)
    assert response["success"] is True
    assert response["business_logic_draft"] == projected


def test_oversized_source_page_drops_claim_with_oversized_citation_without_looping(tmp_path):
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    source = b"if order.paid:\n    ship(order)\n"
    (tmp_path / "order.py").write_bytes(source)
    draft = _draft_for_source("order.py", source)
    draft["evidence"][0]["source"]["quote"] = "x" * 16_000

    projected = _limit_business_logic_draft(draft, 1)

    assert projected["rules"] == []
    assert projected["evidence"] == []
    assert projected["response_truncated"] is True
    assert "next_query" not in projected


def test_source_page_query_does_not_require_or_initialize_declarations(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    config = {"security": {"allowed_roots": [str(root)]}}
    result = query_repository_knowledge(config, {
        "root": str(root), "query": "business logic source page 0", "limit": 4,
    })
    assert result["success"] is True
    assert result["issues"] == ["source_page_only"]
    assert result["records"] == []
    assert not (root / ".local-ai-hub").exists()
    draft_page = query_repository_knowledge(config, {
        "root": str(root), "query": f"business logic draft page 0 {'a' * 64}", "limit": 4,
    })
    assert draft_page["success"] is True
    assert draft_page["query_mode"] == "business_logic_overview"
    assert draft_page["issues"] == ["source_page_only"]
    assert not (root / ".local-ai-hub").exists()


def test_source_page_cursor_requires_revision_after_page_zero():
    import pytest
    from local_ai_hub.business_logic_commands import business_logic_command

    revision = "a" * 64
    assert business_logic_command("business logic source page 0") == ("page", (0, None))
    assert business_logic_command(f"business logic source page 3 {revision}") == ("page", (3, revision))
    with pytest.raises(ValueError, match="catalog revision is required"):
        business_logic_command("business logic source page 3")


def test_business_logic_draft_page_cursor_is_revision_bound():
    import pytest
    from local_ai_hub.business_logic_commands import business_logic_command

    revision = "d" * 64
    assert business_logic_command(f"business logic draft page 8 {revision}") == (
        "draft_page", (8, revision),
    )
    with pytest.raises(ValueError, match="Invalid business logic draft page"):
        business_logic_command("business logic draft page 8")


def test_business_logic_draft_pages_preserve_claim_citations_and_cursor():
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    draft = _draft_for_source("order.py", b"if order.paid:\n    ship(order)\n")
    draft["rules"].append({"statement": "Orders can be refunded.",
                           "evidence_ids": ["evidence-order-paid"]})
    revision = "e" * 64

    first = _limit_business_logic_draft(draft, 1, revision=revision)
    second = _limit_business_logic_draft(draft, 1, offset=1, revision=revision)

    assert [claim["statement"] for claim in first["rules"]] == ["Paid orders can be shipped."]
    assert first["evidence"][0]["id"] == "evidence-order-paid"
    assert first["next_query"] == f"business logic draft page 1 {revision}"
    assert [claim["statement"] for claim in second["rules"]] == ["Orders can be refunded."]
    assert second["evidence"][0]["id"] == "evidence-order-paid"
    assert second["previous_query"] == f"business logic draft page 0 {revision}"
    assert second["next_query"] == f"business logic draft page 2 {revision}"


def test_summary_only_draft_keeps_observations_navigable_when_summary_is_oversized():
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    observations = [{"id": "first", "source": "a.py"}, {"id": "second", "source": "b.py"}]
    draft = {"summary": "x" * 20_000, "summary_evidence_ids": ["first", "second"],
             "evidence": observations}
    revision = "a" * 64
    first = _limit_business_logic_draft(draft, 1, revision=revision)
    second = _limit_business_logic_draft(draft, 1, offset=1, revision=revision)
    assert first["summary_omitted"] is True
    assert first["claim_page"]["kind"] == "observations"
    assert first["evidence"] == observations[:1]
    assert first["next_query"] == f"business logic draft page 1 {revision}"
    assert second["evidence"] == observations[1:]


def test_observation_page_omits_summary_with_unavailable_citations():
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    draft = {"summary": "Two observations", "summary_evidence_ids": ["first", "second"],
             "evidence": [{"id": "first"}, {"id": "second"}]}
    page = _limit_business_logic_draft(draft, 1, revision="a" * 64)
    assert page["evidence"] == draft["evidence"][:1]
    assert page["summary"] == "" and page["summary_evidence_ids"] == []
    assert page["summary_omitted"] is True


def test_compaction_preserves_draft_before_optional_records():
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_response_compact import _compact

    draft = _draft_for_source("order.py", b"if order.paid:\n    ship(order)\n")
    draft["evidence"][0]["source"]["quote"] = "x" * 500
    draft["summary"] = "s" * 500
    draft["rules"] *= 4
    raw = {"success": True, "query_mode": "business_logic_overview", "business_logic_draft": draft,
           "records": [{"statement": "x" * 400, "id": str(i)} for i in range(10)]}
    token = mcp_server._CURRENT_RESPONSE_OPTIONS.set({"max_response_tokens": 1200})
    try:
        result = _compact(raw, "architecture", extra_fields=["business_logic_draft", "records"])
    finally:
        mcp_server._CURRENT_RESPONSE_OPTIONS.reset(token)
    assert result["success"] is True
    assert result["business_logic_draft"] == draft
    assert mcp_server.json_tokens(result) <= 1200


def test_large_summary_does_not_displace_a_cited_rule():
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    draft = _draft_for_source("order.py", b"if order.paid:\n    ship(order)\n")
    draft["summary"] = "x" * 12_000
    page = _limit_business_logic_draft(draft, 1, revision="a" * 64)
    assert page["rules"] == draft["rules"]
    assert page["evidence"] == draft["evidence"]
    assert page["summary"] == "" and page["summary_evidence_ids"] == []
    assert page["response_truncated"] and page["summary_omitted"]


def test_size_limited_draft_advances_by_returned_claims():
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    draft = _draft_for_source("order.py", b"if order.paid:\n    ship(order)\n")
    revision = "a" * 64
    draft["rules"] = [{"statement": letter * 6500, "evidence_ids": ["evidence-order-paid"]}
                      for letter in "ab"]
    first = _limit_business_logic_draft(draft, 2, revision=revision)
    assert first["rules"] == draft["rules"][:1]
    assert first["next_query"] == f"business logic draft page 1 {revision}"
    assert first["claim_page"]["count"] == 1
    assert "projection_status" not in first
    second = _limit_business_logic_draft(draft, 2, offset=1, revision=revision)
    assert second["rules"] == draft["rules"][1:]
    assert first["evidence"] == second["evidence"] == draft["evidence"]


def test_oversized_claim_has_explicit_gap_and_revision_bound_navigation():
    from local_ai_hub.http_routes_post import _limit_business_logic_draft

    draft = _draft_for_source("order.py", b"if order.paid:\n    ship(order)\n")
    revision = "d" * 64
    small = draft["rules"][0]
    large = {"statement": "x" * 12_000, "evidence_ids": small["evidence_ids"]}
    draft.update(rules=[small, large, large, small, large], entities=[], relationships=[])
    offset = 0
    for index in range(5):
        page = _limit_business_logic_draft(draft, 3, offset=offset, revision=revision)
        assert page["claim_page"]["offset"] == index
        if index in (1, 2, 4):
            assert page["projection_status"] == "claim_too_large"
            assert page["claim_page"]["count"] == 0
            assert page["claim_page"]["skipped"] == 1
            assert page["rules"] == page["evidence"] == []
            assert page["previous_query"].endswith(revision)
        else:
            assert page["rules"] == [small]
            assert page["evidence"] == draft["evidence"]
        if index == 4:
            assert "next_query" not in page
        else:
            assert page["next_query"] == f"business logic draft page {index + 1} {revision}"
            offset = int(page["next_query"].split()[4])


def test_business_logic_draft_page_rejects_changed_project_draft(tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.http_routes_post import attach_project_business_logic_draft

    source = b"if order.paid:\n    ship(order)\n"
    (tmp_path / "order.py").write_bytes(source)
    draft = _draft_for_source("order.py", source)
    result = attach_project_business_logic_draft(
        str(tmp_path), f"business logic draft page 1 {'f' * 64}",
        {"success": True, "query_mode": "business_logic_overview"},
        SimpleNamespace(project_business_logic_draft=lambda _root: {
            "success": True, "business_logic": draft,
        }),
    )

    assert result["business_logic_draft"]["status"] == "catalog_changed"
    assert result["business_logic_draft"]["restart_query"] == "business logic"
    assert "rules" not in result["business_logic_draft"]


def test_process_flow_omission_coverage_survives_http_and_mcp_projection(tmp_path):
    from types import SimpleNamespace

    source = b"if order.paid:\n    ship(order)\n"
    (tmp_path / "order.py").write_bytes(source)
    draft = _draft_for_source("order.py", source)
    draft["coverage"]["decision_paths_without_process_flow"] = 2
    provider = SimpleNamespace(
        project_business_logic_draft=lambda _root: {"success": True, "business_logic": draft},
    )

    response = attach_project_business_logic_draft(
        str(tmp_path), "business logic",
        {"success": True, "query_mode": "business_logic_overview"}, provider,
    )

    assert response["business_logic_draft"]["coverage"]["decision_paths_without_process_flow"] == 2
    delivered = _wire_business(response)
    assert delivered["business_logic_draft"]["coverage"]["decision_paths_without_process_flow"] == 2


def test_complete_and_suppressed_switch_graphs_are_candidate_bound_through_http_and_mcp(tmp_path):
    from types import SimpleNamespace

    from local_ai_hub.preprocess_card_store import path_file_card_key
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence

    fixtures = {
        "complete.rs": (
            "fn route(x: u8) -> bool { match x { 1 => true, _ => false } }",
            True, 0,
        ),
        "suppressed.cs": (
            'class C { string Route(int x) { switch(x) { case 1: case 2: return "paid"; default: return "other"; } } }',
            False, 1,
        ),
    }
    for relative_path, (source_text, expects_graph, expected_missing) in fixtures.items():
        path = tmp_path / relative_path
        path.write_text(source_text, encoding="utf-8")
        source = path.read_bytes()
        content_hash = hashlib.sha256(source).hexdigest()
        card = {
            "path": relative_path,
            "content_hash": content_hash,
            "model": "deterministic-stub",
            "card_key": path_file_card_key(content_hash, "deterministic-stub", str(tmp_path), relative_path),
            "card_json": "{}",
        }
        draft = _project_business_logic_evidence(str(tmp_path), [card], total_files=1, max_evidence=64)
        provider = SimpleNamespace(
            project_business_logic_draft=lambda _root, draft=draft: {"success": True, "business_logic": draft},
        )

        response = attach_project_business_logic_draft(
            str(tmp_path), "business logic",
            {"success": True, "query_mode": "business_logic_overview"}, provider,
        )
        delivered = _wire_business(response)["business_logic_draft"]
        assert delivered["coverage"].get("decision_paths_without_process_flow", 0) == expected_missing
        source_evidence = [item for item in delivered["evidence"]
                           if item.get("source", {}).get("path") == relative_path]
        assert source_evidence, (relative_path, delivered)
        assert all(item["source"].get("content_digest") == content_hash for item in source_evidence)
        assert all(item["source"].get("quote") in source_text for item in source_evidence)
        flows = [item.get("flow") for item in source_evidence if item.get("flow")]
        assert bool(flows) is expects_graph, (relative_path, source_evidence)
        missing = delivered["coverage"].get("decision_paths_without_process_flow", 0)
        assert missing == (0 if expects_graph else 1), (relative_path, delivered["coverage"])


def test_changed_source_page_cursor_is_returned_as_restart_without_a_draft(tmp_path):
    from types import SimpleNamespace

    revision = "b" * 64

    def page(root, number, expected_revision):
        assert root == str(tmp_path)
        assert number == 2 and expected_revision == revision
        return {"success": True, "status": "catalog_changed", "page": number,
                "catalog_revision": "c" * 64, "restart_query": "business logic source page 0",
                "business_logic": None}

    result = attach_project_business_logic_draft(
        str(tmp_path), f"business logic source page 2 {revision}",
        {"success": True, "query_mode": "business_logic_overview"},
        SimpleNamespace(project_business_logic_source_page=page),
    )

    assert result["business_logic_source_page"]["status"] == "catalog_changed"
    assert result["business_logic_source_page"]["restart_query"] == "business logic source page 0"
    assert "business_logic" not in result["business_logic_source_page"]


def test_generated_business_search_uses_bounded_preprocessor_query(tmp_path):
    from types import SimpleNamespace

    calls = []
    def search(root, phrase, limit):
        calls.append((root, phrase, limit))
        return {"status": "available", "matches": [], "truncated": False}

    result = attach_project_business_logic_draft(
        str(tmp_path), "business logic search paid orders",
        {"success": True, "query_mode": "business_logic_overview"},
        SimpleNamespace(search_project_business_logic=search), limit=3,
    )
    assert calls == [(str(tmp_path), "paid orders", 3)]
    assert result["business_logic_search"]["status"] == "available"
