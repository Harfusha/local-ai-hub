"""Focused checks for opt-in behavioral evidence and candidate binding."""

from types import SimpleNamespace

from tools import behavioral_surface_gate as gate


def _fixture(tmp_path, monkeypatch, source, *, outcome="passed", change=False):
    monkeypatch.setattr(gate, "_checkout_root", lambda: tmp_path.resolve())
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_example.py").write_text(source, encoding="utf-8")
    selector = "tests/test_example.py::test_operation"
    monkeypatch.setattr(gate, "REVIEWED", {
        "HTTP GET::/api/example": (selector, "/api/example", "Returns selected value."),
    })
    state = {"candidate": 1, "calls": []}

    def collect(_root):
        if change:
            state["candidate"] = 2
        return {"drift": []}

    def run(_root, selected):
        state["calls"].append(selected)
        return outcome

    from tools import behavioral_selector_runner

    monkeypatch.setattr(behavioral_selector_runner, "run_behavioral_selectors",
                        lambda root, selectors: {selector: run(root, selector) for selector in selectors})

    module = SimpleNamespace(
        _behavioral_candidate_identity=lambda _, **kwargs: state["candidate"],
        collect_inventory=collect,
        _findings=lambda inventory: inventory,
        coverage_rows=lambda _: [{"surface": "HTTP GET", "name": "/api/example",
                                  "evidence_status": "confirmed"}],
        _run_behavioral_selector=run,
        BEHAVIORAL_BINDINGS={},
    )
    return module, state


def test_binding_change_during_runtime_invalidates_pass(tmp_path, monkeypatch):
    source = 'def test_operation():\n    assert get("/api/example")["value"] == 7\n'
    module, _ = _fixture(tmp_path, monkeypatch, source)
    checks = iter((True, False))
    monkeypatch.setattr(gate, "bindings_unchanged", lambda: next(checks))
    result = gate.run_gate(tmp_path, module)
    assert not result["success"] and not result["passed"]
    assert result["uncovered"][0]["reason"] == "candidate_changed"


def test_changed_binding_sources_are_rejected_before_inventory(tmp_path, monkeypatch):
    monkeypatch.setattr(gate, "_checkout_root", lambda: tmp_path.resolve())
    monkeypatch.setattr(gate, "bindings_unchanged", lambda: False)
    result = gate.run_gate(tmp_path, SimpleNamespace())
    assert not result["success"] and "bindings changed" in result["error"]


def test_cross_checkout_root_is_rejected_before_inventory(tmp_path):
    module = SimpleNamespace()
    result = gate.run_gate(tmp_path, module)
    assert not result["success"]
    assert "loaded checkout" in result["error"]


def test_excluded_operations_cannot_pass_without_runtime_evidence(tmp_path, monkeypatch):
    source = 'def test_operation():\n    assert get("/api/example")["value"] == 7\n'
    module, state = _fixture(tmp_path, monkeypatch, source)
    module.coverage_rows = lambda _: [{"surface": "HTTP GET", "name": "/api/example",
                                       "evidence_status": "conditional"}]
    result = gate.run_gate(tmp_path, module)
    assert not result["success"] and not result["passed"]
    assert len(result["excluded"]) == 1 and not state["calls"]


def test_reviewed_binding_requires_passing_runtime(tmp_path, monkeypatch):
    source = 'def test_operation():\n    assert get("/api/example")["value"] == 7\n'
    module, state = _fixture(tmp_path, monkeypatch, source, outcome="failed")
    result = gate.run_gate(tmp_path, module)
    assert not result["success"]
    assert result["uncovered"][0]["reason"] == "failed"
    assert len(state["calls"]) == 1


def test_transport_only_and_stale_bindings_do_not_count(tmp_path, monkeypatch):
    source = 'def test_operation():\n    get("/api/example")\n'
    module, state = _fixture(tmp_path, monkeypatch, source)
    result = gate.run_gate(tmp_path, module)
    assert not result["success"] and not state["calls"]
    (tmp_path / "tests/test_example.py").write_text(
        'def test_operation():\n    assert get("/api/other")["value"] == 7\n', encoding="utf-8",
    )
    assert not gate.run_gate(tmp_path, module)["success"]
    assert not state["calls"]


def test_inventory_change_invalidates_passing_runtime(tmp_path, monkeypatch):
    source = 'def test_operation():\n    assert get("/api/example")["value"] == 7\n'
    module, _ = _fixture(tmp_path, monkeypatch, source, change=True)
    result = gate.run_gate(tmp_path, module)
    assert not result["success"] and not result["candidate_unchanged"]
    assert not result["passed"]
    assert result["uncovered"][0]["reason"] == "candidate_changed"


def test_candidate_changes_identifies_paths_and_keeps_summary_compact():
    before = {"head": "a", "sha256": "one", "file_fingerprints": {"a.py": "old", "gone.py": "x"},
              "index_entries": {"a.py": "old-index"}}
    after = {"head": "b", "sha256": "two", "file_fingerprints": {"a.py": "new", "new.py": "y"},
             "index_entries": {"a.py": "new-index"}}
    assert gate._candidate_changes(before, after) == {
        "paths": ["a.py", "gone.py", "new.py"], "count": 3, "head_changed": True,
    }
    assert gate._candidate_summary(before) == {"head": "a", "sha256": "one"}


def test_prefix_cannot_be_accepted_from_one_example(tmp_path, monkeypatch):
    source = 'def test_operation():\n    assert get("/api/example")["value"] == 7\n'
    module, state = _fixture(tmp_path, monkeypatch, source)
    module.collect_inventory = lambda _: {"drift": [], "http_routes": [
        {"method": "GET", "path": "/api/example", "match": "prefix"},
    ]}
    result = gate.run_gate(tmp_path, module)
    assert not result["success"] and not result["passed"] and not state["calls"]
    assert result["uncovered"][0]["reason"] == "prefix requires concrete route coverage"


def test_reviewed_binding_with_passing_runtime(tmp_path, monkeypatch):
    source = 'def test_operation():\n    assert get("/api/example")["value"] == 7\n'
    module, _ = _fixture(tmp_path, monkeypatch, source)
    result = gate.run_gate(tmp_path, module)
    assert result["success"] and len(result["passed"]) == 1
