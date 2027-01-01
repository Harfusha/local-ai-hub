"""Virtual RAG step proving single authoritative ingestion-cache lookup."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from local_ai_hub import preprocess as services_module
from local_ai_hub import preprocess_ingest
from local_ai_hub.preprocess_ingest import SinglePassIngestCache
from local_ai_hub.preprocess_rag import PreprocessRAGMixin
from local_ai_hub.rag import RAGStore


class RAGIngestSingleLookupTests(unittest.TestCase):
    def test_exact_lookup_preserves_priority_and_fences_changed_cache(self):
        root, other_root = "/synthetic-project", "/other-project"
        texts = {
            "direct.py": "direct text", "donor.py": "shared text",
            "warm.py": "warm text", "empty.py": "",
            "wrong-root.py": "other project", "wrong-hash.py": "current text",
            "missing.py": "no cached source", "arrival.py": "newly cached",
            "evicted.py": "previously cached", "mismatch.py": "correct source",
        }
        hashes = {p: hashlib.sha256(text.encode()).hexdigest() for p, text in texts.items()}
        old_text = "old source"
        old_hash = hashlib.sha256(old_text.encode()).hexdigest()
        paths = list(texts)
        rows = [{"path": p, "content_hash": hashes[p]} for p in paths]
        reads, probes, resolutions, publications, key_calls, transactions = [], [], [], [], [], []

        class VirtualPath:
            def __init__(self, path):
                self.path = str(path)

            def resolve(self):
                resolutions.append(self.path)
                return self

            def __str__(self):
                return self.path

        class Cache(SinglePassIngestCache):
            def _key(self, path, root=None, content_hash=None):
                key_calls.append((path, root, content_hash))
                return super()._key(path, root, content_hash)

            def has(self, path, *, root, content_hash):
                probes.append((path, root, content_hash))
                value = super().has(path, root=root, content_hash=content_hash)
                if path == "arrival.py" and not value:
                    # An ordinary writer finishes after the preliminary check.
                    self.put(path, texts[path], content_hash, root=root, parse_ast=False)
                return value

            def get(self, path, *, root, content_hash):
                reads.append((path, root, content_hash))
                if path == "arrival.py":
                    self.put(path, texts[path], content_hash, root=root, parse_ast=False)
                if path == "evicted.py":
                    self.invalidate(path, root=root, content_hash=content_hash)
                if path == "mismatch.py":
                    return SimpleNamespace(content_hash=old_hash, text=old_text)
                return super().get(path, root=root, content_hash=content_hash)

        class Connection:
            def execute(self, sql, args=()):
                if sql == "BEGIN IMMEDIATE":
                    transactions.append("begin")
                    return SimpleNamespace()
                if "SELECT path,content_hash FROM file_refs" in sql:
                    assert args == (root, 32)
                    return SimpleNamespace(fetchall=lambda: rows)
                if "sqlite_master" in sql:
                    return SimpleNamespace(fetchall=lambda: [("source_index",)])
                if "SELECT path,content_hash,text FROM source_index" in sql:
                    assert args == (root, *paths)
                    return SimpleNamespace(fetchall=lambda: [
                        {"path": "direct.py", "content_hash": hashes["direct.py"], "text": texts["direct.py"]},
                        {"path": "wrong-hash.py", "content_hash": old_hash, "text": old_text},
                    ])
                if "WITH requested(content_hash)" in sql:
                    assert hashes["direct.py"] not in args and hashes["donor.py"] in args
                    return [(hashes["donor.py"], texts["donor.py"])]
                raise AssertionError(sql)

            def executemany(self, sql, values):
                assert "UPDATE file_refs SET rag_hash=" in sql
                values = list(values)
                for digest, _, received_root, path, expected in values:
                    assert received_root == root and digest == expected == hashes[path]
                publications.extend(row[3] for row in values)
                return SimpleNamespace(rowcount=len(values))

            def commit(self):
                transactions.append("commit")

            def close(self):
                pass

        with (
            patch.object(preprocess_ingest, "Path", VirtualPath),
            patch.object(services_module, "checked_relative_source", return_value="inside_regular_file"),
        ):
            cache = Cache()
            for path in ("direct.py", "donor.py", "warm.py", "empty.py", "evicted.py", "mismatch.py"):
                cache.put(path, texts[path], hashes[path], root=root, parse_ast=False)
            cache.put("wrong-root.py", texts["wrong-root.py"], hashes["wrong-root.py"], root=other_root, parse_ast=False)
            cache.put("wrong-hash.py", old_text, old_hash, root=root, parse_ast=False)
            resolutions.clear()
            key_calls.clear()

            rag = Mock(spec=RAGStore)
            self.assertIsInstance(rag, RAGStore)
            rag.index_paths_step.return_value = {
                "success": True, "processed_paths": paths,
                "processed_source_sha256": hashes, "inventory_stale_paths": [],
            }
            worker = SimpleNamespace(
                rag=rag, ingest_cache=cache, deterministic=None,
                cfg={"rag_files_per_step": 32},
                _yield=lambda: False, _db_lock=threading.RLock(),
                _stats_lock=threading.RLock(), _stats=defaultdict(int),
                _audit_rag_sync_batch=lambda *_args: False,
                _learned_priority_paths=lambda _root: (),
                _rag_reindex_paths=lambda *_args, **_kwargs: [],
                _connect=Connection, _record_progress=Mock(),
            )
            self.assertTrue(PreprocessRAGMixin._step_rag(worker, {"root": root, "workspace": "fixture"}))

        rag.index_paths_step.assert_called_once_with(
            root, workspace="fixture", paths=paths, should_yield=worker._yield,
            content_overrides={p: texts[p] for p in ("direct.py", "donor.py", "warm.py", "empty.py", "arrival.py")},
            expected_source_sha256=hashes,
        )
        self.assertEqual(probes, [])
        self.assertEqual(key_calls.count(("warm.py", root, hashes["warm.py"])), 1)
        self.assertEqual(key_calls.count(("empty.py", root, hashes["empty.py"])), 1)
        self.assertEqual(reads, [(p, root, hashes[p]) for p in paths[2:]])
        self.assertEqual(transactions, ["begin", "commit"])
        self.assertEqual(sorted(publications), sorted(paths))
        worker._record_progress.assert_called_once_with(root, len(paths))
