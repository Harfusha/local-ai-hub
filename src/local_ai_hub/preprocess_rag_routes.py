"""Explicit project-local structural target staging; never activates a route."""
from __future__ import annotations

from contextlib import closing
import re
import time
from typing import Any
from uuid import uuid4

from .cache import stable_hash
from .rag_outcomes import unconfirmed_embedding_result
from .rag_storage import rag_index_fingerprint
from .rag_structural_store import _shadow_identity, create_managed_e5_structural_store


def _route_identity(owner: Any) -> str:
    return stable_hash({"identity":_shadow_identity(owner.config),
                        "index":rag_index_fingerprint(owner.config),
                        "npu_sequence_buckets":owner.config.get("openvino",{}).get("npu_embedding_sequence_buckets") is True})


def _revision(con: Any, root: str) -> int:
    row=con.execute("SELECT revision FROM file_refs_revision WHERE root=?",(root,)).fetchone()
    return int(row[0]) if row else 0


def _inventory_current(con: Any, root: str, workspace: str) -> bool:
    row=con.execute("SELECT workspace,paused,inventory_request_generation,inventory_completed_generation "
                    "FROM projects WHERE root=?",(root,)).fetchone()
    return bool(row and row[0]==workspace and not row[1] and row[2]==row[3]
                and con.execute("SELECT 1 FROM file_refs WHERE root=? AND "
                                "(needs_hash<>0 OR content_hash='' OR COALESCE(rag_hash,'')<>content_hash) LIMIT 1",
                                (root,)).fetchone() is None)


def _target_publication(store: Any, workspace: str) -> tuple[int,str | None,str | None]:
    with closing(store._connect()) as con:
        con.execute("BEGIN")
        generation=store._workspace_index_generation(con,workspace)
        publication=store._workspace_publication(con,workspace,generation)
        if generation>0 and publication is None:
            raise RuntimeError("structural target publication missing")
        return generation,publication,store._stored_workspace_embedding_space(con,workspace)


def _update(preprocessor: Any, request: dict[str,Any], **values: Any) -> bool:
    def apply(con: Any) -> bool:
        columns=",".join(f"{key}=?" for key in values)
        cur=con.execute(f"UPDATE structural_rag_routes SET {columns} WHERE root=? AND request_id=? AND active_profile='legacy'",
                        (*values.values(),request["root"],request["request_id"]))
        return cur.rowcount==1
    return preprocessor._write_retry(apply,actor_priority=0)


def request_structural_rag_stage(preprocessor: Any, root: str, *, backend: str, device: str) -> dict[str,Any]:
    """Internal future selector entrypoint; only registered canonical roots."""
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
            request_id=uuid4().hex
            con.execute("""INSERT INTO structural_rag_routes(root,workspace,request_id,backend,device,target_identity,status)
                VALUES(?,?,?,?,?,?,'pending') ON CONFLICT(root) DO UPDATE SET workspace=excluded.workspace,
                request_id=excluded.request_id,backend=excluded.backend,device=excluded.device,target_identity=excluded.target_identity,
                status='pending',source_revision=-1,cursor='',target_generation=0,target_publication=NULL,target_space=NULL,
                target_files=0,error_code=NULL""",(root,workspace,request_id,selected["backend"],selected["device"],identity))
            con.execute("UPDATE projects SET phase='rag',status='queued',next_check_at=0,updated_at=? "
                        "WHERE root=? AND phase IN ('files','file_card_enrichment','modules','project','hot_queries','diagnostics','complete') "
                        "AND status IN ('queued','running','complete')",(time.time(),root))
            return {"success":True,"request_id":request_id,"workspace":workspace,"active_profile":"legacy","status":"pending"}
        result=preprocessor._write_retry(queue,actor_priority=0)
    finally:
        lock.release()
    if result.get("success"):
        preprocessor._invalidate_status_cache()
        preprocessor._wake_all()
    return result


def _failed(preprocessor: Any, request: dict[str,Any], code: str) -> None:
    _update(preprocessor,request,status="error",error_code=code)


def _target_store(preprocessor: Any, request: dict[str,Any]) -> Any:
    owner=preprocessor.services.structural_e5_embedding(backend=request["backend"],device=request["device"])
    if _route_identity(owner)!=request["target_identity"]:
        raise ValueError("staged structural route identity changed")
    cached=getattr(preprocessor,"_structural_rag_staging_store",None)
    if cached is None or cached[0]!=request["target_identity"]:
        store=create_managed_e5_structural_store(preprocessor.services,embedding_model=owner,
                                               reranker=getattr(preprocessor.rag,"reranker",None))
        cached=(request["target_identity"],store)
        preprocessor._structural_rag_staging_store=cached
    return cached[1]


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
                def apply(con: Any) -> bool:
                    if _revision(con,root)!=revision or not _inventory_current(con,root,workspace):
                        return False
                    cur=con.execute("""UPDATE structural_rag_routes SET status=?,cursor=?,target_files=?,
                        target_generation=?,target_publication=?,target_space=?,error_code=NULL
                        WHERE root=? AND request_id=? AND source_revision=? AND active_profile='legacy'""",
                        ("ready" if ready else "pending",cursor,files,next_generation,next_publication,next_space,
                         root,request["request_id"],revision))
                    return cur.rowcount==1
                return preprocessor._write_retry(apply,actor_priority=0)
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
