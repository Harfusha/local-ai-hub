"""Synthetic native grammar and publication proof for direct literal return branches."""
import hashlib
import json
from pathlib import Path

import pytest

from local_ai_hub import treesitter_parser as parser
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates
from local_ai_hub.repo_knowledge_graph import process_flow_findings
from local_ai_hub.source_business_sequences import describe_call_sequence, source_call_sequence_processes


CASES = [
 ("php", ".php", '<?php // Přesný zdroj\nclass OrdersController { public function status($paid) { if ($paid) { return "approved"; } return "pending"; }}',
  {"$paid"}, {'return "approved"', 'return "pending"'}),
 ("php", ".php", "<?php function allowed($order,$paid) { if (!$paid || $order->status === 'pending') return true; else return false; }",
  {"!$paid || $order->status === 'pending'"}, {"return true", "return false"}),
 ("php", ".php", "<?php function status($paid,$blocked) { if ($paid) { if (!$blocked) return 'approved'; else return 'denied'; } return 'pending'; }",
  {"$paid", "!$blocked"}, {"return 'approved'", "return 'denied'", "return 'pending'"}),
 ("csharp", ".cs", 'class Orders { string Status(bool paid) { if (paid) return "approved"; return "pending"; }}',
  {"paid"}, {'return "approved"', 'return "pending"'}),
 ("csharp", ".cs", 'class C { bool Can(Order order, bool paid) { if (!paid || order.Status == "pending") return true; else return false; }}',
  {'!paid || order.Status == "pending"'}, {"return true", "return false"}),
 ("csharp", ".cs", 'class C { string Status(bool paid,bool blocked) { if (paid) return "approved"; else if(blocked) return "denied"; else return "pending"; }}',
  {"paid", "blocked"}, {'return "approved"', 'return "denied"', 'return "pending"'}),
]


def require_parser(language):
    if not parser.is_treesitter_available(language):
        pytest.skip(f"actual {language} parser unavailable")


def source_file(tmp_path, suffix, source):
    path = tmp_path / ("Policy" + suffix)
    path.write_text(source, encoding="utf-8")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize(("language", "suffix", "source", "conditions", "returns"), CASES)
def test_literal_return_branches_have_complete_source_bound_process(tmp_path, language, suffix, source, conditions, returns):
    require_parser(language)
    path, digest = source_file(tmp_path, suffix, source)
    result = parser.parse_treesitter_with_status(source, language, include_business_guards=True)
    assert result["business_status"] == "ok"
    assert len(result["business_conditional_flows"]) == 1
    assert source_call_sequence_processes(path, digest) == result["business_conditional_flows"]
    flow = result["business_conditional_flows"][0]["process_flow"]
    assert {node["title"] for node in flow["steps"] if node["kind"] == "decision"} == conditions
    assert {node["title"] for node in flow["steps"] if node["kind"] == "action"} == returns
    assert len([node for node in flow["steps"] if node["kind"] == "terminal"]) == 1
    for node in flow["steps"]:
        outgoing = [edge for edge in flow["transitions"] if edge["from"] == node["id"]]
        if node["kind"] == "decision":
            assert [edge["condition"] for edge in outgoing] == [node["title"], f'not ({node["title"]})']
        elif node["kind"] == "action":
            assert outgoing == [{"from": node["id"], "to": "end", "condition": ""}]
        else:
            assert not outgoing
    evidence = result["business_conditional_flows"][0]["evidence"][0]
    assert evidence["quote"] in source and evidence["quote"].splitlines()[0] in source.splitlines()[evidence["line_start"] - 1]
    assert all(value in evidence["quote"] for value in (x.removeprefix("return ") for x in returns))
    assert all(condition in describe_call_sequence(flow) for condition in conditions)
    assert source_call_sequence_processes(path, "0" * 64) == []


@pytest.mark.parametrize(("language", "suffix", "source"), [
 ("php", ".php", "<?php function x($p) { if (check($p)) return 'a'; return 'b'; }"),
 ("php", ".php", "<?php function x($p) { if ($p->dynamic()) return 'a'; return 'b'; }"),
 ("php", ".php", "<?php function x($p,$field) { if ($p->$field) return 'a'; return 'b'; }"),
 ("php", ".php", "<?php function x($p) { if ($p) { audit(); return 'a'; } return 'b'; }"),
 ("php", ".php", "<?php function x($p) { if ($p) return approve(); return 'b'; }"),
 ("php", ".php", '<?php function x($p) { if ($p) return "a $p"; return "b"; }'),
 ("php", ".php", "<?php function x($p,$q) { if ($p) return 'a'; elseif ($q) return 'b'; else return 'c'; }"),
 ("php", ".php", "<?php function x($p) { if ($p) return 'a'; }"),
 ("php", ".php", "<?php function x($p) { if ($p) return 'a'; else return 'b'; return 'c'; }"),
 ("php", ".php", "<?php function x($p) { if ($p) return '" + "x"*180 + "'; return 'b'; }"),
 ("csharp", ".cs", 'class C { string X(bool p) { if (Check(p)) return "a"; return "b"; }}'),
 ("csharp", ".cs", 'class C { string X(bool p) { if (p) { Audit(); return "a"; } return "b"; }}'),
 ("csharp", ".cs", 'class C { string X(bool p) { if (p) return Approve(); return "b"; }}'),
 ("csharp", ".cs", 'class C { string X(bool p) { if (p) return $"a {p}"; return "b"; }}'),
 ("csharp", ".cs", 'class C { string X(bool p) { if (p) return "a"; }}'),
 ("csharp", ".cs", 'class C { string X(bool p) { if (p) return "a"; else return "b"; return "c"; }}'),
 ("csharp", ".cs", 'class C { string X(bool p) { if (p) return "' + 'x'*180 + '"; return "b"; }}'),
])
def test_unsupported_incomplete_or_unreachable_branch_has_no_invented_flow(tmp_path, language, suffix, source):
    require_parser(language)
    path, digest = source_file(tmp_path, suffix, source)
    parsed = parser.parse_treesitter_with_status(source, language, include_business_guards=True)
    assert parsed["business_status"] == "ok"
    assert parsed["business_conditional_flows"] == []
    assert not any(step["kind"] == "decision" for card in source_call_sequence_processes(path, digest)
                   for step in card["process_flow"]["steps"])


def test_csharp_explicit_test_scope_not_restored_by_new_process_path(tmp_path):
    require_parser("csharp")
    source = '''using Xunit;
class C {
 [Fact] bool Fake(bool fake) { if (fake) return true; return false; }
 bool Real(bool paid) { if (paid) return true; return false; }
}'''
    path, digest = source_file(tmp_path, ".cs", source)
    normal = source_call_sequence_processes(path, digest)
    assert len(normal) == 1 and "paid" in normal[0]["evidence"][0]["quote"]
    explicit = parser.parse_treesitter_with_status(source, "csharp", include_business_guards=True, include_test_code=True)
    assert len(explicit["business_conditional_flows"]) == 2


@pytest.mark.parametrize(("language", "suffix", "source", "conditions", "returns"), [CASES[0], CASES[3]])
def test_actual_publication_and_project_evidence_keep_new_literal_process(tmp_path, language, suffix, source, conditions, returns):
    require_parser(language)
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence, _source_business_logic_candidates
    root = tmp_path / "project"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)
    (metadata / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    path, digest = source_file(root, suffix, source)
    assert publish_source_business_candidates({"security": {"allowed_roots": [str(root)]}},
                                              str(root), path.name, digest) == "published"
    catalog = RepoKnowledgeStore(root).catalog()
    records = [row["record"] for row in catalog["records"] if row["record"]["kind"] == "process"]
    assert len(records) == 1 and records[0]["provenance"]["origin_kind"] == "deterministic"
    assert all(row["content_digest"] == digest and row["path"] == path.name for row in records[0]["evidence"])
    assert process_flow_findings(catalog) == []
    projection = _project_business_logic_evidence(str(root), [{
        "path": path.name, "content_hash": digest, "card_key": None, "card_json": "{}", "model": "",
    }], total_files=1)
    candidate = _source_business_logic_candidates(projection)["processes"]
    assert candidate and all(value in json.dumps(candidate, ensure_ascii=False) for value in conditions)
