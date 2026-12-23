import hashlib

import pytest

from local_ai_hub.source_business_guards import _BusinessParserUnavailable, source_business_rule_evidence
from local_ai_hub.preprocess_cards import _source_business_logic_candidates


def test_rust_match_observations_are_source_bound(tmp_path):
    from local_ai_hub.preprocess_card_store import path_file_card_key
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence

    source = (
        "fn transport(mode: u8, local: bool) -> bool {\n"
        "    match (mode, local) {\n"
        "        (1, true) => true,\n"
        "        (2, _) if local => false,\n"
        "        _ => false,\n"
        "    }\n"
        "}\n"
    )
    path = tmp_path / "transport.rs"
    path.write_text(source, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        rows = source_business_rule_evidence(path, digest, strict=True)
    except _BusinessParserUnavailable:
        pytest.skip("Rust parser unavailable")
    matches = [row for row in rows if row.get("source_kind") == "parsed_match_decision"]
    assert len(matches) == 3
    stored_source = path.read_bytes().decode("utf-8")
    assert all(row["quote"] in stored_source and len(row["quote"]) <= 240 for row in matches)
    assert "match on (mode, local)" in matches[0]["value"]
    assert "expression true" in matches[0]["value"]
    assert "if local" in matches[1]["value"]
    assert "arm _" in matches[2]["value"]
    assert matches[0]["process_flow"]["steps"][0]["title"] == "Match on (mode, local)"
    assert len(matches[0]["process_flow"]["transitions"]) == 3
    root = str(tmp_path)
    card = {"path": "transport.rs", "content_hash": digest, "model": "deterministic-stub",
            "card_key": path_file_card_key(digest, "deterministic-stub", root, "transport.rs"),
            "card_json": "{}"}
    projected = _project_business_logic_evidence(root, [card], total_files=1, max_evidence=64)
    assert any(item.get("flow", {}).get("steps", [{}])[0].get("title") == "Match on (mode, local)"
               and item["source"]["content_digest"] == digest for item in projected["evidence"])
    with pytest.raises(_BusinessParserUnavailable):
        source_business_rule_evidence(path, "0" * 64, strict=True)


@pytest.mark.parametrize("summary", ["", "A cited draft summary."])
def test_source_candidates_are_always_labeled(summary):
    inventory = {"status": "generated_draft" if summary else "evidence_only", "summary": summary,
                 "rules": [], "processes": [], "evidence": [
                     {"id": "e1", "kind": "business_rule", "statement": "A rule."},
                     {"id": "e2", "kind": "process", "statement": "A process."},
                 ]}
    result = _source_business_logic_candidates(inventory)
    assert result["rules"][0]["source_candidate"] is True
    assert result["processes"][0]["source_candidate"] is True
    assert result["status"] == ("generated_draft" if summary else "source_candidates")


def test_match_arm_outside_quote_is_not_reported(tmp_path):
    source = "fn choose(x: u8) -> bool { match x {" + " " * 300 + "1 => true, _ => false } }"
    path = tmp_path / "choose.rs"
    path.write_bytes(source.encode())
    try:
        rows = source_business_rule_evidence(path, hashlib.sha256(path.read_bytes()).hexdigest(), strict=True)
    except _BusinessParserUnavailable:
        pytest.skip("Rust parser unavailable")
    matches = [row for row in rows if row.get("source_kind") == "parsed_match_decision"]
    assert len(matches) == 1
    assert "arm _" in matches[0]["value"]
    assert "=>" in matches[0]["quote"]


def test_rust_match_unit_results_are_kept_as_explicit_process_results(tmp_path):
    source = "fn route(x: u8) { match x { 1 => (), _ => () } }"
    path = tmp_path / "route.rs"
    path.write_text(source, encoding="utf-8")
    try:
        rows = source_business_rule_evidence(path, hashlib.sha256(path.read_bytes()).hexdigest(), strict=True)
    except _BusinessParserUnavailable:
        pytest.skip("Rust parser unavailable")
    matches = [row for row in rows if row.get("source_kind") == "parsed_match_decision"]
    assert matches
    flow = next(row["process_flow"] for row in matches if row.get("process_flow"))
    assert [step["title"] for step in flow["steps"]] == [
        "Match on x", "Result ()", "Result ()",
    ]


def test_guarded_rust_wildcard_keeps_unmatched_process_path(tmp_path):
    source = (
        "fn route(x: i32) -> &'static str { "
        'match x { _ if x > 0 => "positive", 0 => "zero" } }'
    )
    path = tmp_path / "guarded.rs"
    path.write_text(source, encoding="utf-8")
    try:
        rows = source_business_rule_evidence(path, hashlib.sha256(path.read_bytes()).hexdigest(), strict=True)
    except _BusinessParserUnavailable:
        pytest.skip("Rust parser unavailable")
    flow = next(row["process_flow"] for row in rows
                if row.get("source_kind") == "parsed_match_decision" and row.get("process_flow"))
    assert flow["transitions"][-1] == {
        "from": "check", "to": "unmatched", "condition": "otherwise",
    }
