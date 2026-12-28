"""Native PHP source-bound match process with mandatory exhaustive default."""
import hashlib
import json
from pathlib import Path

import pytest

from local_ai_hub import treesitter_parser as parser
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates
from local_ai_hub.repo_knowledge_graph import process_flow_findings
from local_ai_hub.source_business_guards import source_business_rule_evidence
from local_ai_hub.source_business_sequences import describe_call_sequence, source_call_sequence_processes


SIMPLE = '''<?php // Přesný zdroj
function fee($status) { return match ($status) { "paid" => 0, "pending" => 10, default => 20 }; }
'''
TYPED = '''<?php function fee($status) {
 return match ($status) { 0 => 'integer', "0" => 'string', default => 'other', false => 'boolean', null => 'null' };
}'''
MEMBER = '''<?php class OrdersController { public function fee($order) {
 return match ($order->state) { 'paid' => 0, default => 20 }; }}'''


def require_parser():
    if not parser.is_treesitter_available("php"):
        pytest.skip("actual PHP parser unavailable")


def source_file(tmp_path, source):
    path = tmp_path / "Fees.php"
    path.write_text(source, encoding="utf-8")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def expected_paths(flow):
    """Follow false edges in source order; each true edge owns its actual return."""
    steps = {step["id"]: step for step in flow["steps"]}
    cursor = flow["entry"]
    paths = []
    while steps[cursor]["kind"] == "decision":
        step = steps[cursor]
        positive, negative = [edge for edge in flow["transitions"] if edge["from"] == cursor]
        assert positive["condition"] == step["title"]
        assert negative["condition"] == f'not ({step["title"]})'
        target = steps[positive["to"]]
        assert target["kind"] == "action"
        assert [edge for edge in flow["transitions"] if edge["from"] == target["id"]] == [
            {"from": target["id"], "to": "end", "condition": ""}]
        paths.append((step["title"], target["title"]))
        cursor = negative["to"]
    assert steps[cursor]["kind"] == "action"
    assert [edge for edge in flow["transitions"] if edge["from"] == cursor] == [
        {"from": cursor, "to": "end", "condition": ""}]
    return paths, steps[cursor]["title"]


@pytest.mark.parametrize(("source", "paths", "fallback"), [
 (SIMPLE, [('match subject $status === "paid"', 'return 0'), ('match subject $status === "pending"', 'return 10')], 'return 20'),
 (TYPED, [('match subject $status === 0', "return 'integer'"), ('match subject $status === "0"', "return 'string'"),
          ('match subject $status === false', "return 'boolean'"), ('match subject $status === null', "return 'null'")], "return 'other'"),
 (MEMBER, [("match subject $order->state === 'paid'", 'return 0')], 'return 20'),
])
def test_exact_typed_match_branches_and_source_group(tmp_path, source, paths, fallback):
    require_parser()
    path, digest = source_file(tmp_path, source)
    rules = source_business_rule_evidence(path, digest, strict=True)
    assert len(rules) == len(paths) + 1 and all(row["source_kind"] == "parsed_match_decision" for row in rules)
    cards = source_call_sequence_processes(path, digest)
    assert len(cards) == 1 and cards[0]["source_kind"] == "parsed_match_decision"
    flow = cards[0]["process_flow"]
    assert expected_paths(flow) == (paths, fallback)
    evidence = cards[0]["evidence"][0]
    assert evidence["quote"] in source and evidence["quote"].splitlines()[0] in source.splitlines()[evidence["line_start"] - 1]
    assert evidence["quote"].startswith("return match")
    assert source.encode()[cards[0]["decision_group_start_byte"]:].startswith(evidence["quote"].encode())
    assert all(row["decision_group_quote"] == evidence["quote"] and
               row["decision_group_line_start"] == evidence["line_start"] and
               row["decision_group_start_byte"] == cards[0]["decision_group_start_byte"] for row in rules)
    assert all(title in describe_call_sequence(flow) for title, _ in paths)
    assert source_call_sequence_processes(path, "0" * 64) == []


@pytest.mark.parametrize("expression", [
 'match ($status) { "paid" => 0 }',
 'match ($status) { default => 0 }',
 'match ($status) { "paid" => 0, \'paid\' => 1, default => 2 }',
 'match ($status) { true => 0, TRUE => 1, default => 2 }',
 'match ($status) { 1 => 0, 01 => 1, default => 2 }',
 'match ($status) { 1.0 => 0, default => 2 }',
 'match ($status) { 1000000000 => 0, default => 2 }',
 'match ($status) { 1, 2 => 0, default => 2 }',
 'match ($status) { $other => 0, default => 2 }',
 'match ($status) { check() => 0, default => 2 }',
 'match ($status) { "x $other" => 0, default => 2 }',
 'match ($status) { "a\\n" => 0, default => 2 }',
 'match ($status) { "paid" => applyFee(), default => 2 }',
 'match ($status) { "paid" => "x $other", default => 2 }',
 'match (status()) { "paid" => 0, default => 2 }',
 'match ($order->$field) { "paid" => 0, default => 2 }',
 'match (true) { $status === "paid" => 0, default => 2 }',
 'match ($status) { 1=>1, 2=>2, 3=>3, 4=>4, 5=>5, default=>6 }',
])
def test_match_unknown_duplicate_or_nondirect_branch_is_not_a_complete_process(tmp_path, expression):
    require_parser()
    path, digest = source_file(tmp_path, '<?php function fee($status) { return ' + expression + '; }')
    # Existing literal arm rule observations are independent and are not deleted.
    rules = source_business_rule_evidence(path, digest, strict=True)
    assert rules and all(row["source_kind"] == "parsed_match_decision" for row in rules)
    assert source_call_sequence_processes(path, digest) == []


def test_actual_catalog_project_coverage_and_partial_neighbor(tmp_path):
    require_parser()
    from local_ai_hub.preprocess_cards import _decision_process_flow_omitted, _project_business_logic_evidence, _source_business_logic_candidates
    root = tmp_path / "project"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    path, digest = source_file(root, SIMPLE)
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_business_candidates(config, str(root), path.name, digest) == "published"
    catalog = RepoKnowledgeStore(root).catalog()
    records = [row["record"] for row in catalog["records"]]
    assert len([record for record in records if record["kind"] == "business_rule"]) == 3
    processes = [record for record in records if record["kind"] == "process"]
    assert len(processes) == 1 and processes[0]["provenance"]["origin_kind"] == "deterministic"
    assert processes[0]["payload"]["flow"] == source_call_sequence_processes(path, digest)[0]["process_flow"]
    assert all(item["content_digest"] == digest and item["path"] == path.name for item in processes[0]["evidence"])
    assert process_flow_findings(catalog) == []
    def projection(digest):
        return _project_business_logic_evidence(str(root), [{
            "path": path.name, "content_hash": digest, "card_key": None, "card_json": "{}", "model": "",
        }], total_files=1)
    complete = projection(digest)
    assert _source_business_logic_candidates(complete)["processes"]
    assert complete["coverage"].get("decision_paths_without_process_flow", 0) == 0
    # Same-line/different function with identical arm and no default must not
    # borrow the previously complete match's coverage just because text repeats.
    mixed = '<?php function a($status) { return match ($status) { "paid" => 0, default => 20 }; } ' \
            'function b($status) { return match ($status) { "paid" => 0 }; }'
    path, dg2 = source_file(root, mixed)
    rules = source_business_rule_evidence(path, dg2, strict=True)
    cards = source_call_sequence_processes(path, dg2)
    assert len(cards) == 1
    groups = {r["decision_group_start_byte"] for r in rules}
    assert len(groups) == 2
    exact = {"source_kind": "parsed_match_decision", "flow": cards[0]["process_flow"],
             "quote": cards[0]["evidence"][0]["quote"], "line_start": cards[0]["evidence"][0]["line_start"],
             "decision_group_start_byte": cards[0]["decision_group_start_byte"]}
    assert not _decision_process_flow_omitted([r for r in rules if r["decision_group_start_byte"] == exact["decision_group_start_byte"]], [exact])
    assert _decision_process_flow_omitted(rules, [exact])
    assert projection(dg2)["coverage"]["decision_paths_without_process_flow"] == 1
