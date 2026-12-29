from types import SimpleNamespace

from local_ai_hub.change_task_context import attach_index_impact, _removed_symbol_references


def plan_for(names):
    return {
        "success": True,
        "clusters": [{"group_key": "source", "files": ["src/api.ts"], "changes": [{
            "path": "src/api.ts", "atoms": [{"semantic": {"symbols": [
                {"symbol": name, "types": ["removed"], "fact_kind": "ts_function"}
                for name in names
            ]}}],
        }]}],
        "dependency_plan": {"coverage": {"complete": False, "unmodeled_edge_classes": []}},
    }


class Index:
    def __init__(self):
        self.queries = []

    def find_referencing_symbols(self, root, name):
        self.queries.append(name)
        return {"success": True, "references": [
            {"symbol": name, "path": "src/consumer.ts", "line": 12, "kind": "call"},
            {"symbol": name, "path": "src/api.ts", "line": 1, "kind": "call"},
            {"symbol": name + "Extra", "path": "src/other.ts", "line": 1, "kind": "call"},
            {"symbol": name, "path": "../outside.ts", "line": 1, "kind": "call"},
        ]}

    def impact(self, root, paths, **kwargs):
        return {"success": True, "root": root}


def test_removed_declaration_surfaces_unchanged_name_match_without_proving_edge():
    plan = plan_for(["oldApi"])
    index = Index()
    attach_index_impact(SimpleNamespace(code_index=index), plan, "/repo")
    found = plan["dependency_plan"]["removed_symbol_reference_candidates"]
    assert index.queries == ["oldApi"]
    assert found["candidates"] == [{
        "source_path": "src/api.ts", "symbol": "oldApi", "consumer_path": "src/consumer.ts",
        "line": 12, "kind": "call", "reason": "reference_name_match",
    }]
    assert found["complete"] is False and found["ordering_applied"] is False
    assert found["freshness"] == "not_checked"


def test_removed_lookup_uses_reference_overflow_signal():
    for count, more in ((100, False), (10, True)):
        response = {"success": True, "references": [{}] * count, "has_more": more}
        index = SimpleNamespace(find_referencing_symbols=lambda root, name: response)
        found = _removed_symbol_references(index, plan_for(["oldApi"]), "/repo", ["src/api.ts"])
        assert found["scan_truncated"] is more


def test_removed_lookup_is_bounded_and_failure_is_visible():
    class FailingIndex(Index):
        def find_referencing_symbols(self, root, name):
            self.queries.append(name)
            raise RuntimeError("index unavailable")

    index = FailingIndex()
    found = _removed_symbol_references(index, plan_for([f"fn{i}" for i in range(12)]), "/repo", ["src/api.ts"])
    assert len(index.queries) == 8
    assert found["scan_truncated"] is True
    assert found["status"] == "partial_lookup_failure"
    assert found["candidates"] == []


def test_non_declaration_and_modified_facts_do_not_query():
    plan = plan_for(["key", "modified"])
    symbols = plan["clusters"][0]["changes"][0]["atoms"][0]["semantic"]["symbols"]
    symbols[0]["fact_kind"] = "config_key"
    symbols[1]["types"] = ["modified"]
    index = Index()
    found = _removed_symbol_references(index, plan, "/repo", ["src/api.ts"])
    assert not index.queries and not found["candidates"]


def test_real_index_finds_unchanged_consumer_after_declaration_removal(tmp_path):
    from local_ai_hub.code_index import CodeIndex
    from local_ai_hub.repo_tools import RepositoryTools

    root = tmp_path / "project"
    root.mkdir()
    (root / "consumer.py").write_bytes(b"from api import old_api\n\ndef use():\n    return old_api()\n")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    assert index.update_file(str(root), "consumer.py")["success"] is True
    plan = plan_for(["old_api"])
    change = plan["clusters"][0]["changes"][0]
    change["path"] = "api.py"
    plan["clusters"][0]["files"] = ["api.py"]
    change["atoms"][0]["semantic"]["symbols"][0]["fact_kind"] = "async_function"
    attach_index_impact(SimpleNamespace(code_index=index), plan, str(root))
    candidates = plan["dependency_plan"]["removed_symbol_reference_candidates"]["candidates"]
    assert any(row["consumer_path"] == "consumer.py" and row["line"] == 4 for row in candidates)
    assert all(row["source_path"] == "api.py" for row in candidates)
