"""Tests for cross-file architectural neighborhood context formatting."""

import json
import sqlite3

from src.local_ai_hub.preprocess_context import (
    NeighborSummary,
    format_neighborhood_prompt_section,
    find_file_neighbors,
)
from src.local_ai_hub.preprocess_card_store import path_file_card_key


def test_format_neighborhood_prompt_section():
    neighbors = [
        NeighborSummary(
            rel_path="storage/db.py",
            relation="imports",
            purpose="Connection pool and transaction manager",
            key_symbols=("Pool", "connect"),
            epistemic_class="deterministic_fact",
        ),
        NeighborSummary(
            rel_path="api/server.py",
            relation="imported_by",
            purpose="Upstream HTTP gateway",
            key_symbols=(),
            epistemic_class="source_verified_fact",
        ),
    ]

    section = format_neighborhood_prompt_section(neighbors)
    assert "ARCHITECTURAL NEIGHBORHOOD CONTEXT:" in section
    assert "Imports 'storage/db.py': Connection pool and transaction manager" in section
    assert "(exports: Pool, connect)" in section
    assert "Imported by upstream caller 'api/server.py'" in section
    assert "epistemic_class=deterministic_fact" in section
    assert "Only deterministic_fact and source_verified_fact are verified" in section


def test_format_empty_neighborhood():
    assert format_neighborhood_prompt_section([]) == ""


def test_find_file_neighbors_preserves_draft_class_in_prompt():
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE facts(root TEXT, path TEXT, kind TEXT, value TEXT);
        CREATE TABLE content_cards(card_key TEXT, content_hash TEXT, model TEXT, card_json TEXT);
        CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, card_key TEXT);
    """)
    con.execute("INSERT INTO facts VALUES('root', 'main.py', 'import', 'storage')")
    con.execute("INSERT INTO content_cards VALUES(?, ?, ?, ?)", (
        "card", "source-hash", "model", json.dumps({"purpose": "model claim", "symbols": ["Pool"], "epistemic_class": "llm_draft"}),
    ))
    con.execute("INSERT INTO file_refs VALUES('root', 'src/storage.py', 'source-hash', 'card')")

    neighbors = find_file_neighbors(con, "root", "main.py")
    section = format_neighborhood_prompt_section(neighbors)
    assert neighbors[0].epistemic_class == "llm_draft"
    assert "model claim" in section
    assert "epistemic_class=llm_draft" in section
    con.close()


def test_find_file_neighbors_skips_path_mismatched_deterministic_card():
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE facts(root TEXT, path TEXT, kind TEXT, value TEXT);
        CREATE TABLE content_cards(card_key TEXT, content_hash TEXT, model TEXT, card_json TEXT);
        CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, card_key TEXT);
    """)
    con.execute("INSERT INTO facts VALUES('root', 'main.py', 'import', 'storage')")
    content_hash = "source-hash"
    stale_key = path_file_card_key(content_hash, "deterministic-stub", "other-root", "src/storage.py")
    con.execute("INSERT INTO content_cards VALUES(?, ?, ?, ?)", (
        stale_key, content_hash, "deterministic-stub",
        json.dumps({"purpose": "wrong path claim", "symbols": ["Wrong"]}),
    ))
    con.execute("INSERT INTO file_refs VALUES('root', 'src/storage.py', ?, ?)", (content_hash, stale_key))

    neighbors = find_file_neighbors(con, "root", "main.py")
    assert neighbors[0].purpose == "Module storage"
    assert neighbors[0].key_symbols == ()
    con.close()


def test_bounded_file_card_hint_keeps_complete_facts_and_marks_omissions():
    from src.local_ai_hub.preprocess_context import bounded_file_card_hint

    short = '{"dependencies":["dep"], "purpose":"small"}'
    assert bounded_file_card_hint(short, 1800) == short
    assert bounded_file_card_hint("not json", 1800) == "none"
    data = {
        "purpose": "oversized purpose " * 300,
        "symbols": [f"symbol_{i}" * 12 for i in range(24)],
        "dependencies": [f"dependency_{i}" * 8 for i in range(32)],
        "business_rules": ["Raise ValueError when no measurement is supplied."],
        "evidence": [{"value": "long evidence", "quote": "č" * 3000}],
        "keywords": ["small keyword"],
    }
    serialized = json.dumps(data, ensure_ascii=False)
    for budget in (800, 1800):
        hint = bounded_file_card_hint(serialized, budget)
        body, marker = hint.split("\n", 1)
        result = json.loads(body)
        assert len(hint) <= budget
        assert "omitted" in marker and "CURRENT SOURCE" in marker
        assert result["dependencies"][0] == data["dependencies"][0]
        assert result["business_rules"] == data["business_rules"]
        for key, value in result.items():
            if isinstance(value, list):
                assert all(item in data[key] for item in value)
            else:
                assert value == data[key]
        assert "purpose" not in result
        assert "evidence" not in result


def test_bounded_hint_retains_parser_literal_returns_not_in_model_prose():
    from src.local_ai_hub.preprocess_ast import (
        extract_ast_symbol_chunks, enrich_card_with_ast_symbols,
    )
    from src.local_ai_hub.preprocess_context import bounded_file_card_hint

    inputs = {
        "budget.py": "def clamp_budget(value, maximum):\n    return min(max(0, value), maximum)\n",
        "budget_bounds.py": "def in_range(value, lower, upper):\n    return lower <= value <= upper\n",
        "budget_sign.py": (
            "def sign(value):\n    if value < 0:\n        return -1\n"
            "    if value > 0:\n        return 1\n    return 0\n"
        ),
    }
    for path, source in inputs.items():
        card = enrich_card_with_ast_symbols({
            "purpose": "Incomplete summary of only the first branch.",
            "business_rules": ["Returns -1 if negative"],
            "evidence": [{"field": "purpose", "value": "Incomplete", "quote": source.strip()}],
            "symbols": [], "dependencies": [], "side_effects": [], "risks": [],
            "tests": [], "keywords": [], "epistemic_class": "llm_draft",
        }, extract_ast_symbol_chunks(path, source))
        serialized = json.dumps(card, ensure_ascii=False)

        assert bounded_file_card_hint(serialized, len(serialized)) == serialized
        if path != "budget_sign.py":
            # Calls/comparisons are not literal returns: do not infer bounds or truth.
            assert "literal_return_sites" not in card["ast_symbol_chunks"][0]
            assert bounded_file_card_hint(serialized, 800) == serialized
            continue
        hint = bounded_file_card_hint(serialized, 800)
        body, omission = hint.split("\n", 1)
        value = json.loads(body)
        assert len(hint) <= 800
        assert "omitted" in omission and "CURRENT SOURCE" in omission
        assert value["purpose"] == card["purpose"]
        assert value["business_rules"] == card["business_rules"]
        assert value["epistemic_class"] == "llm_draft"
        assert value["ast_symbol_chunks"] == card["ast_symbol_chunks"]
        sites = value["ast_symbol_chunks"][0]["literal_return_sites"]
        assert [(site["value"], site["start_line"]) for site in sites] == [(-1, 3), (1, 5), (0, 6)]

        # If the complete typed atom does not fit, omit it instead of clipping
        # return sites or conflating the old summary with current source.
        for cap in (512, 256):
            tight = bounded_file_card_hint(serialized, cap)
            assert len(tight) <= cap
            tight_body, tight_omission = tight.split("\n", 1)
            assert "ast_symbol_chunks" not in json.loads(tight_body)
            assert "CURRENT SOURCE" in tight_omission

        # A malformed literal scalar must not take precedence over normal hint fields.
        card["ast_symbol_chunks"][0]["literal_return_sites"][0]["value"] = "not an int"
        malformed = bounded_file_card_hint(json.dumps(card), 800)
        assert "ast_symbol_chunks" not in json.loads(malformed.split("\n", 1)[0])


def test_bounded_hint_keeps_typed_scalar_kind_and_truncated_site_preview():
    from src.local_ai_hub.preprocess_ast import (
        extract_ast_symbol_chunks, enrich_card_with_ast_symbols,
    )
    from src.local_ai_hub.preprocess_context import bounded_file_card_hint

    source = "def example():\n    return True\n    return None\n" + "".join(
        f"    return {i}\n" for i in range(8)
    )
    card = enrich_card_with_ast_symbols({
        "purpose": "Short draft.", "business_rules": ["A draft rule."],
        "epistemic_class": "llm_draft",
        "evidence": [{"quote": "irrelevant overflow" * 200}],
    }, extract_ast_symbol_chunks("example.py", source))
    hint = bounded_file_card_hint(json.dumps(card), 1800)
    value = json.loads(hint.split("\n", 1)[0])
    assert len(hint) <= 1800
    assert value["ast_symbol_chunks"] == card["ast_symbol_chunks"]
    chunk = value["ast_symbol_chunks"][0]
    assert chunk["literal_return_sites_truncated"] is True
    assert len(chunk["literal_return_sites"]) == 8
    assert chunk["literal_return_sites"][0]["value"] is True
    assert chunk["literal_return_sites"][1]["value"] is None


def test_complete_minor_source_diff_preserves_indentation_and_atomic_changes():
    from src.local_ai_hub.preprocess_context import complete_minor_source_diff

    old = [f"line{i}" for i in range(60)]
    old[15] = "    return None"
    new = [*old]
    new[15] = "        return None"
    assert complete_minor_source_diff(old, new) == "-    return None\n+        return None"
    new[15] = "---literal"
    assert complete_minor_source_diff(old, new) == "-    return None\n+---literal"
    new[15] = "+++literal"
    assert complete_minor_source_diff(old, new) == "-    return None\n++++literal"
    assert complete_minor_source_diff(old, old) is None
    assert complete_minor_source_diff(old, ["different"]) is None
    new[15] = "x" * 1200
    assert complete_minor_source_diff(old, new) is None
    old = [f"line{i}" for i in range(300)]
    new = [*old]
    new[20:42] = [f"other{i}" for i in range(22)]
    assert complete_minor_source_diff(old, new) is None


def _split_neighborhood_fixture():
    import hashlib
    from src.local_ai_hub.deterministic_index import DeterministicIndexMixin

    cards = sqlite3.connect(":memory:")
    facts = sqlite3.connect(":memory:")
    cards.executescript("""
        CREATE TABLE content_cards(card_key TEXT, content_hash TEXT, model TEXT, card_json TEXT);
        CREATE TABLE file_refs(root TEXT, path TEXT, content_hash TEXT, card_key TEXT, needs_hash INTEGER);
    """)
    facts.executescript("""
        CREATE TABLE files(root TEXT, path TEXT, content_hash TEXT);
        CREATE TABLE facts(root TEXT, path TEXT, kind TEXT, value TEXT, line INTEGER);
    """)
    parser = object.__new__(DeterministicIndexMixin)
    sources = {
        "src/alpha/use.py": "from .storage import A\nfrom .storage import B\n"
                           "from .config import Config\nfrom beta.storage import C\n"
                           "from ..outer import O",
        "src/alpha/storage.py": "A = 1\nB = 2",
        "src/alpha/config.py": "Config = 1",
        "src/beta/storage.py": "C = 1",
        "src/outer.py": "O = 1",
    }
    hashes = {}
    for path, text in sources.items():
        digest = hashlib.sha256(text.encode()).hexdigest()
        hashes[path] = digest
        facts.execute("INSERT INTO files VALUES('root', ?, ?)", (path, digest))
        data = {"purpose": f"{path} summary", "symbols": ["load"], "epistemic_class": "llm_draft"}
        cards.execute("INSERT INTO content_cards VALUES(?, ?, 'model', ?)",
                      (path, digest, json.dumps(data)))
        cards.execute("INSERT INTO file_refs VALUES('root', ?, ?, ?, 0)", (path, digest, path))
        rows = parser._extract_python_ast(text)
        facts.executemany("INSERT INTO facts VALUES('root', ?, ?, ?, ?)",
                          [(path, row["kind"], row["value"], row["line"]) for row in rows])
    return cards, facts, hashes, sources


def test_split_neighborhood_uses_only_exact_relative_current_neighbors():
    from contextlib import closing

    cards, facts, hashes, sources = _split_neighborhood_fixture()
    with closing(cards), closing(facts):
        path = "src/alpha/use.py"
        neighbors = find_file_neighbors(cards, "root", path, facts_con=facts,
                                        expected_content_hash=hashes[path], complete_source=sources[path])
        assert [row.rel_path for row in neighbors] == ["src/alpha/storage.py", "src/alpha/config.py"]
        assert all(row.relation == "imports" for row in neighbors)
        section = format_neighborhood_prompt_section(neighbors)
        assert section.count("Imports 'src/alpha/storage.py'") == 1
        assert "src/beta/storage.py" not in section and "src/outer.py" not in section
        assert "summary (exports: load) [epistemic_class=llm_draft]" in section
        wrong = "src/beta/storage.py"
        assert find_file_neighbors(cards, "root", wrong, facts_con=facts,
                                   expected_content_hash=hashes[wrong], complete_source=sources[wrong]) == []


def test_split_neighborhood_omits_stale_target_or_card_and_partial_source():
    from contextlib import closing

    cards, facts, hashes, sources = _split_neighborhood_fixture()
    with closing(cards), closing(facts):
        path = "src/alpha/use.py"
        assert find_file_neighbors(cards, "root", path, facts_con=facts,
                                   expected_content_hash="wrong", complete_source=sources[path]) == []
        assert find_file_neighbors(cards, "root", path, facts_con=facts,
                                   expected_content_hash=hashes[path]) == []
        cards.execute("UPDATE file_refs SET needs_hash=1 WHERE root='root' AND path='src/alpha/config.py'")
        neighbors = find_file_neighbors(cards, "root", path, facts_con=facts,
                                        expected_content_hash=hashes[path], complete_source=sources[path])
        assert [row.rel_path for row in neighbors] == ["src/alpha/storage.py"]


def test_split_neighborhood_omits_ambiguous_file_and_package():
    from contextlib import closing

    cards, facts, hashes, sources = _split_neighborhood_fixture()
    with closing(cards), closing(facts):
        cards.execute("INSERT INTO file_refs VALUES('root', 'src/alpha/storage/__init__.py', 'other-digest', NULL, 0)")
        facts.execute("INSERT INTO files VALUES('root', 'src/alpha/storage/__init__.py', 'other-digest')")
        path = "src/alpha/use.py"
        neighbors = find_file_neighbors(cards, "root", path, facts_con=facts,
                                        expected_content_hash=hashes[path], complete_source=sources[path])
        assert [row.rel_path for row in neighbors] == ["src/alpha/config.py"]
