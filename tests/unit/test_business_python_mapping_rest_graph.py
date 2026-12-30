"""Virtual indexed-source regression for Python mapping-rest bindings."""

from __future__ import annotations

import hashlib
import io
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub import business_logic_python_graph as graph
from local_ai_hub.preprocess_card_store import path_file_card_key
from local_ai_hub.http_routes_post import attach_project_business_logic_draft


class MappingRestGraphTests(unittest.TestCase):
    def test_module_local_and_nested_rest_capture_are_not_imported_calls(self):
        root = "/synthetic-project"
        sources = {
            "helper.py": "def get(key):\n    return key\n",
            "orders.py": (
                "import helper as extras\n"
                "import helper as nested_alias\n"
                "import helper as outer\n"
                "match {}:\n"
                "    case {**outer}: pass\n"
                "def module_shadowed():\n"
                "    return outer.get('x')\n"
                "def local_shadowed(payload):\n"
                "    match payload:\n"
                "        case {**extras}:\n"
                "            return extras.get('x')\n"
                "def nested_shadowed(payload):\n"
                "    match payload:\n"
                "        case {'nested': {**nested_alias}}:\n"
                "            return nested_alias.get('x')\n"
                "def existing_capture(payload):\n"
                "    match payload:\n"
                "        case {'nested': extras}:\n"
                "            return extras.get('x')\n"
                "def normal():\n"
                "    return extras.get('x')\n"
                "def unrelated_rest(payload):\n"
                "    match payload:\n"
                "        case {'nested': {**other}}:\n"
                "            return extras.get('x')\n"
                "def nested_and_capture(payload):\n"
                "    match payload:\n"
                "        case {'nested': extras, **other}:\n"
                "            return extras.get('x')\n"
            ),
        }

        class Source:
            def __init__(self, value):
                self.raw = value.encode("utf-8")
                self.stamp = SimpleNamespace(st_size=len(self.raw))

            def stat(self):
                return self.stamp

            def open(self, mode):
                assert mode == "rb"
                return io.BytesIO(self.raw)

        files = {path: Source(value) for path, value in sources.items()}
        rows = []
        for path, source in sorted(files.items()):
            digest = hashlib.sha256(source.raw).hexdigest()
            rows.append({"path": path, "content_hash": digest, "model": "deterministic",
                         "card_key": path_file_card_key(digest, "deterministic", root, path)})

        class Connection:
            def execute(self, sql, args):
                assert args == (root,)
                if "FROM projects" in sql:
                    return SimpleNamespace(fetchone=lambda: (1,))
                assert "FROM file_refs" in sql
                return SimpleNamespace(fetchall=lambda: rows)

        def resolve(requested_root, path, *, strict):
            assert requested_root == root and strict is True
            return files[path]

        checked = []

        def recheck(requested_root, stamps, deadline):
            assert requested_root == root and time.monotonic() < deadline
            for path, source, stamp, digest in stamps:
                assert source is files[path] and stamp is source.stamp
                assert hashlib.sha256(source.raw).hexdigest() == digest
                checked.append(path)
            return None

        # Substitute only physical source/recheck and database readers. The
        # real graph parser, path/card identity checks and citation logic run.
        with (
            patch.object(graph, "_evidence_path_under_root", resolve),
            patch.object(graph, "graph_source_error", recheck),
        ):
            result = graph.project_python_graph(Connection(), root, deadline=time.monotonic() + 5)
        self.assertEqual(checked, sorted(sources))
        self.assertEqual(result["status"], "available")
        self.assertEqual(result["unparsed_files"], 0)
        self.assertEqual(result["scanned_files"], 2)
        self.assertEqual(
            [row["source_entity"] for row in result["relationships"]],
            ["orders.py:normal", "orders.py:unrelated_rest"],
        )
        self.assertTrue(all(row["target_entity"] == "helper.py:get" for row in result["relationships"]))
        evidence_ids = {row["id"] for row in result["evidence"]}
        for row in result["relationships"]:
            self.assertTrue(set(row["evidence_ids"]) <= evidence_ids)
            self.assertTrue(row["source_candidate"])

        # Revision is opaque at the existing graph cursor boundary. A v1
        # cursor over these same bytes must restart rather than skip a row.
        legacy = hashlib.sha256(json.dumps(
            ["python-graph-v1", [(row["path"], row["content_hash"]) for row in rows]],
            separators=(",", ":"),
        ).encode()).hexdigest()
        self.assertNotEqual(result["revision"], legacy)

        class Preprocessor:
            def project_business_logic_python_graph(self, requested_root):
                assert requested_root == root
                return result

        def page(query):
            return attach_project_business_logic_draft(
                root, query, {"success": True, "query_mode": "business_logic_overview"},
                Preprocessor(), limit=1,
            )["business_logic_draft"]

        first = page("business logic python calls")
        second = page(first["next_query"])
        self.assertEqual(first["claim_page"]["revision"], result["revision"])
        self.assertEqual(second["relationships"][0]["source_entity"], "orders.py:unrelated_rest")
        self.assertEqual(second["claim_page"]["revision"], result["revision"])
        self.assertEqual(page("business logic python calls"), first)
        self.assertEqual(page(f"business logic python calls page 1 {legacy}"), {
            "status": "catalog_changed", "restart_query": "business logic python calls",
        })
