"""Seed isolated index tests through the compact relation writer."""

import hashlib
import json
import re

from local_ai_hub.code_index_compact_graph import CompactCodeGraph


class RelationFixtureConnection:
    def __init__(self, connection):
        self.connection = connection
        self.graph = CompactCodeGraph(connection)

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def __enter__(self):
        self.connection.__enter__()
        return self

    def __exit__(self, *args):
        return self.connection.__exit__(*args)

    def _insert(self, match, rows):
        relation, columns = match.groups()
        grouped = {}
        for row in rows:
            values = dict(zip((column.strip() for column in columns.split(",")), row, strict=True))
            key = values["root"], values["path"]
            if key not in grouped:
                refs, edges = self.graph.file_relations(*key) or ([], [])
                grouped[key] = refs, edges
            refs, edges = grouped[key]
            if relation == "refs":
                refs.append(tuple(values[name] for name in ("name", "line", "kind")))
            else:
                src, dst = values["src"], values["dst"]
                edges.append((src, dst, values.get("src_name", src.rsplit("/", 1)[-1]),
                              values.get("dst_name", dst.rsplit("/", 1)[-1]), values["kind"], values["line"]))
        for (root, path), (refs, edges) in grouped.items():
            identity = hashlib.sha256(json.dumps([root, path, refs, edges], ensure_ascii=False).encode()).hexdigest()
            self.graph.put_file(root, path, identity, "fixture-v1", "fixture", refs, edges)
        return self.connection.execute("SELECT 1 WHERE 0")

    def execute(self, sql, parameters=()):
        if sql.strip() == "UPDATE edges SET dst=? WHERE root=? AND path=? AND kind=? AND dst_name=?":
            dst, root, path, kind, name = parameters
            refs, edges = self.graph.file_relations(root, path) or ([], [])
            edges = [(src, dst if edge_kind == kind and dst_name == name else target,
                      src_name, dst_name, edge_kind, line)
                     for src, target, src_name, dst_name, edge_kind, line in edges]
            identity = hashlib.sha256(json.dumps([root, path, refs, edges], ensure_ascii=False).encode()).hexdigest()
            self.graph.put_file(root, path, identity, "fixture-v1", "fixture", refs, edges)
            return self.connection.execute("SELECT 1 WHERE 0")
        match = re.match(r"\s*INSERT INTO (refs|edges)\s*\(([^)]+)\)", sql, re.IGNORECASE)
        return self._insert(match, [parameters]) if match else self.connection.execute(sql, parameters)

    def executemany(self, sql, parameters):
        match = re.match(r"\s*INSERT INTO (refs|edges)\s*\(([^)]+)\)", sql, re.IGNORECASE)
        return self._insert(match, parameters) if match else self.connection.executemany(sql, parameters)
