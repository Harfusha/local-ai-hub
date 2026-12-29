from __future__ import annotations

from contextlib import closing
import json
import re
import sqlite3

import pytest

from local_ai_hub import rag_retrieval
from local_ai_hub.project_config import resolve_project_context
from local_ai_hub.rag import RAGStore


class _FakeEmbedding:
    def __init__(self):
        self.calls = []

    def embed(self, texts, **_kwargs):
        self.calls.append(list(texts))
        return {
            "success": True, "embedding_space_id": "fixture-graph-space",
            "space_id": "fixture-graph-space", "model": "fixture-model",
            "backend": "fixture-backend", "device": "cpu", "model_digest": "a" * 64,
            "embeddings": [[1.0, 0.0, 0.0] for _ in texts],
        }


def _words(text):
    return list(set(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{3,}\b", text[:1000])))[:15]


def _setup(tmp_path, monkeypatch, count):
    root, state = tmp_path / "repo", tmp_path / "state"
    root.mkdir()
    state.mkdir()
    paths = []
    for i in range(count):
        path = root / f"module-{i}.md"
        path.write_text(
            "commonword " + " ".join(f"module{i}_entity{j:02}" for j in range(20)) + "\n",
            encoding="utf-8",
        )
        paths.append(path.name)
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _cfg, *, operation, language=None, **_kwargs: {
            "operation": operation, "language": language, "model": "fixture-model",
            "backend": "fixture-backend", "device": "cpu", "model_digest": "a" * 64,
        },
    )
    embedding = _FakeEmbedding()
    store = RAGStore(
        {"server": {"state_dir": str(state)},
         "models": {"embedding": "fixture-model", "embedding_dimension": 3},
         "rag": {"extensions": [".md"], "dedup_near_duplicates": False,
                 "chunk_chars": 4096, "chunk_overlap_chars": 0}},
        services=embedding,
    )
    workspace = store.workspace_id(str(root))
    result = store.index_paths_step(
        str(root), workspace=workspace, paths=paths, document_languages={p: "en" for p in paths},
    )
    assert result["success"] and set(result["processed_paths"]) == set(paths)
    repository_id = resolve_project_context(root, state).coordination_id
    store.require_workspace_root(workspace=workspace, root=str(root))
    assert store._get_workspace_repository_id(workspace) == repository_id
    with closing(store._connect()) as con:
        texts = dict(con.execute("SELECT path,text FROM chunks WHERE workspace=?", (workspace,)))
    assert set(texts) == set(paths) and all(len(_words(text)) == 15 for text in texts.values())

    db = state / "agent_state.sqlite"
    with closing(sqlite3.connect(db)) as con, con:
        con.executescript("""
            CREATE TABLE agent_entity_relations (
                relation_id TEXT PRIMARY KEY, source_entity TEXT NOT NULL, relation TEXT NOT NULL,
                target_entity TEXT NOT NULL, weight REAL NOT NULL, metadata TEXT NOT NULL,
                created_at REAL NOT NULL, updated_at REAL NOT NULL,
                repository_id TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX idx_entity_rel_source ON agent_entity_relations(source_entity);
            CREATE INDEX idx_entity_rel_target ON agent_entity_relations(target_entity);
            CREATE INDEX idx_entity_rel_type ON agent_entity_relations(relation);
        """)

    # Every candidate word has forbidden rows. The metadata, not the
    # denormalized repository_id field or the lexical match, grants access.
    # This includes global-looking retired tenant and invalid metadata.
    invalid = [
        {"scope": "repository", "provenance": {"repository_id": "another-repository"}},
        {"scope": "global", "tenant": "retired"},
        {"scope": "global", "provenance": {"tenant_key": "retired"}},
        {},
        "{invalid json",
    ]
    all_words = set(w for text in texts.values() for w in _words(text))
    with closing(sqlite3.connect(db)) as con, con:
        rows = [
            (f"forbidden-{word}-{i}", word, "forbidden", f"hidden-{i}", 1.0,
             json.dumps(meta) if isinstance(meta, dict) else meta, 1.0, 1.0, repository_id)
            for word in sorted(all_words) for i, meta in enumerate(invalid)
        ]
        con.executemany("INSERT INTO agent_entity_relations VALUES(?,?,?,?,?,?,?,?,?)", rows)

    def authorized(word, target, *, global_scope=False, key=None):
        metadata = (
            {"scope": "global"} if global_scope
            else {"scope": "repository", "provenance": {"repository_id": repository_id}}
        )
        with closing(sqlite3.connect(db)) as con, con:
            con.execute(
                "INSERT INTO agent_entity_relations VALUES(?,?,?,?,?,?,?,?,?)",
                (key or f"valid-{word}-{target}", word, "defines", target, 1.0,
                 json.dumps(metadata), 1.0, 1.0, repository_id),
            )

    return store, workspace, repository_id, db, texts, all_words, authorized, embedding


# The literal previous per-word read and traversal are the result oracle. This
# is intentionally independent of the product's new early-stop decision.
_LEGACY_QUERY = """
    SELECT source_entity, relation, target_entity, weight
    FROM agent_entity_relations
    WHERE (source_entity = ? OR target_entity = ?)
      AND CASE WHEN json_valid(metadata) THEN
        CASE
          WHEN json_type(metadata, '$.tenant') IS NOT NULL
            OR json_type(metadata, '$.tenant_key') IS NOT NULL
            OR json_type(metadata, '$.provenance.tenant') IS NOT NULL
            OR json_type(metadata, '$.provenance.tenant_key') IS NOT NULL
          THEN 0
          WHEN json_extract(metadata, '$.scope') = 'global' THEN 1
          WHEN json_extract(metadata, '$.scope') = 'repository'
            AND json_extract(metadata, '$.provenance.repository_id') = ?
          THEN 1
          ELSE 0
        END
        ELSE 0 END = 1
    LIMIT 5
"""


def _legacy_prefix(db, repository_id, text):
    with closing(sqlite3.connect(db)) as con:
        rows = [
            (word, con.execute(_LEGACY_QUERY, (word, word, repository_id)).fetchall())
            for word in _words(text)
        ]
    full = []
    necessary = []
    for word, matches in rows:
        if len(full) < 5:
            necessary.append((word, len(matches)))
        for row in matches:
            full.append({"source": row[0], "relation": row[1], "target": row[2], "weight": float(row[3])})
    return full[:5], necessary


def _search(store, workspace, count, monkeypatch):
    queries = []
    fetched = []
    original = rag_retrieval.connect_sqlite

    def traced(path, *args, **kwargs):
        con = original(path, *args, **kwargs)
        def record(sql):
            if "FROM agent_entity_relations" in sql:
                match = re.search(r"source_entity = '([^']+)' OR target_entity = '([^']+)'", sql)
                assert match and match.group(1) == match.group(2)
                queries.append(match.group(1))
        con.set_trace_callback(record)
        def row_factory(cur, row):
            if cur.description[0][0] == "source_entity":
                fetched.append(row)
            return row
        con.row_factory = row_factory
        return con

    monkeypatch.setattr(rag_retrieval, "connect_sqlite", traced)
    result = store.search("commonword", workspace=workspace, top_k=count, use_reranker=False, language="en")
    assert result["success"] is True and len(result["results"]) == count
    return result, queries, fetched


def _assert_exact_prefix(result, queries, fetched, db, repository_id):
    expected_word_sequence = []
    expected_fetched = 0
    for row in result["results"]:
        expected, necessary = _legacy_prefix(db, repository_id, row["text"])
        assert json.dumps(row.get("graph_relations", []), ensure_ascii=False) == json.dumps(expected, ensure_ascii=False)
        expected_word_sequence.extend(word for word, _ in necessary)
        expected_fetched += sum(n for _, n in necessary)
    assert queries == expected_word_sequence
    assert len(fetched) == expected_fetched
    assert all(row[1] == "defines" for row in fetched)


def test_rich_graphrag_queries_only_the_returned_five_relation_prefix(tmp_path, monkeypatch):
    store, ws, repository_id, db, _texts, words, authorized, embedding = _setup(tmp_path, monkeypatch, 8)
    for word in sorted(words):
        for j in range(5):
            authorized(word, f"{word}-result{j}", global_scope=j % 2 == 0)
    embedding.calls.clear()
    result, queries, fetched = _search(store, ws, 8, monkeypatch)
    assert result["graphrag_enriched"] is True
    assert embedding.calls == [["commonword"]]
    _assert_exact_prefix(result, queries, fetched, db, repository_id)
    assert len(queries) == 8 and len(fetched) == 40
    assert all(len(row["graph_relations"]) == 5 for row in result["results"])


def test_prefix_across_words_preserves_duplicates_order_and_the_existing_query_limit(tmp_path, monkeypatch):
    store, ws, repository_id, db, texts, _words_set, authorized, _embedding = _setup(tmp_path, monkeypatch, 1)
    first, second, third, *later = _words(next(iter(texts.values())))
    # The same authorized relation matches both words. Existing GraphRAG
    # preserves those duplicates and only takes the first five rows overall.
    authorized(first, second, key="shared-pair")
    authorized(first, "first-result")
    authorized(second, "second-result", global_scope=True)
    for word in [third, *later]:
        for j in range(5):
            authorized(word, f"{word}-result{j}")
    result, queries, fetched = _search(store, ws, 1, monkeypatch)
    _assert_exact_prefix(result, queries, fetched, db, repository_id)
    assert queries == [first, second, third]
    assert len(fetched) == 9
    relations = result["results"][0]["graph_relations"]
    assert sum(row["source"] == first and row["target"] == second for row in relations) == 2


@pytest.mark.parametrize("authorized_count", [0, 2])
def test_sparse_or_foreign_only_graph_checks_every_original_word(tmp_path, monkeypatch, authorized_count):
    store, ws, repository_id, db, texts, _words_set, authorized, _embedding = _setup(tmp_path, monkeypatch, 1)
    words = _words(next(iter(texts.values())))
    for j in range(authorized_count):
        authorized(words[-1], f"sparse-result{j}", global_scope=j % 2 == 0)
    result, queries, fetched = _search(store, ws, 1, monkeypatch)
    _assert_exact_prefix(result, queries, fetched, db, repository_id)
    assert queries == words and len(queries) == 15
    assert len(fetched) == authorized_count
    assert result["graphrag_enriched"] is bool(authorized_count)
    assert len(result["results"][0].get("graph_relations", [])) == authorized_count
