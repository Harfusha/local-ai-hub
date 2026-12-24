import hashlib

import pytest

from local_ai_hub.rag_structural_spans import StructuralSpanError, build_structural_spans


def _embed(text):
    return len("passage: " + text) + 2


def _pair(text):
    return len(text) + 4


def _build(path, source, **kwargs):
    return build_structural_spans(path, source, embedding_tokens=_embed, reranker_tokens=_pair, **kwargs)


def _assert_coverage(source, spans):
    assert b"".join(span.raw.encode("utf8") for span in spans) == source
    previous_byte = previous_char = 0
    for span in spans:
        assert span.start_byte == previous_byte and span.start_char == previous_char
        assert source[span.start_byte:span.end_byte] == span.raw.encode("utf8")
        assert source.decode("utf8")[span.start_char:span.end_char] == span.raw
        assert span.source_sha256 == hashlib.sha256(source).hexdigest()
        assert span.raw_sha256 == hashlib.sha256(span.raw.encode("utf8")).hexdigest()
        assert span.context_sha256 == hashlib.sha256(span.context.encode("utf8")).hexdigest()
        assert span.retrieval_sha256 == hashlib.sha256(span.retrieval_text.encode("utf8")).hexdigest()
        previous_byte, previous_char = span.end_byte, span.end_char


def test_exact_utf8_crlf_nested_declarations_and_tail_budget():
    source = ("# Česky 😀\r\nclass Přístroj:\r\n    def měření(self):\r\n"
              + "        # různý údaj\r\n" * 20 + "        return 17\r\n").encode("utf8")
    spans = _build("src/měření.py", source, embedding_limit=160, reranker_limit=190, query_reserve=64)
    _assert_coverage(source, spans)
    tail = next(span for span in spans if "return 17" in span.raw)
    assert "Declaration: class Přístroj:" in tail.context
    assert "Declaration: def měření(self):" in tail.context
    assert "Declaration:" not in tail.raw
    assert all(_embed(span.retrieval_text) <= 160 and _pair(span.retrieval_text) <= 126 for span in spans)
    assert tail.start_byte > tail.start_char


def test_duplicate_raw_identity_preserves_distinct_paths_and_occurrences():
    source = ("equal row\n" * 8).encode()
    a = _build("a.txt", source, embedding_limit=80, reranker_limit=50, query_reserve=20)
    b = _build("b.txt", source, embedding_limit=80, reranker_limit=50, query_reserve=20)
    _assert_coverage(source, a)
    _assert_coverage(source, b)
    assert a[0].raw_sha256 == b[0].raw_sha256
    assert a[0].retrieval_sha256 != b[0].retrieval_sha256
    assert len({span.raw_sha256 for span in a}) < len(a)
    assert len({(span.path, span.start_byte, span.end_byte) for span in a}) == len(a)


@pytest.mark.parametrize(("path", "source", "expected"), [
    ("config.ts", "export function current(): number {\n  return 3;\n}\n", "export function current(): number {"),
    ("Policy.cs", "public class Policy {\n  public bool Allowed() {\n    return true;\n  }\n}\n", "public bool Allowed() {"),
    ("Policy.php", "<?php\nclass Policy {\n  public function allowed() {\n    return true;\n  }\n}\n", "public function allowed() {"),
    ("readme.md", "## Configuration\n\nUse port 3000.\n", "## Configuration"),
    ("schema.sql", "-- migration\nCREATE TABLE settings (\n  id INTEGER\n);\n", "CREATE TABLE settings ("),
])
def test_conservative_literal_declaration_scopes(path, source, expected):
    spans = _build(path, source.encode())
    _assert_coverage(source.encode(), spans)
    assert any("Declaration: " + expected in span.context for span in spans)


@pytest.mark.parametrize(("path", "source"), [
    ("bad.py", "def fake(:\n   return 1\n"),
    ("bad.ts", "export function fake() {\n return `template ${x}`;\n}\n"),
    ("bad.cs", "public class Fake {\n  public bool X() {\n  return true;\n"),
    ("bad.sql", "CREATE TABLE settings (\n  id INTEGER -- ; fake ending\n);\n"),
    ("bad.md", "```text\n## Not a heading\n```\n"),
])
def test_ambiguous_source_falls_back_to_path_not_fake_scope(path, source):
    spans = _build(path, source.encode())
    _assert_coverage(source.encode(), spans)
    assert all(span.context == f"File: {path}\n\n" for span in spans)


def test_unicode_line_separator_does_not_shift_python_ast_offsets():
    source = '# comment\u2028 still comment\r\ndef ok():\r\n    return 3\r\n'.encode('utf8')
    spans = _build('sample.py', source)
    _assert_coverage(source, spans)
    assert next(span for span in spans if 'return 3' in span.raw).context.endswith('Declaration: def ok():\n\n')


def test_unsupported_encoding_or_tokenizer_and_impossible_budget_fail_explicitly():
    with pytest.raises(StructuralSpanError, match="UTF-8"):
        _build("bad.py", b"\xff")
    with pytest.raises(StructuralSpanError, match="relative source path"):
        _build("../outside.py", b"x")
    with pytest.raises(StructuralSpanError, match="source token budget"):
        _build("sample.py", b"x", reranker_limit=20, query_reserve=16)
    with pytest.raises(StructuralSpanError, match="tokenizer count unavailable"):
        build_structural_spans("sample.py", b"x", embedding_tokens=lambda _: None, reranker_tokens=_pair)
    assert _build("empty.py", b"") == []


def test_oversized_context_is_optional_but_bom_and_raw_bytes_are_not():
    source = b"\xef\xbb\xbf" + "č字\r\n".encode("utf8")
    spans = _build("a" * 220 + ".py", source, embedding_limit=40, reranker_limit=24, query_reserve=8)
    _assert_coverage(source, spans)
    assert all(span.context == "" for span in spans)
