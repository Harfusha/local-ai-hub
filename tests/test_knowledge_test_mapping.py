from local_ai_hub.source_test_references import find_test_source_references


def test_imported_calls_distinguish_assertions_and_nested_functions(tmp_path):
    (tmp_path / "test_orders.py").write_text(
        "import pytest\n"
        "from orders import paid\n"
        "def test_direct():\n"
        "    def helper():\n"
        "        assert paid()\n"
        "    paid()\n"
        "    assert paid()\n"
        "@pytest.mark.skip\n"
        "def test_skipped():\n"
        "    assert paid()\n", encoding="utf-8",
    )
    refs = find_test_source_references(str(tmp_path), "test_orders.py", [{"path": "orders.py", "name": "paid"}])
    assert [(r["line"], r["assertion_line"], r["test_state"]) for r in refs] == [
        (6, None, "declared"), (7, 7, "declared"), (10, 10, "skip_marked"),
    ]
    assert all(r["runtime_verified"] is False for r in refs)
