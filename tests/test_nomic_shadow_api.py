"""Local-only Nomic shadow API contract; no native model or live service."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import patch

from local_ai_hub import embeddings, http_server, nomic_candidate_execution, nomic_shadow_producer
from local_ai_hub import request_budget, service_repository
from local_ai_hub.http_admin import HTTPAdminMixin


WORKSPACE = "project-0123456789ab"
RUN_ID = "a" * 32


def expiry(minutes: int = 5) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


def payload(**changes):
    value = {
        "action": "prepare_nomic_shadow_index_candidate",
        "confirm": True,
        "workspace": WORKSPACE,
        "device": "cpu",
        "run_id": RUN_ID,
        "valid_until": expiry(),
    }
    value.update(changes)
    return value


class _Handler(HTTPAdminMixin):
    def __init__(self, *, overrides=None):
        self.headers = {
            "X-LocalAI-Client": "desktop",
            "X-LocalAI-Cancel-On-Disconnect": "1",
            "X-LocalAI-Request-ID": RUN_ID,
        }
        self._authorization_actor = "local"
        self._journal_request_id = RUN_ID
        self._journal_finished = False
        self.connection = object()
        for key, value in (overrides or {}).items():
            setattr(self, key, value)

    def _loopback_client(self):
        return True


class ShadowApiTests(unittest.TestCase):
    def _call_admin(self, data, service_result, *, cancel=False, headers=None, actor="local"):
        calls = []

        class Services:
            def prepare_nomic_shadow_index_candidate(self, *args, **kwargs):
                calls.append((args, kwargs))
                return service_result

        app = SimpleNamespace(services=Services())
        handler = _Handler(overrides={"_authorization_actor": actor})
        if headers:
            handler.headers.update(headers)

        def invoke(_registry, callback, body, *, connection):
            event = threading.Event()
            if cancel:
                event.set()
            return callback(body, cancel_event=event)

        with patch.object(http_server, "APP", app), \
             patch.object(http_server, "_ACTIVE_DELEGATES", object()), \
             patch.object(http_server, "_invoke_cancellable_request", invoke):
            result = HTTPAdminMixin._handle_nomic_shadow_index_action(handler, data)
        return result, calls

    def test_exact_payload_dispatches_and_returns_metadata_only(self):
        request = payload()
        result, calls = self._call_admin(request, {
            "success": True, "candidate_only": True, "production_authorized": False,
            "qualified": False, "activation_allowed": False, "owner_receipt_verified": True,
            "source_count": 2, "candidate_identity_sha256": "b" * 64,
            "owner_receipt_sha256": "c" * 64, "index_path": "private/path.sqlite3",
            "raw_receipts": [{"raw_content": "private text"}],
        })
        self.assertEqual(len(calls), 1)
        args, kwargs = calls[0]
        self.assertEqual(args, (WORKSPACE, "cpu", RUN_ID, request["valid_until"]))
        self.assertEqual(kwargs["cancel_event"].is_set(), False)
        self.assertLessEqual(kwargs["wait_timeout"], 300.0)
        self.assertTrue(result["success"])
        self.assertEqual(result["status"], "candidate_index_prepared_unqualified")
        self.assertFalse(result["activation_allowed"])
        self.assertFalse(result["qualified"])
        self.assertEqual(result["source_count"], 2)
        self.assertNotIn("index_path", result)
        self.assertNotIn("raw_receipts", result)

    def test_auth_schema_journal_and_expiry_fail_before_service(self):
        valid = payload()
        cases = [
            (valid, {"Origin": "http://evil"}, "local"),
            (valid, {"X-LocalAI-Cancel-On-Disconnect": "0"}, "local"),
            (valid, {}, "remote"),
            (payload(extra="no"), {}, "local"),
            (payload(confirm=1), {}, "local"),
            (payload(device=[]), {}, "local"),
            (payload(valid_until=expiry(-1)), {}, "local"),
        ]
        for data, headers, actor in cases:
            with self.subTest(data=data, headers=headers, actor=actor):
                result, calls = self._call_admin(data, {}, headers=headers, actor=actor)
                self.assertFalse(result["success"])
                self.assertEqual(calls, [])
                self.assertFalse(result["activation_allowed"])

    def test_disconnect_cancels_without_calling_service(self):
        result, calls = self._call_admin(payload(), {}, cancel=True)
        self.assertFalse(result["success"])
        self.assertEqual(calls, [])
        self.assertEqual(result["error_code"], "nomic_shadow_cancelled")

    def test_cleanup_uncertainty_and_malformed_success_are_holds(self):
        uncertain, _ = self._call_admin(payload(), {
            "success": False, "outcome_unknown": True, "cleanup_unconfirmed": True,
        })
        malformed, _ = self._call_admin(payload(), {
            "success": True, "candidate_only": True, "production_authorized": False,
            "qualified": False, "activation_allowed": False,
        })
        self.assertFalse(uncertain["success"])
        self.assertTrue(uncertain["outcome_unknown"])
        self.assertFalse(malformed["success"])
        self.assertTrue(malformed["outcome_unknown"])
        self.assertFalse(malformed["activation_allowed"])


class ShadowServiceTests(unittest.TestCase):
    class _Connection:
        def __init__(self, rows):
            self.rows = rows

        def execute(self, _query, _params):
            return self

        def fetchall(self):
            return self.rows

        def close(self):
            pass

    class _Store:
        def __init__(self, inventory):
            self.inventory = inventory

        @staticmethod
        def workspace_id(root):
            return WORKSPACE if root == "C:/project" else "wrong"

        def require_workspace_root(self, *, workspace, root):
            if workspace != WORKSPACE or root != "C:/project":
                raise ValueError("workspace mismatch")

        def list_original_document_source_receipts(self, workspace, *, standalone_only):
            if workspace != WORKSPACE or standalone_only is not True:
                raise ValueError("inventory scope mismatch")
            return self.inventory

    class _Owner:
        device = "cpu"

    def _service(self, inventory, roots=("C:/project",), route_result=None):
        store = self._Store(inventory)
        service = object.__new__(service_repository.ServiceRepositoryMixin)
        service.embeddings = self._Owner()
        service.config = {"server": {"state_dir": "C:/state"}}
        service.rag = store
        service.preprocessor = SimpleNamespace(_connect=lambda: self._Connection([{"root": x} for x in roots]))

        def run_route(owner, callback, *, wait_timeout, require_current_owner):
            self.assertIs(owner, service.embeddings)
            self.assertTrue(require_current_owner)
            return callback(threading.Event())

        service._run_embedding_route = run_route
        return service

    def _call(self, service):
        with patch.object(service_repository, "current_execution_budget", return_value=object()), \
             patch.object(embeddings, "EmbeddingModel", self._Owner):
            return service.prepare_nomic_shadow_index_candidate(
                WORKSPACE, "cpu", RUN_ID, expiry(), wait_timeout=12.0,
            )

    def test_missing_ambiguous_and_unknown_source_inventory_hold_before_owner(self):
        for roots, inventory in [
            ((), {"status": "verified", "count": 0, "receipts": []}),
            (("C:/project", "C:/other"), {"status": "verified", "count": 1, "receipts": [{}]}),
            (("C:/project",), {"status": "unknown", "count": None, "receipts": []}),
        ]:
            with self.subTest(roots=roots, inventory=inventory):
                service = self._service(inventory, roots=roots)
                result = self._call(service)
                self.assertFalse(result["success"])
                self.assertFalse(result["activation_allowed"])

    def test_verified_zero_standalone_sources_still_builds_project_candidate(self):
        service = self._service({"status": "verified", "count": 0, "receipts": []})
        observations = []

        def runner(owner, *, priority, wait_timeout_seconds, cancel_event, callback):
            observations.append("owner_admitted")
            return callback(owner, deadline=time.monotonic() + 10, should_stop=lambda: False)

        def producer(config, source_store, source_receipts, **kwargs):
            observations.append((source_store, source_receipts, kwargs["root"]))
            return {"success": True, "candidate_only": True, "production_authorized": False,
                    "activation_allowed": False, "full_coverage_verified": False,
                    "owner_receipt_verified": True}

        with patch.object(service_repository, "current_execution_budget", return_value=object()), \
             patch.object(embeddings, "EmbeddingModel", self._Owner), \
             patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", runner), \
             patch.object(nomic_shadow_producer, "produce_nomic_shadow_final_index", producer):
            result = service.prepare_nomic_shadow_index_candidate(WORKSPACE, "cpu", RUN_ID, expiry())
        self.assertEqual(observations[0], "owner_admitted")
        self.assertIs(observations[1][0], service.rag)
        self.assertEqual(observations[1][1], [])
        self.assertEqual(observations[1][2], "C:/project")
        self.assertEqual(result["source_count"], 0)
        self.assertFalse(result["qualified"])
        self.assertFalse(result["activation_allowed"])

    def test_unavailable_owner_holds_without_route_dispatch(self):
        service = self._service({"status": "verified", "count": 1,
                                 "receipts": [{"schema": "hub-rag-original-document-source/1"}]})
        service.embeddings = None
        service._run_embedding_route = lambda *_args, **_kwargs: self.fail("missing owner must not dispatch")
        result = self._call(service)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "nomic_shadow_owner_or_workspace_unavailable")
        self.assertFalse(result["activation_allowed"])

    def test_owner_device_mismatch_holds_before_route_dispatch(self):
        service = self._service({"status": "verified", "count": 0, "receipts": []})
        service.embeddings.device = "cuda:0"
        service._run_embedding_route = lambda *_args, **_kwargs: self.fail("device mismatch must not dispatch")
        result = self._call(service)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "nomic_shadow_owner_device_mismatch")
        self.assertFalse(result["activation_allowed"])

    def test_admitted_owner_is_passed_to_final_producer(self):
        receipt = {"schema": "hub-rag-original-document-source/1", "workspace": WORKSPACE,
                   "path": "doc:Example", "root_path_sha256": "d" * 64}
        service = self._service({"status": "verified", "count": 1, "receipts": [receipt]})
        observed = []

        def runner(owner, *, priority, wait_timeout_seconds, cancel_event, callback):
            self.assertIs(owner, service.embeddings)
            self.assertEqual(priority, 3)
            return callback(owner, deadline=time.monotonic() + 10, should_stop=lambda: False)

        def producer(config, source_store, source_receipts, **kwargs):
            observed.append((config, source_store, source_receipts, kwargs))
            config["mutated_by_test"] = True
            return {"success": True, "candidate_only": True, "production_authorized": False,
                    "activation_allowed": False, "full_coverage_verified": False,
                    "owner_receipt_verified": True, "source_count": 1}

        with patch.object(service_repository, "current_execution_budget", return_value=object()), \
             patch.object(embeddings, "EmbeddingModel", self._Owner), \
             patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", runner), \
             patch.object(nomic_shadow_producer, "produce_nomic_shadow_final_index", producer):
            result = service.prepare_nomic_shadow_index_candidate(WORKSPACE, "cpu", RUN_ID, expiry())
        self.assertTrue(result["success"])
        self.assertFalse(result["qualified"])
        self.assertIs(observed[0][1], service.rag)
        self.assertEqual(observed[0][2], [receipt])
        self.assertEqual(observed[0][3]["root"], "C:/project")
        self.assertIs(observed[0][3]["owner"], service.embeddings)
        self.assertNotIn("mutated_by_test", service.config)

    def test_malformed_runner_result_is_uncertain_hold(self):
        receipt = {"schema": "hub-rag-original-document-source/1", "workspace": WORKSPACE,
                   "path": "doc:Example", "root_path_sha256": "d" * 64}
        service = self._service({"status": "verified", "count": 1, "receipts": [receipt]})
        with patch.object(service_repository, "current_execution_budget", return_value=object()), \
             patch.object(embeddings, "EmbeddingModel", self._Owner), \
             patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", return_value="malformed"):
            result = service.prepare_nomic_shadow_index_candidate(WORKSPACE, "cpu", RUN_ID, expiry())
        self.assertFalse(result["success"])
        self.assertTrue(result["outcome_unknown"])
        self.assertFalse(result["activation_allowed"])


if __name__ == "__main__":
    unittest.main()
