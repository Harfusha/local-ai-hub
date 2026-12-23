from tests.code_index_relation_fixtures import RelationFixtureConnection

from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.treesitter_parser import is_treesitter_available


@pytest.mark.parametrize(
    ("language", "filename", "source", "caller", "callee"),
    [
        ("csharp", "Runner.cs", "class Runner { void Caller() { Target(); } void Target() {} }", "Caller", "Target"),
        ("typescript", "runner.ts", "function caller() { target(); }\nfunction target() {}", "caller", "target"),
        ("javascript", "runner.js", "function caller() { target(); }\nfunction target() {}", "caller", "target"),
        ("go", "runner.go", "package main\nfunc caller() { target() }\nfunc target() {}", "caller", "target"),
        ("rust", "lib.rs", "fn caller() { target(); }\nfn target() {}", "caller", "target"),
    ],
)
def test_deterministic_caller_query_resolves_tree_sitter_edges_across_languages(
    tmp_path: Path, language: str, filename: str, source: str, caller: str, callee: str,
) -> None:
    if not is_treesitter_available(language):
        pytest.skip(f"Tree-sitter parser unavailable for {language}")

    root = tmp_path / "repo"
    relative = f"src/{filename}"
    source_path = root / relative
    source_path.parent.mkdir(parents=True)
    source_path.write_text(source, encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    repo_tools = RepositoryTools(config)
    index = CodeIndex(config, repo_tools=repo_tools)
    assert index.update_files_batch(str(root), [relative])["success"] is True
    callers = index.find_callers(str(root), callee, limit=20)["callers"]
    callees = index.find_callees(str(root), caller, limit=20)["callees"]
    assert any(
        edge["path"] == relative
        and str(edge["caller"]).casefold().endswith(caller.casefold())
        and str(edge["callee"]).casefold().endswith(callee.casefold())
        for edge in callers
    ), callers
    assert any(
        edge["path"] == relative
        and str(edge["caller"]).casefold().endswith(caller.casefold())
        and str(edge["callee"]).casefold().endswith(callee.casefold())
        for edge in callees
    ), callees


def test_batch_rename_and_delete_remove_stale_caller_and_callee_edges(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, repo_tools=RepositoryTools(config))
    old_file = root / "old.py"
    new_file = root / "new.py"
    old_file.write_text("def old_caller(): old_target()\n", encoding="utf-8")

    assert index.update_files_batch(str(root), ["old.py"])["success"] is True
    assert index.find_callers(str(root), "old_target")["callers"]
    assert index.find_callees(str(root), "old_caller")["callees"]

    old_file.rename(new_file)
    new_file.write_text("def new_caller(): new_target()\n", encoding="utf-8")
    assert index.update_files_batch(str(root), ["old.py", "new.py"])["success"] is True
    assert index.find_callers(str(root), "old_target")["callers"] == []
    assert index.find_callees(str(root), "old_caller")["callees"] == []
    assert index.find_callers(str(root), "new_target")["callers"]
    assert index.find_callees(str(root), "new_caller")["callees"]

    new_file.unlink()
    assert index.update_files_batch(str(root), ["new.py"])["success"] is True
    assert index.find_callers(str(root), "new_target")["callers"] == []
    assert index.find_callees(str(root), "new_caller")["callees"] == []


def test_call_graph_sql_is_ordered_and_bounded(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    index = CodeIndex({"server": {"state_dir": str(tmp_path / "state")}}, repo_tools=None)
    resolved = str(root.resolve())
    with closing(RelationFixtureConnection(index._connect())) as con:
        con.executemany(
            "INSERT INTO edges(root,src,dst,src_name,dst_name,kind,path,line) VALUES(?,?,?,?,?,?,?,?)",
            [
                (resolved, f"caller_{i}", "target", f"caller_{i}", "target", "calls", path, 1)
                for i, path in [(0, "z.py"), (1, "a.py"), (2, "m.py")]
            ]
            + [
                (resolved, "Pkg::caller", f"Pkg::target_{i}", "caller", f"target_{i}", "calls", path, 1)
                for i, path in [(0, "z.py"), (1, "a.py"), (2, "m.py")]
            ],
        )
        con.commit()

    statements: list[str] = []
    original_connect = index._connect

    def traced_connect():
        con = original_connect()
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(index, "_connect", traced_connect)
    callers = index.find_callers(str(root), "target", limit=2)
    callees = index.find_callees(str(root), "caller", limit=2)

    assert [item["path"] for item in callers["callers"]] == ["a.py", "m.py"]
    assert [item["path"] for item in callees["callees"]] == ["a.py", "m.py"]
    graph_queries = [statement for statement in statements if "FROM compact_graph_edge_" in statement]
    assert len(graph_queries) == 2
    assert all(
        "ORDER BY path, line, src, dst, kind LIMIT 3" in statement
        for statement in graph_queries
    ), graph_queries
