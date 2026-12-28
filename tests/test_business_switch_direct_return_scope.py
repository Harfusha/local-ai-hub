"""A visible source return is not a complete decision branch after other actions."""
import hashlib

import pytest
from local_ai_hub import treesitter_parser as parser
from local_ai_hub.source_business_guards import source_business_rule_evidence


@pytest.mark.parametrize(("language", "suffix", "source"), [
 ("php", ".php", '<?php function fee($status) { switch ($status) { case "paid": break; return 0; default: return 20; } }'),
 ("php", ".php", '<?php function fee($status) { switch ($status) { case "paid": audit(); return 0; default: return 20; } }'),
 ("php", ".php", '<?php function fee($status) { switch ($status) { case "paid": return 0; audit(); default: return 20; } }'),
 ("php", ".php", '<?php function fee($status) { switch ($status) { case "paid": return 0; return 10; default: return 20; } }'),
 ("php", ".php", '<?php function fee($status) { switch ($status) { case "paid": $cost = 0; return $cost; default: return 20; } }'),
 ("php", ".php", '<?php function fee($status) { switch ($status) { case "paid": return calculateFee(); default: return 20; } }'),
 ("php", ".php", '<?php function fee($status) { switch ($status) { case "paid": return "x $status"; default: return 20; } }'),
 ("javascript", ".js", 'function fee(status) { switch (status) { case "paid": audit(); return 0; default: return 20; } }'),
 ("csharp", ".cs", 'class C { int Fee(string status) { switch (status) { case "paid": break; return 0; default: return 20; } } }'),
 ("go", ".go", 'package p\nfunc fee(status int) int { switch status { case 1: audit(); return 0; default: return 20 } }'),
])
def test_source_return_observation_remains_but_unsafe_complete_graph_is_refused(tmp_path, language, suffix, source):
    if not parser.is_treesitter_available(language):
        pytest.skip(f"actual {language} parser unavailable")
    path = tmp_path / ("Policy" + suffix)
    path.write_text(source, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    rows = [row for row in source_business_rule_evidence(path, digest, strict=True)
            if row.get("source_kind") == "parsed_switch_decision"]
    assert len(rows) == 2 and all(row["quote"] in source for row in rows)
    assert all("has case" in row["value"] and "with return" in row["value"] for row in rows)
    assert not any(row.get("process_flow") for row in rows)


@pytest.mark.parametrize(("language", "suffix", "source", "titles"), [
 ("php", ".php", '''<?php function fee($status) { switch ($status) { case "paid": // comment\n return 0; default: return 20; } }''', ["Switch on ($status)", "Return 0", "Return 20"]),
 ("php", ".php", '''<?php function fee($status) { switch ($status) { case "paid": return true; } }''', ["Switch on ($status)", "Return true", "No case matches"]),
 ("javascript", ".js", '''function fee(status) { switch (status) { case "paid": return 'ok'; default: return false; } }''', ["Switch on (status)", "Return 'ok'", "Return false"]),
 ("csharp", ".cs", '''class C { int Fee(string status) { switch (status) { case "paid": return 0; default: return 20; } } }''', ["Switch on status", "Return 0", "Return 20"]),
 ("go", ".go", '''package p\nfunc fee(status int) int { switch status { case 1: return 0; default: return 20 } }''', ["Switch on status", "Return 0", "Return 20"]),
 ("java", ".java", '''class C { int fee(String status) { switch (status) { case "paid": return 0; default: return 20; } } }''', ["Switch on (status)", "Return 0", "Return 20"]),
 ("cpp", ".cpp", '''int fee(int status) { switch (status) { case 1: return 0; default: return 20; } }''', ["Switch on (status)", "Return 0", "Return 20"]),
])
def test_direct_literal_switch_graph_unchanged(tmp_path, language, suffix, source, titles):
    if not parser.is_treesitter_available(language):
        pytest.skip(f"actual {language} parser unavailable")
    path = tmp_path / ("Policy" + suffix)
    path.write_text(source, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    rows = source_business_rule_evidence(path, digest, strict=True)
    flows = [row for row in rows if row.get("source_kind") == "parsed_switch_decision" and row.get("process_flow")]
    assert len(flows) == 1 and flows[0]["process_quote"] in source
    assert [step["title"] for step in flows[0]["process_flow"]["steps"]] == titles


def test_project_reports_unmodeled_branch_without_losing_case_source_rules(tmp_path):
    if not parser.is_treesitter_available("php"):
        pytest.skip("actual PHP parser unavailable")
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence, _source_business_logic_candidates
    source = '<?php function fee($status) { switch ($status) { case "paid": break; return 0; default: return 20; } }'
    path = tmp_path / "Fees.php"
    path.write_text(source, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    projection = _project_business_logic_evidence(str(tmp_path), [{
        "path": path.name, "content_hash": digest, "card_key": None, "card_json": "{}", "model": "",
    }], total_files=1)
    observed = [row for row in projection["evidence"] if row.get("source_kind") == "parsed_switch_decision"]
    assert len(observed) == 2 and all(row["source"]["content_digest"] == digest for row in observed)
    assert not _source_business_logic_candidates(projection)["processes"]
    assert projection["coverage"]["decision_paths_without_process_flow"] == 1
