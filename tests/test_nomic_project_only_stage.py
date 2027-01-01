from contextlib import closing
import hashlib
import sqlite3

import pytest

from local_ai_hub.nomic_shadow_producer import produce_nomic_shadow_final_index_set
from local_ai_hub.rag_workspaces import _write_original_document_source
from tests.test_audit_round3_rag import FixtureEmbeddings, FixtureStore
from tests.test_nomic_shadow_producer import Owner
from tests.test_nomic_staged_shadow_coverage import _CandidateSQLiteFixture
from tools.embedding_reset import RESET_VERSION
from tools.nomic_staged_shadow_coverage import verify_staged_nomic_shadow_coverage


def _project_store(tmp_path, *, retained_config=None):
    root = tmp_path / "project"
    root.mkdir()
    (root / "example.py").write_text("def example():\n    return 42\n", encoding="utf-8")
    config = retained_config if retained_config is not None else {"server": {}, "models": {}, "rag": {}}
    config["server"]["state_dir"] = str(tmp_path / "state")
    store = FixtureStore(config, FixtureEmbeddings())
    assert store.index(str(root), workspace="project-only")["success"]
    with closing(sqlite3.connect(store.db_path)) as con:
        assert con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='rag_original_sources'"
        ).fetchone() is None
        assert con.execute("SELECT COUNT(*) FROM rag_documents WHERE workspace=?",
                           ("project-only",)).fetchone()[0] == 0
        con.execute("INSERT OR REPLACE INTO rag_meta VALUES(?,?)",
                    ("embedding_reset_version", RESET_VERSION))
        con.commit()
    return config, store, root


def test_missing_original_schema_is_unknown(tmp_path):
    _, store, _ = _project_store(tmp_path)
    inventory = store.list_original_document_source_receipts("project-only", standalone_only=True)
    assert inventory == {"status": "unknown", "count": None, "receipts": None,
                         "reason": "original_source_inventory_schema_unavailable"}


class _LazyCandidate(_CandidateSQLiteFixture):
    def __init__(self, config, *, source):
        super().__init__(config, source=source)
        with closing(sqlite3.connect(self.db_path)) as con:
            con.execute("DROP TRIGGER IF EXISTS rag_original_sources_delete_document")
            con.execute("DROP TABLE IF EXISTS rag_original_sources")
            con.commit()


def _empty_standalone_store(tmp_path, *, retained_config=None):
    config, store, root = _project_store(tmp_path, retained_config=retained_config)
    # Establish the canonical schema through its writer, then remove only
    # this synthetic source. Missing schema alone cannot prove an empty set.
    with closing(sqlite3.connect(store.db_path)) as con:
        _write_original_document_source(
            con, root_path_sha256="a" * 64, workspace="project-only", path="doc:fixture",
            raw_content="fixture", indexed_input="fixture", title="fixture", metadata_json="{}")
        con.execute("DELETE FROM rag_original_sources WHERE workspace=? AND path=?",
                    ("project-only", "doc:fixture"))
        con.commit()
    inventory = store.list_original_document_source_receipts("project-only", standalone_only=True)
    assert inventory["status"] == "verified", inventory
    assert inventory["count"] == 0
    assert inventory["receipts"] == []
    return config, store, root, inventory


@pytest.fixture(params=["cpu", "cuda:0"])
def project_only_stage(tmp_path, request):
    config, store, root, inventory = _empty_standalone_store(tmp_path)
    legacy_before = hashlib.sha256(store.db_path.read_bytes()).hexdigest()
    result = produce_nomic_shadow_final_index_set(
        config, workspace_entries=[{"workspace": "project-only", "root": str(root),
                                    "source_store": store, "source_receipts": inventory["receipts"]}],
        owner=Owner(request.param), deadline=123.0,
        store_factory=lambda config, **kwargs: _LazyCandidate(config, source=store))
    assert result["success"], result
    assert result["owner_terminal_receipt"]["device"] == request.param
    assert result["identity"]["device"] == request.param
    return config, result, root, store, legacy_before


def _offline_incumbent(monkeypatch, device):
    from contextlib import contextmanager
    import threading
    from types import SimpleNamespace
    from local_ai_hub import nomic_candidate_execution as execution, nomic_managed_owner as native
    from local_ai_hub.priority_gate import CooperativePriorityGate
    from tests import test_nomic_shadow_producer as producer_fixture
    from tests.test_nomic_shadow_cuda_incumbent import _Incumbent
    from tests.test_nomic_shadow_projection import _config

    incumbent = _Incumbent()
    incumbent.config = _config(device)
    incumbent.device = incumbent.config["models"]["embedding_device"]
    incumbent.backend = incumbent.config["models"]["embedding_backend"]
    profile = incumbent.config["nomic_shadow"]
    monkeypatch.setattr(producer_fixture, "RUNTIME", profile["runtime_fingerprint"])
    if device == "cpu":
        incumbent._cpu_gate = CooperativePriorityGate()
        incumbent._nomic_cpu_scheduler = object()
        lost = threading.Event()
        lease = SimpleNamespace(current=lambda: not lost.is_set(), lost=lost,
                                release=lambda **kw: lost.set())
        monkeypatch.setattr(native.NomicCpuCapacityLease, "acquire", lambda *a, **k: lease)
        monkeypatch.setattr(native, "observe_nomic_cpu_runtime", lambda config: dict(profile))
        monkeypatch.setattr(execution, "os", SimpleNamespace(
            path=execution.os.path, getpid=execution.os.getpid, stat=lambda _: SimpleNamespace(st_size=123)))

    class OfflineNative(Owner):
        def __init__(self, projected, reservation):
            assert projected["models"]["embedding_device"] == device
            assert projected["models"]["embedding"] != incumbent.model_name
            assert reservation.current()
            super().__init__(device)
            self.reservation = reservation
            self.cleanup_event = threading.Event()

        def close(self):
            if device == "cpu":
                self.reservation.release(cleanup_confirmed=True)
            self.cleanup_event.set()

        @contextmanager
        def candidate_shadow_session(self, deadline, should_stop):
            try:
                with super().candidate_shadow_session(deadline, should_stop):
                    yield self
            finally:
                self.close()

        def candidate_shadow_terminal_receipt(self):
            assert self.cleanup_event.is_set()
            return native.NomicShadowTerminalReceipt(**self.terminal)

    monkeypatch.setattr(native, "NomicManagedOwner", OfflineNative)
    return incumbent


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
@pytest.mark.parametrize("use_incumbent", [False, True])
def test_admin_to_closed_stage_preserves_real_owner_receipt(tmp_path, monkeypatch, device, use_incumbent):
    """Use the actual handler, service, callback, finalizer and verifier offline."""
    import json
    from pathlib import Path
    from types import SimpleNamespace
    from tools.nomic_staged_shadow_coverage import verify_recorded_nomic_shadow_coverage
    import threading
    import time
    from local_ai_hub import embeddings, http_server, nomic_candidate_execution, nomic_shadow_producer
    from local_ai_hub.nomic_managed_owner import NomicShadowTerminalReceipt
    from tests.test_nomic_shadow_api import ShadowServiceTests, _Handler, payload

    incumbent = _offline_incumbent(monkeypatch, device) if use_incumbent else None
    config, store, root, inventory = _empty_standalone_store(
        tmp_path, retained_config=incumbent.config if incumbent else None)
    retained_sha = hashlib.sha256(store.db_path.read_bytes()).hexdigest()
    service = ShadowServiceTests()._service(
        inventory, project_rows=[{"workspace": "project-only", "root": str(root)}])
    service.config = config
    if incumbent is not None:
        service.embeddings = incumbent
    else:
        service.embeddings.config = config
        service.embeddings.device = device
    service.rag = store
    monkeypatch.setattr(store, "workspace_id", lambda path: "project-only" if path == str(root) else None)
    if incumbent is None:
        monkeypatch.setattr(embeddings, "EmbeddingModel", type(service.embeddings))

    class OfflineOwner(Owner):
        def candidate_shadow_terminal_receipt(self):
            return NomicShadowTerminalReceipt(**self.terminal)

    def run(_embedder, *, callback, cancel_event, wait_timeout_seconds, **kwargs):
        return nomic_candidate_execution._run_candidate_shadow_callback(
            callback, OfflineOwner(device), time.monotonic() + wait_timeout_seconds, cancel_event.is_set)

    staged = []

    def build(config, **kwargs):
        result = produce_nomic_shadow_final_index_set(
            config, **kwargs, store_factory=lambda config, **kw: _LazyCandidate(config, source=store))
        staged.append(result)
        return result

    if incumbent is None:
        monkeypatch.setattr(nomic_candidate_execution, "run_nomic_shadow_index_candidate", run)
    monkeypatch.setattr(nomic_shadow_producer, "produce_nomic_shadow_final_index_set", build)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(services=service))
    monkeypatch.setattr(http_server, "_invoke_cancellable_request",
                        lambda registry, callback, body, **kw: callback(body, cancel_event=threading.Event()))
    response = _Handler()._handle_nomic_shadow_index_action(payload(workspace="project-only", device=device))
    assert response["success"] is True, response
    assert response["status"] == "candidate_index_prepared_unqualified"
    if incumbent is not None:
        assert incumbent._nomic_candidate_owner is None
        assert incumbent._nomic_candidate_active is incumbent._nomic_candidate_hold is False
        assert incumbent.config is config and incumbent.device != device
        if device == "cuda:0":
            assert incumbent.events == ["shadow_claim", "parent_release"]
    assert response["source_count"] == 0
    assert response["activation_allowed"] is response["qualified"] is False
    assert not ({"index_path", "owner_terminal_receipt", "artifact_binding"} & response.keys())
    assert len(staged) == 1
    assert response["artifact_sha256"] == staged[0]["artifact_binding"]["artifact_sha256"]
    assert response["owner_receipt_sha256"] == staged[0]["artifact_binding"]["terminal_receipt_sha256"]
    report = verify_staged_nomic_shadow_coverage(
        config, staged_result=staged[0], workspace_roots={"project-only": str(root)}, source_snapshot={})
    assert report["coverage_verified"] is True
    assert report["activation_allowed"] is False
    status, body = http_server._api_result_http_response(response)
    assert status == 200
    projected = http_server.project_agent_response(body, enabled=False, include_response_budget=False)
    wire = json.loads(http_server._json_bytes({**projected, "request_id": "test-stage"}))
    recorded = verify_recorded_nomic_shadow_coverage(
        config, operator_summary=wire, device=device, stage_name=Path(staged[0]["index_path"]).name,
        workspace_roots={"project-only": str(root)}, source_snapshot={})
    assert recorded["standalone_source_inventory"]["payload_status"] == "matched"
    assert recorded["standalone_candidate_coverage"]["status"] == "verified_zero"
    assert recorded["candidate_only"] is True
    assert recorded["coverage_verified"] is True
    assert recorded["production_authorized"] is False
    assert recorded["activation_allowed"] is False
    assert recorded["artifact_sha256"] == response["artifact_sha256"]
    assert not ({"index_path", "owner_terminal_receipt", "artifact_binding"} & recorded.keys())
    if use_incumbent:
        from copy import deepcopy

        changes = ["runtime", "disabled", "missing", "device"]
        if device == "cpu":
            changes.append("capabilities")
        for change in changes:
            altered = deepcopy(config)
            if change == "runtime":
                altered["nomic_shadow"]["runtime_fingerprint"] = "0" * 64
            elif change == "disabled":
                altered["nomic_shadow"]["enabled"] = False
            elif change == "missing":
                del altered["nomic_shadow"]
            elif change == "device":
                altered["nomic_shadow"]["device"] = "cuda:0" if device == "cpu" else "cpu"
            else:
                altered["nomic_shadow"]["cpu_capabilities_sha256"] = "0" * 64
            with pytest.raises(ValueError):
                verify_recorded_nomic_shadow_coverage(
                    altered, operator_summary=wire, device=device, stage_name=Path(staged[0]["index_path"]).name,
                    workspace_roots={"project-only": str(root)}, source_snapshot={})
    assert hashlib.sha256(store.db_path.read_bytes()).hexdigest() == retained_sha


def test_wrong_terminal_identity_cannot_bind_or_verify_stage(project_only_stage):
    from pathlib import Path
    from local_ai_hub.nomic_shadow_finalizer import bind_verified_nomic_terminal_receipt

    config, result, root, _, _ = project_only_stage
    terminal = result["owner_terminal_receipt"]
    stage = Path(result["index_path"])
    for change in (
        {"device": "CUDA0"},
        {"device": "cpu" if terminal["device"] == "cuda:0" else "cuda:0"},
        {"terminal_ns": True},
        {"terminal_ns": 0},
        {"native_process_identity": None},
        {"native_process_identity": [float(x) for x in terminal["native_process_identity"]]},
    ):
        altered = {**terminal, **change}
        with pytest.raises(ValueError, match="terminal receipt does not match"):
            bind_verified_nomic_terminal_receipt(stage, altered, result["identity"])
        with pytest.raises(ValueError, match="terminal owner differs"):
            verify_staged_nomic_shadow_coverage(
                config, staged_result={**result, "owner_terminal_receipt": altered},
                workspace_roots={"project-only": str(root)}, source_snapshot={})
    assert hashlib.sha256(stage.read_bytes()).hexdigest() == result["artifact_binding"]["artifact_sha256"]


def test_project_only_stage_rejects_contradictory_summary_or_binding(project_only_stage):
    config, result, root, _, _ = project_only_stage
    binding = result["artifact_binding"]
    accepted = []
    for key, value in (
        ("workspace_count", True),
        ("standalone_receipt_count", False),
        ("standalone_receipt_count", 1),
        ("standalone_inventory_verified", False),
        ("source_roster_sha256", "0" * 64),
        ("full_coverage_verified", True),
        ("artifact_binding", {**binding, "candidate_only": False}),
        ("artifact_binding", {**binding, "activation_allowed": True}),
        ("artifact_binding", {**binding, "production_authorized": True}),
    ):
        try:
            verify_staged_nomic_shadow_coverage(
                config, staged_result={**result, key: value},
                workspace_roots={"project-only": str(root)}, source_snapshot={})
        except ValueError:
            continue
        accepted.append(key)
    assert not accepted, accepted


def test_project_only_stage_verifies_empty_standalone_inventory(project_only_stage):
    config, result, root, store, legacy_before = project_only_stage
    report = verify_staged_nomic_shadow_coverage(
        config, staged_result=result, workspace_roots={"project-only": str(root)}, source_snapshot={})
    assert report["coverage_verified"] is True
    assert report["standalone_candidate_coverage"] == {
        "status": "verified_zero", "source_count": 0, "candidate_count": 0}
    schema = """SELECT name,sql FROM sqlite_master
                WHERE name IN ('rag_original_sources','rag_original_sources_delete_document')
                ORDER BY name"""
    with closing(sqlite3.connect(store.db_path)) as old, closing(
            sqlite3.connect(result["index_path"])) as candidate:
        expected = old.execute(schema).fetchall()
        assert len(expected) == 2
        assert candidate.execute(schema).fetchall() == expected
        assert candidate.execute("SELECT COUNT(*) FROM rag_original_sources").fetchone() == (0,)
    assert report["activation_allowed"] is False
    assert hashlib.sha256(store.db_path.read_bytes()).hexdigest() == legacy_before
