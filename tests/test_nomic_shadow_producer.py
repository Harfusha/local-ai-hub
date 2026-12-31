from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import threading

from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
from local_ai_hub.nomic_shadow_producer import produce_nomic_shadow_index

RUNTIME = "a" * 64


def _snapshot(text: str, generation: int = 1, source_id: str | None = None):
    raw = text.encode()
    receipt = {
        "schema": "hub-rag-original-document-source/1", "workspace": "default",
        "path": "doc:source", "root_path_sha256": "b" * 64,
        "source_id": source_id or "ragdoc:" + hashlib.sha256(b"one").hexdigest(),
        "generation": generation, "raw_content_sha256": hashlib.sha256(raw).hexdigest(),
        "indexed_input_sha256": hashlib.sha256(raw).hexdigest(),
        "content_bytes": len(raw), "updated_at_ns": generation,
    }
    return receipt, {"receipt": dict(receipt), "raw_content": text,
                     "indexed_input": text, "title": "source", "metadata_json": "{}"}


class SourceStore:
    def __init__(self, receipt, snapshot):
        self.receipt, self.snapshot = receipt, snapshot
        self.lock = threading.RLock()
        self.read_count = 0
        self.final_read_locked = False
        self.on_final_read = None

    def _read_original_document_source(self, receipt):
        self.read_count += 1
        if self.read_count > 1:
            self.final_read_locked = self.lock._is_owned()
            if self.on_final_read is not None:
                self.on_final_read()
        if receipt != self.receipt:
            return None
        return {**self.snapshot, "receipt": dict(self.snapshot["receipt"])}

    def _get_workspace_lock(self, _workspace):
        return self.lock

    def update(self, text):
        with self.lock:
            updated, snapshot = _snapshot(text, self.receipt["generation"] + 1,
                                          self.receipt["source_id"])
            self.receipt, self.snapshot = updated, snapshot


class Owner:
    def __init__(self, device="cpu"):
        self.cpu_selected = device == "cpu"
        self._owner_process = (4321, 987654321)
        self._receipt = {
            "model": NOMIC_V2_MOE_MODEL,
            "model_digest": NOMIC_Q5_SHA256,
            "device": "cpu" if self.cpu_selected else "CUDA0",
            "runtime_fingerprint": RUNTIME,
            "native_process_identity": self._owner_process,
            "candidate_shadow_session_id": "c" * 32,
        }
        self._session_deadline = time.monotonic() + 30
        self._session_should_stop = None
        self.active = False
        self.terminal = None

    @contextmanager
    def candidate_shadow_session(self, _deadline, _stop):
        self.active = True
        try:
            yield self
        finally:
            self.active = False
            startup = json.dumps(self._receipt, sort_keys=True, separators=(",", ":"),
                                 ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.terminal = {
                "schema": "hub-nomic-shadow-terminal-owner-receipt/1",
                "session_id": self._receipt["candidate_shadow_session_id"],
                "startup_receipt_sha256": hashlib.sha256(startup).hexdigest(),
                "runtime_fingerprint": RUNTIME, "model_digest": NOMIC_Q5_SHA256,
                "device": "cpu" if self.cpu_selected else "cuda:0",
                "native_process_identity": self._owner_process,
                "terminal_ns": time.perf_counter_ns(), "cleanup_confirmed": True,
            }
            self._receipt = None

    def candidate_shadow_terminal_receipt(self):
        return self.terminal

    def document_token_count(self, text, *, route):
        assert self.active and route["candidate_only"] is True
        assert route["production_authorized"] is False
        return max(1, len(text.split()))

    def embed(self, texts, *, query, deadline, should_stop):
        assert self.active and query is False
        return {"success": True, "vectors": [[0.0] * 256 for _ in texts]}


class FakeStore:
    def __init__(self, config, *, services, on_index=None):
        self.config, self.services, self.on_index = config, services, on_index

    def workspace_id(self, _root):
        return "candidate"

    def index(self, root, *, workspace):
        assert workspace == "candidate"
        shadow = self.config["nomic_candidate_shadow"]
        assert shadow["candidate_only"] is True and shadow["production_authorized"] is False
        paths = list(Path(root).glob("*.txt"))
        text = paths[0].read_text(encoding="utf-8")
        chunks = self.services.prepare_nomic_document_chunks(
            [text], language="en", splitter=lambda values, fits, require_fit: values)
        assert chunks["success"] is True
        assert self.services.embed([text])["success"] is True
        with closing(sqlite3.connect(shadow["staging_db_path"])) as con:
            con.execute("CREATE TABLE source_text(value TEXT NOT NULL)")
            con.execute("INSERT INTO source_text VALUES(?)", (text,))
            con.execute("CREATE TABLE files(workspace TEXT,path TEXT,source_hash TEXT)")
            con.execute("INSERT INTO files VALUES(?,?,?)", (
                workspace, paths[0].name,
                hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()))
            con.commit()
        if self.on_index:
            self.on_index()
        return {"success": True, "candidate_only": True, "production_authorized": False}


def _run(tmp_path, store, receipt, owner=None, on_index=None):
    config = {"server": {"state_dir": str(tmp_path)}, "models": {}, "rag": {}}
    return produce_nomic_shadow_index(
        config, store, [receipt], owner=owner or Owner(), deadline=time.monotonic() + 30,
        store_factory=lambda config, services: FakeStore(config, services=services,
                                                         on_index=on_index))


def test_original_standalone_source_is_bound_and_published_under_lock(tmp_path):
    receipt, snapshot = _snapshot("original standalone submission")
    source = SourceStore(receipt, snapshot)
    result = _run(tmp_path, source, receipt)

    assert result["success"] is True
    assert result["candidate_only"] is True and result["production_authorized"] is False
    assert source.final_read_locked is True
    with closing(sqlite3.connect(result["index_path"])) as con:
        assert con.execute("SELECT value FROM source_text").fetchone()[0] == snapshot["indexed_input"]
        identity = json.loads(con.execute(
            "SELECT value FROM rag_meta WHERE key='nomic_candidate_shadow_identity'"
        ).fetchone()[0])
        source_map = con.execute("""
            SELECT candidate_workspace,candidate_path,original_workspace,root_path_sha256,
                   source_id,generation,raw_content_sha256,indexed_input_sha256,
                   content_bytes,updated_at_ns,candidate_content_hash
              FROM nomic_shadow_source_map
        """).fetchone()
    assert identity["source_set_sha256"] == result["source_set_sha256"]
    assert source_map[:10] == (
        "candidate", "source-00000.txt", receipt["workspace"], receipt["root_path_sha256"],
        receipt["source_id"], receipt["generation"], receipt["raw_content_sha256"],
        receipt["indexed_input_sha256"], receipt["content_bytes"], receipt["updated_at_ns"])
    assert source_map[10] == receipt["indexed_input_sha256"]
    with closing(sqlite3.connect(result["index_path"])) as con:
        candidate_source_hash = con.execute(
            "SELECT source_hash FROM files WHERE workspace=? AND path=?",
            ("candidate", "source-00000.txt"),
        ).fetchone()[0]
    assert candidate_source_hash == hashlib.sha1(
        snapshot["indexed_input"].encode(), usedforsecurity=False).hexdigest()


def test_missing_original_source_and_legacy_fragments_are_denied(tmp_path):
    receipt, snapshot = _snapshot("legacy fragments")
    source = SourceStore(receipt, snapshot)
    source._read_original_document_source = lambda _receipt: None
    result = _run(tmp_path, source, receipt)
    assert result["success"] is False
    assert result["error_code"] == "nomic_shadow_original_source_unavailable"
    assert not list(Path(tmp_path).rglob("*.sqlite3"))


def test_same_id_source_update_during_staging_blocks_publication(tmp_path):
    receipt, snapshot = _snapshot("captured standalone text")
    source = SourceStore(receipt, snapshot)
    result = _run(tmp_path, source, receipt,
                  on_index=lambda: source.update("new generation for same id"))
    assert result["success"] is False
    assert "source changed" in result["error"]
    assert not list(Path(tmp_path).rglob("*.sqlite3"))


def test_cpu_and_cuda_shadow_spaces_are_distinct(tmp_path):
    receipt, snapshot = _snapshot("same standalone text")
    source = SourceStore(receipt, snapshot)
    cpu = _run(tmp_path, source, receipt, Owner("cpu"))
    cuda = _run(tmp_path, source, receipt, Owner("cuda:0"))
    assert cpu["success"] is True and cuda["success"] is True
    assert cpu["embedding_space_id"] != cuda["embedding_space_id"]
    assert cpu["index_path"] != cuda["index_path"]


def test_same_id_update_at_finalization_serializes_after_candidate_publication(tmp_path):
    receipt, snapshot = _snapshot("source at finalization boundary")
    source = SourceStore(receipt, snapshot)
    attempted, finished = threading.Event(), threading.Event()
    updater = None

    def update():
        attempted.set()
        source.update("new generation after publication")
        finished.set()

    def start_update_while_finalization_lock_is_held():
        nonlocal updater
        updater = threading.Thread(target=update)
        updater.start()
        assert attempted.wait(timeout=2)
        assert updater.is_alive() and not finished.is_set()

    source.on_final_read = start_update_while_finalization_lock_is_held
    result = _run(tmp_path, source, receipt)
    assert updater is not None
    updater.join(timeout=2)

    assert result["success"] is True
    assert source.final_read_locked is True
    assert finished.is_set()
    assert source.receipt["generation"] == 2
    assert Path(result["index_path"]).is_file()


def test_terminal_startup_digest_mismatch_blocks_publication(tmp_path):
    receipt, snapshot = _snapshot("startup binding mismatch")
    source = SourceStore(receipt, snapshot)
    owner = Owner()
    original_session = owner.candidate_shadow_session

    @contextmanager
    def mismatched_session(deadline, stop):
        with original_session(deadline, stop):
            yield owner
        owner.terminal["startup_receipt_sha256"] = "0" * 64

    owner.candidate_shadow_session = mismatched_session
    result = _run(tmp_path, source, receipt, owner)

    assert result["success"] is False
    assert "does not bind captured startup" in result["error"]
    assert not list(Path(tmp_path).rglob("*.sqlite3"))
