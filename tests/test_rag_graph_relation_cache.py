from contextlib import closing
import sqlite3

from local_ai_hub.rag_retrieval import _cached_graph_relations


def test_graph_relation_cache_reuses_hits_and_misses_without_crossing_scope():
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.execute(
            "CREATE TABLE agent_entity_relations "
            "(source_entity TEXT, relation TEXT, target_entity TEXT, weight REAL, metadata TEXT)"
        )
        connection.executemany(
            "INSERT INTO agent_entity_relations VALUES (?, ?, ?, ?, ?)",
            [
                ("watcher", "global", "events", 1, '{"scope":"global"}'),
                ("watcher", "local", "index", 2,
                 '{"scope":"repository","provenance":{"repository_id":"one"}}'),
                ("watcher", "private", "secret", 3,
                 '{"scope":"global","tenant":"other"}'),
            ],
        )
        queries = []
        connection.set_trace_callback(queries.append)
        cache = {}
        cursor = connection.cursor()
        first = _cached_graph_relations(cursor, "watcher", "one", cache)
        assert {row[1] for row in first} == {"global", "local"}
        assert _cached_graph_relations(cursor, "watcher", "one", cache) is first
        assert _cached_graph_relations(cursor, "missing", "one", cache) == []
        assert _cached_graph_relations(cursor, "missing", "one", cache) == []
        other = _cached_graph_relations(cursor, "watcher", "two", cache)
        assert {row[1] for row in other} == {"global"}
        assert len(queries) == 3
