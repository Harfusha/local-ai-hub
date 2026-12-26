import sqlite3
from types import SimpleNamespace

from local_ai_hub.rag_workspace_router import RAGWorkspaceRouter, WorkspaceRoute


def test_status_reads_route_registry_twice_for_many_workspaces(tmp_path):
    database = tmp_path / "registry.sqlite3"
    sqlite3.connect(database).close()
    reads = []

    def connect(*, read_only):
        assert read_only
        reads.append(1)
        return sqlite3.connect(database)

    store = SimpleNamespace(workspace_stats=lambda workspaces, **_: {
        workspace: {"chunks": 1} for workspace in workspaces
    })
    # The router groups workspaces by store identity.
    class Store:
        workspace_stats = staticmethod(store.workspace_stats)

    router = RAGWorkspaceRouter.__new__(RAGWorkspaceRouter)
    router.legacy_store = Store()
    router._registry = SimpleNamespace(_connect=connect)
    workspaces = [f"workspace-{index}" for index in range(500)]
    result = router.workspace_stats(workspaces, include_vector_coverage=False)
    assert len(result) == 500
    assert all(row["chunks"] == 1 for row in result.values())
    assert len(reads) == 2


def test_status_rejects_route_changed_during_read():
    class Store:
        def workspace_stats(self, workspaces, **kwargs):
            return {"workspace": {"chunks": 1}}

    router = RAGWorkspaceRouter.__new__(RAGWorkspaceRouter)
    router.legacy_store = Store()
    snapshots = iter([
        {"workspace": WorkspaceRoute()},
        {"workspace": WorkspaceRoute("legacy", 1)},
    ])
    router._route_snapshot = lambda _: next(snapshots)
    result = router.workspace_stats(["workspace"])
    assert result["workspace"]["route_status"] == "unavailable"
    assert result["workspace"]["coverage_unknown"]
