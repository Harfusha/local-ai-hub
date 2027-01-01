from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import sqlite3
from pathlib import Path

import pytest

from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
from local_ai_hub.nomic_retrieval_config import nomic_shadow_candidate_space_id
from local_ai_hub.nomic_shadow_finalizer import (
    _final_source_roster_digest, candidate_build_fingerprint, build_final_nomic_candidate_index,
    build_final_nomic_candidate_index_set,
    validate_final_source_snapshots,
)
from local_ai_hub.nomic_shadow_producer import (
    _owner_receipt_sha256, produce_nomic_shadow_final_index,
    produce_nomic_shadow_final_index_set,
)
from local_ai_hub.rag_workspaces import _original_document_source_id

def test_candidate_build_fingerprint_binds_chunk_policy_and_owner():
    config = {"server": {"state_dir": "unused"}, "models": {}, "rag": {"chunk_chars": 4500}}
    owner = {"device": "cpu", "identity_sha256": "a" * 64, "owner_session_id": "one"}
    fingerprint = candidate_build_fingerprint(config, owner)
    assert fingerprint == candidate_build_fingerprint(config, dict(owner))
    assert fingerprint != candidate_build_fingerprint({**config, "rag": {"chunk_chars": 5000}}, owner)
    assert fingerprint != candidate_build_fingerprint(config, {**owner, "owner_session_id": "two"})


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_profiled_build_requires_the_observed_device_and_runtime(device):
    from tests.test_nomic_shadow_projection import _config

    config = _config(device)
    profile = config["nomic_shadow"]
    owner = {"device": device, "runtime_fingerprint": profile["runtime_fingerprint"]}
    fingerprint = candidate_build_fingerprint(config, owner)
    for field, value in (("runtime_fingerprint", "1" * 64),
                         ("device", "cpu" if device == "cuda:0" else "cuda:0")):
        with pytest.raises(ValueError):
            candidate_build_fingerprint(config, {**owner, field: value})
    for key, value in (("url", "http://127.0.0.1:29999"), ("model_dir", r"C:\AI\models\other")):
        changed = {**config, "nomic_shadow": {**profile, key: value}}
        assert candidate_build_fingerprint(changed, owner) != fingerprint
    assert candidate_build_fingerprint(config, owner) == fingerprint


WORKSPACE = "workspace-final-test"
RUNTIME = "a" * 64
SPACE = nomic_shadow_candidate_space_id("cpu", RUNTIME)


def _snapshot(root: Path, *, workspace=WORKSPACE, path="doc:notes", raw="original standalone body"):
    title = path.removeprefix("doc:")
    indexed = f"Title: {title}\nContent:\n{raw.strip()}"
    root_sha = hashlib.sha256(__import__("os").path.normcase(str(root)).encode()).hexdigest()
    receipt = {
        "schema": "hub-rag-original-document-source/1", "workspace": workspace,
        "path": path, "root_path_sha256": root_sha,
        "source_id": _original_document_source_id(root_sha, workspace, path),
        "generation": 3, "raw_content_sha256": hashlib.sha256(raw.encode()).hexdigest(),
        "indexed_input_sha256": hashlib.sha256(indexed.encode()).hexdigest(),
        "content_bytes": len(raw.encode()), "updated_at_ns": 123456789,
    }
    return {"path": path, "receipt": receipt, "raw_content": raw,
            "title": title, "metadata": {}, "metadata_json": "{}", "indexed_input": indexed}


def _owner_identity():
    return {"schema": "hub-nomic-candidate-shadow-identity/1", "model": NOMIC_V2_MOE_MODEL,
            "model_sha256": NOMIC_Q5_SHA256, "backend": "llama_cpp", "device": "cpu",
            "runtime_fingerprint": RUNTIME, "dimension": 256, "normalized": True,
            "input_protocol": nomic_input_protocol_id(256),
            "embedding_space_id": SPACE, "identity_sha256": SPACE,
            "owner_session_id": "c" * 32, "owner_startup_receipt_sha256": "d" * 64,
            "native_process_identity": [321, 654987],
            "candidate_only": True, "production_authorized": False}


class _SourceStore:
    def __init__(self, path: Path, snapshot, workspace=WORKSPACE):
        self.path = path
        self.snapshot = snapshot
        self.workspace = workspace
        self._init_db()

    def _init_db(self):
        with closing(sqlite3.connect(self.path)) as con:
            con.executescript("""
                CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE rag_documents(workspace TEXT,path TEXT,content_hash TEXT,language TEXT,route_id TEXT);
                CREATE TABLE project_file_owners(workspace TEXT,root TEXT,path TEXT);
                CREATE TABLE files(workspace TEXT,path TEXT,source_hash TEXT,language TEXT,chunk_count INTEGER);
                CREATE TABLE chunks(workspace TEXT,path TEXT,chunk_no INTEGER);
                CREATE TABLE rag_original_sources(workspace TEXT,path TEXT,root_path_sha256 TEXT,source_id TEXT,
                    raw_content_sha256 TEXT,indexed_input_sha256 TEXT,content_bytes INTEGER,generation INTEGER,updated_at_ns INTEGER);
            """)
            c = self.snapshot
            if c is None:
                con.commit()
                return
            con.execute("INSERT INTO rag_documents VALUES(?,?,?,?,?)",
                        (self.workspace, c["path"], c["receipt"]["indexed_input_sha256"], "en", "legacy"))
            indexed_bytes = c["indexed_input"].encode()
            source_hash = hashlib.sha1(indexed_bytes, usedforsecurity=False).hexdigest()
            con.execute("INSERT INTO files VALUES(?,?,?,?,?)",
                        (self.workspace, c["path"], source_hash, "en", 1))
            con.execute("INSERT INTO chunks VALUES(?,?,?)", (self.workspace, c["path"], 0))
            con.execute("INSERT INTO rag_original_sources VALUES(?,?,?,?,?,?,?,?,?)",
                        (self.workspace, c["path"], c["receipt"]["root_path_sha256"],
                         c["receipt"]["source_id"], c["receipt"]["raw_content_sha256"],
                         c["receipt"]["indexed_input_sha256"], c["receipt"]["content_bytes"],
                         c["receipt"]["generation"], c["receipt"]["updated_at_ns"]))
            con.commit()

    def _connect(self):
        return sqlite3.connect(self.path)

    def require_workspace_root_metadata(self, *, workspace, root):
        assert workspace == self.workspace and Path(root).is_dir()

    @contextmanager
    def _get_workspace_lock(self, _workspace):
        yield

    def _read_original_document_source(self, receipt):
        if self.snapshot is None or receipt != self.snapshot["receipt"]:
            return None
        return {**{key: self.snapshot[key] for key in (
            "raw_content", "title", "metadata_json", "indexed_input")},
                "receipt": dict(receipt)}

    def list_original_document_source_receipts(self, workspace, *, standalone_only=True):
        if workspace != self.workspace or standalone_only is not True:
            return {"status": "unknown", "count": None, "receipts": None}
        receipts = [] if self.snapshot is None else [dict(self.snapshot["receipt"])]
        return {"status": "verified", "count": len(receipts), "receipts": receipts}


class _CandidateStore:
    def __init__(self, config, services, source_store, extra_document=False):
        self.config = config
        self.services = services
        self.source_store = source_store
        self.db_path = Path(config["nomic_candidate_shadow"]["staging_db_path"])
        self.identity = config["nomic_candidate_shadow"]["identity"]
        self.index_fingerprint = self.identity["identity_sha256"]
        self._nomic_candidate_shadow_identity = self.identity
        self.extra_document = extra_document
        with closing(sqlite3.connect(self.db_path)) as con:
            con.executescript("""
                CREATE TABLE rag_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE rag_documents(workspace TEXT,path TEXT,content_hash TEXT,language TEXT,route_id TEXT);
                CREATE TABLE project_file_owners(workspace TEXT,root TEXT,path TEXT);
                CREATE TABLE files(workspace TEXT,path TEXT,source_hash TEXT,language TEXT,chunk_count INTEGER);
                CREATE TABLE chunks(workspace TEXT,path TEXT,chunk_no INTEGER);
                CREATE TABLE rag_original_sources(workspace TEXT,path TEXT,root_path_sha256 TEXT,source_id TEXT,
                    raw_content_sha256 TEXT,indexed_input_sha256 TEXT,content_bytes INTEGER,generation INTEGER,
                    updated_at_ns INTEGER,raw_content TEXT,title TEXT,metadata_json TEXT,PRIMARY KEY(workspace,path));
            """)

    def _embedding_retrieval_route(self, operation, *, language=None):
        return {"operation": operation, "language": language, "model": NOMIC_V2_MOE_MODEL,
                "backend": "llama_cpp", "device": self.identity["device"],
                "embedding_space_id": self.identity["embedding_space_id"],
                "candidate_identity_sha256": self.identity["identity_sha256"],
                "candidate_only": True, "production_authorized": False}

    def require_workspace_root_metadata(self, *, workspace, root):
        assert workspace in ({self.source_store.workspace} if hasattr(self.source_store, "workspace")
                             else set(self.source_store)) and Path(root).is_dir()

    def index(self, _root, *, workspace):
        source_store = (self.source_store[workspace] if isinstance(self.source_store, dict)
                        else self.source_store)
        with closing(sqlite3.connect(self.db_path)) as con, closing(source_store._connect()) as source:
            for table, columns in (("rag_documents", "workspace,path,content_hash,language,route_id"),
                                   ("project_file_owners", "workspace,root,path"),
                                   ("files", "workspace,path,source_hash,language,chunk_count"),
                                   ("chunks", "workspace,path,chunk_no")):
                rows = source.execute(f"SELECT {columns} FROM {table} WHERE workspace=?", (workspace,)).fetchall()
                if table == "rag_documents" and self.extra_document:
                    rows.append((workspace, "doc:extra", "extra-hash", "en", "candidate"))
                con.executemany(f"INSERT INTO {table} VALUES({','.join('?' for _ in rows[0])})", rows) if rows else None
            con.commit()
        return {"success": True}

    def ingest_document(self, *, workspace, **kwargs):
        from local_ai_hub.rag_workspaces import _write_original_document_source

        source = self.source_store[workspace] if isinstance(self.source_store, dict) else self.source_store
        row = source.snapshot
        with closing(self._connect()) as con:
            receipt = _write_original_document_source(
                con, workspace=workspace, path=row["path"], root_path_sha256=row["receipt"]["root_path_sha256"],
                raw_content=kwargs["content"], title=kwargs["title"], indexed_input=row["indexed_input"],
                metadata_json=row["metadata_json"])
            con.commit()
        return {"success": True, "source_receipt": receipt.to_dict(), "embedded": True,
                "degraded": False, "chunks_ingested": 1, "embedded_chunks": 1}

    def _connect(self):
        return sqlite3.connect(self.db_path)


class _Owner:
    def __init__(self):
        self.cpu_selected = True
        self._receipt = {
            "model": NOMIC_V2_MOE_MODEL, "model_digest": NOMIC_Q5_SHA256,
            "device": "cpu", "runtime_fingerprint": RUNTIME,
            "native_process_identity": (321, 654987),
            "candidate_shadow_session_id": "c" * 32,
        }
        self.terminal = None

    @contextmanager
    def candidate_shadow_session(self, _deadline, _should_stop):
        yield self
        self.terminal = {
            "schema": "hub-nomic-shadow-terminal-owner-receipt/1",
            "session_id": self._receipt["candidate_shadow_session_id"],
            "startup_receipt_sha256": _owner_receipt_sha256(self._receipt),
            "runtime_fingerprint": RUNTIME, "model_digest": NOMIC_Q5_SHA256,
            "device": "cpu", "native_process_identity": (321, 654987),
            "terminal_ns": 123456789, "cleanup_confirmed": True,
        }
        self._receipt = None

    def candidate_shadow_terminal_receipt(self):
        return self.terminal


@pytest.mark.parametrize("when", ["before", "during"])
def test_profile_drift_does_not_publish_a_stage(tmp_path, when):
    from tests.test_nomic_project_only_stage import _empty_standalone_store, _LazyCandidate
    from tests.test_nomic_shadow_projection import _config

    config, source, root, inventory = _empty_standalone_store(tmp_path, retained_config=_config("cpu"))
    state = Path(config["server"]["state_dir"])
    before = source.db_path.read_bytes()
    made = []

    def factory(projected, *, services):
        made.append(True)
        config["nomic_shadow"]["cpu_capabilities_sha256"] = "e" * 64
        return _LazyCandidate(projected, source=source)

    if when == "before":
        config["nomic_shadow"]["runtime_fingerprint"] = "1" * 64
    result = produce_nomic_shadow_final_index_set(
        config, workspace_entries=[{"workspace": "project-only", "root": str(root),
                                    "source_store": source, "source_receipts": inventory["receipts"]}],
        owner=_Owner(), deadline=123.0, store_factory=factory)
    assert result["success"] is False
    assert "profile" in result["error"]
    assert "index_path" not in result and "artifact_binding" not in result
    assert bool(made) == (when == "during")
    if when == "before":
        assert not (state / "rag-nomic-shadow").exists()
    assert not list(state.rglob("final-*.sqlite3*"))
    assert source.db_path.read_bytes() == before


def test_registered_owner_final_builder_binds_closed_session_and_returns_staging_only(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    snapshot = _snapshot(root)
    source = _SourceStore(tmp_path / "source.sqlite3", snapshot)
    retained_source_before = source.path.read_bytes()
    owner = _Owner()
    made = []

    def factory(config, *, services):
        store = _CandidateStore(config, services, source)
        made.append(store)
        return store

    result = produce_nomic_shadow_final_index(
        {"server": {"state_dir": str(tmp_path / "state")}, "models": {}},
        source, [snapshot["receipt"]], root=str(root), workspace=WORKSPACE,
        owner=owner, deadline=123.0, store_factory=factory,
    )

    assert result["success"] is True, result
    assert result["owner_receipt_verified"] is True
    assert result["owner_terminal_receipt"]["session_id"] == "c" * 32
    assert owner._receipt is None
    assert result["candidate_only"] is True
    assert result["production_authorized"] is False
    assert result["activation_allowed"] is False
    assert result["full_coverage_verified"] is False
    assert source.path.read_bytes() == retained_source_before
    assert Path(result["index_path"]).is_file()
    binding = result["artifact_binding"]
    assert binding["candidate_only"] is True
    assert binding["activation_allowed"] is False
    assert len(binding["source_roster_sha256"]) == 64
    assert len(binding["terminal_receipt_sha256"]) == 64
    assert hashlib.sha256(Path(result["index_path"]).read_bytes()).hexdigest() == binding["artifact_sha256"]
    with closing(sqlite3.connect(result["index_path"])) as con:
        persisted = dict(con.execute("SELECT key,value FROM rag_meta WHERE key LIKE 'nomic_shadow_final_%'"))
    assert persisted["nomic_shadow_final_build_fingerprint"] == result["build_fingerprint"]
    assert persisted["nomic_shadow_final_source_roster_sha256"] == binding["source_roster_sha256"]
    assert persisted["nomic_shadow_final_terminal_receipt_sha256"] == binding["terminal_receipt_sha256"]
    assert persisted["nomic_shadow_final_artifact_binding_sha256"] == binding["artifact_binding_sha256"]


def test_registered_owner_final_builder_records_verified_zero_standalone_sources(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    source = _SourceStore(tmp_path / "empty-source.sqlite3", None)
    owner = _Owner()

    def factory(config, *, services):
        return _CandidateStore(config, services, source)

    result = produce_nomic_shadow_final_index(
        {"server": {"state_dir": str(tmp_path / "state")}, "models": {}},
        source, [], root=str(root), workspace=WORKSPACE,
        owner=owner, deadline=123.0, store_factory=factory,
    )

    assert result["success"] is True, result
    assert result["standalone_inventory_verified"] is True
    assert result["standalone_receipt_count"] == 0
    assert result["activation_allowed"] is False
    assert result["full_coverage_verified"] is False
    assert result["artifact_binding"]["source_roster_sha256"] == result["source_roster_sha256"]


def test_registered_owner_multi_workspace_producer_uses_one_owner_session_and_stage(tmp_path):
    roots = [tmp_path / "repo-a", tmp_path / "repo-b"]
    for root in roots:
        root.mkdir()
    workspaces = ["workspace-final-a", "workspace-final-b"]
    snapshots = [_snapshot(root, workspace=workspace, raw=f"producer body {workspace}")
                 for root, workspace in zip(roots, workspaces)]
    stores = {workspace: _SourceStore(tmp_path / f"{workspace}.sqlite3", snapshot, workspace)
              for workspace, snapshot in zip(workspaces, snapshots)}
    entries = [{"workspace": workspace, "root": str(root), "source_store": stores[workspace],
                "source_receipts": [snapshot["receipt"]]}
               for workspace, root, snapshot in zip(workspaces, roots, snapshots)]
    owner = _Owner()
    made = []

    def factory(config, *, services):
        store = _CandidateStore(config, services, stores)
        made.append(store)
        return store

    result = produce_nomic_shadow_final_index_set(
        {"server": {"state_dir": str(tmp_path / "state")}, "models": {}},
        workspace_entries=entries, owner=owner, deadline=123.0, store_factory=factory,
    )

    assert result["success"] is True, result
    assert result["owner_receipt_verified"] is True
    assert result["workspace_count"] == 2
    assert result["candidate_only"] is True
    assert result["activation_allowed"] is False
    assert owner._receipt is None
    assert len(made) == 1
    with closing(sqlite3.connect(result["index_path"])) as con:
        assert con.execute("SELECT DISTINCT workspace FROM rag_documents ORDER BY workspace").fetchall() == [
            ("workspace-final-a",), ("workspace-final-b",)]
        assert con.execute("SELECT COUNT(*) FROM nomic_shadow_final_source_map").fetchone() == (2,)


def test_final_source_roster_digest_binds_project_owner_and_source_hash(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    source = _SourceStore(tmp_path / "source.sqlite3", _snapshot(root))
    before = _final_source_roster_digest(source, WORKSPACE)
    with closing(source._connect()) as con:
        con.execute("INSERT INTO project_file_owners VALUES(?,?,?)",
                    (WORKSPACE, str(root), "src/main.py"))
        con.execute("INSERT INTO files VALUES(?,?,?,?,?)",
                    (WORKSPACE, "src/main.py", "e" * 40, "en", 1))
        con.commit()
    after = _final_source_roster_digest(source, WORKSPACE)
    assert before != after


def test_inventory_is_order_independent_but_rejects_duplicate_or_missing_receipts(tmp_path):
    from local_ai_hub.nomic_shadow_finalizer import _require_current_inventory

    rows = [_snapshot(tmp_path, path="doc:first"), _snapshot(tmp_path, path="doc:second")]
    receipts = [row["receipt"] for row in reversed(rows)]

    class Inventory:
        def list_original_document_source_receipts(self, workspace, *, standalone_only):
            assert workspace == WORKSPACE and standalone_only is True
            return {"status": "verified", "count": len(receipts), "receipts": receipts}

    _require_current_inventory(Inventory(), WORKSPACE, rows)
    receipts[1] = receipts[0]
    with pytest.raises(ValueError, match="inventory changed"):
        _require_current_inventory(Inventory(), WORKSPACE, rows)
    receipts.pop()
    with pytest.raises(ValueError, match="inventory incomplete"):
        _require_current_inventory(Inventory(), WORKSPACE, rows)


@pytest.mark.parametrize("fault", ["typed_drift", "lost_after_scan"])
def test_final_inventory_requires_exact_receipts_through_the_locked_recheck(tmp_path, fault):
    root = tmp_path / "repo"
    root.mkdir()
    # A previously empty inventory also needs revalidation. There are no
    # individual documents for the per-source reader to check in this case.
    snapshot = _snapshot(root) if fault == "typed_drift" else None
    source = _SourceStore(tmp_path / "source.sqlite3", snapshot)
    original = source.list_original_document_source_receipts
    calls = []

    def inventory(workspace, *, standalone_only):
        calls.append(workspace)
        observed = original(workspace, standalone_only=standalone_only)
        if fault == "typed_drift":
            observed["receipts"][0]["generation"] = float(snapshot["receipt"]["generation"])
        elif len(calls) > 1:
            return {"status": "unknown", "count": None, "receipts": None}
        return observed

    source.list_original_document_source_receipts = inventory
    result = build_final_nomic_candidate_index(
        config={"server": {"state_dir": str(tmp_path / "state")}, "models": {}},
        root=str(root), workspace=WORKSPACE, source_store=source,
        source_snapshots=[snapshot] if snapshot else [], owner_identity=_owner_identity(),
        services=object(), store_factory=lambda config, services: _CandidateStore(config, services, source),
    )
    assert result["success"] is False
    assert "inventory" in result["error"]
    assert result["staging_retained"] is False
    assert len(calls) == (1 if fault == "typed_drift" else 2)


def test_final_candidate_builder_preserves_original_roster_and_is_not_activation(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    snapshot = _snapshot(root)
    source = _SourceStore(tmp_path / "source.sqlite3", snapshot)
    made = []

    def factory(config, *, services):
        store = _CandidateStore(config, services, source)
        made.append(store)
        return store

    result = build_final_nomic_candidate_index(
        config={"server": {"state_dir": str(tmp_path / "state")}, "models": {}},
        root=str(root), workspace=WORKSPACE, source_store=source,
        source_snapshots=[snapshot], owner_identity=_owner_identity(),
        services=object(), store_factory=factory,
    )

    assert result["success"] is True, result
    assert result["candidate_only"] is True
    assert result["production_authorized"] is False
    assert result["activation_allowed"] is False
    assert result["full_coverage_verified"] is False
    assert result["standalone_receipt_count"] == 1
    assert Path(result["index_path"]).is_file()
    with closing(sqlite3.connect(result["index_path"])) as con:
        row = con.execute("SELECT candidate_path,original_workspace,generation FROM nomic_shadow_final_source_map").fetchone()
        assert row == ("doc:notes", WORKSPACE, 3)
        assert con.execute("SELECT generation,updated_at_ns,raw_content FROM rag_original_sources").fetchone() == (
            3, snapshot["receipt"]["updated_at_ns"], snapshot["raw_content"])


@pytest.mark.parametrize("fault", [
    "degraded", "partial", "wrong_hash", "generation", "missing_receipt",
    "raw_content", "title", "metadata_json", "updated_at_ns", "chunk_count",
])
def test_final_replay_never_restamps_unverified_candidate_rows(tmp_path, fault):
    root = tmp_path / "repo"
    root.mkdir()
    snapshot = _snapshot(root)
    source = _SourceStore(tmp_path / "source.sqlite3", snapshot)
    before = source.path.read_bytes()
    staged = []

    class BrokenReplay(_CandidateStore):
        def ingest_document(self, **kwargs):
            result = super().ingest_document(**kwargs)
            if fault == "degraded":
                result["degraded"] = True
            elif fault == "partial":
                result["embedded_chunks"] = 0
            elif fault == "wrong_hash":
                result["source_receipt"]["raw_content_sha256"] = "0" * 64
            elif fault == "generation":
                result["source_receipt"]["generation"] = True
            elif fault == "missing_receipt":
                result.pop("source_receipt")
            elif fault == "chunk_count":
                result.update(embedded_chunks=2, chunks_ingested=2)
            else:
                assert fault in ("raw_content", "title", "metadata_json", "updated_at_ns")
                with closing(self._connect()) as con:
                    value = 1 if fault == "updated_at_ns" else "changed"
                    con.execute(f"UPDATE rag_original_sources SET {fault}=?", (value,))
                    con.commit()
            return result

    def factory(config, *, services):
        store = BrokenReplay(config, services, source)
        staged.append(store.db_path)
        return store

    result = build_final_nomic_candidate_index(
        config={"server": {"state_dir": str(tmp_path / "state")}, "models": {}},
        root=str(root), workspace=WORKSPACE, source_store=source,
        source_snapshots=[snapshot], owner_identity=_owner_identity(),
        services=object(), store_factory=factory,
    )
    assert result["success"] is False and result["activation_allowed"] is False
    assert "standalone" in result["error"]
    assert not staged[0].exists()
    assert source.path.read_bytes() == before


def test_final_candidate_rejects_extra_unmapped_document_and_removes_stage(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    snapshot = _snapshot(root)
    source = _SourceStore(tmp_path / "source.sqlite3", snapshot)
    made = []

    def factory(config, *, services):
        store = _CandidateStore(config, services, source, extra_document=True)
        made.append(store)
        return store

    result = build_final_nomic_candidate_index(
        config={"server": {"state_dir": str(tmp_path / "state")}, "models": {}},
        root=str(root), workspace=WORKSPACE, source_store=source,
        source_snapshots=[snapshot], owner_identity=_owner_identity(),
        services=object(), store_factory=factory,
    )

    assert result["success"] is False
    assert result["production_authorized"] is False
    assert result["activation_allowed"] is False
    assert not Path(made[0].db_path).exists()


def test_final_candidate_set_builds_both_workspaces_in_one_unqualified_index(tmp_path):
    roots = [tmp_path / "repo-a", tmp_path / "repo-b"]
    for root in roots:
        root.mkdir()
    workspaces = ["workspace-final-a", "workspace-final-b"]
    snapshots = [_snapshot(root, workspace=workspace, raw=f"body {workspace}")
                 for root, workspace in zip(roots, workspaces)]
    stores = {workspace: _SourceStore(tmp_path / f"{workspace}.sqlite3", snapshot, workspace)
              for workspace, snapshot in zip(workspaces, snapshots)}
    entries = [{"workspace": workspace, "root": str(root), "source_store": stores[workspace],
                "source_snapshots": [snapshot]}
               for workspace, root, snapshot in zip(workspaces, roots, snapshots)]
    made = []

    def factory(config, *, services):
        store = _CandidateStore(config, services, stores)
        made.append(store)
        return store

    result = build_final_nomic_candidate_index_set(
        config={"server": {"state_dir": str(tmp_path / "state")}, "models": {}},
        workspace_entries=entries, owner_identity=_owner_identity(),
        services=object(), store_factory=factory,
    )

    assert result["success"] is True, result
    assert result["workspace_count"] == 2
    assert result["candidate_only"] is True
    assert result["production_authorized"] is False
    assert result["activation_allowed"] is False
    assert result["full_coverage_verified"] is False
    assert len(result["source_roster_sha256"]) == 64
    with closing(sqlite3.connect(result["index_path"])) as con:
        assert con.execute("SELECT DISTINCT workspace FROM rag_documents ORDER BY workspace").fetchall() == [
            ("workspace-final-a",), ("workspace-final-b",)]
        assert con.execute("SELECT original_workspace FROM nomic_shadow_final_source_map ORDER BY original_workspace").fetchall() == [
            ("workspace-final-a",), ("workspace-final-b",)]


def test_final_candidate_set_rejects_duplicate_workspace_before_staging(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    snapshot = _snapshot(root)
    source = _SourceStore(tmp_path / "source.sqlite3", snapshot)
    entry = {"workspace": WORKSPACE, "root": str(root), "source_store": source,
             "source_snapshots": [snapshot]}

    result = build_final_nomic_candidate_index_set(
        config={"server": {"state_dir": str(tmp_path / "state")}, "models": {}},
        workspace_entries=[entry, entry], owner_identity=_owner_identity(),
        services=object(), store_factory=lambda *_args, **_kwargs: pytest.fail("must reject before store"),
    )

    assert result["success"] is False
    assert result["activation_allowed"] is False


def test_final_snapshot_validation_rejects_wrong_root_and_duplicates(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    snapshot = _snapshot(root)

    with pytest.raises(ValueError, match="identity"):
        validate_final_source_snapshots(tmp_path, WORKSPACE, [snapshot])
    with pytest.raises(ValueError, match="duplicates"):
        validate_final_source_snapshots(root, WORKSPACE, [snapshot, snapshot])


def test_final_snapshot_validation_rejects_path_relabel(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    snapshot = _snapshot(root)
    snapshot["path"] = "doc:other"
    with pytest.raises(ValueError, match="identity"):
        validate_final_source_snapshots(root, WORKSPACE, [snapshot])
