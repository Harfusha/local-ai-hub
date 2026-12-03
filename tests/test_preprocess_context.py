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
