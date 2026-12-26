from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import http_api_get
from local_ai_hub.process_utils import canonical_workspace_id
from local_ai_hub.rag_workspaces import RAGWorkspaceMixin


class WorkspaceStore(RAGWorkspaceMixin):
    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)


class ProjectRegistry:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        return con


class Handler(http_api_get.HttpGetMixin):
    def __init__(self) -> None:
        self.responses = []

    def _send(self, status: int, body: dict) -> None:
        self.responses.append((status, body))


def test_workspace_counts_use_file_metadata_and_fall_back_for_unknown(tmp_path):
    path = tmp_path / "rag.sqlite3"
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("CREATE TABLE chunks (workspace TEXT, path TEXT)")
        con.execute("CREATE TABLE files (workspace TEXT, path TEXT, chunk_count INTEGER)")
        con.executemany("INSERT INTO chunks VALUES (?, ?)", [
            ("known", "a"), ("known", "a"), ("known", "b"),
            ("old", "a"), ("old", "a"),
        ])
        con.executemany("INSERT INTO files VALUES (?, ?, ?)", [
            ("known", "a", 2), ("known", "b", 1), ("known", "empty", 0), ("old", "a", -1),
        ])
    rows, total = WorkspaceStore(path).list_workspaces(10, 0)
    assert total == 2
    assert rows == [{"workspace": "known", "chunks": 3, "files": 2},
                    {"workspace": "old", "chunks": 2, "files": 1}]


@pytest.fixture
def workspace_handler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Handler:
    db_path = tmp_path / "rag.sqlite3"
    con = sqlite3.connect(db_path)
    try:
        con.execute("CREATE TABLE chunks (workspace TEXT, path TEXT)")
        con.executemany(
            "INSERT INTO chunks VALUES (?, ?)",
            [("a", "/a/1"), ("a", "/a/1"), ("b", "/b/1"), ("c", "/c/1")],
        )
        registered_root = tmp_path / "registered-project"
        registered_workspace = canonical_workspace_id(registered_root)
        con.execute("INSERT INTO chunks VALUES (?, ?)", (registered_workspace, str(registered_root / "file.py")))
        con.commit()
    finally:
        con.close()
    preprocess_db = tmp_path / "preprocess.sqlite3"
    con = sqlite3.connect(preprocess_db)
    try:
        con.execute("CREATE TABLE projects (workspace TEXT, root TEXT, status TEXT, phase TEXT, updated_at REAL)")
        con.execute("INSERT INTO projects VALUES (?, ?, 'waiting', 'rag', 123.0)", (registered_workspace, str(registered_root)))
        con.commit()
    finally:
        con.close()
    monkeypatch.setattr(
        http_api_get.services_module,
        "APP",
        SimpleNamespace(rag=WorkspaceStore(db_path), preprocessor=ProjectRegistry(preprocess_db)),
    )
    handler = Handler()
    handler.registered_workspace = registered_workspace
    handler.root = registered_root
    return handler


def test_default_page_has_the_same_shape_as_an_explicit_page(workspace_handler: Handler) -> None:
    workspace_handler._handle_get_rag_workspaces({})
    workspace_handler._handle_get_rag_workspaces({"limit": ["20"], "offset": ["0"]})

    assert workspace_handler.responses[0] == workspace_handler.responses[1]
    status, page = workspace_handler.responses[0]
    assert status == 200
    assert page["limit"] == 20
    assert page["total"] == 4
    assert [row["workspace_id"] for row in page["workspaces"]] == [
        "a", "b", "c", workspace_handler.registered_workspace,
    ]


def test_page_response_is_bounded_and_last_page_keeps_total(workspace_handler: Handler) -> None:
    workspace_handler._handle_get_rag_workspaces({"limit": ["2"], "offset": ["2"]})

    assert workspace_handler.responses == [
        (200, {
            "success": True,
            "workspaces": [
                {"workspace_id": "c", "chunks": 1, "files": 1, "registration_status": "unregistered"},
                {
                    "workspace_id": workspace_handler.registered_workspace,
                    "chunks": 1,
                    "files": 1,
                    "root": str(workspace_handler.root),
                    "registration_status": "registered",
                    "project": "registered-project",
                    "root_available": False,
                    "preprocessing": {"status": "waiting", "phase": "rag", "updated_at": 123.0},
                },
            ],
            "total": 4,
            "limit": 2,
            "offset": 2,
        })
    ]


def test_page_joins_registered_root_and_keeps_stable_workspace_ids(workspace_handler: Handler) -> None:
    workspace_handler._handle_get_rag_workspaces({"limit": ["100"], "offset": ["0"]})

    _, response = workspace_handler.responses[0]
    registered = next(item for item in response["workspaces"] if item["registration_status"] == "registered")
    assert registered["workspace_id"] == workspace_handler.registered_workspace
    assert registered["root"].endswith("registered-project")
    assert registered["project"] == "registered-project"
    assert registered["root_available"] is False
    assert registered["workspace_id"] == canonical_workspace_id(registered["root"])
    assert registered["workspace_id"] == workspace_handler.registered_workspace
    unregistered = next(item for item in response["workspaces"] if item["workspace_id"] == "b")
    assert unregistered["registration_status"] == "unregistered"
    assert "root" not in unregistered
    assert all("workspace" not in item for item in response["workspaces"])
    assert unregistered["workspace_id"] in {"a", "b", "c"}


def test_ambiguous_workspace_does_not_expose_a_project_or_status(workspace_handler: Handler, tmp_path: Path) -> None:
    con = http_api_get.services_module.APP.preprocessor._connect()
    try:
        con.execute("INSERT INTO projects VALUES (?, ?, 'running', 'hash', 456.0)",
                    (workspace_handler.registered_workspace, str(tmp_path / "other-project")))
        con.commit()
    finally:
        con.close()
    workspace_handler._handle_get_rag_workspaces({"limit": ["100"], "offset": ["0"]})
    _, page = workspace_handler.responses[0]
    row = next(item for item in page["workspaces"] if item["workspace_id"] == workspace_handler.registered_workspace)
    assert row["registration_status"] == "unknown"
    assert "root" not in row and "preprocessing" not in row


def test_query_filters_all_rag_indexes_before_paging_with_exact_total(workspace_handler: Handler) -> None:
    workspace_handler._handle_get_rag_workspaces({
        "limit": ["1"], "offset": ["0"], "query": ["registered-project"],
    })

    status, page = workspace_handler.responses[0]
    assert status == 200
    assert page["query"] == "registered-project"
    assert page["total"] == 1
    assert page["offset"] == 0
    assert page["workspaces"][0]["workspace_id"] == workspace_handler.registered_workspace


def test_query_accepts_exact_registered_project_path(workspace_handler: Handler) -> None:
    query = str(workspace_handler.root)
    workspace_handler._handle_get_rag_workspaces({
        "limit": ["1"], "offset": ["0"], "query": [query],
    })
    status, page = workspace_handler.responses[0]
    assert status == 200
    assert page["query"] == query
    assert page["total"] == 1
    assert page["workspaces"][0]["workspace_id"] == workspace_handler.registered_workspace


def test_query_uses_unicode_casefold_for_workspace_paths(workspace_handler: Handler) -> None:
    workspace = "C:/Users/Müller/Straße"
    store = http_api_get.services_module.APP.rag
    con = store._connect()
    try:
        con.execute("INSERT INTO chunks VALUES (?, ?)", (workspace, workspace + "/file.py"))
        con.commit()
    finally:
        con.close()

    workspace_handler._handle_get_rag_workspaces({
        "limit": ["1"], "offset": ["0"], "query": ["STRASSE"],
    })

    status, page = workspace_handler.responses[0]
    assert status == 200
    assert page["total"] == 1
    assert page["workspaces"][0]["workspace_id"] == workspace


def test_page_marks_registry_failure_unknown(
    workspace_handler: Handler, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(http_api_get.services_module, "APP", SimpleNamespace(rag=workspace_handler))
    monkeypatch.setattr(
        workspace_handler,
        "list_workspaces",
        lambda *_, **__: ([{"workspace": "a", "chunks": 2, "files": 1}], 1),
        raising=False,
    )
    # Simulate an unavailable registry without requiring a filesystem probe.
    workspace_handler._handle_get_rag_workspaces({"limit": ["2"], "offset": ["0"]})
    _, response = workspace_handler.responses[0]
    assert response["workspaces"] == [
        {"workspace_id": "a", "chunks": 2, "files": 1, "registration_status": "unknown"},
    ]


def test_empty_page_keeps_total(workspace_handler: Handler) -> None:
    workspace_handler._handle_get_rag_workspaces({"limit": ["2"], "offset": ["4"]})

    assert workspace_handler.responses == [
        (200, {"success": True, "workspaces": [], "total": 4, "limit": 2, "offset": 4})
    ]


@pytest.mark.parametrize(
    "query",
    [
        {"limit": ["2"]},
        {"offset": ["0"]},
        {"limit": ["0"], "offset": ["0"]},
        {"limit": ["101"], "offset": ["0"]},
        {"limit": ["1"], "offset": ["-1"]},
        {"limit": ["1"], "offset": ["2147483648"]},
        {"limit": ["x"], "offset": ["0"]},
        {"limit": ["1", "2"], "offset": ["0"]},
        {"limit": ["1"], "offset": ["0"], "unexpected": ["x"]},
        {"limit": ["1"], "offset": ["0"], "query": ["x", "y"]},
        {"limit": ["1"], "offset": ["0"], "query": ["x" * 257]},
        {"limit": ["1"], "offset": ["0"], "query": ["bad\nquery"]},
    ],
)
def test_invalid_page_params_return_400(workspace_handler: Handler, query: dict) -> None:
    workspace_handler._handle_get_rag_workspaces(query)

    status, response = workspace_handler.responses[0]
    assert status == 400
    assert response["success"] is False
    assert response["error_code"] == "invalid_page"


def test_recorded_preprocessing_over_real_loopback_http(workspace_handler: Handler, tmp_path: Path, monkeypatch) -> None:
    import json
    import threading
    from urllib.request import urlopen
    from local_ai_hub.http_routes_api import Handler as HTTPHandler
    from local_ai_hub.http_server import LocalAIHTTPServer
    from tools.desktop import HubControl

    http_api_get.services_module.APP.config = {"server": {"state_dir": str(tmp_path / "state")}, "security": {}}
    server = LocalAIHTTPServer(("127.0.0.1", 0), HTTPHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/rag/workspaces?limit=100&offset=0", timeout=5) as response:
            page = json.load(response)
        registered = next(row for row in page["workspaces"] if row["registration_status"] == "registered")
        assert registered["preprocessing"] == {"status": "waiting", "phase": "rag", "updated_at": 123.0}
        assert all("preprocessing" not in row for row in page["workspaces"] if row["registration_status"] == "unregistered")
        config = tmp_path / "client.toml"
        config.write_text(
            "[local_ai_hub]\nconfig_schema_version=1\n[server]\n"
            f"port={server.server_address[1]}\nstate_dir={json.dumps(str(tmp_path / 'state'))}\n",
            encoding="utf-8",
        )
        # The fixture has no readiness service; the actual read still uses HTTP.
        monkeypatch.setattr(HubControl, "_reachable", staticmethod(lambda _client: True))
        bridge_page = HubControl(str(config)).read("Search workspaces", limit=100, offset=0)
        bridge_row = next(row for row in bridge_page["workspaces"] if row["registration_status"] == "registered")
        assert bridge_row["preprocessing"] == registered["preprocessing"]
        assert "workspace" not in bridge_row
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
