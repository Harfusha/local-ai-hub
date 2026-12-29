from pathlib import Path

from local_ai_hub.source_outline import ast_outline, fold_brace_blocks


def test_ast_outline_collapses_python_bodies(tmp_path):
    source = tmp_path / "example.py"
    source.write_text(
        "class Greeter:\n"
        "    def greet(self):\n"
        "        private_detail = 1\n"
        "        return private_detail\n",
        encoding="utf-8",
    )

    result = ast_outline(str(tmp_path), "example.py")

    assert result["success"] is True
    assert "class Greeter:" in result["outline"]
    assert "def greet" in result["outline"]
    assert "..." in result["outline"]
    assert "private_detail" not in result["outline"]


def test_ast_outline_keeps_root_confinement(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("private_detail = 1\n", encoding="utf-8")

    result = ast_outline(str(root), "../outside.py")

    assert result["success"] is False
    assert result["error"] == "file is outside project root"
    assert result["status_code"] == 403 and result["terminal"] and not result["retryable"]


def test_ast_outline_reports_source_read_failure(tmp_path, monkeypatch):
    source = tmp_path / "example.py"
    source.write_text("value = 1\n", encoding="utf-8")
    original_open = Path.open

    def fail_target_read(path, *args, **kwargs):
        if path == source:
            raise OSError("access denied")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_target_read)

    result = ast_outline(str(tmp_path), "example.py")

    assert result == {
        "success": False,
        "error": "unable to read source file",
        "error_code": "source_read_error",
    }


def test_ast_outline_bounds_read_when_stat_is_stale(tmp_path, monkeypatch):
    import os

    source = tmp_path / "growing.py"
    source.write_text("value = 1\n" * 100, encoding="utf-8")
    original_stat = Path.stat

    def stale_stat(path, *args, **kwargs):
        result = original_stat(path, *args, **kwargs)
        if path == source:
            fields = list(result)
            fields[6] = 0
            return os.stat_result(fields)
        return result

    monkeypatch.setattr(Path, "stat", stale_stat)
    result = ast_outline(str(tmp_path), "growing.py", max_source_bytes=32)

    assert result["success"] is True
    assert result["truncated"] is True
    assert result["outline_verified"] is False
    assert result["completeness"] == "partial"
    assert result["original_chars"] >= 33


def test_ast_outline_uses_brace_language_fallback(tmp_path):
    source = tmp_path / "example.js"
    source.write_text("function calculate() {\n  return 42;\n}\n", encoding="utf-8")

    result = ast_outline(str(tmp_path), "example.js")

    assert result["success"] is True
    assert result["polyglot"] is True
    assert "function calculate() {" in result["outline"]
    assert "return 42" not in result["outline"]


def test_fold_brace_blocks_can_preserve_target_symbols():
    folded = fold_brace_blocks(
        "function calculate() {\n  return 42;\n}\n", {"calculate"}
    )

    assert "return 42" in folded


def test_fold_brace_blocks_handles_strings_comments_and_templates():
    source = (
        "function complexMethod() {\n"
        '    const a = "}";\n'
        "    const b = '};';\n"
        "    const c = `template ${x + '}'} text`;\n"
        "    /* block comment with } */\n"
        "    // line comment with }\n"
        "    const regex = /\\/}/g;\n"
        "    return a;\n"
        "}\n"
    )
    folded = fold_brace_blocks(source)
    assert "function complexMethod() {" in folded
    assert "/* ... */" in folded
    assert "const a" not in folded
    assert "return a" not in folded


def test_fold_brace_blocks_handles_php_heredoc():
    source = (
        "function renderTemplate() {\n"
        "    $html = <<<EOD\n"
        "    <div class='test'>}</div>\n"
        "EOD;\n"
        "    return $html;\n"
        "}\n"
    )
    folded = fold_brace_blocks(source)
    assert "function renderTemplate() {" in folded
    assert "/* ... */" in folded
    assert "<div" not in folded


def test_fold_brace_blocks_handles_typescript_generics():
    source = (
        "function processItem<T extends { id: string }>(item: T): void {\n"
        "    const secret = item.id;\n"
        "    return;\n"
        "}\n"
    )
    folded = fold_brace_blocks(source)
    assert "function processItem<T extends { id: string }>(item: T): void {" in folded
    assert "/* ... */" in folded
    assert "const secret" not in folded


def test_fold_brace_blocks_handles_one_liners():
    source = "function oneLiner() { return 42; }\n"
    folded = fold_brace_blocks(source)
    assert "function oneLiner() { /* ... */ }" in folded


def test_ast_outline_bounded_large_file(tmp_path):
    source = tmp_path / "huge.js"
    # Create file larger than budget
    content = "function a() {\n    return 1;\n}\n" * 2000
    source.write_text(content, encoding="utf-8")
    file_size = source.stat().st_size
    assert file_size > 10000

    # Call with max_source_bytes = 4096
    result = ast_outline(str(tmp_path), "huge.js", max_source_bytes=4096)
    assert result["success"] is True
    assert result.get("truncated") is True
    assert result.get("partial") is True
    assert result.get("completeness") == "partial"
    assert result.get("fallback_type") == "truncated_head"
    assert "suggested_slice" in result
    assert result["suggested_slice"]["start_line"] == 1
    assert result["suggested_slice"]["end_line"] > 1


def test_outline_read_is_capped_even_when_caller_requests_more(tmp_path, monkeypatch):
    from io import BytesIO

    source = tmp_path / "small.py"
    source.write_bytes(b"pass\n")
    reads = []

    class RecordingSource(BytesIO):
        def read(self, size=-1):
            reads.append(size)
            return super().read(size)

    original_open = Path.open

    def observed_open(path, *args, **kwargs):
        if path == source and args == ("rb",):
            return RecordingSource(b"pass\n")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", observed_open)
    for budget in (2**60, True, 0, -1, 5):
        result = ast_outline(str(tmp_path), source.name, max_source_bytes=budget)
        assert result["success"] and result["partial"] is False
    # The single extra byte detects growth beyond the requested prefix.
    assert reads == [10 * 1024 * 1024 + 1, *([512 * 1024 + 1] * 3), 6]


def test_ast_outline_zero_byte_file(tmp_path):
    source = tmp_path / "empty.py"
    source.write_text("", encoding="utf-8")
    result = ast_outline(str(tmp_path), "empty.py")
    assert result["success"] is True
    assert result["outline"] == ""
    assert result["original_chars"] == 0
    assert result["outline_chars"] == 0


def test_ast_outline_binary_file_rejected(tmp_path):
    source = tmp_path / "binary.bin"
    source.write_bytes(b"\x00\x01\x02\x03\x04\x05")
    result = ast_outline(str(tmp_path), "binary.bin")
    assert result["success"] is False
    assert result["error_code"] == "binary_file"


def test_ast_outline_max_source_bytes_safety_and_completeness_enum(tmp_path):
    source = tmp_path / "example.py"
    source.write_text("def hello():\n    return 'world'\n", encoding="utf-8")

    # Negative max_source_bytes should not crash or read(-1)
    res_neg = ast_outline(str(tmp_path), "example.py", max_source_bytes=-1)
    assert res_neg["success"] is True
    assert res_neg.get("completeness") == "complete"
    assert res_neg.get("partial") is False

    # Boolean max_source_bytes
    res_bool = ast_outline(str(tmp_path), "example.py", max_source_bytes=True)  # type: ignore[arg-type]
    assert res_bool["success"] is True
    assert res_bool.get("completeness") == "complete"


def test_fold_brace_blocks_target_symbols_exact_identifier_match():
    # Target symbol "run" should NOT match "grunt" or "running"
    code = (
        "function grunt() {\n  return 1;\n}\n"
        "function run() {\n  return 2;\n}\n"
    )
    folded = fold_brace_blocks(code, target_symbols={"run"})
    assert "return 1" not in folded  # folded
    assert "return 2" in folded  # preserved exact target
