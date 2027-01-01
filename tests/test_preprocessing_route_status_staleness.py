"""Expired preprocessing observation is not current runtime readiness."""

from copy import deepcopy
import unittest

from local_ai_hub import app_status


def preprocessing_snapshot():
    return {
        "success": True, "enabled": True, "paused": False,
        "scheduler_background_allowed": True, "cpu_background_allowed": True,
        "activity_snapshot": {"state": "observed", "executing_projects": 2, "reserved_projects": 1},
        "queue_summary": {"registered_projects": 5, "running_slots": 2},
    }


def background_snapshot():
    return {
        "enabled": True, "model": "qwen-preprocessing-fixture",
        "ready": True, "server_online": True, "lease": True,
        "lease_mode": "exclusive_idle", "active": 2,
        "models": [{"name": "qwen-preprocessing-fixture", "backend": "llama_cpp", "device": "cuda:0"}],
        "preprocessing_accelerator": {"preferred": "cuda", "qualified": True, "device": "cuda:0",
                                      "reason": "verified_owned_cuda_device", "fallback": "cpu"},
        "cpu_fallback": {"enabled": True, "route_available": True, "server_online": True,
                         "capacity_reserved": True, "cleanup_unconfirmed": False, "route_error": None},
        "stats": {"completed": 7},
    }


class PreprocessingRouteStatusStalenessTests(unittest.TestCase):
    def assert_unknown_background(self, row):
        self.assertIs(row["stale"], True)
        self.assertIs(row["status_available"], False)
        for key in ("ready", "server_online", "lease", "lease_mode", "active"):
            self.assertIsNone(row[key])
        self.assertEqual(row["models"], [])
        self.assertIs(row["models_available"], False)
        self.assertIsNone(row["preprocessing_accelerator"]["qualified"])
        self.assertIsNone(row["preprocessing_accelerator"]["device"])
        self.assertIs(row["preprocessing_accelerator"]["status_available"], False)
        for key in ("route_available", "server_online", "capacity_reserved"):
            self.assertIsNone(row["cpu_fallback"][key])
        self.assertIs(row["cpu_fallback"]["status_available"], False)

    def test_expired_or_offline_route_is_not_current_and_counts_remain_last_known(self):
        for flags in ({"snapshot_stale": True}, {"hub_online": False}):
            with self.subTest(flags=flags):
                prep, bg = preprocessing_snapshot(), background_snapshot()
                bg["cpu_fallback"]["cleanup_unconfirmed"] = True
                before_prep, before_bg = deepcopy(prep), deepcopy(bg)
                snapshot = {**flags, "preprocessing": prep, "background_gpu": bg}
                app_status._mark_stale_activity(snapshot)
                self.assert_unknown_background(snapshot["background_gpu"])
                self.assertIsNone(snapshot["preprocessing"]["scheduler_background_allowed"])
                self.assertIsNone(snapshot["preprocessing"]["cpu_background_allowed"])
                self.assertEqual(snapshot["preprocessing"]["activity_snapshot"], before_prep["activity_snapshot"])
                self.assertEqual(snapshot["preprocessing"]["queue_summary"], before_prep["queue_summary"])
                row = snapshot["background_gpu"]
                self.assertEqual(row["model"], before_bg["model"])
                self.assertEqual(row["preprocessing_accelerator"]["preferred"], "cuda")
                self.assertEqual(row["preprocessing_accelerator"]["fallback"], "cpu")
                self.assertIs(row["cpu_fallback"]["enabled"], True)
                self.assertIs(row["cpu_fallback"]["cleanup_unconfirmed"], True)
                self.assertEqual(row["stats"], before_bg["stats"])
                self.assertEqual(prep, before_prep)
                self.assertEqual(bg, before_bg)

    def test_degraded_probes_do_not_retire_unrelated_fresh_component(self):
        for dependency in ("preprocessing", "preprocessing.status"):
            for flag in ("degraded", "stale"):
                with self.subTest(dependency=dependency, flag=flag):
                    prep, bg = preprocessing_snapshot(), background_snapshot()
                    snapshot = {"preprocessing": prep, "background_gpu": bg,
                                "dependency_status": {dependency: {flag: True}}}
                    app_status._mark_stale_activity(snapshot)
                    self.assertIsNone(snapshot["preprocessing"]["scheduler_background_allowed"])
                    self.assertIsNone(snapshot["preprocessing"]["cpu_background_allowed"])
                    self.assertEqual(snapshot["preprocessing"]["activity_snapshot"], prep["activity_snapshot"])
                    self.assertIs(snapshot["background_gpu"], bg)
        for flag in ("degraded", "stale"):
            prep, bg = preprocessing_snapshot(), background_snapshot()
            snapshot = {"preprocessing": prep, "background_gpu": bg,
                        "dependency_status": {"background_gpu": {flag: True}}}
            app_status._mark_stale_activity(snapshot)
            self.assert_unknown_background(snapshot["background_gpu"])
            self.assertIs(snapshot["preprocessing"], prep)

    def test_incomplete_envelopes_demote_nested_runtime_permissions(self):
        envelopes = (
            {"success": False},
            {"complete": False},
            {"status_read_complete": False},
            {"status_available": False},
            {"incomplete": True},
            {"degraded": True},
            {"outcome_unknown": True},
        )
        for envelope in envelopes:
            with self.subTest(envelope=envelope):
                prep, bg = preprocessing_snapshot(), background_snapshot()
                snapshot = {**envelope, "preprocessing": prep, "background_gpu": bg}
                app_status._mark_stale_activity(snapshot)
                self.assertIsNone(snapshot["preprocessing"]["scheduler_background_allowed"])
                self.assertIsNone(snapshot["preprocessing"]["cpu_background_allowed"])
                self.assertEqual(snapshot["preprocessing"]["activity_snapshot"], prep["activity_snapshot"])
                self.assertEqual(snapshot["preprocessing"]["queue_summary"], prep["queue_summary"])
                self.assertIs(prep["scheduler_background_allowed"], True)
                self.assertIs(prep["cpu_background_allowed"], True)
                self.assert_unknown_background(snapshot["background_gpu"])

    def test_fresh_loaded_unloaded_and_absent_status_are_unchanged(self):
        fresh = background_snapshot()
        idle = {**fresh, "ready": False, "server_online": False, "active": 0, "lease": False, "models": []}
        for bg in (fresh, idle, {}):
            prep = preprocessing_snapshot()
            snapshot = {"snapshot_cached": True, "snapshot_stale": False, "preprocessing": prep, "background_gpu": bg}
            before = deepcopy(snapshot)
            app_status._mark_stale_activity(snapshot)
            self.assertEqual(snapshot, before)
            self.assertIs(snapshot["background_gpu"], bg)
        snapshot = {"snapshot_stale": True, "background_gpu": {}, "preprocessing": {}}
        app_status._mark_stale_activity(snapshot)
        self.assertEqual(snapshot["background_gpu"], {})
        self.assertEqual(snapshot["preprocessing"], {})

    def test_partial_or_missing_permission_is_unknown_not_true(self):
        for key in ("scheduler_background_allowed", "cpu_background_allowed"):
            for value, expected in ((True, True), (False, False), (None, None), (1, None), ("true", None)):
                with self.subTest(key=key, value=value):
                    self.assertIs(app_status._observed_preprocessing_permission({key: value}, key), expected)
            self.assertIsNone(app_status._observed_preprocessing_permission({"success": False, "projects": []}, key))
            self.assertIsNone(app_status._observed_preprocessing_permission({"success": True, "status_read_complete": False}, key))
            self.assertIsNone(app_status._observed_preprocessing_permission(None, key))


if __name__ == "__main__":
    unittest.main()
