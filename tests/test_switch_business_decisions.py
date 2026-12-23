import hashlib
import json

import pytest

from local_ai_hub.source_business_guards import _BusinessParserUnavailable, source_business_rule_evidence


def test_python_match_decisions_preserve_subject_guard_and_scope(tmp_path):
    source = ("def outer(state, enabled):\n"
              "    def route():\n"
              "        match state:\n"
              "            case 'paid' if enabled:\n"
              "                return True\n"
              "            case _:\n"
              "                return False\n"
              "    return route\n").encode()
    path = tmp_path / "route.py"
    path.write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    rows = [row for row in source_business_rule_evidence(path, digest, strict=True)
            if row.get("source_kind") == "python_match_decision"]
    assert len(rows) == 2
    assert "In route, match state case 'paid' with guard enabled returns True" in rows[0]["value"]
    assert "case _ returns False" in rows[1]["value"]
    assert all(row["quote"] in source.decode() and row["line_start"] == 3 for row in rows)
    assert all("outer" not in row["value"] for row in rows)
    path.write_bytes(source + b"\n")
    assert source_business_rule_evidence(path, digest) == []


def test_python_match_is_published_and_project_cited(tmp_path):
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence
    from local_ai_hub.repo_knowledge_discovery import publish_source_guard_candidates
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    root = tmp_path / "project"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    source = b"def route(state):\n    match state:\n        case 'paid':\n            return True\n"
    (root / "route.py").write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_guard_candidates(config, str(root), "route.py", digest) == "published"
    records = [item["record"] for item in RepoKnowledgeStore(root).catalog()["records"]]
    assert any(record["kind"] == "business_rule" and "case 'paid'" in record["payload"]["statement"]
               for record in records)
    rows = [{"path": "route.py", "content_hash": digest, "card_key": None, "card_json": "{}", "model": ""}]
    projection = _project_business_logic_evidence(str(root), rows, total_files=1)
    assert any(item.get("source_kind") == "python_match_decision" and item["source"]["content_digest"] == digest
               for item in projection["evidence"])


@pytest.mark.parametrize(("suffix", "source"), [
    (".js", "function route(x) { switch(x) { case 1: return true; default: return false; } }"),
    (".ts", "function route(x: number) { switch(x) { case 1: return true; default: return false; } }"),
    (".cs", "class C { bool Route(int x) { switch(x) { case 1: return true; default: return false; } } }"),
    (".java", "class C { boolean route(int x) { switch(x) { case 1: return true; default: return false; } } }"),
    (".go", "package p\nfunc route(x int) bool { switch x { case 1: return true; default: return false } }"),
])
def test_switch_returns_are_source_bound(tmp_path, suffix, source):
    path = tmp_path / ("route" + suffix)
    data = source.encode()
    path.write_bytes(data)
    try:
        rows = source_business_rule_evidence(path, hashlib.sha256(data).hexdigest(), strict=True)
    except _BusinessParserUnavailable:
        pytest.skip("optional parser unavailable")
    matches = [row for row in rows if row.get("source_kind") == "parsed_switch_decision"]
    assert len(matches) == 2, rows
    assert all(row["quote"] in source for row in matches)
    assert "case 1" in matches[0]["value"] and "return true" in matches[0]["value"]
    assert "case default" in matches[1]["value"] and "return false" in matches[1]["value"]


def test_switch_label_with_colon_is_not_split(tmp_path):
    source = b'function route(x) { switch(x) { case "a:b": return true; } }'
    path = tmp_path / "route.ts"
    path.write_bytes(source)
    try:
        rows = source_business_rule_evidence(path, hashlib.sha256(source).hexdigest(), strict=True)
    except _BusinessParserUnavailable:
        pytest.skip("optional parser unavailable")
    matches = [row for row in rows if row.get("source_kind") == "parsed_switch_decision"]
    assert len(matches) == 1
    assert 'case "a:b"' in matches[0]["value"]


def test_switch_fallthrough_and_nested_returns_are_not_inferred(tmp_path):
    source = b"function route(x) { switch(x) { case 1: case 2: return true; default: if(x) return false; } }"
    path = tmp_path / "route.ts"
    path.write_bytes(source)
    try:
        rows = source_business_rule_evidence(path, hashlib.sha256(source).hexdigest(), strict=True)
    except _BusinessParserUnavailable:
        pytest.skip("optional parser unavailable")
    matches = [row for row in rows if row.get("source_kind") == "parsed_switch_decision"]
    assert len(matches) == 1
    assert "case 2" in matches[0]["value"]
    assert not any(row.get("process_flow") for row in matches)


def test_switch_observation_limit_is_reported_in_project_coverage(tmp_path):
    from local_ai_hub.preprocess_card_store import path_file_card_key
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence

    source = ("function route(x) { switch(x) { " +
              " ".join(f"case {index}: return true;" for index in range(20)) + " } }").encode()
    path = tmp_path / "route.ts"
    path.write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    try:
        rows = source_business_rule_evidence(path, digest, strict=True)
    except _BusinessParserUnavailable:
        pytest.skip("optional parser unavailable")
    assert len([row for row in rows if row.get("source_kind") == "parsed_switch_decision"]) == 16
    root = str(tmp_path)
    card = {"path": "route.ts", "content_hash": digest, "model": "deterministic-stub",
            "card_key": path_file_card_key(digest, "deterministic-stub", root, "route.ts"),
            "card_json": "{}"}
    result = _project_business_logic_evidence(root, [card], total_files=1, max_evidence=64)
    assert result["coverage"]["truncated"] is True
    assert result["coverage"]["source_observation_limit_reached"] == 1


def test_switch_returns_project_a_cited_process_flow(tmp_path):
    from local_ai_hub.preprocess_card_store import path_file_card_key
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence

    source = (
        "function route(state) {\n"
        "  switch (state) {\n"
        "    case 'paid': return 'ship';\n"
        "    case 'cancelled': return 'refund';\n"
        "  }\n"
        "}\n"
    ).encode()
    path = tmp_path / "route.ts"
    path.write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    try:
        rows = source_business_rule_evidence(path, digest, strict=True)
    except _BusinessParserUnavailable:
        pytest.skip("optional parser unavailable")
    root = str(tmp_path)
    card = {"path": "route.ts", "content_hash": digest, "model": "deterministic-stub",
            "card_key": path_file_card_key(digest, "deterministic-stub", root, "route.ts"),
            "card_json": "{}"}
    result = _project_business_logic_evidence(root, [card], total_files=1, max_evidence=64)
    flows = [item["flow"] for item in result["evidence"]
             if item.get("source_kind") == "parsed_switch_decision" and item.get("flow")]
    assert len(flows) == 1, (rows, result.get("evidence"))
    assert [step["title"] for step in flows[0]["steps"]] == [
        "Switch on (state)", "Return 'ship'", "Return 'refund'", "No case matches",
    ]
    assert flows[0]["transitions"][-1]["condition"] == "otherwise"
    assert result["evidence"][0]["source"]["content_digest"] == digest


def test_grouped_case_labels_do_not_produce_incomplete_switch_flow(tmp_path):
    source = (
        "class C { string Route(int x) { switch(x) { "
        'case 1: case 2: return "paid"; default: return "other"; } } }'
    ).encode()
    path = tmp_path / "route.cs"
    path.write_bytes(source)
    try:
        rows = source_business_rule_evidence(path, hashlib.sha256(source).hexdigest(), strict=True)
    except _BusinessParserUnavailable:
        pytest.skip("optional parser unavailable")
    matches = [row for row in rows if row.get("source_kind") == "parsed_switch_decision"]
    assert matches
    assert not any(row.get("process_flow") for row in matches)


@pytest.mark.parametrize(("suffix", "source"), [
    (".js", "function route(x) { switch(x) { case 1: return 'paid'; default: return 'other'; } }"),
    (".cs", "class C { string Route(int x) { switch(x) { case 1: return \"paid\"; default: return \"other\"; } } }"),
    (".java", "class C { String route(int x) { switch(x) { case 1: return \"paid\"; default: return \"other\"; } } }"),
    (".go", "package p\nfunc route(x int) string { switch x { case 1: return \"paid\"; default: return \"other\" } }"),
    (".cpp", "std::string route(int x) { switch(x) { case 1: return \"paid\"; default: return \"other\"; } }"),
    (".php", "<?php function route($x) { switch($x) { case 1: return 'paid'; default: return 'other'; } }"),
])
def test_supported_switch_languages_project_cited_flows(tmp_path, suffix, source):
    from local_ai_hub.preprocess_card_store import path_file_card_key
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence

    relative = "route" + suffix
    path = tmp_path / relative
    data = source.encode()
    path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    try:
        rows = source_business_rule_evidence(path, digest, strict=True)
    except _BusinessParserUnavailable:
        pytest.skip("optional parser unavailable")
    assert any(row.get("process_flow") for row in rows), rows
    root = str(tmp_path)
    card = {"path": relative, "content_hash": digest, "model": "deterministic-stub",
            "card_key": path_file_card_key(digest, "deterministic-stub", root, relative),
            "card_json": "{}"}
    result = _project_business_logic_evidence(root, [card], total_files=1, max_evidence=64)
    flows = [item for item in result["evidence"] if item.get("flow")]
    assert len(flows) == 1, (rows, result.get("evidence"))
    assert flows[0]["source"]["content_digest"] == digest
    assert flows[0]["flow"]["transitions"]
