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
        "src/main.py": "from storage import A\nfrom storage import B\nfrom storage import C\n"
                       "from . import sibling\nimport config\nimport contracts\nimport main",
        "src/caller_a.py": "from main import A\nfrom main import B\nfrom main import C",
        "src/caller_b.py": "from main import D",
        "src/caller_c.py": "from main import E",
    }
    hashes = {}
    for path, text in sources.items():
        digest = hashlib.sha256(text.encode()).hexdigest()
        hashes[path] = digest
        facts.execute("INSERT INTO files VALUES('root', ?, ?)", (path, digest))
        cards.execute("INSERT INTO file_refs VALUES('root', ?, ?, NULL, 0)", (path, digest))
        rows = parser._extract_python_ast(text)
        facts.executemany("INSERT INTO facts VALUES('root', ?, ?, ?, ?)",
                          [(path, row["kind"], row["value"], row["line"]) for row in rows])
    facts.execute("INSERT INTO facts VALUES('other', 'src/main.py', 'import', 'foreign', 1)")
    for name in ("storage", "config", "contracts"):
        path = f"src/{name}.py"
        digest = hashlib.sha256(name.encode()).hexdigest()
        data = {"purpose": f"{name} summary", "symbols": [name],
                "epistemic_class": "llm_draft"}
        cards.execute("INSERT INTO content_cards VALUES(?, ?, 'model', ?)",
                      (name, digest, json.dumps(data)))
        cards.execute("INSERT INTO file_refs VALUES('root', ?, ?, ?, 0)", (path, digest, name))
        facts.execute("INSERT INTO files VALUES('root', ?, ?)", (path, digest))
    return cards, facts, hashes["src/main.py"]


def test_split_neighborhood_uses_distinct_indexed_imports_and_callers():
    from contextlib import closing

    cards, facts, digest = _split_neighborhood_fixture()
    with closing(cards), closing(facts):
        assert find_file_neighbors(cards, "root", "src/main.py") == []
        neighbors = find_file_neighbors(cards, "root", "src/main.py",
                                        facts_con=facts, expected_content_hash=digest)
        assert [row.rel_path for row in neighbors] == [
            "storage", "config", "contracts", "src/caller_a.py", "src/caller_b.py", "src/caller_c.py",
        ]
        section = format_neighborhood_prompt_section(neighbors)
        assert section.count("Imports 'storage'") == 1
        assert section.count("caller_a.py") == 1
        assert "foreign" not in section and "Imports ''" not in section
        assert "storage summary (exports: storage) [epistemic_class=llm_draft]" in section


def test_split_neighborhood_omits_stale_target_caller_and_card():
    from contextlib import closing

    cards, facts, digest = _split_neighborhood_fixture()
    with closing(cards), closing(facts):
        assert find_file_neighbors(cards, "root", "src/main.py",
                                   facts_con=facts, expected_content_hash="wrong") == []
        assert find_file_neighbors(cards, "root", "src/main.py", facts_con=facts) == []
        cards.execute("UPDATE file_refs SET content_hash='changed' WHERE root='root' AND path='src/caller_a.py'")
        cards.execute("UPDATE file_refs SET needs_hash=1 WHERE root='root' AND path='src/config.py'")
        neighbors = find_file_neighbors(cards, "root", "src/main.py",
                                        facts_con=facts, expected_content_hash=digest)
        assert [row.rel_path for row in neighbors] == [
            "storage", "config", "contracts", "src/caller_b.py", "src/caller_c.py",
        ]
        config = next(row for row in neighbors if row.rel_path == "config")
        assert config.purpose == "Module config" and config.key_symbols == ()


def test_split_neighborhood_does_not_choose_ambiguous_stem_card():
    from contextlib import closing

    cards, facts, digest = _split_neighborhood_fixture()
    with closing(cards), closing(facts):
        cards.execute("INSERT INTO content_cards VALUES('other-storage', 'other-digest', 'model', ?)",
                      (json.dumps({"purpose": "unrelated storage summary", "epistemic_class": "llm_draft"}),))
        cards.execute("INSERT INTO file_refs VALUES('root', 'pkg/storage.py', 'other-digest', 'other-storage', 0)")
        facts.execute("INSERT INTO files VALUES('root', 'pkg/storage.py', 'other-digest')")
        neighbors = find_file_neighbors(cards, "root", "src/main.py",
                                        facts_con=facts, expected_content_hash=digest)
        storage = next(row for row in neighbors if row.rel_path == "storage")
        assert storage.purpose == "Module storage" and storage.key_symbols == ()
        assert "storage summary" not in format_neighborhood_prompt_section(neighbors)
