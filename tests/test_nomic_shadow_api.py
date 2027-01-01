"""Local-only Nomic shadow API contract; no native model or live service."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import Mock, patch

from local_ai_hub import embeddings, http_server, nomic_candidate_execution, nomic_shadow_producer
from local_ai_hub import service_repository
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
    def _call_admin(self, data, service_result, *, cancel=False, headers=None, actor="local", config=None):
        calls = []

        class Services:
            def prepare_nomic_shadow_index_candidate(self, *args, **kwargs):
                calls.append((args, kwargs))
                return service_result() if callable(service_result) else service_result

        app = SimpleNamespace(services=Services())
        app.services.config = {} if config is None else config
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

    def test_only_bounded_index_auxiliary_calls_are_funded(self):
        from local_ai_hub.request_budget import current_execution_budget

        config = {"server": {"request_timeout_seconds": 18},
                  "async_jobs": {"rag_index_max_auxiliary_calls": 3,
                                 "rag_index_max_auxiliary_input_tokens": 4096},
                  "execution_budget": {"limits": {"max_auxiliary_calls": 2}}}
        seen = []

        def observe():
            seen.append(current_execution_budget().limits)
            return {"success": False}

        self._call_admin(payload(), observe, config=config)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]["max_auxiliary_calls"], 2)
        self.assertEqual(seen[0]["max_auxiliary_input_tokens"], 4096)
        self.assertEqual(seen[0]["max_model_calls"], 0)
        self.assertEqual(seen[0]["timeout_seconds"], 18)
        for override in ({"max_auxiliary_calls": 0}, {"max_auxiliary_input_tokens": 511},
                         {"max_auxiliary_input_tokens": True}):
            config["execution_budget"]["limits"] = override
            result, calls = self._call_admin(payload(), observe, config=config)
            self.assertEqual(calls, [])
            self.assertEqual(result["error_code"], "nomic_shadow_budget_unavailable")

    def test_exact_payload_dispatches_and_returns_metadata_only(self):
        request = payload()
        result, calls = self._call_admin(request, {
            "success": True, "candidate_only": True, "production_authorized": False,
            "qualified": False, "activation_allowed": False, "owner_receipt_verified": True,
            "source_count": 2, "identity": {"identity_sha256": "b" * 64, "device": "cpu"},
            "artifact_binding": {"terminal_receipt_sha256": "c" * 64, "artifact_sha256": "d" * 64},
            "index_path": "private/path.sqlite3", "raw_receipts": [{"raw_content": "private text"}],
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
        self.assertEqual(result["candidate_identity_sha256"], "b" * 64)
        self.assertEqual(result["owner_receipt_sha256"], "c" * 64)
        self.assertEqual(result["artifact_sha256"], "d" * 64)
        self.assertNotIn("index_path", result)
        self.assertNotIn("raw_receipts", result)

    def test_unresolved_owner_outcome_never_becomes_terminal_or_prepared(self):
        for success in (True, False):
            for flag in ({"in_progress": True}, {"terminal": False}, {"outcome_unknown": 1},
                         {"cleanup_unconfirmed": 1}, {"cleanup_confirmed": False}):
                with self.subTest(success=success, flag=flag):
                    result, _ = self._call_admin(payload(), {
                        "success": success, "candidate_only": True, "production_authorized": False,
                        "qualified": False, "activation_allowed": False, "owner_receipt_verified": True,
                        "source_count": 1, "identity": {"identity_sha256": "b" * 64, "device": "cpu"},
                        "artifact_binding": {"terminal_receipt_sha256": "c" * 64, "artifact_sha256": "d" * 64},
                        **flag,
                    })
                    self.assertFalse(result["success"])
                    self.assertFalse(result["terminal"])
                    self.assertTrue(result["outcome_unknown"])
                    self.assertNotIn("artifact_sha256", result)
                    self.assertNotIn("request_not_sent", result)

    def test_success_with_contradictory_evidence_is_never_prepared(self):
        for fault in ({"partial": True}, {"cancelled": True}, {"stale_candidate_retained": True},
                      {"degraded": True}, {"fallback": True}, {"timed_out": True},
                      {"identity": {"identity_sha256": "b" * 64, "device": "cuda:0"}}):
            with self.subTest(fault=fault):
                result, _ = self._call_admin(payload(), {
                    "success": True, "candidate_only": True, "production_authorized": False,
                    "qualified": False, "activation_allowed": False, "owner_receipt_verified": True,
                    "source_count": 1, "identity": {"identity_sha256": "b" * 64, "device": "cpu"},
                    "artifact_binding": {"terminal_receipt_sha256": "c" * 64, "artifact_sha256": "d" * 64},
                    **fault,
                })
                self.assertFalse(result["success"])
                self.assertTrue(result["outcome_unknown"])
                self.assertFalse(result["activation_allowed"])

    def test_success_without_bound_artifact_receipts_is_unconfirmed(self):
        result, calls = self._call_admin(payload(), {
            "success": True, "candidate_only": True, "production_authorized": False,
            "qualified": False, "activation_allowed": False, "owner_receipt_verified": True,
            "identity": {"identity_sha256": "b" * 64, "device": "cpu"},
            "artifact_binding": {"terminal_receipt_sha256": "c" * 64},
        })
        self.assertEqual(len(calls), 1)
        self.assertFalse(result["success"])
        self.assertTrue(result["outcome_unknown"])
        self.assertTrue(result["cleanup_unconfirmed"])

    def test_dispatched_hold_does_not_claim_not_sent_and_keeps_safe_receipt(self):
        result, calls = self._call_admin(payload(), {
            "success": False, "error_code": "nomic_shadow_cancelled", "cancelled": True,
            "stale_candidate_retained": True, "index_path": "private/path.sqlite3",
            "artifact_binding": {"artifact_sha256": "a" * 64, "raw": "private"},
        })
        self.assertEqual(len(calls), 1)
        self.assertTrue(result["request_dispatched"])
        self.assertTrue(result["cancelled"])
        self.assertTrue(result["stale_candidate_retained"])
        self.assertEqual(result["artifact_sha256"], "a" * 64)
        self.assertNotIn("operation_not_started", result)
        self.assertNotIn("request_not_sent", result)
        self.assertNotIn("index_path", result)
        self.assertNotIn("artifact_binding", result)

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
        def __init__(self, rows, after_rows=None):
            self.rows = rows
            self.after_rows = after_rows
            self.reads = 0

        def execute(self, _query, _params):
            return self

        def fetchall(self):
            self.reads += 1
            return self.rows if self.reads == 1 or self.after_rows is None else self.after_rows

        def close(self):
            pass

    class _Store:
        def __init__(self, inventory, workspace_roots=None):
            self.inventory = inventory
            self.workspace_roots = workspace_roots or {WORKSPACE: "C:/project"}
            self.extra_roster_rows = []
            self.reindex_targets = {}

        def _connect(self):
            import sqlite3

            con = sqlite3.connect(":memory:")
            con.row_factory = sqlite3.Row
            con.execute("CREATE TABLE rag_meta (key TEXT, value TEXT)")
            for table in ("files", "chunks", "rag_documents", "project_file_owners", "rag_original_sources"):
                con.execute(f"CREATE TABLE {table} (workspace TEXT)")
            con.executemany("INSERT INTO files VALUES (?)", ((ws,) for ws in self.workspace_roots))
            for table, workspace in self.extra_roster_rows:
                if table not in ("files", "chunks", "rag_documents", "project_file_owners", "rag_original_sources"):
                    raise ValueError("invalid fixture table")
                con.execute(f"INSERT INTO {table} VALUES (?)", (workspace,))
            con.executemany("INSERT INTO rag_meta VALUES (?, ?)",
                            ((f"workspace_reindex_target:{ws}", value)
                             for ws, value in self.reindex_targets.items()))
            con.commit()
            return con

        def workspace_id(self, root):
            return next((workspace for workspace, registered_root in self.workspace_roots.items()
                         if registered_root == root), "wrong")

        def require_workspace_root(self, *, workspace, root):
            if self.workspace_roots.get(workspace) != root:
                raise ValueError("workspace mismatch")

        def list_original_document_source_receipts(self, workspace, *, standalone_only):
            if workspace not in self.workspace_roots or standalone_only is not True:
                raise ValueError("inventory scope mismatch")
            return self.inventory

    class _Owner:
        device = "cpu"

    def _service(self, inventory, roots=("C:/project",), route_result=None, project_rows=None,
                 roster_after=None):
        workspace_roots = ({WORKSPACE: roots[0]} if project_rows is None and roots else
                           {row["workspace"]: row["root"] for row in (project_rows or [])})
        store = self._Store(inventory, workspace_roots)
        service = object.__new__(service_repository.ServiceRepositoryMixin)
        service.embeddings = self._Owner()
        service.config = {"server": {"state_dir": "C:/state"}}
        service.embeddings.config = service.config
        service.rag = store
        rows = (project_rows if project_rows is not None else
                [{"root": x, "workspace": WORKSPACE} for x in roots])
        connect_count = 0

        def connect():
            nonlocal connect_count
            connect_count += 1
            return self._Connection(rows if connect_count == 1 or roster_after is None else roster_after)

        service.preprocessor = SimpleNamespace(_connect=connect)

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

    def test_cancellation_after_dispatch_does_not_claim_request_was_not_sent(self):
        for cleanup_unknown in (False, True):
            with self.subTest(cleanup_unknown=cleanup_unknown):
                service = self._service({"status": "verified", "count": 0, "receipts": []})
                cancel = threading.Event()

                def runner(owner, *, priority, wait_timeout_seconds, cancel_event, callback):
                    cancel.set()
                    result = callback(owner, deadline=time.monotonic() + 10, should_stop=lambda: False)
                    if cleanup_unknown:
                        return {**result, "outcome_unknown": True, "cleanup_unconfirmed": True,
                                "terminal": False}
                    return result

                with patch.object(service_repository, "current_execution_budget", return_value=object()), \
                     patch.object(embeddings, "EmbeddingModel", self._Owner), \
                     patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", side_effect=runner):
                    result = service.prepare_nomic_shadow_index_candidate(
                        WORKSPACE, "cpu", RUN_ID, expiry(), wait_timeout=12.0, cancel_event=cancel)
                self.assertFalse(result["success"])
                self.assertNotIn("operation_not_started", result)
                self.assertNotIn("request_not_sent", result)
                if cleanup_unknown:
                    self.assertTrue(result["outcome_unknown"])
                    self.assertFalse(result["terminal"])
                else:
                    self.assertTrue(result["cancelled"])
                    self.assertEqual(result["error_code"], "nomic_shadow_cancelled")

    def test_abort_never_converts_ambiguous_cleanup_to_terminal_cancellation(self):
        for fault in ({"cleanup_confirmed": False}, {"in_progress": 1}, {"outcome_unknown": 1},
                      {"terminal": None}, {"success": "true"}, {"cleanup_unconfirmed": 1}):
            with self.subTest(fault=fault):
                service = self._service({"status": "verified", "count": 0, "receipts": []})
                cancel = threading.Event()

                def runner(*_args, **_kwargs):
                    cancel.set()
                    return {"success": True, "candidate_only": True, "production_authorized": False,
                            "activation_allowed": False, "full_coverage_verified": False,
                            "owner_receipt_verified": True, "index_path": "private-stage.sqlite3",
                            "artifact_binding": {"artifact_sha256": "a" * 64}, **fault}

                with patch.object(service_repository, "current_execution_budget", return_value=object()), \
                     patch.object(embeddings, "EmbeddingModel", self._Owner), \
                     patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", runner):
                    result = service.prepare_nomic_shadow_index_candidate(
                        WORKSPACE, "cpu", RUN_ID, expiry(), wait_timeout=12.0, cancel_event=cancel)
                self.assertFalse(result["terminal"])
                self.assertTrue(result["outcome_unknown"])
                self.assertNotIn("artifact_binding", result)
                self.assertNotIn("request_not_sent", result)

    def test_cancellation_retains_completed_candidate_reference(self):
        service = self._service({"status": "verified", "count": 0, "receipts": []})
        cancel = threading.Event()
        binding = {"artifact_sha256": "a" * 64}

        def runner(owner, **kwargs):
            cancel.set()
            return {"success": True, "candidate_only": True, "production_authorized": False,
                    "activation_allowed": False, "full_coverage_verified": False, "owner_receipt_verified": True,
                    "index_path": "private-stage.sqlite3", "artifact_binding": binding}

        with patch.object(service_repository, "current_execution_budget", return_value=object()), \
             patch.object(embeddings, "EmbeddingModel", self._Owner), \
             patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", side_effect=runner):
            result = service.prepare_nomic_shadow_index_candidate(
                WORKSPACE, "cpu", RUN_ID, expiry(), wait_timeout=12.0, cancel_event=cancel)
        self.assertFalse(result["success"])
        self.assertTrue(result["cancelled"])
        self.assertTrue(result["stale_candidate_retained"])
        self.assertEqual(result["index_path"], "private-stage.sqlite3")
        self.assertEqual(result["artifact_binding"], binding)
        self.assertFalse(result["activation_allowed"])

    def test_verified_zero_standalone_sources_still_builds_project_candidate(self):
        service = self._service({"status": "verified", "count": 0, "receipts": []})
        observations = []

        def runner(owner, *, priority, wait_timeout_seconds, cancel_event, callback):
            observations.append("owner_admitted")
            return callback(owner, deadline=time.monotonic() + 10, should_stop=lambda: False)

        def producer(config, *, workspace_entries, **kwargs):
            observations.append((workspace_entries[0]["source_store"],
                                 workspace_entries[0]["source_receipts"],
                                 workspace_entries[0]["root"]))
            return {"success": True, "candidate_only": True, "production_authorized": False,
                    "activation_allowed": False, "full_coverage_verified": False,
                    "owner_receipt_verified": True, "standalone_inventory_verified": True,
                    "standalone_receipt_count": 0, "workspace_count": 1}

        with patch.object(service_repository, "current_execution_budget", return_value=object()), \
             patch.object(embeddings, "EmbeddingModel", self._Owner), \
             patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", runner), \
             patch.object(nomic_shadow_producer, "produce_nomic_shadow_final_index_set", producer):
            result = service.prepare_nomic_shadow_index_candidate(WORKSPACE, "cpu", RUN_ID, expiry())
        self.assertEqual(observations[0], "owner_admitted")
        self.assertIs(observations[1][0], service.rag)
        self.assertEqual(observations[1][1], [])
        self.assertEqual(observations[1][2], "C:/project")
        self.assertEqual(result["source_count"], 0)
        self.assertFalse(result["qualified"])
        self.assertFalse(result["activation_allowed"])

    def test_inventory_read_error_holds_before_owner_admission(self):
        import sqlite3

        service = self._service(None)
        service.preprocessor._connect = Mock(side_effect=sqlite3.OperationalError("locked"))
        service._run_embedding_route = Mock(return_value={})
        result = self._call(service)
        service._run_embedding_route.assert_not_called()
        self.assertEqual(result["error_code"], "nomic_shadow_source_inventory_unknown")
        self.assertTrue(result["operation_not_started"])

    def test_retained_global_roster_rejects_unregistered_rows_before_owner(self):
        for table in ("files", "chunks", "rag_documents", "project_file_owners", "rag_original_sources"):
            with self.subTest(table=table):
                service = self._service({"status": "verified", "count": 0, "receipts": []})
                service.rag.extra_roster_rows.append((table, "private-unregistered"))
                service._run_embedding_route = Mock(return_value={})
                result = self._call(service)
                service._run_embedding_route.assert_not_called()
                self.assertEqual(result["error_code"], "nomic_shadow_retained_roster_mismatch")
                self.assertTrue(result["operation_not_started"])
                self.assertNotIn("private-unregistered", repr(result))

    def test_retained_read_failure_never_admits_or_leaks_paths(self):
        import sqlite3

        service = self._service({"status": "verified", "count": 0, "receipts": []})
        service._run_embedding_route = Mock()
        service.rag._connect = Mock(side_effect=sqlite3.OperationalError("private/retained.db locked"))
        result = self._call(service)
        service._run_embedding_route.assert_not_called()
        self.assertEqual(result["error_code"], "nomic_shadow_source_inventory_unknown")
        self.assertTrue(result["operation_not_started"])
        self.assertNotIn("private", repr(result))

    def test_structural_target_cannot_replace_the_retained_database(self):
        from local_ai_hub.rag_workspace_router import RAGWorkspaceRouter

        service = self._service({"status": "verified", "count": 0, "receipts": []})
        service.rag.config = service.config
        service.rag = RAGWorkspaceRouter(service.rag)
        service.rag.store_for_workspace = Mock(return_value=self._Store({}))
        service._run_embedding_route = Mock()
        result = self._call(service)
        service._run_embedding_route.assert_not_called()
        self.assertEqual(result["error_code"], "nomic_shadow_retained_store_mismatch")

    def test_retained_inventory_consumes_existing_owner_timeout(self):
        service = self._service({"status": "verified", "count": 0, "receipts": []})
        service._run_embedding_route = Mock()
        connect = service.rag._connect
        clock = SimpleNamespace(now=100.0)
        clock.monotonic = lambda: clock.now

        def late_connect():
            clock.now += 13.0
            return connect()

        service.rag._connect = late_connect
        with patch.object(service_repository, "time", clock):
            result = self._call(service)
        service._run_embedding_route.assert_not_called()
        self.assertEqual(result["error_code"], "nomic_shadow_request_expired")
        self.assertTrue(result["operation_not_started"])

    def test_retained_incomplete_empty_workspace_holds_before_owner(self):
        service = self._service({"status": "verified", "count": 0, "receipts": []})
        service.rag.reindex_targets[WORKSPACE] = "a" * 64
        service._run_embedding_route = Mock(return_value={})
        result = self._call(service)
        service._run_embedding_route.assert_not_called()
        self.assertEqual(result["error_code"], "nomic_shadow_retained_publication_incomplete")
        self.assertTrue(result["operation_not_started"])

    def test_retained_roster_change_after_cleanup_keeps_safe_candidate_binding(self):
        service = self._service({"status": "verified", "count": 0, "receipts": []})

        def runner(*args, **kwargs):
            service.rag.extra_roster_rows.append(("chunks", "private-unregistered"))
            return {"success": True, "candidate_only": True, "production_authorized": False,
                    "activation_allowed": False, "full_coverage_verified": False,
                    "owner_receipt_verified": True, "standalone_inventory_verified": True,
                    "workspace_count": 1, "standalone_receipt_count": 0,
                    "index_path": "private-stage.sqlite3", "artifact_binding": {"artifact_sha256": "a" * 64}}

        with patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", runner):
            result = self._call(service)
        self.assertFalse(result["success"])
        self.assertTrue(result["stale_candidate_retained"])
        self.assertEqual(result["artifact_binding"]["artifact_sha256"], "a" * 64)
        self.assertNotIn("private-unregistered", repr(result))

    def test_authorization_expiring_during_inventory_never_dispatches(self):
        now = datetime.now(timezone.utc)
        service = self._service({"status": "verified", "count": 0, "receipts": []})
        service._run_embedding_route = Mock(return_value={})
        with patch("datetime.datetime", wraps=datetime) as clock:
            clock.now.side_effect = [now, now + timedelta(minutes=10)]
            result = self._call(service)
        service._run_embedding_route.assert_not_called()
        self.assertEqual(result["error_code"], "nomic_shadow_request_expired")
        self.assertTrue(result["operation_not_started"])

    def test_expiry_in_route_queue_does_not_start_native_owner(self):
        now = datetime.now(timezone.utc)
        service = self._service({"status": "verified", "count": 0, "receipts": []})
        with patch("datetime.datetime", wraps=datetime) as clock, patch.object(
                nomic_candidate_execution, "run_nomic_shadow_index_candidate") as runner:
            clock.now.side_effect = [now, now, now + timedelta(minutes=10)]
            result = self._call(service)
        runner.assert_not_called()
        self.assertEqual(result["error_code"], "nomic_shadow_request_expired")

    def test_inventory_order_is_irrelevant_but_each_id_must_be_unique(self):
        rows = [{"source_id": "doc-b", "generation": 2}, {"source_id": "doc-a", "generation": 1}]
        service = self._service({"status": "verified", "count": 2, "receipts": rows})

        def runner(*args, **kwargs):
            rows.reverse()
            service.config["desktop"] = {"language": "cs"}
            return {"success": True, "candidate_only": True, "production_authorized": False,
                    "activation_allowed": False, "full_coverage_verified": False,
                    "owner_receipt_verified": True, "standalone_inventory_verified": True,
                    "workspace_count": 1, "standalone_receipt_count": 2}

        with patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", runner):
            result = self._call(service)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["source_count"], 2)

    def test_unknown_or_duplicate_source_identity_stops_before_admission(self):
        for rows in ([{}], [{"source_id": ""}], [{"source_id": 1}],
                     [{"source_id": "doc-a"}, {"source_id": "doc-a"}]):
            with self.subTest(rows=rows):
                service = self._service({"status": "verified", "count": len(rows), "receipts": rows})
                service._run_embedding_route = Mock(return_value={})
                result = self._call(service)
                service._run_embedding_route.assert_not_called()
                self.assertEqual(result["error_code"], "nomic_shadow_source_inventory_unknown")

    def test_contradictory_producer_counts_cannot_be_relabelled_as_prepared(self):
        service = self._service({"status": "verified", "count": 0, "receipts": []})
        completed = {"success": True, "candidate_only": True, "production_authorized": False,
                     "activation_allowed": False, "full_coverage_verified": False,
                     "owner_receipt_verified": True, "standalone_inventory_verified": True,
                     "workspace_count": 1, "standalone_receipt_count": 0,
                     "index_path": "private-stage.sqlite3", "artifact_binding": {"artifact_sha256": "a" * 64}}
        for change in ({"standalone_receipt_count": False}, {"standalone_receipt_count": 1},
                       {"workspace_count": True}, {"workspace_count": 2},
                       {"standalone_inventory_verified": False}):
            with self.subTest(change=change), patch.object(
                    nomic_candidate_execution, "run_nomic_shadow_index_candidate",
                    return_value={**completed, **change}):
                result = self._call(service)
                self.assertFalse(result["success"])
                self.assertTrue(result["stale_candidate_retained"])
                self.assertFalse(result["activation_allowed"])
                self.assertNotIn("source_count", result)

    def test_post_cleanup_source_changes_withhold_success_and_keep_artifact(self):
        for fault in ("same_id", "addition", "unknown", "bad_count", "unreadable"):
            with self.subTest(fault=fault):
                receipt = {"source_id": "doc-a", "generation": 1}
                inventory = {"status": "verified", "count": 1, "receipts": [receipt]}
                service = self._service(inventory)
                binding = {"artifact_sha256": "b" * 64}

                def runner(*args, **kwargs):
                    # Simulate a change between final staging and release of the owner.
                    if fault == "same_id":
                        receipt["generation"] += 1
                    elif fault == "addition":
                        inventory["count"] += 1
                        inventory["receipts"].append({"source_id": "doc-b", "generation": 1})
                    elif fault == "unknown":
                        inventory["status"] = "unknown"
                    elif fault == "bad_count":
                        inventory["count"] = True
                    else:
                        service.rag.list_original_document_source_receipts = Mock(side_effect=OSError())
                    return {"success": True, "candidate_only": True, "production_authorized": False,
                            "activation_allowed": False, "full_coverage_verified": False,
                            "owner_receipt_verified": True, "index_path": "private-stage.sqlite3",
                            "artifact_binding": binding}

                with patch.object(service_repository, "current_execution_budget", return_value=object()), \
                     patch.object(embeddings, "EmbeddingModel", self._Owner), \
                     patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", runner):
                    result = service.prepare_nomic_shadow_index_candidate(WORKSPACE, "cpu", RUN_ID, expiry())
                self.assertFalse(result["success"])
                self.assertTrue(result["stale_candidate_retained"])
                self.assertEqual(result["artifact_binding"], binding)
                self.assertFalse(result["activation_allowed"])
                self.assertNotIn("operation_not_started", result)
                self.assertNotIn("cleanup_unconfirmed", result)

    def test_unavailable_owner_holds_without_route_dispatch(self):
        service = self._service({"status": "verified", "count": 1,
                                 "receipts": [{"schema": "hub-rag-original-document-source/1"}]})
        service.embeddings = None
        service._run_embedding_route = lambda *_args, **_kwargs: self.fail("missing owner must not dispatch")
        result = self._call(service)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "nomic_shadow_owner_or_workspace_unavailable")
        self.assertFalse(result["activation_allowed"])

    def test_detached_embedding_configuration_never_reaches_source_or_owner(self):
        service = self._service({"status": "verified", "count": 0, "receipts": []})
        service.embeddings.config = dict(service.config)
        service.preprocessor._connect = Mock()
        service._run_embedding_route = Mock()
        result = self._call(service)
        service.preprocessor._connect.assert_not_called()
        service._run_embedding_route.assert_not_called()
        self.assertEqual(result["error_code"], "nomic_shadow_owner_configuration_changed")

    def test_post_cleanup_route_drift_keeps_candidate_unavailable(self):
        for fault in ("device", "owner", "config", "state_dir", "store", "model", "backend", "rag_settings"):
            with self.subTest(fault=fault):
                service = self._service({"status": "verified", "count": 0, "receipts": []})

                def runner(*args, **kwargs):
                    if fault == "device":
                        service.embeddings.device = "cuda:0"
                    elif fault == "owner":
                        service.embeddings = self._Owner()
                    elif fault == "config":
                        service.config = dict(service.config)
                    elif fault == "state_dir":
                        service.config["server"]["state_dir"] = "D:/different"
                    elif fault == "model":
                        service.embeddings.model_name = "different"
                    elif fault == "backend":
                        service.embeddings.backend = "different"
                    elif fault == "rag_settings":
                        service.config["rag"] = {"chunk_chars": 999}
                    else:
                        service.rag = object()
                    return {"success": True, "candidate_only": True, "production_authorized": False,
                            "activation_allowed": False, "full_coverage_verified": False,
                            "owner_receipt_verified": True, "standalone_inventory_verified": True,
                            "workspace_count": 1, "standalone_receipt_count": 0,
                            "index_path": "private-stage.sqlite3", "artifact_binding": {"artifact_sha256": "b" * 64}}

                with patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", runner):
                    result = self._call(service)
                self.assertFalse(result["success"])
                self.assertTrue(result["stale_candidate_retained"])
                self.assertFalse(result["activation_allowed"])
                self.assertNotIn("operation_not_started", result)

    def test_owner_device_mismatch_holds_before_route_dispatch(self):
        service = self._service({"status": "verified", "count": 0, "receipts": []})
        service.embeddings.device = "cuda:0"
        service._run_embedding_route = lambda *_args, **_kwargs: self.fail("device mismatch must not dispatch")
        result = self._call(service)
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "nomic_shadow_owner_device_mismatch")
        self.assertFalse(result["activation_allowed"])

    def test_admitted_owner_is_passed_to_final_producer(self):
        receipt = {"source_id": "doc-a", "schema": "hub-rag-original-document-source/1", "workspace": WORKSPACE,
                   "path": "doc:Example", "root_path_sha256": "d" * 64}
        service = self._service({"status": "verified", "count": 1, "receipts": [receipt]})
        observed = []

        def runner(owner, *, priority, wait_timeout_seconds, cancel_event, callback):
            self.assertIs(owner, service.embeddings)
            self.assertEqual(priority, 3)
            return callback(owner, deadline=time.monotonic() + 10, should_stop=lambda: False)

        def producer(config, *, workspace_entries, **kwargs):
            observed.append((config, workspace_entries, kwargs))
            config["mutated_by_test"] = True
            return {"success": True, "candidate_only": True, "production_authorized": False,
                    "activation_allowed": False, "full_coverage_verified": False,
                    "owner_receipt_verified": True, "standalone_inventory_verified": True,
                    "standalone_receipt_count": 1, "workspace_count": 1}

        with patch.object(service_repository, "current_execution_budget", return_value=object()), \
             patch.object(embeddings, "EmbeddingModel", self._Owner), \
             patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", runner), \
             patch.object(nomic_shadow_producer, "produce_nomic_shadow_final_index_set", producer):
            result = service.prepare_nomic_shadow_index_candidate(WORKSPACE, "cpu", RUN_ID, expiry())
        self.assertTrue(result["success"])
        self.assertFalse(result["qualified"])
        self.assertIs(observed[0][1][0]["source_store"], service.rag)
        self.assertEqual(observed[0][1][0]["source_receipts"], [receipt])
        self.assertEqual(observed[0][1][0]["root"], "C:/project")
        self.assertIs(observed[0][2]["owner"], service.embeddings)
        self.assertNotIn("mutated_by_test", service.config)

    def test_complete_registered_workspace_roster_is_forwarded_to_one_producer(self):
        rows = [
            {"root": "C:/project", "workspace": WORKSPACE},
            {"root": "C:/other", "workspace": "project-abcdef012345"},
        ]
        service = self._service({"status": "verified", "count": 0, "receipts": []}, project_rows=rows)
        captured = []

        def runner(owner, *, priority, wait_timeout_seconds, cancel_event, callback):
            return callback(owner, deadline=time.monotonic() + 10, should_stop=lambda: False)

        def producer(_config, *, workspace_entries, **_kwargs):
            captured.extend(workspace_entries)
            return {"success": True, "candidate_only": True, "production_authorized": False,
                    "activation_allowed": False, "full_coverage_verified": False,
                    "owner_receipt_verified": True, "standalone_inventory_verified": True,
                    "standalone_receipt_count": 0, "workspace_count": 2}

        with patch.object(service_repository, "current_execution_budget", return_value=object()), \
             patch.object(embeddings, "EmbeddingModel", self._Owner), \
             patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", runner), \
             patch.object(nomic_shadow_producer, "produce_nomic_shadow_final_index_set", producer):
            result = service.prepare_nomic_shadow_index_candidate(WORKSPACE, "cpu", RUN_ID, expiry())
        self.assertTrue(result["success"])
        self.assertEqual([(entry["root"], entry["workspace"]) for entry in captured],
                         [("C:/project", WORKSPACE), ("C:/other", "project-abcdef012345")])

    def test_registered_roster_drift_during_owner_job_returns_hold(self):
        rows = [{"root": "C:/project", "workspace": WORKSPACE}]
        service = self._service({"status": "verified", "count": 0, "receipts": []},
                                project_rows=rows,
                                roster_after=[{"root": "C:/project", "workspace": WORKSPACE},
                                              {"root": "C:/new", "workspace": "project-fedcba987654"}])

        def runner(owner, *, priority, wait_timeout_seconds, cancel_event, callback):
            return callback(owner, deadline=time.monotonic() + 10, should_stop=lambda: False)

        def producer(_config, **_kwargs):
            return {"success": True, "candidate_only": True, "production_authorized": False,
                    "activation_allowed": False, "full_coverage_verified": False,
                    "owner_receipt_verified": True, "index_path": "private-stage.sqlite3",
                    "artifact_binding": {"artifact_sha256": "a" * 64}}

        with patch.object(service_repository, "current_execution_budget", return_value=object()), \
             patch.object(embeddings, "EmbeddingModel", self._Owner), \
             patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", runner), \
             patch.object(nomic_shadow_producer, "produce_nomic_shadow_final_index_set", producer):
            result = service.prepare_nomic_shadow_index_candidate(WORKSPACE, "cpu", RUN_ID, expiry())
        self.assertFalse(result["success"])
        self.assertEqual(result["error_code"], "nomic_shadow_workspace_roster_changed")
        self.assertTrue(result["terminal"])
        self.assertTrue(result["stale_candidate_retained"])
        self.assertEqual(result["index_path"], "private-stage.sqlite3")
        self.assertEqual(result["artifact_binding"]["artifact_sha256"], "a" * 64)
        self.assertNotIn("cleanup_unconfirmed", result)
        self.assertFalse(result["activation_allowed"])

    def test_malformed_runner_result_is_uncertain_hold(self):
        receipt = {"source_id": "doc-a", "schema": "hub-rag-original-document-source/1", "workspace": WORKSPACE,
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
