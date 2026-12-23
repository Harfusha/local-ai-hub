from local_ai_hub.change_dependencies import _dependency_coverage


def test_dependency_coverage_reports_only_returned_evidence():
    empty = _dependency_coverage("selected_paths", [], [])
    assert empty["observed_edge_classes"] == []
    assert not empty["complete"]
    relations = [{"evidence": [
        {"kind": "python_ast_import_requires_provider"},
        {"kind": "import_removal_candidate"},
    ]}]
    report = _dependency_coverage("selected_paths", [], relations)
    assert set(report["observed_edge_classes"]) == {
        "unique_import_resolution", "complete_python_ast_import_ordering",
        "unique_import_removal_resolution",
    }
    assert "complete_js_ts_ast_import_ordering" not in report["observed_edge_classes"]
