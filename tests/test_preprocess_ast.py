"""Tests for AST symbol-level granular chunking."""

import json

import pytest

from src.local_ai_hub.preprocess_ast import (
    AstSymbolChunk,
    diff_ast_symbols,
    enrich_card_with_ast_symbols,
    extract_ast_symbol_chunks,
)


def test_extract_python_symbols():
    code = '''
class ServiceWorker:
    def __init__(self, name: str):
        self.name = name

    def execute(self) -> bool:
        return True

def standalone_task(x: int) -> int:
    return x * 2
'''
    chunks = extract_ast_symbol_chunks("test_service.py", code)
    names = [c.name for c in chunks]
    assert "ServiceWorker" in names
    assert "ServiceWorker.__init__" in names
    assert "ServiceWorker.execute" in names
    assert "standalone_task" in names

    assert all(c.body_sha256 for c in chunks)


def test_python_signature_preserves_parameter_names_and_kinds_without_defaults():
    source = '''
def plain(a, b="SYNTHETIC_DEFAULT"): return 1
def empty(): pass
def positional_only(a, b, /): return None
def mixed(a, /, b=1): pass
def keywords(*, started_at: float, stage: str, budget_seconds: float): pass
def vararg(*items): pass
def kwarg(**options): pass
def mixed_variadic(a, /, b, *items, flag=True, **options): pass
def keyword_and_kwargs(a, *, flag=False, **options): pass
async def async_task(a, /, **kwargs): pass
class Worker:
    def execute(self, /, *, task, **options): pass
    async def check(self, *args, gate=False): pass
'''
    expected = {
        "plain": "plain(a, b)",
        "empty": "empty()",
        "positional_only": "positional_only(a, b, /)",
        "mixed": "mixed(a, /, b)",
        "keywords": "keywords(*, started_at, stage, budget_seconds)",
        "vararg": "vararg(*items)",
        "kwarg": "kwarg(**options)",
        "mixed_variadic": "mixed_variadic(a, /, b, *items, flag, **options)",
        "keyword_and_kwargs": "keyword_and_kwargs(a, *, flag, **options)",
        "async_task": "async_task(a, /, **kwargs)",
        "Worker": "class Worker",
        "Worker.execute": "execute(self, /, *, task, **options)",
        "Worker.check": "check(self, *args, gate)",
    }
    chunks = extract_ast_symbol_chunks("synthetic.py", source)
    assert {chunk.name: chunk.signature for chunk in chunks} == expected
    assert all(AstSymbolChunk.from_dict(chunk.to_dict()) == chunk for chunk in chunks)
    assert {row["name"]: row["signature"] for row in
            enrich_card_with_ast_symbols({}, chunks)["ast_symbol_chunks"]} == expected
    assert all("SYNTHETIC_DEFAULT" not in chunk.signature for chunk in chunks)


def test_python_decorator_is_part_of_symbol_hash():
    old_source = "@lru_cache(maxsize=32)\ndef cached():\n    return 1\n"
    new_source = old_source.replace("maxsize=32", "maxsize=64")

    old_chunk = extract_ast_symbol_chunks("cache.py", old_source)[0]
    new_chunk = extract_ast_symbol_chunks("cache.py", new_source)[0]

    assert old_chunk.start_line == 1
    assert old_chunk.body_sha256 != new_chunk.body_sha256
    diff = diff_ast_symbols([old_chunk], [new_chunk])
    assert len(diff.modified) == 1
    assert diff.modified[0][0].name == "cached"
    assert diff.modified[0][1].name == "cached"


def test_duplicate_property_accessor_change_is_not_lost():
    old_source = '''class Item:
    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, new_value):
        self._value = new_value
'''
    new_source = old_source.replace("return self._value", "return self._value + 1")

    old_chunks = extract_ast_symbol_chunks("item.py", old_source)
    new_chunks = extract_ast_symbol_chunks("item.py", new_source)
    diff = diff_ast_symbols(old_chunks, new_chunks)

    changed_accessors = [
        pair for pair in diff.modified if pair[1].name == "Item.value"
    ]
    unchanged_accessors = [
        chunk for chunk in diff.unchanged if chunk.name == "Item.value"
    ]
    assert len(changed_accessors) == 1
    assert changed_accessors[0][0].body_sha256 != changed_accessors[0][1].body_sha256
    assert len(unchanged_accessors) == 1


def test_diff_ast_symbols_and_reuse():
    code_v1 = '''
def func_a():
    return 1

def func_b():
    return 2
'''
    code_v2 = '''
def func_a():
    return 1

def func_b():
    # modified!
    return 999
'''
    chunks_v1 = extract_ast_symbol_chunks("module.py", code_v1)
    chunks_v2 = extract_ast_symbol_chunks("module.py", code_v2)

    diff = diff_ast_symbols(chunks_v1, chunks_v2)
    assert len(diff.unchanged) == 1
    assert diff.unchanged[0].name == "func_a"
    assert len(diff.modified) == 1
    assert diff.modified[0][1].name == "func_b"
    assert diff.reuse_ratio == 0.5


def test_enrich_card_with_ast_symbols():
    code = "def process(): pass"
    chunks = extract_ast_symbol_chunks("proc.py", code)
    base_card = {"purpose": "testing", "symbols": []}
    enriched = enrich_card_with_ast_symbols(base_card, chunks)
    assert "process" in enriched["symbols"]
    assert "ast_symbol_chunks" in enriched
    assert len(enriched["ast_symbol_chunks"]) == 1


def test_grounded_file_card_accepts_only_locally_attached_ast_chunks(monkeypatch):
    from local_ai_hub.preprocess import ProjectPreprocessor

    preprocessor = ProjectPreprocessor.__new__(ProjectPreprocessor)
    source = "def process():\n    return 42\n"
    raw = {
        "purpose": "Return the value 42.",
        "symbols": ["process"],
        "dependencies": [],
        "side_effects": [],
        "risks": [],
        "tests": [],
        "keywords": [],
    }
    assert preprocessor._valid_enriched_file_card(raw)
    grounded = preprocessor._ground_card_data(raw.copy(), "proc.py", source)

    assert grounded["ast_symbol_chunks"][0]["name"] == "process"
    assert grounded["ast_symbol_chunks"][0]["literal_return_sites"][0]["value"] == 42
    assert grounded["epistemic_class"] == "llm_draft"
    monkeypatch.setattr(preprocessor, "_content_card_key", lambda _hash: "generated-card")
    stored = {"content_hash": "source-hash", "card_key": "generated-card", "model": "prep:3b",
              "card_json": json.dumps(grounded)}
    assert preprocessor._reusable_file_card(stored, {"prep:3b"})
    assert preprocessor._valid_grounded_file_card(grounded)
    assert not preprocessor._valid_enriched_file_card(grounded)
    assert not preprocessor._valid_grounded_file_card({**grounded, "ast_symbol_chunks": "invalid"})
    assert not preprocessor._valid_grounded_file_card({**grounded, "unknown": True})


def test_enrichment_serializes_only_published_prefix(monkeypatch):
    chunks = extract_ast_symbol_chunks(
        "many.py", "\n".join(f"def item_{i}(): pass" for i in range(65))
    )
    original = AstSymbolChunk.to_dict
    calls = []

    def counted(chunk):
        calls.append(chunk.name)
        return original(chunk)

    monkeypatch.setattr(AstSymbolChunk, "to_dict", counted)
    for count in (0, 1, 63, 64, 65):
        calls.clear()
        selected = tuple(chunks[:count])
        base = {"purpose": "test", "symbols": ["existing"]}
        result = enrich_card_with_ast_symbols(base, selected)
        assert calls == [chunk.name for chunk in selected[:64]]
        assert result["ast_symbol_chunks"] == [original(chunk) for chunk in selected[:64]]
        assert result["symbols"] == sorted({"existing", *(chunk.name for chunk in selected[:31])})
        assert base == {"purpose": "test", "symbols": ["existing"]}


def test_grounded_dense_card_skips_unpublished_serialization(monkeypatch):
    from local_ai_hub import preprocess_ast
    from local_ai_hub.preprocess import ProjectPreprocessor

    # Repeated definitions fill the record prefix, while distinct later names
    # still contribute to the independently capped symbols list.
    source = "\n".join(
        ["def repeated(): pass"] * 64
        + [f"def late_{i:04d}(): return {i}" for i in range(4032)]
    )
    chunks = preprocess_ast.extract_ast_symbol_chunks("many.py", source)
    assert len(chunks) == 4096
    original = preprocess_ast.AstSymbolChunk.to_dict
    calls = []

    def counted(chunk):
        calls.append(chunk.name)
        return original(chunk)

    monkeypatch.setattr(preprocess_ast.AstSymbolChunk, "to_dict", counted)
    preprocessor = ProjectPreprocessor.__new__(ProjectPreprocessor)
    raw = {"purpose": "Synthetic functions.", "symbols": [], "dependencies": [],
           "side_effects": [], "risks": [], "tests": [], "keywords": []}
    grounded = preprocessor._ground_card_data(raw, "many.py", source)
    assert calls == [chunk.name for chunk in chunks[:64]]
    assert grounded["ast_symbol_chunks"] == [original(chunk) for chunk in chunks[:64]]
    assert grounded["symbols"] == sorted({"repeated", *(f"late_{i:04d}" for i in range(31))})
    assert grounded["epistemic_class"] == "llm_draft"

def _statement_text(source, site):
    lines = source.splitlines(keepends=True)
    first, last = site.start_line - 1, site.end_line - 1
    if first == last:
        return lines[first].encode("utf-8")[site.start_col_utf8:site.end_col_utf8].decode("utf-8")
    return (lines[first].encode("utf-8")[site.start_col_utf8:]
            + b"".join(line.encode("utf-8") for line in lines[first + 1:last])
            + lines[last].encode("utf-8")[:site.end_col_utf8]).decode("utf-8")


def test_literal_return_sites_belong_to_owning_parsed_symbol_not_other_scopes():
    source = '''def outer(flag):
    """return 999"""
    # return 888
    if flag:
        return -17
    def inner():
        return "Café"
    class Hidden:
        def method(self):
            return 999
    try:
        return 2.5
    finally:
        if flag:
            return False
    return None
def bare():
    return
class C:
    async def actual(self):
        return 7
def unicode_prefix(): name = "Café"; return 17
'''
    chunks = {chunk.name: chunk for chunk in extract_ast_symbol_chunks("fixture.py", source)}
    outer = chunks["outer"]
    assert [site.value for site in outer.literal_return_sites] == [-17, 2.5, False, None]
    assert [_statement_text(source, site) for site in outer.literal_return_sites] == [
        "return -17", "return 2.5", "return False", "return None",
    ]
    assert all(site.explicit_value for site in outer.literal_return_sites)
    inner = chunks["outer.inner"].literal_return_sites[0]
    assert inner.literal_kind == "str" and not inner.value_recorded
    assert _statement_text(source, inner) == 'return "Café"'
    assert not chunks["bare"].literal_return_sites[0].explicit_value
    assert chunks["bare"].literal_return_sites[0].value_recorded
    assert chunks["C.actual"].literal_return_sites[0].value == 7
    assert not chunks["C"].literal_return_sites
    assert _statement_text(source, chunks["unicode_prefix"].literal_return_sites[0]) == "return 17"
    # The existing symbol extractor does not publish this nested class; never attribute
    # its method to outer, even though its return is syntactically present.
    assert "outer.Hidden.method" not in chunks
    assert "unconditional" not in outer.to_dict()


def test_literal_return_sites_omit_raw_text_and_nonexact_json_numbers():
    source = '''def literals(flag):
    if flag == 1: return "synthetic Café"
    if flag == 2: return b"synthetic bytes"
    if flag == 3: return 9007199254740992
    if flag == 4: return 1e309
    if flag == 5: return 1j
    if flag == 6: return ...
    return (
        +17
    )
'''
    chunk = extract_ast_symbol_chunks("literals.py", source)[0]
    sites = chunk.to_dict()["literal_return_sites"]
    assert [row["literal_kind"] for row in sites] == ["str", "bytes", "int", "float", "complex", "ellipsis", "int"]
    assert all("value" not in row for row in sites[:-1])
    assert sites[-1]["value"] == 17
    assert _statement_text(source, chunk.literal_return_sites[-1]) == "return (\n        +17\n    )"
    encoded = json.dumps(chunk.to_dict(), allow_nan=False)
    assert "synthetic Café" not in encoded and "synthetic bytes" not in encoded
    assert AstSymbolChunk.from_dict(json.loads(encoded)) == chunk


def test_dynamic_returns_comment_text_parse_failure_and_nonpython_do_not_create_literal_sites():
    source = '''def dynamic(value, flag):
    """return 17"""
    # return 33
    if flag: return value
    if flag: return call()
    if flag: return 1 + 2
    if flag: return f"{value}"
    return [1, 2]
'''
    for path, text in [("fixture.py", source), ("broken.py", "def broken(:\n    return 17"),
                       ("fixture.js", "function test() { return 17; }")]:
        chunks = extract_ast_symbol_chunks(path, text)
        assert chunks
        assert all(not c.literal_return_sites and "literal_return_sites" not in c.to_dict() for c in chunks)


def test_literal_return_site_preview_is_bounded_and_legacy_serialization_unchanged():
    source = "def choose(x):\n" + "\n".join(f"    if x == {i}: return {i}" for i in range(10))
    chunk = extract_ast_symbol_chunks("choose.py", source)[0]
    assert len(chunk.literal_return_sites) == 8
    assert [site.value for site in chunk.literal_return_sites] == list(range(8))
    assert chunk.literal_return_sites_truncated is True
    assert chunk.to_dict()["literal_return_sites_truncated"] is True
    assert AstSymbolChunk.from_dict(json.loads(json.dumps(chunk.to_dict()))) == chunk
    legacy = AstSymbolChunk("unchanged", "function", 1, 1, "digest")
    assert set(legacy.to_dict()) == {"name", "kind", "start_line", "end_line",
                                    "body_sha256", "signature", "docstring"}
    assert AstSymbolChunk.from_dict(legacy.to_dict()) == legacy


def test_literal_return_site_deserialization_rejects_malformed_or_wrong_owner():
    import copy

    chunk = extract_ast_symbol_chunks("fixture.py", "def f():\n    return 17")[0]
    valid = chunk.to_dict()
    for change in (
        {"start_line": True}, {"start_line": 99, "end_line": 99},
        {"literal_kind": "str", "value": "raw text"}, {"literal_kind": "bool", "value": 1},
    ):
        invalid = copy.deepcopy(valid)
        invalid["literal_return_sites"][0].update(change)
        with pytest.raises(ValueError):
            AstSymbolChunk.from_dict(invalid)
    duplicate = copy.deepcopy(valid)
    duplicate["literal_return_sites"].append(duplicate["literal_return_sites"][0])
    with pytest.raises(ValueError):
        AstSymbolChunk.from_dict(duplicate)
    wrong = {**valid, "kind": "class"}
    with pytest.raises(ValueError):
        AstSymbolChunk.from_dict(wrong)


def test_decorator_only_change_invalidates_function_chunk_reuse():
    old = extract_ast_symbol_chunks(
        "decorated.py", "@lru_cache(maxsize=32)\ndef compute(value): return value\n"
    )
    new = extract_ast_symbol_chunks(
        "decorated.py", "@lru_cache(maxsize=64)\ndef compute(value): return value\n"
    )

    result = diff_ast_symbols(old, new)

    assert not result.unchanged
    assert len(result.modified) == 1
    assert result.modified[0][0].name == result.modified[0][1].name == "compute"
    assert result.modified[0][0].body_sha256 != result.modified[0][1].body_sha256


def test_getter_only_edit_is_not_hidden_by_unchanged_setter_with_same_name():
    old_source = """class Item:
    @property
    def value(self): return self._value
    @value.setter
    def value(self, new_value): self._value = new_value
"""
    new_source = """class Item:
    @property
    def value(self): return self.value_source
    @value.setter
    def value(self, new_value): self._value = new_value
"""

    old = extract_ast_symbol_chunks("item.py", old_source)
    new = extract_ast_symbol_chunks("item.py", new_source)
    result = diff_ast_symbols(old, new)

    getters = [pair for pair in result.modified if pair[0].name == "Item.value"]
    assert len(getters) == 1
    old_getter, new_getter = getters[0]
    assert old_getter.name == new_getter.name == "Item.value"
    assert old_getter.start_line == new_getter.start_line == 2
    assert old_getter.body_sha256 != new_getter.body_sha256
    assert any(chunk.name == "Item.value" and chunk.start_line == 4
               for chunk in result.unchanged)
    assert not result.added
    assert not result.deleted
