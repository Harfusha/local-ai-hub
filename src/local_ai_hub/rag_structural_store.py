"""Explicit structural E5 shadow storage. Never activates itself."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import stat
from typing import TYPE_CHECKING, Any

from .cache import stable_hash
from .embedding_contracts import _E5_MODEL, _E5_REVISION, _E5_SOURCE_FILES, e5_cuda_precision_contract
from .rag_storage import RAGStorageMixin, rag_index_fingerprint
from .rag import RAGStore
from .rag_structural_spans import STRUCTURAL_CONTEXT_PROTOCOL
from .sqlite_support import connect_sqlite

if TYPE_CHECKING:
    from .rag_state import EmbeddingService


_IDENTITY_KEY = "structural_shadow_identity"
_SPAN_TABLE = "rag_structural_spans"
_SPAN_COLUMNS = (
    "workspace", "path", "chunk_no", "protocol", "source_sha256",
    "start_char", "end_char", "start_byte", "end_byte", "raw_sha256",
    "context", "context_sha256", "retrieval_sha256",
)
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _shadow_identity(config: dict[str, Any]) -> dict[str, Any]:
    models = config.get("models", {})
    cpu = config.get("cpu_retrieval", {})
    if not isinstance(models, dict) or not isinstance(cpu, dict):
        raise ValueError("E5 structural shadow requires explicit model settings")
    model, revision, digest = (models.get(name) for name in ("embedding", "embedding_revision", "embedding_digest"))
    backend, device = (models.get(name) for name in ("embedding_backend", "embedding_device"))
    dimension = models.get("embedding_dimension", cpu.get("embedding_dimension", 384))
    normalized = models.get("embedding_normalized", True)
    configured_max = cpu.get("embedding_max_seq_length", 512)
    expected_digest = _E5_SOURCE_FILES["model.safetensors"][1]
    if (model != _E5_MODEL or revision != _E5_REVISION or not isinstance(digest, str)
            or digest.removeprefix("sha256:").lower() != expected_digest
            or not isinstance(backend, str) or not isinstance(device, str)
            or type(dimension) is not int or dimension != 384 or normalized is not True
            or type(configured_max) is not int or configured_max <= 0):
        raise ValueError("E5 structural shadow requires the exact pinned, normalized 384-dimensional E5 route")
    backend, device = backend.casefold(), device.casefold()
    known = ((backend == "sentence-transformers" and re.fullmatch(r"cpu|cuda(?::[0-9]+)?", device))
             or (backend == "openvino" and re.fullmatch(r"cpu|(?:npu|gpu)(?:\.[0-9]+)?", device)))
    if not known:
        raise ValueError("E5 structural shadow requires a concrete backend and device")
    precision = e5_cuda_precision_contract(config)
    return {"protocol": STRUCTURAL_CONTEXT_PROTOCOL, "model": _E5_MODEL,
            "revision": _E5_REVISION, "digest": expected_digest, "backend": backend,
            "device": device, "dimension": 384, "normalized": True,
            "max_seq_length": min(configured_max, 512),
            **({"precision_contract": precision} if precision is not None else {})}


def _unlinked(info: Any) -> bool:
    return not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & _REPARSE


def _check_shadow_directory(base: Path, directory: Path) -> None:
    for component in (base / "rag-shadow", base / "rag-shadow" / STRUCTURAL_CONTEXT_PROTOCOL, directory):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if not _unlinked(info) or not stat.S_ISDIR(info.st_mode):
            raise RuntimeError("unsafe shadow directory component")
    if directory.resolve() != directory:
        raise RuntimeError("shadow directory escapes its namespace")
    # SQLite files must never alias the incumbent index or cache through links.
    for filename in ("rag.sqlite3", "cache.sqlite"):
        for suffix in ("", "-wal", "-shm", "-journal"):
            path = directory / (filename + suffix)
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if not _unlinked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise RuntimeError("linked shadow artifact or nonregular SQLite file")


def _validate_shadow_identity(con: sqlite3.Connection, identity_json: str, fingerprint: str) -> None:
    row = con.execute("SELECT value FROM rag_meta WHERE key=?", (_IDENTITY_KEY,)).fetchone()
    if row is None or row[0] != identity_json:
        raise RuntimeError("structural shadow identity does not match; original preserved")
    fingerprint_row = con.execute("SELECT value FROM rag_meta WHERE key='index_fingerprint'").fetchone()
    if fingerprint_row is None or fingerprint_row[0] != fingerprint:
        raise RuntimeError("structural shadow identity fingerprint differs; original preserved")
    columns = list(con.execute(f"PRAGMA table_info({_SPAN_TABLE})"))
    primary_key = tuple(str(row[1]) for row in sorted((row for row in columns if row[5]), key=lambda row: row[5]))
    foreign = {(row[2], row[3], row[4], row[6]) for row in con.execute(f"PRAGMA foreign_key_list({_SPAN_TABLE})")}
    expected_foreign = {("chunks", name, name, "CASCADE") for name in ("workspace", "path", "chunk_no")}
    if (tuple(str(row[1]) for row in columns) != _SPAN_COLUMNS
            or primary_key != ("workspace", "path", "chunk_no") or foreign != expected_foreign):
        raise RuntimeError("structural shadow metadata schema differs; original preserved")


def structural_storage_layout(config: dict[str, Any], *, managed: bool=False) -> tuple[dict[str,Any],dict[str,Any],Path,Path,str]:
    """Exact shared structural storage identity and config; does not open or create storage."""
    identity = _shadow_identity(config)
    if managed:
        # Managed rows use ordinary RAG provenance (SHA1, document route,
        # root binding). Never reinterpret the manual witness database.
        identity["storage_contract"] = "managed-structural-v1"
    base = Path(config["server"]["state_dir"]).resolve()
    directory = base / "rag-shadow" / STRUCTURAL_CONTEXT_PROTOCOL / stable_hash(identity)
    _check_shadow_directory(base, directory)
    db_path = directory / "rag.sqlite3"
    cache_path = directory / "cache.sqlite"
    # Normalize only the explicitly selected shadow route. Case aliases and
    # an oversized configured cap must not create ambiguous cache identity.
    isolated = {**config, "server": {**config["server"], "state_dir": str(directory)},
        "models": {**config["models"], "embedding_backend": identity["backend"],
            "embedding_device": identity["device"], "embedding_digest": identity["digest"],
            "embedding_dimension": identity["dimension"], "embedding_normalized": True,
            "allow_hf_downloads": False},
        "openvino": ({**config.get("openvino", {})} if managed else
                     {**config.get("openvino", {}), "cache_dir": str(directory / "openvino-cache")}),
        "cpu_retrieval": {**config.get("cpu_retrieval", {}), "embedding_max_seq_length": identity["max_seq_length"]}}
    fingerprint = stable_hash({"base": rag_index_fingerprint(isolated), "storage_variant": identity})
    return identity,isolated,db_path,cache_path,fingerprint


class _StructuralStorageMixin:
    """Shared database identity and schema for isolated structural stores."""

    index_fingerprint: str

    def _isolated_storage_config(self, config: dict[str, Any], *, managed: bool = False) -> dict[str, Any]:
        identity,isolated,db_path,cache_path,fingerprint=structural_storage_layout(config,managed=managed)
        self._storage_variant_identity=identity
        self.identity_json=json.dumps(identity,sort_keys=True,separators=(",",":"))
        if db_path.is_file() and db_path.stat().st_size:
            # Refuse foreign/incomplete existing storage before opening writable.
            try:
                with closing(connect_sqlite(db_path, read_only=True, wal=False)) as con:
                    _validate_shadow_identity(con, self.identity_json, fingerprint)
            except sqlite3.Error as exc:
                raise RuntimeError("structural shadow identity unavailable; original preserved") from exc
        elif cache_path.is_file() and cache_path.stat().st_size:
            raise RuntimeError("structural shadow identity unavailable for existing cache; original preserved")
        return isolated


    def _initialize_storage_variant_schema(self, con: sqlite3.Connection) -> None:
        # Called inside the base schema's serialized BEGIN IMMEDIATE transaction.
        existing = con.execute("SELECT value FROM rag_meta WHERE key=?", (_IDENTITY_KEY,)).fetchone()
        if existing is not None:
            _validate_shadow_identity(con, self.identity_json, self.index_fingerprint)
            return
        # An empty database is the only acceptable initial state. Never claim
        # legacy chunk/evidence rows as structural source spans.
        if any(con.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None
               for table in ("chunks", "files", "rag_documents", "content_rag_chunks", "project_file_owners")):
            raise RuntimeError("structural shadow identity missing on nonempty index; original preserved")
        con.execute(
            """CREATE TABLE rag_structural_spans (
                   workspace TEXT NOT NULL, path TEXT NOT NULL,
                   chunk_no INTEGER NOT NULL CHECK(typeof(chunk_no)='integer' AND chunk_no>=0),
                   protocol TEXT NOT NULL CHECK(protocol='source-exact-e5-structural-v1'),
                   source_sha256 TEXT NOT NULL CHECK(length(source_sha256)=64),
                   start_char INTEGER NOT NULL CHECK(typeof(start_char)='integer' AND start_char>=0),
                   end_char INTEGER NOT NULL CHECK(typeof(end_char)='integer' AND end_char>start_char),
                   start_byte INTEGER NOT NULL CHECK(typeof(start_byte)='integer' AND start_byte>=0),
                   end_byte INTEGER NOT NULL CHECK(typeof(end_byte)='integer' AND end_byte>start_byte),
                   raw_sha256 TEXT NOT NULL CHECK(length(raw_sha256)=64),
                   context TEXT NOT NULL,
                   context_sha256 TEXT NOT NULL CHECK(length(context_sha256)=64),
                   retrieval_sha256 TEXT NOT NULL CHECK(length(retrieval_sha256)=64),
                   PRIMARY KEY(workspace,path,chunk_no),
                   FOREIGN KEY(workspace,path,chunk_no) REFERENCES chunks(workspace,path,chunk_no) ON DELETE CASCADE
               )"""
        )
        con.execute("INSERT INTO rag_meta(key,value) VALUES(?,?)", (_IDENTITY_KEY, self.identity_json))
        _validate_shadow_identity(con, self.identity_json, self.index_fingerprint)


class StructuralE5ShadowStore(_StructuralStorageMixin, RAGStorageMixin):
    """Explicit manual shadow operations; no scheduler or activation."""

    indexing_ready = False

    @staticmethod
    def shadow_directory(config: dict[str, Any]) -> Path:
        identity = _shadow_identity(config)
        base = Path(config["server"]["state_dir"]).resolve()
        return base / "rag-shadow" / STRUCTURAL_CONTEXT_PROTOCOL / stable_hash(identity)

    def __init__(self, config: dict[str, Any]):
        super().__init__(self._isolated_storage_config(config))

    def index_manual_file(self, root: Path | str, relative: str, *, embedding_model: Any) -> dict[str, Any]:
        """Explicit one-file shadow publication; not a qualified RAG runtime."""
        from .rag_structural_index import index_manual_file
        return index_manual_file(self, root, relative, embedding_model=embedding_model)

    def search_manual_workspace(self, root: Path | str, query: str, *, embedding_model: Any,
                                reranker: Any = None, top_k: int = 8) -> dict[str, Any]:
        """Bounded isolated qualification search; never the default RAG route."""
        from .rag_structural_retrieval import search_manual_workspace
        return search_manual_workspace(self, root, query, embedding_model=embedding_model,
                                       reranker=reranker, top_k=top_k)


def create_e5_structural_shadow_store(config: dict[str, Any]) -> StructuralE5ShadowStore:
    """Create only explicitly requested, separately identified shadow storage."""
    return StructuralE5ShadowStore(config)


class _ManagedEmbeddingServices:
    """Use one explicitly selected canonical service owner, never a new scheduler."""

    def __init__(self, services: EmbeddingService, embedding_model: Any):
        self._services = services
        self.embeddings = embedding_model

    def embed(self, texts: list[str], **options: Any) -> dict[str, Any]:
        return self._services.embed(texts, _selected_embedder=self.embeddings, **options)


class ManagedStructuralE5Store(_StructuralStorageMixin, RAGStore):
    """Normal incremental publisher over separately identified structural storage."""

    indexing_ready = False  # Search/selector/activation are separate slices.
    _managed_structural_identity: dict[str, Any]

    def __init__(self, services: Any, embedding_model: Any, reranker: Any = None):
        if not services._structural_embedding_route_matches(embedding_model):
            raise ValueError("unowned managed E5 structural route")
        cfg = embedding_model.config
        self._managed_policy_state_dir = cfg["server"]["state_dir"]
        isolated = self._isolated_storage_config(cfg, managed=True)
        self._managed_structural_identity = self._storage_variant_identity
        super().__init__(isolated, _ManagedEmbeddingServices(services, embedding_model), reranker)

    def _rag_chunker_version(self) -> str:
        return STRUCTURAL_CONTEXT_PROTOCOL

    def project_context(self, root: str | Path) -> Any:
        api = self.project_config_api()
        return api.resolve_project_context(root, self._managed_policy_state_dir) if api is not None else None

    def index_paths_step(self, root: str, *, workspace: str, **options: Any) -> dict[str, Any]:
        if workspace != self.workspace_id(root) or "_space_override" in options or "_identity_retry" in options:
            return {"success": False, "error_code": "structural_workspace_mismatch",
                    "operation_not_started": True, "retryable": False, "terminal": True}
        return super().index_paths_step(root, workspace=workspace, **options)

    def indexed_paths(self, *, workspace: str, paths: list[str]) -> set[str]:
        found = super().indexed_paths(workspace=workspace, paths=paths)
        if not found:
            return found
        verified: set[str] = set()
        requested = sorted(found)
        with closing(self._connect()) as con:
            for offset in range(0, len(requested), 500):
                batch = requested[offset:offset+500]
                placeholders = ",".join("?" for _ in batch)
                verified.update(row[0] for row in con.execute(
                    "SELECT f.path FROM files f WHERE f.workspace=? AND f.path IN (" + placeholders + ") "
                    "AND (SELECT COUNT(*) FROM rag_structural_spans s WHERE s.workspace=f.workspace AND s.path=f.path)=f.chunk_count",
                    (workspace, *batch)))
        return verified

    def structural_source_receipts(self, root: str, *, workspace: str, paths: list[str]) -> dict[str, str]:
        """Prove persisted source bytes and contextual vectors for a bounded staging page."""
        import hashlib
        from .rag_structural_index import _embedding_text, _sha, managed_chunk_hash, structural_blob_valid
        if workspace != self.workspace_id(root) or len(paths)>512:
            raise ValueError("canonical bounded structural receipt scope required")
        self.require_workspace_root(workspace=workspace,root=root)
        verified: dict[str, str] = {}
        identity = self._managed_structural_identity
        with closing(self._connect()) as con:
            con.execute("BEGIN")
            space = self._stored_workspace_embedding_space(con,workspace)
            if self._workspace_read_uncertain_paths(con,workspace):
                return verified
            for path in paths:
                rows=con.execute("""SELECT f.size,f.source_hash,f.content_hash,f.language,f.route_id,f.chunk_count,o.root
                    FROM files f JOIN project_file_owners o ON o.workspace=f.workspace AND o.path=f.path
                    WHERE f.workspace=? AND f.path=? LIMIT 2""",(workspace,path)).fetchall()
                if len(rows)!=1 or rows[0][6]!=root:
                    continue
                size,source_sha1,file_hash,language,route,count,_=rows[0]
                if (type(count) is not int or count<0 or type(size) is not int or size<0
                        or not isinstance(language,str) or not isinstance(route,str)
                        or self._document_route_id(self._embedding_retrieval_route("document",language=language))!=route):
                    continue
                digest=hashlib.sha256(); legacy=hashlib.sha1(usedforsecurity=False)
                char_end=byte_end=seen=0
                inputs=[]
                valid=True
                chunks=con.execute("""SELECT c.chunk_no,c.content_hash,c.text,c.embedding,c.embedding_space,
                    s.protocol,s.source_sha256,s.start_char,s.end_char,s.start_byte,s.end_byte,s.raw_sha256,
                    s.context,s.context_sha256,s.retrieval_sha256,cas.chunk_text,cas.embedding_blob
                    FROM chunks c LEFT JOIN rag_structural_spans s ON s.workspace=c.workspace AND s.path=c.path AND s.chunk_no=c.chunk_no
                    LEFT JOIN content_rag_chunks cas ON cas.content_hash=? AND cas.embedding_space=c.embedding_space AND cas.chunk_index=c.chunk_no
                    WHERE c.workspace=? AND c.path=? ORDER BY c.chunk_no""",(file_hash,workspace,path))
                fts=con.execute("""SELECT t.chunk_no,t.text,t.workspace,t.path FROM chunk_fts_path_rows m
                    JOIN chunk_fts t ON t.rowid=m.fts_rowid WHERE m.workspace=? AND m.path=? ORDER BY CAST(t.chunk_no AS INTEGER)""",
                    (workspace,path))
                source=None
                for row in chunks:
                    (number,chash,raw,blob,chunk_space,protocol,src,start,end,begin_byte,finish_byte,raw_sha,
                     context,context_sha,retrieval_sha,cas_text,cas_blob)=row
                    lexical=fts.fetchone()
                    if (lexical is None or tuple(lexical)!=(number,raw,workspace,path)
                            or number!=seen or not isinstance(raw,str) or not raw or not isinstance(context,str)
                            or protocol!=STRUCTURAL_CONTEXT_PROTOCOL or not space or chunk_space!=space
                            or not isinstance(src,str) or not re.fullmatch(r"[a-f0-9]{64}",src)
                            or (source is not None and source!=src) or start!=char_end or begin_byte!=byte_end):
                        valid=False;break
                    raw_bytes=raw.encode("utf-8");retrieval=context+raw;norm=_embedding_text(retrieval)
                    input_sha=_sha(("passage: "+norm).encode("utf-8"))
                    if (end!=start+len(raw) or finish_byte!=begin_byte+len(raw_bytes)
                            or _sha(raw_bytes)!=raw_sha or _sha(context.encode("utf-8"))!=context_sha
                            or _sha(retrieval.encode("utf-8"))!=retrieval_sha or cas_text!=norm or cas_blob!=blob
                            or chash!=managed_chunk_hash(identity,path,language,route,input_sha)
                            or not structural_blob_valid(blob,identity["dimension"])):
                        valid=False;break
                    digest.update(raw_bytes);legacy.update(raw_bytes);inputs.append(input_sha)
                    char_end=end;byte_end=finish_byte;seen+=1;source=src
                chunks.close()
                valid=valid and fts.fetchone() is None
                fts.close()
                actual=digest.hexdigest()
                actual_hash=stable_hash({"protocol":STRUCTURAL_CONTEXT_PROTOCOL,"identity":identity,"path":path,
                                         "source_sha256":actual,"embedding_inputs":inputs,"language":language,"route_id":route})
                if (valid and seen==count and byte_end==size and legacy.hexdigest()==source_sha1 and actual_hash==file_hash
                        and (source==actual or (count==0 and size==0))):
                    verified[path]=actual
        return verified

    def chunker_migration_paths(self, *args: Any, **kwargs: Any) -> list[str]:
        return []  # Explicit selected-workspace rebuild only, never automatic.

    def paths_needing_reindex(self, *args: Any, **kwargs: Any) -> list[str]:
        return []

    def index(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("managed structural full index not enabled")

    @staticmethod
    def _postprocess_search_payload(result: dict[str, Any], top_k: int) -> dict[str, Any]:
        # Contextual input identity may recur at distinct raw source occurrences.
        seen = set()
        unique = []
        for item in result.get("results", []):
            key = (item.get("path"), item.get("chunk_no"))
            if key not in seen:
                seen.add(key)
                unique.append(item)
        return {**result, "results": unique[:top_k]}


    def ingest_document(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("managed structural derived ingest not enabled")

    def ingest_diagram(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("managed structural diagram ingest not enabled")


def create_managed_e5_structural_store(services: Any, *, embedding_model: Any,
                                       reranker: Any = None) -> ManagedStructuralE5Store:
    """Explicit managed publisher, not a global store selector."""
    return ManagedStructuralE5Store(services, embedding_model, reranker)
