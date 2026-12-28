"""Publish only exact qualified existing PHP/Rust decision source fragments."""
from contextlib import closing
from copy import deepcopy
import hashlib
import json
import sqlite3

import pytest
from local_ai_hub import treesitter_parser as parser
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_discovery import publish_process_card_candidate, publish_source_business_candidates
from local_ai_hub.repo_knowledge_graph import process_flow_findings
from local_ai_hub.source_business_guards import source_business_rule_evidence

PHP = '''<?php // Přesný zdroj
function fee($status) {
    switch ($status) {
        case "paid": return 0;
        case "pending": return 10;
        default: return 20;
    }
}
'''
RUST = '''fn fee(status:u32)->i32 {
    match status {
        1 => 0,
        2 => 10,
        _ => 20
    }
}
'''
PHP_UNMATCHED = '<?php function fee($status) { switch ($status) { case "paid": return 0; case "pending": return 10; } }'
RUST_UNMATCHED = 'fn fee(status:u32)->i32 { match status { 1 => 0, 2 => 10 } }'


def require_parser(language):
    if not parser.is_treesitter_available(language):
        pytest.skip(f"actual {language} parser unavailable")


def project(tmp_path, suffix, source):
    root = tmp_path / "project"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    path = root / ("Policy" + suffix)
    path.write_text(source, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return root, path, digest


def catalog_processes(root):
    return [row["record"] for row in RepoKnowledgeStore(root).catalog()["records"] if row["record"]["kind"] == "process"]


def observed_graph(rules):
    return next(row for row in rules if row.get("process_flow"))


@pytest.mark.parametrize(("language", "suffix", "source", "unmatched"), [
 ("php", ".php", PHP, False), ("rust", ".rs", RUST, False),
 ("php", ".php", PHP_UNMATCHED, True), ("rust", ".rs", RUST_UNMATCHED, True),
])
def test_catalog_retains_exact_existing_graph_and_fragment_exit_only(tmp_path, language, suffix, source, unmatched):
    require_parser(language)
    root, path, digest = project(tmp_path, suffix, source)
    config = {"security": {"allowed_roots": [str(root)]}}
    rules = source_business_rule_evidence(path, digest, strict=True)
    original = deepcopy(observed_graph(rules))
    assert publish_source_business_candidates(config, str(root), path.name, digest) == "published"
    processes = catalog_processes(root)
    assert len(processes) == 1
    from local_ai_hub.source_business_guards import source_attached_decision_processes
    cards = source_attached_decision_processes(path, digest)
    assert len(cards) == 1 and cards[0]["process_flow"] == processes[0]["payload"]["flow"]
    normalized = cards[0]["process_flow"]
    prior = original["process_flow"]
    assert normalized["steps"][:-1] == prior["steps"]
    assert normalized["steps"][-1] == {"id": "fragment_end", "title": "End of observed decision fragment", "kind": "terminal"}
    assert normalized["transitions"][:len(prior["transitions"])] == prior["transitions"]
    assert normalized["transitions"][len(prior["transitions"]):] == [
        {"from": step["id"], "to": "fragment_end", "condition": ""}
        for step in prior["steps"] if step["kind"] == "action"]
    assert any(step["id"] == "unmatched" for step in normalized["steps"]) is unmatched
    assert observed_graph(rules) == original  # no mutation of cached producer graph
    evidence = cards[0]["evidence"][0]
    assert evidence["quote"] == original["process_quote"]
    assert source.encode()[cards[0]["process_start_byte"]:].startswith(evidence["quote"].encode())
    assert source.splitlines()[evidence["line_start"] - 1].strip().startswith(evidence["quote"].splitlines()[0]) or evidence["quote"].splitlines()[0] in source.splitlines()[evidence["line_start"] - 1]
    record = processes[0]
    assert record["provenance"]["origin_kind"] == "deterministic"
    assert record["evidence"][0]["content_digest"] == digest and record["evidence"][0]["start_line"] == evidence["line_start"]
    assert process_flow_findings(RepoKnowledgeStore(root).catalog()) == []
    assert publish_source_business_candidates(config, str(root), path.name, digest) == "unchanged"
    assert catalog_processes(root) == processes


@pytest.mark.parametrize(("language", "suffix", "source"), [
 ("php", ".php", '<?php function f($x) { switch($x) { case 1: break; return 0; default: return 2; } }'),
 ("php", ".php", '<?php function f($x) { switch($x) { case 1: audit(); return 0; default: return 2; } }'),
 ("php", ".php", '<?php function f($x) { switch($x) { case check(): return 0; default: return 2; } }'),
 ("php", ".php", '<?php function f($x) { switch($x) { case 1: return 0; case "1": return 1; default: return 2; } }'),
 ("php", ".php", '<?php function f($x) { switch($x) { case "1.0": return 0; case "1": return 1; default: return 2; } }'),
 ("php", ".php", '<?php function f($x) { switch($x) { case "same": return 0; case \'same\': return 1; default: return 2; } }'),
 ("php", ".php", '<?php function f($x) { switch(status()) { case 1: return 0; default: return 2; } }'),
 ("rust", ".rs", 'fn f(x:i32)->i32 { match x { _ if x>5 => 0, 1 => 1 } }'),
 ("rust", ".rs", 'fn f(x:i32)->i32 { match x { 1 => call(), _ => 2 } }'),
 ("rust", ".rs", 'fn f(x:i32)->i32 { match x { 1|2=>0, 3..=4=>1, _=>5 } }'),
 ("rust", ".rs", 'fn f(x:i32)->i32 { match x { _=>0, 1=>1 } }'),
 ("rust", ".rs", 'fn f(x:i32)->i32 { match x { 1=>0, 1=>1, _=>2 } }'),
 ("rust", ".rs", 'fn f(x:i32)->i32 { match read() { 1=>0, _=>2 } }'),
])
def test_unqualified_source_observations_never_become_published_graph(tmp_path, language, suffix, source):
    require_parser(language)
    root, path, digest = project(tmp_path, suffix, source)
    rules = source_business_rule_evidence(path, digest, strict=True)
    assert rules and not any(row.get("process_publication_qualified") for row in rules)
    assert publish_source_business_candidates({"security": {"allowed_roots": [str(root)]}},
                                              str(root), path.name, digest) == "published"
    assert catalog_processes(root) == []


@pytest.mark.parametrize(("language", "suffix", "source"), [("php", ".php", PHP), ("rust", ".rs", RUST)])
def test_actual_portable_report_contains_same_qualified_graph(tmp_path, language, suffix, source):
    require_parser(language)
    from local_ai_hub.business_logic_export import iter_business_logic_report
    from local_ai_hub.preprocess_card_store import path_file_card_key
    root, path, digest = project(tmp_path, suffix, source)
    db = tmp_path / "index.sqlite"
    key = path_file_card_key(digest, "deterministic", str(root), path.name)
    with closing(sqlite3.connect(db)) as con:
        con.row_factory = sqlite3.Row
        con.executescript('''CREATE TABLE projects(root TEXT PRIMARY KEY);
            CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT);
            CREATE TABLE content_cards(card_key TEXT,card_json TEXT,model TEXT);
            CREATE TABLE project_business_logic_pages(root TEXT,path TEXT,input_digest TEXT,draft_json TEXT);
            CREATE TABLE project_cards(root TEXT PRIMARY KEY,revision_hash TEXT NOT NULL,card_json TEXT NOT NULL,updated_at REAL NOT NULL);''')
        con.execute("INSERT INTO projects VALUES(?)", (str(root),))
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), path.name, digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "{}", "deterministic"))
        con.commit()
        report = "".join(iter_business_logic_report(con, str(root)))
    appendix = report.split("## Supported source observations", 1)[1]
    assert "Observed source decision flow" in appendix
    assert "End of observed decision fragment" in appendix
    assert "case0" in appendix and "fragment" in appendix


def test_exact_distinct_locations_same_text_and_ambiguous_line(tmp_path):
    require_parser("php")
    branch = 'switch ($status) { case "paid": return 0; default: return 20; }'
    source = '<?php function a($status) { ' + branch + ' }\nfunction b($status) { ' + branch + ' }'
    root, path, digest = project(tmp_path, ".php", source)
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_business_candidates(config, str(root), path.name, digest) == "published"
    records = catalog_processes(root)
    assert len(records) == 2 and len({row["id"] for row in records}) == 2
    assert {row["evidence"][0]["start_line"] for row in records} == {1, 2}
    assert records[0]["payload"]["flow"] == records[1]["payload"]["flow"]
    # An ambiguous complete quote repeated on the same line cannot be cited.
    other = tmp_path / "other"
    root2, path2, digest2 = project(other, ".php", source.replace("\n", " "))
    assert publish_source_business_candidates({"security": {"allowed_roots": [str(root2)]}},
                                              str(root2), path2.name, digest2) in {"published", "no_candidate"}
    assert catalog_processes(root2) == []


def test_forged_and_stale_direct_publication_refused_and_malformed_fragment_rejected(tmp_path):
    require_parser("php")
    from local_ai_hub.source_business_guards import source_attached_decision_processes
    root, path, digest = project(tmp_path, ".php", PHP)
    config = {"security": {"allowed_roots": [str(root)]}}
    card = source_attached_decision_processes(path, digest)[0]
    forged = deepcopy(card)
    forged["process_flow"]["steps"][1]["title"] = "Return invented"
    assert publish_process_card_candidate(config, str(root), path.name, digest, forged, "source-ast-decision") == "no_candidate"
    malformed = deepcopy(observed_graph(source_business_rule_evidence(path, digest, strict=True)))
    malformed["process_flow"]["transitions"].append({"from": "case0", "to": "case1", "condition": ""})
    assert source_attached_decision_processes(path, digest, observations=[malformed]) == []
    assert publish_process_card_candidate(config, str(root), path.name, digest, card, "source-ast-decision") == "published"
    path.write_text(PHP.replace("return 20", "return 30"), encoding="utf-8")
    assert publish_process_card_candidate(config, str(root), path.name, digest, card, "source-ast-decision") == "no_candidate"
    assert len(catalog_processes(root)) == 1
    assert source_attached_decision_processes(path, digest) == []
