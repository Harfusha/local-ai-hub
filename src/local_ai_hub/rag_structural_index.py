"""Explicit one-file publication for isolated structural E5 shadow storage."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import math
import re
from pathlib import Path
import stat
import struct
import time
from typing import Any
import uuid

from . import embedding_contracts, reranker_contracts
from .cache import stable_hash
from .rag_chunking import _read_bounded_file, _serialize_embedding
from .rag_outcomes import unconfirmed_embedding_result
from .rag_structural_spans import STRUCTURAL_CONTEXT_PROTOCOL, StructuralSpan, build_structural_spans
from .rag_structural_store import _shadow_identity, _validate_shadow_identity, _unlinked
from .sqlite_support import write_transaction

_MAX_BYTES = 2_000_000
_BATCH = 16


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _embedding_text(text: str) -> str:
    # Matches EmbeddingModel's documented/current CRLF normalization. Raw
    # source, structural offsets and retrieval SHA remain byte-exact.
    return text.replace("\r\n", "\n")


def _read_source(root: Path, path: Path) -> tuple[bytes, tuple[int, ...]]:
    def identity(info: Any) -> tuple[int, ...]:
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
    try:
        root_before = root.lstat()
        if not _unlinked(root_before) or not stat.S_ISDIR(root_before.st_mode) or root.resolve(strict=True) != root:
            raise OSError("unsafe source root")
        before = path.lstat()
        if not _unlinked(before) or not stat.S_ISREG(before.st_mode):
            raise OSError("unsafe source file")
        raw = _read_bounded_file(path, _MAX_BYTES, root=root)
        after = path.lstat()
        root_after = root.lstat()
        if (raw is None or identity(before) != identity(after) or len(raw) != after.st_size
                or not _unlinked(after) or not _unlinked(root_after)
                or (root_before.st_dev, root_before.st_ino) != (root_after.st_dev, root_after.st_ino)
                or root.resolve(strict=True) != root or str(path.resolve(strict=True)) != str(path)):
            raise OSError("source identity changed")
        return raw, (*identity(after), root_after.st_dev, root_after.st_ino)
    except (OSError, ValueError, RuntimeError) as exc:
        raise RuntimeError("source changed or unavailable during exact read") from exc


def _verify_encoder(store: Any, model: Any) -> None:
    config = getattr(model, "config", None)
    if not isinstance(config, dict):
        raise ValueError("isolated shadow encoder configuration required")
    try:
        state = Path(config["server"]["state_dir"]).resolve()
        cache_path = getattr(getattr(getattr(model, "cache", None), "l2", None), "path", None)
        native_cache = Path(config["openvino"]["cache_dir"]).resolve()
        if (state != store.db_path.parent or _shadow_identity(config) != store._storage_variant_identity
                or config["models"].get("allow_hf_downloads") is not False
                or native_cache != state / "openvino-cache"
                or (state / "openvino-models").resolve() != state / "openvino-models"
                or (cache_path is not None and Path(cache_path).resolve() != state / "cache.sqlite")):
            raise ValueError("isolated shadow encoder route/cache mismatch")
    except (KeyError, TypeError) as exc:
        raise ValueError("isolated shadow encoder configuration required") from exc


def _normalized_vector(vector: Any, dimension: int) -> bool:
    try:
        return (isinstance(vector, (list, tuple)) and len(vector) == dimension
                and all(type(v) in (int, float) and math.isfinite(v) for v in vector)
                and math.isclose(math.fsum(v * v for v in vector), 1.0, rel_tol=0.01))
    except (TypeError, ValueError, OverflowError):
        return False


def pack_structural_vector(vector: Any, dimension: int) -> bytes | str | None:
    return _serialize_embedding(vector) if _normalized_vector(vector, dimension) else None


def structural_blob_valid(blob: Any, dimension: int) -> bool:
    try:
        if isinstance(blob, (bytes, memoryview)) and len(blob) == dimension * 4:
            vector = struct.unpack(f"={dimension}f", blob)
        elif isinstance(blob, str):
            vector = json.loads(blob)
        else:
            return False
        return _normalized_vector(vector, dimension)
    except (TypeError, ValueError, struct.error):
        return False


def _encode(model: Any, texts: list[str], identity: dict[str, Any], *, query: bool = False) -> tuple[str | None, list[bytes | str]]:
    if not texts:
        return None, []
    prepared = model.prepare_document_chunking()
    limit = prepared.get("max_seq_length") if isinstance(prepared, dict) else None
    if (not isinstance(prepared, dict) or prepared.get("success") is not True
            or prepared.get("loaded") is not True or prepared.get("model") != identity["model"]
            or type(limit) is not int or limit < identity["max_seq_length"]):
        raise RuntimeError("exact embedding input cap unavailable or smaller than shadow contract")
    space = None
    packed = []
    for offset in range(0, len(texts), _BATCH):
        batch = texts[offset:offset + _BATCH]
        result = model.encode(batch, query=query, priority=3)
        if not isinstance(result, dict) or result.get("success") is not True or unconfirmed_embedding_result(result):
            raise RuntimeError("shadow embedding did not complete")
        digest = result.get("model_digest")
        observed_space = result.get("embedding_space_id")
        if (result.get("model") != identity["model"] or result.get("model_revision") != identity["revision"]
                or not isinstance(digest, str) or digest.removeprefix("sha256:").lower() != identity["digest"]
                or str(result.get("backend", "")).casefold() != identity["backend"]
                or str(result.get("device", "")).casefold() != identity["device"]
                or result.get("embedding_dimension") != identity["dimension"] or result.get("normalized") is not True
                or result.get("degraded") is not False or result.get("fallback")
                or not isinstance(observed_space, str) or not re.fullmatch(r"[a-f0-9]{64}", observed_space)):
            raise RuntimeError("shadow embedding observed route/identity differs")
        if space is not None and space != observed_space:
            raise RuntimeError("shadow embedding space changed during file encoding")
        space = observed_space
        vectors = result.get("embeddings")
        if not isinstance(vectors, (list, tuple)) or len(vectors) != len(batch):
            raise RuntimeError("shadow embedding result count differs")
        for vector in vectors:
            blob = pack_structural_vector(vector, identity["dimension"])
            if blob is None:
                raise RuntimeError("shadow embedding vector is invalid or not normalized")
            packed.append(blob)
    return space, packed


def build_structural_records(relative: str, raw: bytes, identity: dict[str, Any], *,
                             language: str | None = None, route_id: str | None = None) -> tuple[
                                 list[StructuralSpan], list[str], list[str], str, str,
                             ]:
    try:
        raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError("source is not exact UTF-8") from exc
    if b"\x00" in raw:
        raise ValueError("source contains binary NUL; not a structural text file")
    embed_tokenizer = embedding_contracts.local_e5_tokenizer()
    rerank_tokenizer = reranker_contracts.local_bge_reranker_tokenizer()
    spans = build_structural_spans(
        relative, raw,
        embedding_tokens=lambda text: len(embed_tokenizer.encode("passage: " + _embedding_text(text),
                                                                 add_special_tokens=True, truncation=False)),
        reranker_tokens=lambda text: len(rerank_tokenizer.encode("", text_pair=text,
                                                                add_special_tokens=True, truncation=False)),
        embedding_limit=identity["max_seq_length"],
    )
    texts = [_embedding_text(span.retrieval_text) for span in spans]
    input_shas = [_sha(("passage: " + text).encode("utf-8")) for text in texts]
    source_sha = _sha(raw)
    file_hash = stable_hash({"protocol": STRUCTURAL_CONTEXT_PROTOCOL, "identity": identity,
                             "path": relative, "source_sha256": source_sha, "embedding_inputs": input_shas,
                             **({"language": language, "route_id": route_id} if route_id is not None else {})})
    return spans, texts, input_shas, source_sha, file_hash


def managed_chunk_hash(identity: dict[str, Any], path: str, language: str, route_id: str, input_sha: str) -> str:
    """Bind actual contextual input, not a normalized raw-only fragment."""
    return stable_hash({"protocol": STRUCTURAL_CONTEXT_PROTOCOL, "identity": identity,
                        "path": path, "language": language, "route_id": route_id,
                        "embedding_input_sha256": input_sha})


def structural_span_row(workspace: str, number: int, span: Any) -> tuple[Any, ...]:
    return (workspace, span.path, number, STRUCTURAL_CONTEXT_PROTOCOL, span.source_sha256,
            span.start_char, span.end_char, span.start_byte, span.end_byte, span.raw_sha256,
            span.context, span.context_sha256, span.retrieval_sha256)


def index_manual_file(store: Any, root: Path | str, relative: str, *, embedding_model: Any) -> dict[str, Any]:
    """Publish one explicitly selected original file; never schedules or searches."""
    if (not isinstance(relative, str) or not relative or "\\" in relative or ":" in relative
            or any(ord(char) < 32 for char in relative)
            or any(part in {"", ".", ".."} for part in relative.split("/"))):
        raise ValueError("expected normalized relative source path")
    canonical = Path(root).resolve(strict=True)
    path = canonical.joinpath(*relative.split("/"))
    workspace = store.workspace_id(str(canonical))
    _verify_encoder(store, embedding_model)
    identity = store._storage_variant_identity
    with store._get_workspace_lock(workspace):
        raw, witness = _read_source(canonical, path)
        spans, texts, input_shas, source_sha, file_hash = build_structural_records(relative, raw, identity)
        space, vectors = _encode(embedding_model, texts, identity)

        def verify_current() -> None:
            current, current_witness = _read_source(canonical, path)
            if current_witness != witness or _sha(current) != source_sha:
                raise RuntimeError("source changed after structural encoding; prior index preserved")

        with closing(store._connect()) as con, write_transaction(con, rollback_label="structural shadow publish"):
            _validate_shadow_identity(con, store.identity_json, store.index_fingerprint)
            verify_current()
            # A workspace may never contain incompatible vector spaces. Keep
            # this binding even when its last file becomes empty.
            scope = stable_hash({"workspace": workspace})
            space_key = "structural_embedding_space:" + scope
            old_space = con.execute("SELECT value FROM rag_meta WHERE key=?", (space_key,)).fetchone()
            if old_space and space is not None and old_space[0] != space:
                raise RuntimeError("shadow embedding space differs from existing workspace")
            observed_root = con.execute("SELECT root FROM project_file_owners WHERE workspace=? AND root<>? LIMIT 1",
                                        (workspace, str(canonical))).fetchone()
            if observed_root:
                raise RuntimeError("shadow workspace root differs")
            if space is not None and old_space is None:
                con.execute("INSERT INTO rag_meta(key,value) VALUES(?,?)", (space_key, space))
            store._delete_chunk_fts_paths(con, workspace, [relative])
            con.execute("DELETE FROM chunks WHERE workspace=? AND path=?", (workspace, relative))
            con.execute("DELETE FROM files WHERE workspace=? AND path=?", (workspace, relative))
            con.execute("DELETE FROM project_file_owners WHERE workspace=? AND path=?", (workspace, relative))
            for number, (span, text, input_sha, vector) in enumerate(zip(spans, texts, input_shas, vectors)):
                chunk_hash = stable_hash({"protocol": STRUCTURAL_CONTEXT_PROTOCOL, "file": file_hash,
                                          "embedding_input_sha256": input_sha, "chunk": number})
                con.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?)",
                            (workspace, relative, number, chunk_hash, span.raw, vector, space))
                con.execute("INSERT INTO rag_structural_spans VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            structural_span_row(workspace, number, span))
                con.execute("INSERT OR REPLACE INTO content_rag_chunks "
                            "(content_hash,embedding_space,chunk_index,chunk_text,embedding_blob,created_at) VALUES(?,?,?,?,?,?)",
                            (file_hash, space, number, text, vector, time.time()))
            if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_fts'").fetchone() is None:
                raise RuntimeError("shadow raw lexical index unavailable")
            store._insert_chunk_fts_rows(con, [(workspace, relative, i, span.raw) for i, span in enumerate(spans)])
            con.execute("INSERT INTO files VALUES(?,?,?,?,?,?,?,?,?)",
                        (workspace, relative, witness[3], len(raw), file_hash, source_sha,
                         None, STRUCTURAL_CONTEXT_PROTOCOL, len(spans)))
            con.execute("INSERT INTO project_file_owners VALUES(?,?,?)", (workspace, str(canonical), relative))
            con.execute("INSERT OR REPLACE INTO rag_file_chunker_versions VALUES(?,?,?,?)",
                        (workspace, relative, source_sha, STRUCTURAL_CONTEXT_PROTOCOL))
            generation_key = "workspace_index_generation:" + scope
            current = con.execute("SELECT value FROM rag_meta WHERE key=?", (generation_key,)).fetchone()
            generation = (int(current[0]) if current else 0) + 1
            con.executemany("INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)",
                            [(generation_key, str(generation)),
                             ("workspace_publication:" + scope, f"{generation}:{uuid.uuid4().hex}")])
            verify_current()
        return {"workspace": workspace, "path": relative, "source_sha256": source_sha,
                "content_hash": file_hash, "chunk_count": len(spans), "embedding_space": space,
                "generation": generation}
