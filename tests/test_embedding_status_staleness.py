"""A last-known embedding route is not current model residency."""

from copy import deepcopy
import unittest

from local_ai_hub.app_status import _mark_stale_activity


def embedding_snapshot(*, structural=False):
    row = {
        "enabled": True,
        "model": "BAAI/bge-small-en-v1.5",
        "backend": "sentence-transformers",
        "device": "cuda:0",
        "loaded": True,
        "active_backend": "sentence-transformers",
        "active_device": "cuda:0",
        "cache": {"hits": 7},
        "computed_runtime": 9,
    }
    if structural:
        row.update(
            structural_e5={
                "selected": True, "model": "intfloat/e5-small-v2",
                "loaded": True, "active_backend": "openvino", "active_device": "NPU",
            },
            managed_embedding_route="structural_e5", active_embedding_route="structural_e5",
        )
    return row


class EmbeddingStatusStalenessTests(unittest.TestCase):
    def assert_unknown(self, row):
        self.assertIsNone(row["loaded"])
        self.assertIsNone(row["active_backend"])
        self.assertIsNone(row["active_device"])
        self.assertIs(row["status_available"], False)
        self.assertIs(row["stale"], True)

    def test_expired_cached_route_is_unknown_without_mutating_previous_probe(self):
        for structural in (False, True):
            with self.subTest(structural=structural):
                observed = embedding_snapshot(structural=structural)
                before = deepcopy(observed)
                snapshot = {"snapshot_stale": True, "hub_online": True,
                            "gpu_admission_state": "available",
                            "models": {"embedding": "nomic-ai/nomic-embed-text-v2-moe"},
                            "dependency_status": {"embeddings": {"degraded": False}},
                            "embeddings": observed}
                _mark_stale_activity(snapshot)
                self.assert_unknown(snapshot["embeddings"])
                self.assertEqual(snapshot["embeddings"]["model"], before["model"])
                self.assertEqual(snapshot["models"]["embedding"], "nomic-ai/nomic-embed-text-v2-moe")
                self.assertEqual(snapshot["embeddings"]["cache"], before["cache"])
                self.assertEqual(snapshot["embeddings"]["computed_runtime"], before["computed_runtime"])
                self.assertEqual(snapshot["gpu_admission_state"], "unknown")
                if structural:
                    row = snapshot["embeddings"]
                    self.assertIsNone(row["managed_embedding_route"])
                    self.assertIsNone(row["active_embedding_route"])
                    self.assert_unknown(row["structural_e5"])
                    self.assertIsNone(row["structural_e5"]["selected"])
                self.assertEqual(observed, before)
                self.assertIsNot(snapshot["embeddings"], observed)

    def test_fresh_loaded_unloaded_and_uncertain_nomic_remain_exact(self):
        loaded = embedding_snapshot(structural=True)
        unloaded = {"model": "nomic-ai/nomic-embed-text-v2-moe", "backend": "llama_cpp",
                    "device": "cpu", "loaded": False, "active_backend": None, "active_device": None}
        registered = {**unloaded, "loaded": None, "status_available": False,
                      "reason": "nomic_owned_session_registered"}
        uncertain = {**registered, "reason": "nomic_owner_cleanup_unconfirmed", "outcome_unknown": True}
        for row in (loaded, unloaded, registered, uncertain, {}):
            with self.subTest(row=row):
                before = deepcopy(row)
                snapshot = {"snapshot_stale": False, "snapshot_cached": True, "hub_online": True,
                            "dependency_status": {"embeddings": {"degraded": False}},
                            "embeddings": row}
                _mark_stale_activity(snapshot)
                self.assertEqual(snapshot["embeddings"], before)
                self.assertIs(snapshot["embeddings"], row)
        snapshot = {"snapshot_stale": True, "embeddings": uncertain}
        _mark_stale_activity(snapshot)
        self.assert_unknown(snapshot["embeddings"])
        self.assertEqual(snapshot["embeddings"]["reason"], uncertain["reason"])
        self.assertIs(snapshot["embeddings"]["outcome_unknown"], True)

    def test_stale_dependency_or_offline_is_unknown_and_empty_is_not_invented(self):
        cases = [
            {"hub_online": False},
            {"dependency_status": {"embeddings": {"degraded": True}}},
            {"dependency_status": {"embeddings": {"stale": True}}},
            {"success": False},
            {"complete": False},
            {"status_read_complete": False},
            {"status_available": False},
            {"incomplete": True},
            {"degraded": True},
            {"outcome_unknown": True},
        ]
        for flags in cases:
            with self.subTest(flags=flags):
                snapshot = {**flags, "embeddings": embedding_snapshot()}
                _mark_stale_activity(snapshot)
                self.assert_unknown(snapshot["embeddings"])
        for flag in ("stale", "degraded"):
            snapshot = {"embeddings": {**embedding_snapshot(), flag: True}}
            _mark_stale_activity(snapshot)
            self.assert_unknown(snapshot["embeddings"])
        snapshot = {"snapshot_stale": True, "dependency_status": {"embeddings": {"degraded": True}},
                    "embeddings": {}}
        _mark_stale_activity(snapshot)
        self.assertEqual(snapshot["embeddings"], {})
        missing = {"snapshot_stale": True}
        _mark_stale_activity(missing)
        self.assertNotIn("embeddings", missing)


if __name__ == "__main__":
    unittest.main()
