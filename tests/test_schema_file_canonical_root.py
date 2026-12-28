from __future__ import annotations

import time
from pathlib import Path

from local_ai_hub.schema_file_scanning import scan_schema_files


def test_migration_scan_accepts_relative_root(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "repo"
    migrations = root / "db" / "migrations"
    migrations.mkdir(parents=True)
    (migrations / "001.sql").write_text("CREATE TABLE app;")
    (root / "schema.sql").write_text("CREATE TABLE other;")
    monkeypatch.chdir(tmp_path)

    result = scan_schema_files(
        Path("repo"),
        suffix=".sql",
        deadline=time.monotonic() + 10,
        migrations_only=True,
        max_dirs=20,
        max_entries=100,
        max_files=20,
    )

    assert result == [migrations.resolve() / "001.sql"]
