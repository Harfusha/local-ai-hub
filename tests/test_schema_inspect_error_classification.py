from unittest.mock import MagicMock
import pytest

from local_ai_hub.deterministic import DeterministicEngine


@pytest.mark.parametrize("profile", ["compact", "minimal"])
def test_schema_inspect_mcp_preserves_sqlite_tables(tmp_path, monkeypatch, mcp_diagnostics_enabled, profile):
    import asyncio
    import hashlib
    import sqlite3
    from contextlib import closing
    from mcp.shared.memory import create_connected_server_and_client_session
    from local_ai_hub import mcp_server

    db = tmp_path / "fixture.sqlite"
    with closing(sqlite3.connect(db)) as connection:
        connection.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL)")
        connection.execute("CREATE INDEX users_email ON users(email)")
        connection.commit()
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    calls = []

    def post(path, payload, **kwargs):
        if path == "/api/telemetry/tool-accounting":
            return {"success": True}
        calls.append((path, payload))
        return DeterministicEngine().schema_inspect(payload["root"], payload["db_path"])

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)

    async def read():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            response = await session.call_tool("local_ai_repo", {
                "action": "schema_inspect", "root": str(tmp_path), "path": str(db),
                "response_profile": profile, "max_response_tokens": 4096,
            })
            assert not response.isError
            return response.structuredContent

    result = asyncio.run(read())
    assert calls == [("/api/repo/schema_inspect", {"root": str(tmp_path), "db_path": str(db)})]
    assert result["success"] is True
    assert result["tables"]["users"]["indexes"] == ["users_email"]
    assert result["tables"]["users"]["columns"][1]["notnull"] is True
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before


def test_schema_inspect_rejects_non_sqlite_file_as_terminal_input_error(tmp_path):
    db_path = tmp_path / "not-a-database.sqlite"
    db_path.write_text("this is not SQLite", encoding="utf-8")
    engine = DeterministicEngine(
        {"deterministic": {"enabled": True}, "server": {"state_dir": str(tmp_path)}},
        MagicMock(),
        MagicMock(),
        MagicMock(),
    )

    result = engine.schema_inspect(str(tmp_path), db_path=str(db_path))

    assert result["success"] is False
    assert result["status_code"] == 400
    assert result["error_code"] == "invalid_sqlite_database"
    assert result["terminal"] is True
    assert result["retryable"] is False
