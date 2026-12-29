from contextlib import closing
import hashlib
import os
import sqlite3
import time

import pytest

from local_ai_hub.business_logic_csharp_graph import project_csharp_graph
from local_ai_hub.business_logic_export import iter_business_logic_report
from local_ai_hub.http_routes_post import attach_project_business_logic_draft
from local_ai_hub.preprocess_card_store import path_file_card_key
from local_ai_hub.repo_knowledge import query_repository_knowledge


def store(tmp_path, sources):
    root = tmp_path / "project"
    root.mkdir()
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE projects(root TEXT PRIMARY KEY);
        CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,card_key TEXT);
        CREATE TABLE content_cards(card_key TEXT,model TEXT,card_json TEXT);
        CREATE TABLE project_business_logic_pages(root TEXT,path TEXT,input_digest TEXT,draft_json TEXT);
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
    from local_ai_hub import business_logic_csharp_graph as graph

    root, con = store(tmp_path, {
        "Rules.cs": "namespace Shop;\npublic static class Rules {\n public static bool Valid(int n) => n > 0;\n}",
        "Orders.cs": "namespace Shop;\npublic class Orders {\n public bool Create(int n) => Rules.Valid(n);\n}",
    })
    parse = graph.parse_module_links_batch
    source = root / "Rules.cs"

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
        assert project_csharp_graph(con, str(root), deadline=time.monotonic() + 10)["relationships"]
        monkeypatch.setattr(graph, "parse_module_links_batch", rewrite_after_parse)
        result = project_csharp_graph(con, str(root), deadline=time.monotonic() + 10)
        assert result == {"status": "source_unavailable", "relationships": [], "evidence": []}


def test_static_calls_resolve_using_alias_and_namespace_with_citations(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "Rules.cs": "namespace Shop.Rules;\npublic static class Eligibility {\n public static bool Valid(int n) => n > 0;\n}",
        "Orders.cs": ("using Shop.Rules;\nusing R = Shop.Rules.Eligibility;\nnamespace Shop.Orders;\n"
                      "public class Orders {\n public bool Create(int n) => Eligibility.Valid(n);\n"
                      " public bool Update(int n) => R.Valid(n);\n"
                      " public bool Shadow(object R) => R.Valid(1);\n}"),
        "Other.cs": ("namespace Shop.Orders { using static Shop.Rules.Eligibility;\n"
                     " public class Other { public bool Run(int n) => Valid(n); } }"),
        "Empty.cs": "",
    })
    with closing(con):
        graph = project_csharp_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert {(r["source_entity"], r["target_entity"]) for r in graph["relationships"]} == {
            ("Orders.cs:Shop.Orders.Orders.Create", "Rules.cs:Shop.Rules.Eligibility.Valid"),
            ("Orders.cs:Shop.Orders.Orders.Update", "Rules.cs:Shop.Rules.Eligibility.Valid"),
            ("Other.cs:Shop.Orders.Other.Run", "Rules.cs:Shop.Rules.Eligibility.Valid"),
        }
        sources = {item["id"]: item["source"] for item in graph["evidence"]}
        for relation in graph["relationships"]:
            expected = "Other.cs" if relation["source_entity"].startswith("Other.cs:") else "Orders.cs"
            assert {sources[i]["path"] for i in relation["evidence_ids"]} == {"Rules.cs", expected}

        class Preprocessor:
            def project_business_logic_csharp_graph(self, requested_root):
                return project_csharp_graph(con, requested_root, deadline=time.monotonic() + 15)

        query = "business logic csharp calls"
        overview = query_repository_knowledge({}, {"root": str(root), "query": query})
        draft = attach_project_business_logic_draft(str(root), query, overview, Preprocessor(), limit=1)["business_logic_draft"]
        assert draft["claim_page"]["total"] == 3 and "next_query" in draft
        report = "".join(iter_business_logic_report(con, str(root)))
        assert "Cross-file C# calls" in report and "Rules.cs:L" in report
        (root / "Rules.cs").write_text("// changed", encoding="utf-8")
        assert project_csharp_graph(con, str(root), deadline=time.monotonic() + 15)["status"] == "source_unavailable"


def test_csharp_overloads_partial_types_and_shadowed_names_are_excluded(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "A.cs": "namespace N; public static class Rules { public static bool Check(int n) => true; public static bool Check(string n) => true; }",
        "B.cs": "namespace N; public static partial class Split { public static bool Check() => true; }",
        "C.cs": "namespace N; public static partial class Split { public static bool Other() => true; }",
        "Use.cs": "namespace N; public class Use { public bool Run(object Rules) => Rules.Check(1) || Split.Check(); }",
        "Bad.cs": "namespace N; class {",
    })
    with closing(con):
        graph = project_csharp_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert graph["unparsed_files"] == 1 and graph["relationships"] == []


def test_sealed_instance_receivers_require_declared_type_evidence(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "Rules.cs": ("namespace N;\npublic sealed class Rules { public bool Valid(int n) => n > 0; }\n"
                     "public class Open { public virtual bool Valid(int n) => true; }"),
        "Orders.cs": ("namespace N;\npublic class Orders {\n"
                      " public bool Run(Rules rules, Open open) {\n"
                      "  var local = new Rules();\n  Rules other = new Rules();\n"
                      "  return rules.Valid(1) && local.Valid(2) && other.Valid(3) && open.Valid(4);\n }\n}"),
    })
    with closing(con):
        graph = project_csharp_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert len(graph["relationships"]) == 3
        assert all(r["target_entity"] == "Rules.cs:N.Rules.Valid" and "sealed type" in r["statement"]
                   for r in graph["relationships"])
        sources = {item["id"]: item["source"] for item in graph["evidence"]}
        assert any("new Rules()" in sources[i]["quote"] for r in graph["relationships"] for i in r["evidence_ids"])


def test_qualified_global_calls_and_ambiguous_type_names(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "A.cs": "namespace Local; public class Rules { public static bool Other() => true; }",
        "B.cs": "namespace Shared; public class Rules { public static bool Valid() => true; }",
        "Use.cs": ("using Shared;\nnamespace Local;\npublic class Use {\n"
                   " public bool Ambiguous() => Rules.Valid();\n"
                   " public bool Explicit() => global::Shared.Rules.Valid();\n}"),
    })
    with closing(con):
        graph = project_csharp_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available", graph
        assert [(r["source_entity"], r["target_entity"]) for r in graph["relationships"]] == [
            ("Use.cs:Local.Use.Explicit", "B.cs:Shared.Rules.Valid")]


def test_generic_parameter_does_not_bind_to_unrelated_sealed_type(tmp_path):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, {
        "T.cs": "namespace N; public sealed class T { public bool Valid() => true; }",
        "Use.cs": "namespace N; public class Use { public bool Run<T>(T value) => value.Valid(); }",
    })
    with closing(con):
        graph = project_csharp_graph(con, str(root), deadline=time.monotonic() + 15)
        assert graph["status"] == "available" and graph["relationships"] == []
