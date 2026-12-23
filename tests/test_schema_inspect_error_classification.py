from unittest.mock import MagicMock

from local_ai_hub.deterministic import DeterministicEngine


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
