from __future__ import annotations

from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import threading

import pytest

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
        return {"success": True, **self._receipt, "embedding_backend": "llama_cpp",
                "embedding_device": "cpu" if self.cpu_selected else "cuda:0",
                "embeddings": [[1.0] + [0.0] * 255 for _ in texts]}


def _split_fitted(values, fits, require_fit):
    assert require_fit is True
    if not all(fits(value) for value in values):
        return []
    return values


class FakeStore:
    def __init__(self, config, *, services, on_index=None, splitter=_split_fitted, observations=None):
        self.config, self.services, self.on_index = config, services, on_index
        self.splitter, self.observations = splitter, observations

    def workspace_id(self, _root):
        return "candidate"

    def index(self, root, *, workspace):
        assert workspace == "candidate"
        shadow = self.config["nomic_candidate_shadow"]
        assert shadow["candidate_only"] is True and shadow["production_authorized"] is False
        paths = list(Path(root).glob("*.txt"))
        text = paths[0].read_text(encoding="utf-8")
        chunks = self.services.prepare_nomic_document_chunks(
            [text], language="en", splitter=self.splitter)
        if self.observations is not None:
            self.observations.append(chunks)
        if chunks["success"] is not True:
            return chunks
        embedding = self.services.embed([text])
        if self.observations is not None:
            self.observations.append(embedding)
        if embedding["success"] is not True:
            return embedding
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


def _run(tmp_path, store, receipt, owner=None, on_index=None, splitter=_split_fitted, observations=None):
    config = {"server": {"state_dir": str(tmp_path)}, "models": {}, "rag": {}}
    return produce_nomic_shadow_index(
        config, store, [receipt], owner=owner or Owner(), deadline=time.monotonic() + 30,
        store_factory=lambda config, services: FakeStore(config, services=services,
                                                         on_index=on_index, splitter=splitter,
                                                         observations=observations))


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


@pytest.mark.parametrize("kind", ["untested", "unrelated", "empty", "over_budget"])
def test_splitter_must_return_only_tested_original_fitting_parts(tmp_path, kind):
    receipt, snapshot = _snapshot("original standalone submission")
    source = SourceStore(receipt, snapshot)
    observed = []

    def invalid_splitter(values, fits, require_fit):
        assert require_fit is True
        if kind == "untested":
            return values
        if kind == "unrelated":
            assert fits(values[0])
            return ["unrelated content"]
        if kind == "empty":
            return []
        return ["word " * 513] if not fits("word " * 513) else values

    result = _run(tmp_path, source, receipt, splitter=invalid_splitter, observations=observed)
    assert observed and observed[0]["success"] is False
    assert result["success"] is False
    assert not list(Path(tmp_path).rglob("*.sqlite3"))


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
@pytest.mark.parametrize("fault", [
    "zero", "partial", "missing_model", "wrong_model", "wrong_digest", "wrong_device",
    "wrong_backend", "wrong_process", "wrong_session", "wrong_runtime", "too_few", "too_many",
    "short", "not_unit", "nonfinite", "huge", "partial_success", "fallback", "wrong_space",
    "wrong_candidate", "session_drift", "uncertain",
])
def test_owner_embedding_envelope_must_bind_complete_valid_vectors(tmp_path, device, fault):
    class FaultyOwner(Owner):
        def embed(self, texts, **kwargs):
            result = super().embed(texts, **kwargs)
            if fault == "zero":
                result["embeddings"] = [[0.0] * 256 for _ in texts]
            elif fault == "partial":
                result.update(success=False, partial=True)
            elif fault == "short":
                result["embeddings"][0].pop()
            elif fault == "not_unit":
                result["embeddings"][0][0] = 0.5
            elif fault == "nonfinite":
                result["embeddings"][0][0] = float("nan")
            elif fault == "huge":
                result["embeddings"][0][0] = 10 ** 400
            elif fault == "partial_success":
                result["partial"] = True
            elif fault == "fallback":
                result["fallback"] = True
            elif fault == "wrong_space":
                result["embedding_space_id"] = "another-space"
            elif fault == "wrong_candidate":
                result["candidate_identity_sha256"] = "e" * 64
            elif fault == "session_drift":
                self._receipt["candidate_shadow_session_id"] = "d" * 32
            elif fault == "uncertain":
                result.update(success=False, outcome_unknown=True, retryable=False)
            elif fault == "missing_model":
                del result["model"]
            elif fault == "wrong_model":
                result["model"] = "other-model"
            elif fault == "wrong_digest":
                result["model_digest"] = "d" * 64
            elif fault == "wrong_device":
                result["embedding_device"] = "cuda:0" if device == "cpu" else "cpu"
            elif fault == "wrong_backend":
                result["embedding_backend"] = "sentence_transformers"
            elif fault == "wrong_process":
                result["native_process_identity"] = (9999, 123)
            elif fault == "wrong_session":
                result["candidate_shadow_session_id"] = "e" * 32
            elif fault == "wrong_runtime":
                result["runtime_fingerprint"] = "f" * 64
            elif fault == "too_few":
                result["embeddings"] = []
            elif fault == "too_many":
                result["embeddings"].append([1.0] + [0.0] * 255)
            return result

    receipt, snapshot = _snapshot("original standalone submission")
    observed = []
    result = _run(tmp_path, SourceStore(receipt, snapshot), receipt,
                  owner=FaultyOwner(device), observations=observed)
    assert len(observed) == 2 and observed[0]["success"] is True
    assert observed[1]["success"] is False
    assert "embeddings" not in observed[1]
    if fault == "uncertain":
        assert observed[1]["outcome_unknown"] is True
    assert result["success"] is False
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
