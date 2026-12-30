from __future__ import annotations

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.file_card_summary import build_file_card


def test_file_card_summary_combines_facts_and_code_index_without_mutating_inputs():
    kinds = {
        "database": ["users"],
        "route": ["/api/search"],
        "env": ["APP_MODE"],
        "concurrency": ["Lock"],
        "security": ["token"],
        "db_table": ["users"],
        "todo": ["TODO"],
        "entrypoint": ["main"],
        "ci_job": ["unit"],
        "terraform_module": ["network"],
        "proto_rpc": ["Lookup"],
        "service": ["api"],
        "port": ["8080"],
    }
    symbols = ["Existing"]
    dependencies = ["existing_package"]

    result = build_file_card(
        "src/app.py",
        "python",
        False,
        kinds,
        symbols,
        dependencies,
        {
            "symbols": [{"name": "SearchHandler"}, {"name": "Existing"}],
            "edges": [{"kind": "imports", "dst": "index_package"}],
            "references": [{"name": "search_index"}],
        },
    )

    assert result == {
        "success": True,
        "deterministic": True,
        "confidence": 0.95,
        "card": {
            "purpose": "app.py: source, python, HTTP routing, entry point, data access, configuration, container infrastructure, CI workflow, RPC schema",
            "symbols": ["Existing", "SearchHandler"],
            "dependencies": ["existing_package", "index_package"],
            "side_effects": [
                "database",
                "http-route",
                "configuration",
                "concurrency",
                "containers",
                "network-ports",
                "ci",
                "infrastructure",
                "rpc-api",
            ],
            "risks": ["security-sensitive", "concurrency-sensitive", "data/persistence", "todo/fixme"],
            "tests": [],
            "keywords": ["existing", "searchhandler", "existing_package", "index_package", "search_index", "api", "search", "app_mode"],
        },
    }
    assert symbols == ["Existing"]
    assert dependencies == ["existing_package"]


def test_file_card_summary_uses_manifest_confidence_and_test_path():
    result = build_file_card(
        "tests/pyproject.toml",
        "toml",
        True,
        {"config": ["tool.pytest"]},
        [],
        [],
        {},
    )

    assert result["confidence"] == 0.97
    assert result["card"]["purpose"] == "pyproject.toml: test, toml, configuration"
    assert result["card"]["tests"] == ["tests/pyproject.toml"]
    assert result["card"]["side_effects"] == ["configuration"]


def test_deterministic_engine_file_card_keeps_fact_and_code_index_enrichment(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    source = repo / "app.py"
    source.write_text("import json\n\ndef search_index():\n    return json.loads('{}')\n", encoding="utf-8")
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})

    assert engine.update_file(str(repo), "app.py")["success"] is True
    result = engine.file_card(str(repo), "app.py")

    assert result["success"] is True
    assert result["deterministic"] is True
    assert result["card"]["symbols"] == ["search_index"]
    assert "json" in result["card"]["dependencies"]


def test_file_card_summary_keyword_limit_applies_across_all_fact_groups():
    symbols = [f"symbol_{i:02}" for i in range(24)]
    dependencies = [f"module_{i:02}" for i in range(24)]
    result = build_file_card("fixture.py", "python", False, {"route": ["/api/extra"]}, symbols, dependencies, {})
    assert result["card"]["keywords"] == symbols + dependencies[:6]
    assert result["card"]["symbols"] == symbols and result["card"]["dependencies"] == dependencies


def test_file_card_from_dense_facts_deduplicates_without_growing_list_scans(monkeypatch):
    from collections import defaultdict
    from types import SimpleNamespace

    from local_ai_hub import deterministic_analysis
    from local_ai_hub.source_facts import extract_source_facts

    def fact(kind, name, value, line, **extra):
        return {"kind": kind, "name": name, "value": value, "line": line, "extra_json": ""}

    # Generated stylesheets can have thousands of distinct facts of one kind.
    source = "".join(f".item-{i} {{ color: red; }}\n" for i in range(2048))
    dense = extract_source_facts(
        "generated.css", source,
        language=lambda _path: "css", fact=fact, flatten_config=lambda _value: [],
        extract_python_ast=lambda _text: [], extract_infra_facts=lambda *_args: [],
        is_test=lambda _path: False,
    )
    assert sum(row["kind"] == "css_class" for row in dense) == 2048
    rows = [
        fact("class", "First", "", 1), fact("function", "Last", "", 2),
        fact("class", "", "First", 3), fact("function", "First", "", 4),
        fact("route", "/api/one", "GET", 5), fact("route", "/api/one", "POST", 6),
        fact("env", "APP_MODE", "", 7), fact("config", "", "", 8),
        *[fact("import", f"module_{i}", "", i + 9) for i in range(20)],
        fact("container_base", "module_0", "", 30),
        fact("container_base", "base", "", 31), fact("ci_action", "build", "", 32),
        fact("terraform_provider", "infra", "", 33), fact("container_image", "image", "", 34),
        *dense, *dense[::3],
    ]
    expected_kinds = defaultdict(list)
    for row in rows:
        value = str(row.get("name") or row.get("value") or "")
        if value and value not in expected_kinds[str(row.get("kind"))]:
            expected_kinds[str(row.get("kind"))].append(value)
    dependencies = [f"module_{i}" for i in range(20)] + ["base", "image", "build", "infra"]
    expected = build_file_card(
        "generated.css", "css", False, expected_kinds,
        ["First", "Last", "First"], dependencies, {},
    )

    comparisons = 0

    class CountedList(list):
        def __contains__(self, value):
            nonlocal comparisons
            for item in self:
                comparisons += 1
                if item == value:
                    return True
            return False

    def tracked_defaultdict(factory):
        return defaultdict(CountedList if factory is list else factory)

    captured = []
    def capture_card(path, language, is_test, kinds, symbols, deps, ci):
        captured.append(dict(kinds))
        return build_file_card(path, language, is_test, kinds, symbols, deps, ci)

    monkeypatch.setattr(deterministic_analysis, "defaultdict", tracked_defaultdict)
    monkeypatch.setattr(deterministic_analysis, "build_file_card", capture_card)
    card = deterministic_analysis.DeterministicAnalysisMixin._file_card_from_rows(
        SimpleNamespace(code_index=None), "/virtual", "generated.css", "a" * 64,
        {"language": "css", "is_test": False}, rows,
    )
    assert captured == [dict(expected_kinds)]
    assert card == expected
    assert comparisons == 0

