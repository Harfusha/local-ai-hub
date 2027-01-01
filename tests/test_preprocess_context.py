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
