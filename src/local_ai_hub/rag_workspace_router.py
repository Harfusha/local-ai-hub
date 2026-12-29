"""One registry-selected RAG facade over the retained legacy and managed store."""
from __future__ import annotations

from contextlib import closing,contextmanager
from dataclasses import dataclass
import re
import sqlite3
from typing import Any, Callable, Iterator, Literal, Protocol, TypeVar, overload

from .cache import stable_hash
from .rag import RAGStore
from .search_modes import stop_search


_Result = TypeVar("_Result")


class _Registry(Protocol):
    def _connect(self, *, read_only: bool) -> sqlite3.Connection: ...
    def _root(self, root: str) -> str: ...
    def _project_step_lock(self, root: str) -> Any: ...


class WorkspaceRouteError(ValueError):
    """Unknown or changed selected route: do not fall back to another index."""


class WorkspaceRouteChanged(WorkspaceRouteError):
    pass


class WorkspaceBundleError(WorkspaceRouteError):
    def __init__(self, code: str, message: str, *, retryable: bool=False):
        super().__init__(message)
        self.error_code=code
        self.retryable=retryable


@dataclass(frozen=True)
class WorkspaceRoute:
    profile: str = "legacy"
    epoch: int = 0
    record: dict[str,Any] | None = None

    @property
    def token(self) -> tuple[str, int, str | None]:
        request_id = self.structural_record()["request_id"] if self.profile == "structural_e5" else None
        return self.profile, self.epoch, request_id

    def structural_record(self) -> dict[str, Any]:
        if self.record is None:
            raise WorkspaceRouteError("RAG active structural receipt missing")
        return self.record


class RAGWorkspaceRouter:
    """No extra scheduler, embedding owner, legacy database, or default reindex."""

    def __init__(self, legacy_store: RAGStore):
        self.legacy_store=legacy_store
        self._registry: _Registry | None = None
        self.reranker=legacy_store.reranker
        self.config=legacy_store.config

    @property
    def db_path(self) -> Any:
        # Existing derived-database maintenance owns the retained legacy file.
        # Query/index routing never uses this path to choose a project store.
        return self.legacy_store.db_path

    @property
    def index_reset(self) -> bool:
        return self.legacy_store.index_reset

    @property
    def index_fingerprint(self) -> str:
        return self.legacy_store.index_fingerprint

    def bind_registry(self, registry: _Registry) -> None:
        if self._registry is not None and self._registry is not registry:
            raise WorkspaceRouteError("RAG registry already bound")
        self._registry=registry

    workspace_id=staticmethod(RAGStore.workspace_id)

    def _route(self, workspace: str) -> WorkspaceRoute:
        if self._registry is None:
            raise WorkspaceRouteError("RAG registry unavailable")
        try:
            with closing(self._registry._connect(read_only=True)) as con:
                con.execute("BEGIN")
                if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='structural_rag_routes'").fetchone() is None:
                    return WorkspaceRoute()
                rows=con.execute("""SELECT r.*,p.workspace AS registered_workspace FROM structural_rag_routes r
                    LEFT JOIN projects p ON p.root=r.root WHERE r.workspace=? LIMIT 2""",(workspace,)).fetchall()
                if not rows:
                    return WorkspaceRoute()
                if len(rows)!=1:
                    raise WorkspaceRouteError("RAG route registry workspace ambiguous")
                record=dict(rows[0])
        except sqlite3.Error as exc:
            raise WorkspaceRouteError("RAG route registry unreadable") from exc
        return self._validated_route(workspace, record)

    def _validated_route(self, workspace: str, record: dict[str, Any]) -> WorkspaceRoute:
        root=record.get("root");profile=record.get("active_profile");epoch=record.get("route_epoch",0)
        if (not isinstance(root,str) or not root or record.get("registered_workspace")!=workspace
                or profile not in {"legacy","structural_e5"}
                or type(epoch) is not int or epoch<0):
            raise WorkspaceRouteError("RAG route registry scope differs")
        try:
            canonical_matches=self.workspace_id(root)==workspace
        except (OSError,RuntimeError,TypeError,ValueError) as exc:
            raise WorkspaceRouteError("RAG route registry scope differs") from exc
        if not canonical_matches:
            raise WorkspaceRouteError("RAG route registry scope differs")
        if profile=="structural_e5" and (record.get("status")!="ready" or epoch<=0
                or not isinstance(record.get("request_id"),str) or not re.fullmatch(r"[a-f0-9]{32}",record["request_id"])
                or not isinstance(record.get("target_identity"),str) or not re.fullmatch(r"[a-f0-9]{64}",record["target_identity"])
                or type(record.get("target_generation")) is not int or record["target_generation"]<=0
                or not isinstance(record.get("target_space"),str) or not record["target_space"]):
            raise WorkspaceRouteError("RAG active structural receipt invalid")
        return WorkspaceRoute(profile,epoch,record)

    def _route_snapshot(self, workspaces: list[str]) -> dict[str, WorkspaceRoute | None]:
        """Read route identities together. Invalid rows remain unavailable."""
        if self._registry is None:
            raise WorkspaceRouteError("RAG registry unavailable")
        selected = list(dict.fromkeys(workspaces))
        routes: dict[str, WorkspaceRoute | None] = {workspace: WorkspaceRoute() for workspace in selected}
        seen: set[str] = set()
        try:
            with closing(self._registry._connect(read_only=True)) as con:
                con.execute("BEGIN")
                if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='structural_rag_routes'").fetchone() is None:
                    return routes
                for offset in range(0, len(selected), 400):
                    batch = selected[offset:offset + 400]
                    placeholders = ",".join("?" for _ in batch)
                    rows = con.execute(f"""SELECT r.*,p.workspace AS registered_workspace
                        FROM structural_rag_routes r LEFT JOIN projects p ON p.root=r.root
                        WHERE r.workspace IN ({placeholders})""", batch).fetchall()
                    for row in rows:
                        record = dict(row)
                        workspace = record["workspace"]
                        if workspace in seen:
                            # Multiple records for one registered workspace are
                            # ambiguous, even if an earlier row was invalid.
                            routes[workspace] = None
                            continue
                        seen.add(workspace)
                        try:
                            routes[workspace] = self._validated_route(workspace, record)
                        except WorkspaceRouteError:
                            routes[workspace] = None
        except sqlite3.Error as exc:
            raise WorkspaceRouteError("RAG route registry unreadable") from exc
        return routes

    def _store(self, workspace: str, route: WorkspaceRoute, *, verify_root: bool=True) -> RAGStore:
        if route.profile=="legacy":
            return self.legacy_store
        from .preprocess_rag_routes import _target_publication, _target_store
        try:
            record = route.structural_record()
            store: RAGStore = _target_store(self._registry,record,require_existing=True)
            if verify_root:
                store.require_workspace_root(workspace=workspace,root=record["root"])
            generation,publication,space=_target_publication(store,workspace)
            if (generation<record["target_generation"] or not publication or space!=record["target_space"]
                    or (generation==record["target_generation"] and publication!=record["target_publication"])):
                raise WorkspaceRouteError("RAG active structural publication differs")
            return store
        except (OSError,ValueError,RuntimeError,KeyError,sqlite3.Error) as exc:
            raise WorkspaceRouteError("RAG active structural store unavailable") from exc

    def store_for_workspace(self, workspace: str) -> RAGStore:
        route=self._route(workspace)
        return self._store(workspace,route)

    def route_profile(self, workspace: str) -> dict[str,Any]:
        route=self._route(workspace)
        return {"active_profile":route.profile,"route_epoch":route.epoch}

    def _read(self, workspace: str, action: Callable[[RAGStore], _Result]) -> _Result:
        route=self._route(workspace)
        result=action(self._store(workspace,route))
        if self._route(workspace).token!=route.token:
            raise WorkspaceRouteError("RAG route changed during read")
        return result

    @overload
    def _write(self, workspace: str, action: Callable[[RAGStore], _Result], *,
               index: Literal[False] = False, should_yield: Any = None) -> _Result: ...

    @overload
    def _write(self, workspace: str, action: Callable[[RAGStore], dict[str, Any]], *,
               index: Literal[True], should_yield: Any = None) -> dict[str, Any]: ...

    def _write(self, workspace: str, action: Callable[[RAGStore], _Result], *, index: bool = False,
               should_yield: Any = None) -> _Result | dict[str, Any]:
        route=self._route(workspace)
        store=self._store(workspace,route)
        lock=store._get_workspace_lock(workspace)
        def dispatch() -> _Result:
            if self._route(workspace).token!=route.token:
                raise WorkspaceRouteChanged("RAG route changed before write")
            return action(store)
        if index:
            from .rag_index_wait import RAGIndexWait
            waits=RAGIndexWait(should_yield,store._index_wait_timeout_seconds)
            with waits.workspace_lock(lock) as stopped:
                return stopped if stopped is not None else dispatch()
        with lock:
            return dispatch()

    @staticmethod
    def _rejected(workspace: str, code: str="structural_route_unavailable") -> dict[str,Any]:
        return {"success":False,"workspace":workspace,"results":[],"fully_indexed":False,
                "degraded":True,"status_code":409,"error_code":code,
                "operation_not_started":True,"retryable":False,"terminal":True}

    @staticmethod
    def _revision(value: str, route: WorkspaceRoute) -> str:
        if route.profile=="legacy" and route.epoch==0:
            return value
        return stable_hash({"revision":value,"profile":route.profile,"epoch":route.epoch})

    def revision(self, *, workspace: str) -> str:
        route=self._route(workspace)
        value=self._store(workspace,route).revision(workspace=workspace)
        if self._route(workspace).token!=route.token:
            raise WorkspaceRouteError("RAG route changed during revision read")
        return self._revision(value,route)

    def search(self, query: str, *, workspace: str, **options: Any) -> dict[str,Any]:
        try:
            route=self._route(workspace)
            store=self._store(workspace,route)
        except WorkspaceRouteError:
            return self._rejected(workspace)
        result=store.search(query,workspace=workspace,**options)
        # Never mask an unsettled physical outcome or resend it on another route.
        if stop_search(result):
            return result
        try:
            if self._route(workspace).token!=route.token:
                return {**self._rejected(workspace,"rag_route_changed_during_search"),
                        "operation_not_started":False,"retryable":True,"terminal":False}
        except WorkspaceRouteError:
            return {**self._rejected(workspace),"operation_not_started":False}
        if route.record is not None:
            result={**result,"active_profile":route.profile,"route_epoch":route.epoch}
            if isinstance(result.get("index_revision"),str):
                result["index_revision"]=self._revision(result["index_revision"],route)
                if isinstance(result.get("search_cache"),dict):
                    result["search_cache"]={**result["search_cache"],"revision":result["index_revision"]}
        return result

    def require_workspace_root(self, *, workspace: str, root: str) -> str:
        route=self._route(workspace)
        if route.profile == "structural_e5" and (
                self._registry is None or self._registry._root(root) != route.structural_record()["root"]):
            raise ValueError("RAG selected structural root differs")
        self._store(workspace,route).require_workspace_root(workspace=workspace,root=root)
        if self._route(workspace).token!=route.token:
            raise WorkspaceRouteChanged("RAG route changed during root check")
        return route.profile

    def has_workspace_chunks(self, *, workspace: str) -> bool:
        return self._read(workspace,lambda store:store.has_workspace_chunks(workspace=workspace))

    def indexed_paths(self, *, workspace: str, paths: list[str]) -> set[str]:
        return self._read(workspace,lambda store:store.indexed_paths(workspace=workspace,paths=paths))

    def indexed_lexical_paths(self, *, workspace: str, paths: list[str]) -> set[str]:
        return self._read(workspace,lambda store:store.indexed_lexical_paths(workspace=workspace,paths=paths))

    def indexed_chunk_paths(self, *, workspace: str, paths: list[str]) -> set[str]:
        return self._read(workspace,lambda store:store.indexed_chunk_paths(workspace=workspace,paths=paths))

    def paths_needing_reindex(self, root: str, *, workspace: str, **options: Any) -> list[str]:
        return self._read(workspace,lambda store:store.paths_needing_reindex(root,workspace=workspace,**options))

    def chunker_migration_paths(self, root: str, *, workspace: str, **options: Any) -> list[str]:
        return self._read(workspace,lambda store:store.chunker_migration_paths(root,workspace=workspace,**options))

    def prune_missing(self, root: str, workspace: str, current_paths: list[str]) -> int:
        def prune(store: RAGStore) -> int:
            if store is not self.legacy_store:
                if self.workspace_id(root)!=workspace:
                    raise WorkspaceRouteError("RAG selected structural prune root differs")
                store.require_workspace_root(workspace=workspace,root=root)
            return store.prune_missing(root,workspace,current_paths)
        return self._write(workspace,prune)

    def remove_paths(self, *, workspace: str, paths: list[str]) -> int:
        return self._write(workspace,lambda store:store.remove_paths(workspace=workspace,paths=paths))

    def remove_project(self, root: str, *, workspace: str, preserve_paths: set[str] | None=None) -> int:
        """Existing explicit project cleanup owns both retained namespaces."""
        route=self._route(workspace)
        with self.legacy_store._get_workspace_lock(workspace):
            current=self._route(workspace)
            if current.token!=route.token or current.record!=route.record:
                raise WorkspaceRouteError("RAG route changed before project cleanup")
            target_count=0
            if route.record is not None:
                from .preprocess_rag_routes import _target_database_path,_target_store
                if route.record["root"]!=root:
                    raise WorkspaceRouteError("RAG cleanup root differs")
                if _target_database_path(self._registry,route.record).exists():
                    target=_target_store(self._registry,route.record,require_existing=True)
                    with target._get_workspace_lock(workspace):
                        target_count=target.remove_project(root,workspace=workspace,preserve_paths=preserve_paths)
                elif route.record["target_generation"]>0:
                    raise WorkspaceRouteError("RAG owned structural store missing during cleanup")
            legacy_count=self.legacy_store.remove_project(root,workspace=workspace,preserve_paths=preserve_paths)
            return max(legacy_count,target_count)

    def index_paths_step(self, root: str, *, workspace: str, **options: Any) -> dict[str,Any]:
        try:
            return self._write(workspace,lambda store:store.index_paths_step(root,workspace=workspace,**options),
                               index=True,should_yield=options.get("should_yield"))
        except WorkspaceRouteChanged:
            return {**self._rejected(workspace,"rag_route_changed_before_write"),"retryable":True,"terminal":False}
        except WorkspaceRouteError:
            return self._rejected(workspace)

    def index(self, root: str, *, workspace: str | None=None, **options: Any) -> dict[str,Any]:
        workspace=workspace or self.workspace_id(root)
        try:
            return self._write(workspace,lambda store:self._rejected(workspace,"structural_full_index_use_project_refresh")
                               if store is not self.legacy_store else store.index(root,workspace=workspace,**options),
                               index=True,should_yield=options.get("should_yield"))
        except WorkspaceRouteError:
            return self._rejected(workspace)

    def _ingest(self, method: str, root: str, workspace: str, options: dict[str,Any]) -> dict[str,Any]:
        effective=workspace or self.workspace_id(root)
        try:
            return self._write(effective,lambda store:self._rejected(effective,"structural_derived_ingest_unsupported")
                               if store is not self.legacy_store else getattr(store,method)(root=root,workspace=workspace,**options))
        except WorkspaceRouteError:
            return self._rejected(effective)

    def ingest_document(self, *, root: str, workspace: str, **options: Any) -> dict[str,Any]:
        return self._ingest("ingest_document",root,workspace,options)

    def ingest_diagram(self, *, root: str, workspace: str, **options: Any) -> dict[str,Any]:
        return self._ingest("ingest_diagram",root,workspace,options)

    def docset_index(self, name: str, **options: Any) -> dict[str,Any]:
        return self.legacy_store.docset_index(name,**options)

    def docset_search(self, name: str, **options: Any) -> dict[str,Any]:
        return self.legacy_store.docset_search(name,**options)

    @contextmanager
    def legacy_bundle_scope(self, root: str, *, write: bool=False) -> Iterator[RAGStore]:
        """Existing bundle format is legacy-only, fenced for the whole operation."""
        from .rag_index_wait import RAGIndexWait
        if self._registry is None or self._registry._root(root)!=root:
            raise WorkspaceBundleError("rag_bundle_route_unavailable","Bundle project route unavailable")
        workspace=self.workspace_id(root)
        lock=self._registry._project_step_lock(root)
        waits=RAGIndexWait(None,self.legacy_store._index_wait_timeout_seconds)
        with waits.workspace_lock(lock) as stopped:
            if stopped is not None:
                raise WorkspaceBundleError("rag_bundle_project_step_active","Bundle project step unavailable",retryable=True)
            try:
                route=self._route(workspace)
                if route.profile!="legacy":
                    raise WorkspaceBundleError("structural_bundle_unsupported","Structural E5 project bundles are not supported")
                if write and route.record is not None and route.record.get("status") in {"pending","ready"}:
                    raise WorkspaceBundleError("structural_staged_bundle_import_unsupported",
                                               "Bundle import would replace the existing structural staging receipt")
            except WorkspaceRouteError as exc:
                if isinstance(exc,WorkspaceBundleError):
                    raise
                raise WorkspaceBundleError("rag_bundle_route_unavailable","Bundle project route unavailable") from exc
            yield self.legacy_store

    def project_context(self, root: Any) -> Any:
        return self.legacy_store.project_context(root)

    def _project_path_decision(self, *args: Any, **options: Any) -> Any:
        return self.legacy_store._project_path_decision(*args,**options)

    def workspace_stats(self, workspaces: list[str], *, include_vector_coverage: bool=True) -> dict[str,Any]:
        result: dict[str, Any] = {}
        groups: dict[RAGStore, list[str]] = {}
        routes: dict[str, WorkspaceRoute] = {}
        structural: dict[tuple[str, str, str], list[tuple[str, dict[str, Any]]]] = {}
        selected_workspaces=list(dict.fromkeys(workspaces))
        unavailable={"route_status":"unavailable","coverage_unknown":True,"fully_indexed":False}

        def unavailable_with_route(workspace: str, route: WorkspaceRoute | None) -> None:
            result[workspace]={**unavailable,
                               **({"active_profile":route.profile,"route_epoch":route.epoch} if route else {})}

        try:
            initial=self._route_snapshot(selected_workspaces)
        except WorkspaceRouteError:
            return {workspace:dict(unavailable) for workspace in selected_workspaces}
        for workspace in selected_workspaces:
            route=initial[workspace]
            try:
                if route is None:
                    raise WorkspaceRouteError("RAG route unavailable")
                if route.profile=="structural_e5":
                    # Passive status must not resolve/initialize the embedding
                    # or writable structural target owner.
                    record=route.record
                    if not isinstance(record,dict):
                        raise WorkspaceRouteError("invalid structural status identity")
                    identity = record.get("target_identity")
                    backend = record.get("backend")
                    device = record.get("device")
                    if (type(identity) is not str or not identity or type(backend) is not str
                            or not backend or type(device) is not str or not device):
                        raise WorkspaceRouteError("invalid structural status identity")
                    structural.setdefault((identity, backend, device), []).append((workspace, record))
                else:
                    store=self._store(workspace,route)
                    groups.setdefault(store,[]).append(workspace)
                routes[workspace]=route
            except WorkspaceRouteError:
                unavailable_with_route(workspace,route)
        statistics={}
        for store,selected in groups.items():
            statistics.update(store.workspace_stats(selected,include_vector_coverage=include_vector_coverage))
        if structural:
            from .preprocess_rag_routes import read_structural_workspace_statuses
            for records in structural.values():
                try:
                    stats=read_structural_workspace_statuses(self._registry,records,
                        include_vector_coverage=include_vector_coverage)
                except (OSError,ValueError,RuntimeError,KeyError,TypeError,AttributeError,sqlite3.Error):
                    stats={}
                for workspace,_record in records:
                    values=stats.get(workspace)
                    if isinstance(values,dict) and values:
                        statistics[workspace]=values
                    else:
                        unavailable_with_route(workspace,routes[workspace])
        try:
            final=self._route_snapshot(list(routes))
        except WorkspaceRouteError:
            final={}
        receipt_fields=("root","workspace","target_identity","backend","device",
                        "target_generation","target_publication","target_space")
        for workspace in selected_workspaces:
            if workspace not in routes:
                continue
            route=routes[workspace]
            try:
                current=final.get(workspace)
                if (current is None or current.token!=route.token
                        or (route.profile=="structural_e5" and any(
                            current.structural_record().get(key) != route.structural_record().get(key)
                            for key in receipt_fields))):
                    raise WorkspaceRouteError("RAG route changed")
                if workspace in result:
                    # Keep an explicit unavailable structural observation.
                    continue
                values=statistics.get(workspace,{})
                if route.record is not None:
                    values={**values,"active_profile":route.profile,"route_epoch":route.epoch}
                    if route.profile=="structural_e5":
                        values["route_observation_scope"]="persisted_metadata_only"
                if values:
                    result[workspace]=values
            except WorkspaceRouteError:
                result[workspace]=dict(unavailable)
        return result

    def _active_workspaces(self, query: str) -> set[tuple[str, int]]:
        if self._registry is None:
            raise WorkspaceRouteError("RAG registry unavailable")
        try:
            with closing(self._registry._connect(read_only=True)) as con:
                con.execute("BEGIN")
                if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='structural_rag_routes'").fetchone():
                    return set()
                return {
                    (str(row[0]), row[1]) for row in con.execute(
                        "SELECT workspace, route_epoch FROM structural_rag_routes WHERE active_profile='structural_e5'"
                    ) if query in str(row[0]).casefold()
                }
        except sqlite3.Error as exc:
            raise WorkspaceRouteError("RAG registry unavailable") from exc

    def list_workspaces(self, limit: int, offset: int, query: str="") -> tuple[list[dict[str,Any]],int]:
        query = query.strip().casefold()
        routes = self._active_workspaces(query)
        active = {workspace for workspace, _ in routes}
        page, rows, total = self.legacy_store._workspace_page(limit, offset, query, active)
        by_workspace = {row["workspace"]: row for row in rows}
        selected_active = [workspace for workspace in page if workspace in active]
        for workspace, stats in self.workspace_stats(selected_active, include_vector_coverage=False).items():
            by_workspace[workspace] = {**stats, "workspace": workspace, "chunks": stats.get("chunks"),
                                       "files": stats.get("chunked_files")}
        if routes != self._active_workspaces(query):
            raise WorkspaceRouteChanged("RAG route changed during workspace listing")
        return [by_workspace[workspace] for workspace in page], total
