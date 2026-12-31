"""Explicit project-local structural target staging; never activates a route."""
from __future__ import annotations

from contextlib import closing
import json
import re
import sqlite3
import time
from typing import Any, Protocol
from uuid import uuid4

from .cache import stable_hash
from .rag_outcomes import unconfirmed_embedding_result
from .rag_storage import rag_index_fingerprint
from .rag_structural_store import _shadow_identity, create_managed_e5_structural_store


def _route_identity_config(config: dict[str,Any]) -> str:
    return stable_hash({"identity":_shadow_identity(config),
                        "index":rag_index_fingerprint(config),
                        "npu_sequence_buckets":config.get("openvino",{}).get("npu_embedding_sequence_buckets") is True})


def _route_identity(owner: Any) -> str:
    return _route_identity_config(owner.config)


def _revision(con: Any, root: str) -> int:
    row=con.execute("SELECT revision FROM file_refs_revision WHERE root=?",(root,)).fetchone()
    return int(row[0]) if row else 0


def _inventory_current(con: Any, root: str, workspace: str) -> bool:
    row = con.execute(
        "SELECT workspace,paused,inventory_request_generation,inventory_completed_generation,"
        "stats_json,last_error FROM projects WHERE root=?", (root,),
    ).fetchone()
    if (not row or row[0] != workspace or row[1] or row[2] != row[3]
            or row[5] == "inventory_incomplete:oversized_file"):
        return False
    # A partial scan can advance the completed generation and synchronize
    # every retained file without covering the omitted paths.
    try:
        stats = json.loads(row[4])
    except (TypeError, ValueError, RecursionError):
        return False
    if not isinstance(stats, dict) or stats.get("inventory_size_gap", False) is not False:
        return False
    return con.execute(
        "SELECT 1 FROM file_refs WHERE root=? AND "
        "(needs_hash<>0 OR content_hash='' OR COALESCE(rag_hash,'')<>content_hash) LIMIT 1",
        (root,),
    ).fetchone() is None


def _target_publication_from_connection(store: Any, con: Any, workspace: str) -> tuple[int,str | None,str | None]:
    generation=store._workspace_index_generation(con,workspace)
    publication=store._workspace_publication(con,workspace,generation)
    if generation>0 and publication is None:
        raise RuntimeError("structural target publication missing")
    return generation,publication,store._stored_workspace_embedding_space(con,workspace)


def _target_publication(store: Any, workspace: str) -> tuple[int,str | None,str | None]:
    with closing(store._connect()) as con:
        con.execute("BEGIN")
        return _target_publication_from_connection(store,con,workspace)


def _update(preprocessor: Any, request: dict[str,Any], **values: Any) -> bool:
    def apply(con: sqlite3.Connection) -> bool:
        columns=",".join(f"{key}=?" for key in values)
        cur=con.execute(f"UPDATE structural_rag_routes SET {columns} WHERE root=? AND request_id=? AND active_profile='legacy'",
                        (*values.values(),request["root"],request["request_id"]))
        return cur.rowcount==1
    updated: bool = preprocessor._write_retry(apply, actor_priority=0)
    return updated


STRUCTURAL_RAG_OPERATOR_ACTIONS = frozenset({"rag_route_stage", "rag_route_activate", "rag_route_rollback"})


_STRUCTURAL_STATUS_REQUEST_UNSET = object()


def structural_rag_request_status(preprocessor: Any, con: Any, root: str, workspace: str, *,
                                  request: Any = _STRUCTURAL_STATUS_REQUEST_UNSET) -> dict[str,Any] | None:
    """Read the durable request, not a new verification or native model probe."""
    reader = getattr(preprocessor, "_structural_rag_route", None)
    if reader is None:
        return None
    try:
        preloaded = request is not _STRUCTURAL_STATUS_REQUEST_UNSET
        if not preloaded:
            request = reader(con, root)
        if request is None:
            return {"active_profile": "legacy", "route_epoch": 0, "recorded_status": "not_requested"}
        if preloaded and (not isinstance(request, dict) or request.get("root") != root):
            return {"recorded_status": "unknown"}
        request_id = request["request_id"]
        profile, recorded = request["active_profile"], request["status"]
        epoch = request.get("route_epoch", 0)
        if (request["workspace"] != workspace or not isinstance(request_id, str)
                or re.fullmatch(r"[a-f0-9]{32}", request_id) is None
                or profile not in {"legacy", "structural_e5"} or recorded not in {"pending", "ready", "error"}
                or type(epoch) is not int or epoch < 0
                or type(request["target_files"]) is not int or request["target_files"] < 0
                or type(request["source_revision"]) is not int
                or request["backend"] != "openvino" or not isinstance(request["device"], str)
                or re.fullmatch(r"cpu|(?:npu|gpu)(?:\.[0-9]{1,3})?", request["device"], re.IGNORECASE) is None):
            return {"recorded_status": "unknown"}
        source_revision = request["source_revision"]
        revision_current = (source_revision >= 0 and source_revision == _revision(con, root)
                            and _inventory_current(con, root, workspace)
                            and not preprocessor._dirty_paths_pending(root))
        # Even a recorded ready request must pass activation's full publication
        # and source verification. Current revision alone is not that proof.
        readiness = ("active" if profile == "structural_e5" else
                     "recorded_ready" if recorded == "ready" and revision_current else
                     "stale" if recorded == "ready" else recorded)
        return {"requested_profile": "structural_e5", "route_request_id": request_id,
                "active_profile": profile, "route_epoch": epoch, "recorded_status": recorded,
                "readiness": readiness, "source_revision_current": bool(revision_current),
                "backend": request["backend"], "device": request["device"],
                "target_files": request["target_files"], "error_code": request["error_code"]}
    except (sqlite3.Error, KeyError, TypeError, ValueError, AttributeError):
        return {"recorded_status": "unknown"}


def structural_rag_request_statuses(preprocessor: Any, con: Any,
                                    projects: list[tuple[str, str]]) -> dict[str, dict[str, Any] | None]:
    """One bounded route-row read; keep every requested root's existing checks."""
    if not projects:
        return {}
    batch_reader = getattr(preprocessor, "_structural_rag_routes_for_roots", None)
    if not callable(batch_reader):
        return {root: structural_rag_request_status(preprocessor, con, root, workspace)
                for root, workspace in projects}
    try:
        requests = batch_reader(con, [root for root, _ in projects])
        if not isinstance(requests, dict):
            raise TypeError("invalid structural status rows")
    except (sqlite3.Error, KeyError, TypeError, ValueError, AttributeError):
        return {root: {"recorded_status": "unknown"} for root, _ in projects}
    return {root: structural_rag_request_status(preprocessor, con, root, workspace, request=requests.get(root))
            for root, workspace in projects}


def request_structural_rag_stage(preprocessor: Any, root: str, *, backend: str, device: str) -> dict[str,Any]:
    """Explicit local operator request; only registered canonical roots."""
    resolved=preprocessor._root(root)
    if resolved!=root or not preprocessor.enabled:
        return {"success":False,"error_code":"structural_project_unavailable"}
    lock=preprocessor._project_step_lock(root)
    if not lock.acquire(blocking=False):
        return {"success":False,"retryable":True,"error_code":"project_step_active"}
    try:
        workspace=preprocessor.rag.workspace_id(root)
        project=preprocessor._project_row(root)
        if (project is None or project["workspace"]!=workspace or project["paused"]
                or not preprocessor._project_phase_allowed(root,"rag")):
            return {"success":False,"error_code":"structural_project_unavailable"}
        try:
            owner=preprocessor.services.structural_e5_embedding(backend=backend,device=device)
            identity=_route_identity(owner)
            selected=_shadow_identity(owner.config)
        except (ValueError,RuntimeError,KeyError):
            return {"success":False,"error_code":"structural_route_unavailable"}
        def queue(con: Any) -> dict[str,Any]:
            row=con.execute("SELECT workspace,paused FROM projects WHERE root=?",(root,)).fetchone()
            if row is None or row[0]!=workspace or row[1]:
                return {"success":False,"error_code":"structural_project_unavailable"}
            preprocessor._ensure_structural_rag_routes(con)
            existing=preprocessor._structural_rag_route(con,root)
            if existing and existing["active_profile"]!="legacy":
                return {"success":False,"error_code":"structural_route_already_active"}
            if (existing and existing["workspace"] == workspace
                    and existing["target_identity"] == identity
                    and existing["backend"] == selected["backend"] and existing["device"] == selected["device"]
                    and (existing["status"] == "pending" or (existing["status"] == "ready"
                        and existing["source_revision"] == _revision(con, root)
                        and _inventory_current(con, root, workspace)
                        and not preprocessor._dirty_paths_pending(root)))):
                return {"success": True, "request_id": existing["request_id"], "workspace": workspace,
                        "active_profile": "legacy", "status": existing["status"], "reused_request": True}
            request_id=uuid4().hex
            con.execute("""INSERT INTO structural_rag_routes(root,workspace,request_id,backend,device,target_identity,status)
                VALUES(?,?,?,?,?,?,'pending') ON CONFLICT(root) DO UPDATE SET workspace=excluded.workspace,
                request_id=excluded.request_id,backend=excluded.backend,device=excluded.device,target_identity=excluded.target_identity,
                status='pending',source_revision=-1,cursor='',target_generation=0,target_publication=NULL,target_space=NULL,
                target_files=0,error_code=NULL,legacy_generation=NULL,legacy_publication=NULL,legacy_space=NULL""",(root,workspace,request_id,selected["backend"],selected["device"],identity))
            con.execute("UPDATE projects SET phase='rag',status='queued',next_check_at=0,updated_at=? "
                        "WHERE root=? AND phase IN ('files','file_card_enrichment','modules','project','hot_queries','diagnostics','complete') "
                        "AND status IN ('queued','running','complete')",(time.time(),root))
            return {"success":True,"request_id":request_id,"workspace":workspace,"active_profile":"legacy","status":"pending"}
        result: dict[str, Any] = preprocessor._write_retry(queue, actor_priority=0)
    finally:
        lock.release()
    if result.get("success"):
        preprocessor._invalidate_status_cache()
        preprocessor._wake_all()
    return result


def _failed(preprocessor: Any, request: dict[str,Any], code: str) -> None:
    _update(preprocessor,request,status="error",error_code=code)


def _selected_target_owner(preprocessor: Any, request: dict[str,Any]) -> Any:
    owner=preprocessor.services.structural_e5_embedding(backend=request["backend"],device=request["device"])
    if _route_identity(owner)!=request["target_identity"]:
        raise ValueError("staged structural route identity changed")
    return owner


def _target_database_path(preprocessor: Any, request: dict[str,Any], *, owner: Any=None) -> Any:
    from pathlib import Path
    from .rag_structural_store import _check_shadow_directory
    from .rag_structural_spans import STRUCTURAL_CONTEXT_PROTOCOL
    owner=owner if owner is not None else _selected_target_owner(preprocessor,request)
    identity={**_shadow_identity(owner.config),"storage_contract":"managed-structural-v1"}
    base=Path(owner.config["server"]["state_dir"]).resolve()
    directory=base/"rag-shadow"/STRUCTURAL_CONTEXT_PROTOCOL/stable_hash(identity)
    _check_shadow_directory(base,directory)
    return directory/"rag.sqlite3"


def _target_store(preprocessor: Any, request: dict[str,Any], *, require_existing: bool=False) -> Any:
    owner=_selected_target_owner(preprocessor,request)
    with preprocessor._db_lock:
        if require_existing:
            path=_target_database_path(preprocessor,request,owner=owner)
            if not path.is_file() or path.stat().st_size<=0:
                raise ValueError("active structural database absent; no replacement created")
        cached=getattr(preprocessor,"_structural_rag_staging_store",None)
        if cached is None or cached[0]!=request["target_identity"]:
            store=create_managed_e5_structural_store(preprocessor.services,embedding_model=owner)
            cached=(request["target_identity"],store)
            preprocessor._structural_rag_staging_store=cached
        return cached[1]


class _MetadataReader(Protocol):
    """Read-only operations bound to the existing SQLite snapshot."""

    def require_workspace_root_metadata(
        self, *, workspace: str, root: str, _connection: sqlite3.Connection,
    ) -> None: ...

    def workspace_stats(
        self, workspaces: list[str], *, include_vector_coverage: bool, _connection: sqlite3.Connection,
    ) -> dict[str, dict[str, Any]]: ...


def read_structural_workspace_statuses(preprocessor: Any, requests: list[tuple[str,dict[str,Any]]],
                                       *, include_vector_coverage: bool=False) -> dict[str,Any]:
    """One exact existing target snapshot. No embedding/cache/store owner is constructed."""
    import json
    from pathlib import Path
    import stat

    from .rag_index import RAGIndexMixin
    from .rag_structural_store import (structural_storage_layout, _check_shadow_directory,
                                       _validate_shadow_identity, _unlinked)
    from .rag_workspaces import RAGWorkspaceMixin
    from .sqlite_support import connect_sqlite

    # workspace_stats batches SQL parameters within this target's single read transaction.
    if not requests or len({workspace for workspace,_ in requests})!=len(requests):
        raise ValueError("invalid structural metadata request")
    first=requests[0][1]
    expected=(first["target_identity"],first["backend"],first["device"])
    if any((row.get("target_identity"),row.get("backend"),row.get("device"))!=expected
           or row.get("workspace")!=workspace for workspace,row in requests):
        raise ValueError("structural metadata route differs")
    config=preprocessor.services.structural_e5_metadata_config(backend=expected[1],device=expected[2])
    if _route_identity_config(config)!=expected[0]:
        raise ValueError("structural metadata identity changed")
    identity,_isolated,path,_cache,fingerprint=structural_storage_layout(config,managed=True)
    identity_json=json.dumps(identity,sort_keys=True,separators=(",",":"))
    base=Path(config["server"]["state_dir"]).resolve()

    def file_identity() -> tuple[int,int,int]:
        info=path.lstat()
        if (not _unlinked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
                or not info.st_ino or info.st_size<=0):
            raise ValueError("structural metadata database unavailable")
        return info.st_dev,info.st_ino,info.st_mode

    # Only the existing metadata helpers: this object has no owner,
    # constructor opening storage, or writable connection method.
    class _MetadataView:
        _workspace_root_identity_key=staticmethod(RAGIndexMixin._workspace_root_identity_key)
        _project_root_identity=staticmethod(RAGIndexMixin._project_root_identity)
        _workspace_has_rows=staticmethod(RAGIndexMixin._workspace_has_rows)
        _verified_workspace_root_binding=RAGIndexMixin._verified_workspace_root_binding
        require_workspace_root_metadata=RAGIndexMixin.require_workspace_root_metadata
        _workspace_index_generation_key=staticmethod(RAGIndexMixin._workspace_index_generation_key)
        _workspace_publication_key=staticmethod(RAGIndexMixin._workspace_publication_key)
        _workspace_embedding_space_key=staticmethod(RAGIndexMixin._workspace_embedding_space_key)
        _workspace_read_uncertainty_key=staticmethod(RAGIndexMixin._workspace_read_uncertainty_key)
        _workspace_index_generation=RAGIndexMixin._workspace_index_generation
        _workspace_publication=RAGIndexMixin._workspace_publication
        _stored_workspace_embedding_space=RAGIndexMixin._stored_workspace_embedding_space
        workspace_stats=RAGWorkspaceMixin.workspace_stats

    metadata: _MetadataReader = _MetadataView()
    physical=file_identity()
    with closing(connect_sqlite(path,timeout_seconds=1.0,read_only=True,wal=False)) as con:
        con.execute("BEGIN")
        _validate_shadow_identity(con,identity_json,fingerprint)
        valid=[]
        for workspace,record in requests:
            try:
                metadata.require_workspace_root_metadata(workspace=workspace,root=record["root"],_connection=con)
                generation,publication,space=_target_publication_from_connection(metadata,con,workspace)
                if (generation<record["target_generation"] or not publication or space!=record["target_space"]
                        or (generation==record["target_generation"] and publication!=record["target_publication"])):
                    continue
                valid.append(workspace)
            except (OSError,ValueError,RuntimeError,KeyError,TypeError,sqlite3.Error):
                continue
        observed=metadata.workspace_stats(valid,include_vector_coverage=include_vector_coverage,_connection=con)
    _check_shadow_directory(base,path.parent)
    if file_identity()!=physical:
        raise ValueError("structural metadata database changed during status read")
    return observed


def _eligible(preprocessor: Any, root: str, path: str) -> bool:
    return (preprocessor.deterministic is None
            or not preprocessor.cfg.get("skip_rag_for_deterministic_declarative",True)
            or preprocessor.deterministic.semantic_needed(root,path))


def step_structural_rag_stage(preprocessor: Any, root: str, workspace: str, *, limit: int) -> bool | None:
    """Run one bounded target page inside the ordinary root's RAG phase.

    None means no stage work; False means yield. The active BGE hash/rows are
    never reset. The target's own durable file receipts survive a crash.
    """
    with preprocessor._db_lock,closing(preprocessor._connect()) as con:
        request=preprocessor._structural_rag_route(con,root)
        if request is None or request["status"]=="error":
            return None
        if request["workspace"]!=workspace or preprocessor.rag.workspace_id(root)!=workspace or request["active_profile"]!="legacy":
            return None
        revision=_revision(con,root)
        if not _inventory_current(con,root,workspace):
            return None
        if request["status"]=="ready" and request["source_revision"]==revision:
            return None
    if preprocessor._yield() or preprocessor._dirty_paths_pending(root):
        return False
    try:
        target=_target_store(preprocessor,request)
        with target._get_workspace_lock(workspace):
            generation,publication,space=_target_publication(target,workspace)
            # A committed target batch without a matching cursor (e.g. process
            # stopped between commits) restarts metadata verification, not inference.
            if (request["source_revision"]!=revision or request["target_generation"]!=generation
                    or request["target_publication"]!=publication or request["target_space"]!=space):
                _update(preprocessor,request,status="pending",source_revision=revision,cursor="",target_files=0,
                        target_generation=generation,target_publication=publication,target_space=space,error_code=None)
                return True
            with preprocessor._db_lock,closing(preprocessor._connect()) as con:
                rows=con.execute("SELECT path,content_hash FROM file_refs WHERE root=? AND path>? ORDER BY path LIMIT ?",
                                 (root,request["cursor"],max(1,min(128,limit)))).fetchall()
            def publish_cursor(*, cursor: str, files: int, ready: bool=False) -> bool:
                next_generation,next_publication,next_space=_target_publication(target,workspace)
                if preprocessor._dirty_paths_pending(root):
                    return False
                def apply(con: sqlite3.Connection) -> bool:
                    if _revision(con,root)!=revision or not _inventory_current(con,root,workspace):
                        return False
                    cur=con.execute("""UPDATE structural_rag_routes SET status=?,cursor=?,target_files=?,
                        target_generation=?,target_publication=?,target_space=?,error_code=NULL
                        WHERE root=? AND request_id=? AND source_revision=? AND active_profile='legacy'""",
                        ("ready" if ready else "pending",cursor,files,next_generation,next_publication,next_space,
                         root,request["request_id"],revision))
                    return cur.rowcount==1
                published: bool = preprocessor._write_retry(apply, actor_priority=0)
                return published
            if rows:
                expected={str(row[0]):str(row[1]) for row in rows if _eligible(preprocessor,root,str(row[0]))}
                if any(re.fullmatch(r"[a-f0-9]{64}",sha) is None for sha in expected.values()):
                    _failed(preprocessor,request,"structural_source_hash_invalid");return None
                receipts=target.structural_source_receipts(root,workspace=workspace,paths=list(expected))
                pending=[path for path,sha in expected.items() if receipts.get(path)!=sha]
                if pending:
                    result=target.index_paths_step(root,workspace=workspace,paths=pending,should_yield=preprocessor._yield)
                    unconfirmed=unconfirmed_embedding_result(result)
                    if unconfirmed is not None:
                        if result.get("preempted") and unconfirmed.get("error_code")=="document_embedding_incomplete":
                            return False
                        _failed(preprocessor,request,"structural_target_outcome_unknown");return None
                    if result.get("preempted"):
                        return False
                    if result.get("success") is not True:
                        if result.get("retryable") is True and (result.get("operation_not_started") is True or result.get("request_not_sent") is True):
                            from .preprocess import _RetryablePreprocessingError
                            raise _RetryablePreprocessingError("Structural target admission deferred",retry_after_seconds=30,
                                                                error_code="structural_target_admission_deferred")
                        _failed(preprocessor,request,"structural_target_index_failed");return None
                    actual=result.get("processed_source_sha256")
                    if (not isinstance(actual,dict) or set(actual)!=set(pending)
                            or any(actual[path]!=expected[path] for path in pending)):
                        # A source change/missing read must never acknowledge a stale ref.
                        if isinstance(actual,dict) and any(path in actual and actual[path]!=expected[path] for path in pending):
                            preprocessor._set_project(root,phase="inventory",status="queued",force_refresh=1,next_check_at=0)
                            return True
                        _failed(preprocessor,request,"structural_target_incomplete");return None
                    receipts=target.structural_source_receipts(root,workspace=workspace,paths=list(expected))
                if receipts!=expected:
                    _failed(preprocessor,request,"structural_target_receipts_invalid");return None
                publish_cursor(cursor=str(rows[-1][0]),files=request["target_files"]+len(expected))
                return True
            # One final inventory/ownership reconciliation; no target index is
            # exposed yet, and no active rows are deleted or re-acknowledged.
            with preprocessor._db_lock,closing(preprocessor._connect()) as con:
                current=[str(row[0]) for row in con.execute("SELECT path FROM file_refs WHERE root=? ORDER BY path",(root,))]
            eligible=[path for path in current if _eligible(preprocessor,root,path)]
            if len(eligible)!=request["target_files"]:
                _update(preprocessor,request,source_revision=-1,cursor="",target_files=0,status="pending")
                return True
            target.prune_missing(root,workspace,eligible)
            with closing(target._connect()) as con:
                stats=con.execute("SELECT COUNT(*),COALESCE(SUM(chunk_count),0) FROM files WHERE workspace=?",(workspace,)).fetchone()
                counts=[con.execute(f"SELECT COUNT(*) FROM {table} WHERE workspace=?",(workspace,)).fetchone()[0]
                        for table in ("chunks","rag_structural_spans","project_file_owners","chunk_fts")]
                if (stats[0]!=len(eligible) or counts!=[stats[1],stats[1],stats[0],stats[1]]
                        or target._workspace_read_uncertain_paths(con,workspace)):
                    _failed(preprocessor,request,"structural_target_coverage_invalid");return None
            return True if not publish_cursor(cursor=request["cursor"],files=len(eligible),ready=True) else None
    except (ValueError,RuntimeError,KeyError,OSError) as exc:
        from .preprocess import _RetryablePreprocessingError
        if isinstance(exc,_RetryablePreprocessingError):
            raise
        _failed(preprocessor,request,"structural_target_unavailable")
        return None


def _activation_failure(code: str, *, retryable: bool = False) -> dict[str,Any]:
    return {"success":False,"error_code":code,"operation_not_started":True,"retryable":retryable}


def _activation_inventory(preprocessor: Any, root: str, request_id: str, active: str) -> tuple[dict[str,Any],int,dict[str,str]]:
    with preprocessor._db_lock,closing(preprocessor._connect()) as con:
        con.execute("BEGIN")
        request=preprocessor._structural_rag_route(con,root)
        workspace=preprocessor.rag.workspace_id(root)
        if (request is None or request["request_id"]!=request_id or request["workspace"]!=workspace
                or request["active_profile"]!=active or request["status"]!="ready"
                or not _inventory_current(con,root,workspace)):
            raise ValueError("route request or registry not ready")
        revision=_revision(con,root)
        if revision!=request["source_revision"]:
            raise ValueError("source generation changed")
        rows=con.execute("SELECT path,content_hash FROM file_refs WHERE root=? ORDER BY path",(root,)).fetchall()
    if preprocessor._dirty_paths_pending(root):
        raise ValueError("watcher reports dirty sources")
    expected={str(row[0]):str(row[1]) for row in rows if _eligible(preprocessor,root,str(row[0]))}
    if len(expected)!=request["target_files"] or any(re.fullmatch(r"[a-f0-9]{64}",sha) is None for sha in expected.values()):
        raise ValueError("target inventory changed")
    return request,revision,expected


def _verify_activation_sources(preprocessor: Any, root: str, workspace: str, expected: dict[str,str],
                               legacy: Any, target: Any = None) -> dict[str,tuple[int,...]]:
    """One actual source read per eligible path, plus persisted target/BGE evidence."""
    import hashlib
    from pathlib import Path
    from .rag_structural_index import _read_source
    from .rag_structural_retrieval import _relative
    legacy.require_workspace_root(workspace=workspace,root=root)
    with closing(legacy._connect()) as con:
        if legacy._workspace_read_uncertain_paths(con,workspace):
            raise ValueError("legacy source evidence uncertain")
    source_root=Path(root)
    witness={}
    paths=list(expected)
    for offset in range(0,len(paths),128):
        batch=paths[offset:offset+128]
        if preprocessor._dirty_paths_pending(root) or preprocessor._yield():
            raise ValueError("source verification interrupted")
        if target is not None and target.structural_source_receipts(root,workspace=workspace,paths=batch)!={path:expected[path] for path in batch}:
            raise ValueError("target source receipts changed")
        indexed=legacy.indexed_paths(workspace=workspace,paths=batch)
        lexical=legacy.indexed_lexical_paths(workspace=workspace,paths=batch)
        with closing(legacy._connect()) as con:
            marks=",".join("?" for _ in batch)
            rows=con.execute(f"""SELECT f.path,f.source_hash,f.size,f.chunk_count,o.root FROM files f
                JOIN project_file_owners o ON o.workspace=f.workspace AND o.path=f.path
                WHERE f.workspace=? AND f.path IN ({marks}) ORDER BY f.path""",(workspace,*batch)).fetchall()
        bypath={str(row[0]):row for row in rows}
        if len(rows)!=len(batch) or set(bypath)!=set(batch):
            raise ValueError("retained legacy file ownership incomplete")
        for path in batch:
            if not _relative(path):
                raise ValueError("noncanonical source path")
            raw,identity=_read_source(source_root,source_root.joinpath(*path.split("/")))
            row=bypath[path]
            if (hashlib.sha256(raw).hexdigest()!=expected[path]
                    or hashlib.sha1(raw,usedforsecurity=False).hexdigest()!=row[1]
                    or len(raw)!=row[2] or row[4]!=root
                    or (path not in indexed and not (path in lexical and not raw.strip() and row[3]==0))):
                raise ValueError("source or retained legacy index changed")
            witness[path]=identity
    return witness


def _witness_current(root: str, witnesses: dict[str,tuple[int,...]]) -> bool:
    """Cheap stat fence after byte verification; no repeat content hash/read."""
    from pathlib import Path
    import stat
    from .rag_structural_store import _unlinked
    try:
        source_root=Path(root)
        root_info=source_root.lstat()
        if not _unlinked(root_info) or not stat.S_ISDIR(root_info.st_mode) or source_root.resolve(strict=True)!=source_root:
            return False
        for path,prior in witnesses.items():
            file=source_root.joinpath(*path.split("/"))
            info=file.lstat()
            if (not _unlinked(info) or not stat.S_ISREG(info.st_mode) or file.resolve(strict=True)!=file
                    or (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,root_info.st_dev,root_info.st_ino)!=prior):
                return False
        return True
    except (OSError,ValueError,RuntimeError):
        return False


def _write_pointer(preprocessor: Any, request: dict[str,Any], desired: str, write: Any) -> dict[str,Any]:
    try:
        result: dict[str, Any] = preprocessor._write_retry(write, actor_priority=0)
        return result
    except Exception:
        # If acknowledgement was lost, verify the durable transition once.
        # Do not automatically replay an ambiguous pointer write.
        try:
            with preprocessor._db_lock,closing(preprocessor._connect()) as con:
                current=preprocessor._structural_rag_route(con,request["root"])
            if (current and current["request_id"]==request["request_id"] and current["workspace"]==request["workspace"]
                    and current["active_profile"]==desired and current["route_epoch"]==request.get("route_epoch",0)+1):
                return {"success":True,"workspace":current["workspace"],"active_profile":desired,
                        "route_epoch":current["route_epoch"],"recovered_readback":True}
        except Exception:
            pass
        return {"success":False,"error_code":"structural_activation_outcome_unknown",
                "outcome_unknown":True,"retryable":False}


def commit_structural_rag_activation(preprocessor: Any, root: str, *, request_id: str) -> dict[str,Any]:
    """Explicit compare-and-switch; verify current source and both publications."""
    if (not isinstance(root,str) or not isinstance(request_id,str) or re.fullmatch(r"[a-f0-9]{32}",request_id) is None
            or preprocessor._root(root)!=root or not preprocessor.enabled):
        return _activation_failure("structural_project_unavailable")
    lock=preprocessor._project_step_lock(root)
    if not lock.acquire(blocking=False):
        return _activation_failure("project_step_active",retryable=True)
    try:
        request,revision,expected=_activation_inventory(preprocessor,root,request_id,"legacy")
        workspace=request["workspace"]
        legacy=getattr(preprocessor.rag,"legacy_store",preprocessor.rag)
        target=_target_store(preprocessor,request)
        with legacy._get_workspace_lock(workspace),target._get_workspace_lock(workspace):
            with closing(legacy._connect()) as con:
                if con.execute("SELECT 1 FROM rag_documents WHERE workspace=? LIMIT 1",(workspace,)).fetchone():
                    return _activation_failure("structural_derived_documents_unsupported")
            prior=_target_publication(legacy,workspace)
            staged=_target_publication(target,workspace)
            if (not prior[0] or not prior[1] or not prior[2]
                    or not staged[0] or not staged[1] or not staged[2]
                    or staged!=(request["target_generation"],request["target_publication"],request["target_space"])):
                return _activation_failure("structural_publication_not_verified")
            witness=_verify_activation_sources(preprocessor,root,workspace,expected,legacy,target)
            with closing(target._connect()) as con:
                files=con.execute("SELECT COUNT(*),COALESCE(SUM(chunk_count),0) FROM files WHERE workspace=?",(workspace,)).fetchone()
                counts=[con.execute(f"SELECT COUNT(*) FROM {table} WHERE workspace=?",(workspace,)).fetchone()[0]
                        for table in ("chunks","rag_structural_spans","project_file_owners","chunk_fts")]
                if files[0]!=len(expected) or counts!=[files[1],files[1],files[0],files[1]] or not files[1]:
                    return _activation_failure("structural_target_coverage_invalid")
            if (_target_publication(legacy,workspace)!=prior or _target_publication(target,workspace)!=staged
                    or preprocessor._dirty_paths_pending(root) or not _witness_current(root,witness)):
                return _activation_failure("structural_source_or_publication_changed",retryable=True)
            def switch(con: Any) -> dict[str,Any]:
                # Add columns only under an explicit verified activation; the
                # staged-only schema can exist from earlier source revisions.
                preprocessor._ensure_structural_rag_routes(con)
                if (_revision(con,root)!=revision or not _inventory_current(con,root,workspace)
                        or preprocessor._dirty_paths_pending(root)):
                    return _activation_failure("structural_source_or_publication_changed",retryable=True)
                changed=con.execute("""UPDATE structural_rag_routes SET active_profile='structural_e5',
                    legacy_generation=?,legacy_publication=?,legacy_space=?,route_epoch=route_epoch+1
                    WHERE root=? AND request_id=? AND workspace=? AND status='ready' AND active_profile='legacy'
                      AND source_revision=? AND target_generation=? AND target_publication=? AND target_space=?
                      AND target_identity=? AND route_epoch=?""",
                    (*prior,root,request_id,workspace,revision,*staged,request["target_identity"],request.get("route_epoch",0)))
                if changed.rowcount!=1:
                    return _activation_failure("structural_activation_conflict",retryable=True)
                return {"success":True,"workspace":workspace,"active_profile":"structural_e5",
                        "route_epoch":request.get("route_epoch",0)+1,"target_generation":staged[0]}
            result=_write_pointer(preprocessor,request,"structural_e5",switch)
    except (ValueError,RuntimeError,KeyError,OSError,sqlite3.Error):
        return _activation_failure("structural_activation_evidence_unavailable")
    finally:
        lock.release()
    if result.get("success"):
        preprocessor._invalidate_status_cache()
    return result


def rollback_structural_rag_activation(preprocessor: Any, root: str, *, request_id: str) -> dict[str,Any]:
    """No automatic rebuild: a changed or unverified incumbent cannot be restored."""
    if (not isinstance(root,str) or not isinstance(request_id,str) or re.fullmatch(r"[a-f0-9]{32}",request_id) is None
            or preprocessor._root(root)!=root or not preprocessor.enabled):
        return _activation_failure("structural_project_unavailable")
    lock=preprocessor._project_step_lock(root)
    if not lock.acquire(blocking=False):
        return _activation_failure("project_step_active",retryable=True)
    try:
        request,revision,expected=_activation_inventory(preprocessor,root,request_id,"structural_e5")
        workspace=request["workspace"]
        legacy=getattr(preprocessor.rag,"legacy_store",preprocessor.rag)
        with legacy._get_workspace_lock(workspace):
            prior=_target_publication(legacy,workspace)
            if prior!=(request.get("legacy_generation"),request.get("legacy_publication"),request.get("legacy_space")) or not prior[2]:
                return _activation_failure("structural_rollback_rebuild_required")
            witness=_verify_activation_sources(preprocessor,root,workspace,expected,legacy)
            if (_target_publication(legacy,workspace)!=prior or preprocessor._dirty_paths_pending(root)
                    or not _witness_current(root,witness)):
                return _activation_failure("structural_rollback_rebuild_required")
            def restore(con: Any) -> dict[str,Any]:
                if (_revision(con,root)!=revision or not _inventory_current(con,root,workspace)
                        or preprocessor._dirty_paths_pending(root)):
                    return _activation_failure("structural_rollback_rebuild_required")
                changed=con.execute("""UPDATE structural_rag_routes SET active_profile='legacy',status='error',
                    error_code='structural_route_rolled_back',route_epoch=route_epoch+1
                    WHERE root=? AND workspace=? AND request_id=? AND active_profile='structural_e5'
                    AND route_epoch=? AND source_revision=? AND legacy_generation=? AND legacy_publication=? AND legacy_space=?""",
                    (root,workspace,request_id,request["route_epoch"],revision,*prior))
                if changed.rowcount!=1:
                    return _activation_failure("structural_activation_conflict",retryable=True)
                return {"success":True,"workspace":workspace,"active_profile":"legacy","route_epoch":request["route_epoch"]+1}
            result=_write_pointer(preprocessor,request,"legacy",restore)
    except (ValueError,RuntimeError,KeyError,OSError,sqlite3.Error):
        return _activation_failure("structural_rollback_rebuild_required")
    finally:
        lock.release()
    if result.get("success"):
        preprocessor._invalidate_status_cache()
    return result
