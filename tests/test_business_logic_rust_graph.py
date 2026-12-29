from contextlib import closing
import hashlib
import os
import sqlite3
import time

import pytest

from local_ai_hub.business_logic_commands import business_logic_command
from local_ai_hub.business_logic_rust_graph import project_rust_graph
from local_ai_hub.http_routes_post import attach_project_business_logic_draft
from local_ai_hub.preprocess_card_store import path_file_card_key


def store(tmp_path, sources):
    root = tmp_path / "project"
    root.mkdir()
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE projects(root TEXT PRIMARY KEY);
        CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT);
        CREATE TABLE content_cards(card_key TEXT,model TEXT,card_json TEXT);
    """)
    con.execute("INSERT INTO projects VALUES(?)", (str(root),))
    for path, content in sources.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        key = path_file_card_key(digest, "deterministic", str(root), path)
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?)", (str(root), path, digest, key))
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "deterministic", "{}"))
    return root, con


def test_rejects_source_rewritten_after_parse_with_same_size_and_mtime(tmp_path, monkeypatch):
    pytest.importorskip("tree_sitter_language_pack")
    from local_ai_hub import business_logic_rust_graph as graph

    root, con = store(tmp_path, {
        "Cargo.toml": '[package]\nname = "shop"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/lib.rs": "pub mod rules;\npub mod orders;\n",
        "src/rules.rs": "pub fn valid(n: i32) -> bool { n > 0 }\n",
        "src/orders.rs": "pub fn create(n: i32) -> bool { crate::rules::valid(n) }\n",
    })
    parse = graph.parse_module_links_batch
    source = root / "src/rules.rs"

    def rewrite_after_parse(*args, **kwargs):
        result = parse(*args, **kwargs)
        stat = source.stat()
        original = source.read_bytes()
        changed = original.replace(b"> 0", b"> 1")
        assert original != changed
        source.write_bytes(changed)
        os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        assert source.stat().st_mtime_ns == stat.st_mtime_ns
        return result

    with closing(con):
        assert project_rust_graph(con, str(root), deadline=time.monotonic() + 10)["relationships"]
        monkeypatch.setattr(graph, "parse_module_links_batch", rewrite_after_parse)
        result = project_rust_graph(con, str(root), deadline=time.monotonic() + 10)
        assert result == {"status": "source_unavailable", "relationships": [], "evidence": []}


def test_rust_explicit_modules_import_aliases_and_citations(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "Cargo.toml": '[package]\nname = "shop"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/lib.rs": "pub mod rules;\npub mod orders;\n",
        "src/rules.rs": "pub fn valid(n: i32) -> bool { n > 0 }\nfn hidden() {}\n",
        "src/orders.rs": (
            "use crate::rules::{valid as check, hidden};\n"
            "pub fn create(n: i32) -> bool { check(n) && crate::rules::valid(n) }\n"
            "fn shadow(check: fn(i32) -> bool) -> bool { check(1) }\n"
            "fn missing() { hidden(); }\n"
        ),
    })
    with closing(con):
        graph = project_rust_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert len(graph["relationships"]) == 2, graph
        sources = {item["id"]: item["source"] for item in graph["evidence"]}
        for relation in graph["relationships"]:
            assert relation["source_entity"] == "src/orders.rs:create"
            assert relation["target_entity"] == "src/rules.rs:valid"
            assert {"Cargo.toml", "src/lib.rs", "src/orders.rs", "src/rules.rs"} == {
                sources[i]["path"] for i in relation["evidence_ids"]
            }
        from local_ai_hub.preprocess_cards import _include_verified_source_links, _source_business_logic_candidates

        inventory = _include_verified_source_links({"coverage": {}, "evidence": []}, graph, 24, kind="rust")
        candidates = _source_business_logic_candidates(inventory)
        assert len(candidates["relationships"]) == 1
        assert len(candidates["entities"]) == 2
        assert candidates["relationships"][0]["source_candidate"] is True
        assert set(candidates["relationships"][0]["evidence_ids"]) <= {
            item["id"] for item in inventory["evidence"]
        }

        class Preprocessor:
            def project_business_logic_rust_graph(self, requested_root):
                return graph

        response = attach_project_business_logic_draft(
            str(root), "business logic rust calls",
            {"success": True, "query_mode": "business_logic_overview"}, Preprocessor(), limit=12,
        )
        assert response["business_logic_draft"]["rust_graph"]["scanned_files"] == 3
        assert business_logic_command("Rust volání obchodní logiky")[0] == "rust_graph"


def test_rust_graph_rejects_stale_sources_and_conditional_modules(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "Cargo.toml": '[package]\nname = "shop"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/lib.rs": "#[cfg(feature = \"other\")]\npub mod rules;\npub fn create() { crate::rules::valid(); }\n",
        "src/rules.rs": "pub fn valid() {}\n",
    })
    with closing(con):
        graph = project_rust_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available"
        assert graph["relationships"] == []
        (root / "src/rules.rs").write_text("pub fn changed() {}\n", encoding="utf-8")
        assert project_rust_graph(con, str(root), deadline=time.monotonic() + 15)["status"] == "source_unavailable"


@pytest.mark.parametrize("alternate", ["pub fn valid() {}\n", "pub fn broken(\n"])
def test_rust_ambiguous_module_paths_do_not_produce_edges(tmp_path, alternate):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "Cargo.toml": '[package]\nname = "shop"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/lib.rs": "pub mod orders;\n",
        "src/orders.rs": "mod rules;\nmod audit;\npub fn create() { self::rules::valid(); self::audit::log(); }\n",
        "src/orders/rules.rs": "pub fn valid() {}\n",
        "src/orders/rules/mod.rs": alternate,
        "src/orders/audit/mod.rs": "pub fn log() {}\n",
    })
    with closing(con):
        graph = project_rust_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert [(r["source_entity"], r["target_entity"]) for r in graph["relationships"]] == [
            ("src/orders.rs:create", "src/orders/audit/mod.rs:log")
        ]
        assert all(not e["source"]["path"].startswith("src/orders/rules") for e in graph["evidence"])


def test_rust_private_module_visibility_is_scoped(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "Cargo.toml": '[package]\nname = "shop"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/lib.rs": "mod a;\nmod b;\n",
        "src/a.rs": "mod hidden;\npub fn run() { self::hidden::valid(); }\n",
        "src/a/hidden.rs": "pub(crate) fn valid() {}\n",
        "src/b.rs": "fn invalid() { crate::a::hidden::valid(); }\n",
    })
    with closing(con):
        graph = project_rust_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert [(r["source_entity"], r["target_entity"]) for r in graph["relationships"]] == [
            ("src/a.rs:run", "src/a/hidden.rs:valid")]
