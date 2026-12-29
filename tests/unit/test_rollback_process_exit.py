"""Exercise offline CLI retries after a process dies between root renames."""
from __future__ import annotations

import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_LABELS = ("code", "config", "state")
_CRASH = """
from tools import rollback_snapshot
from pathlib import Path
import sys, os

root = Path(sys.argv[1])
replace = os.replace
count = 0

def interrupt(source, destination):
    global count
    replace(source, destination)
    count += 1
    if count == int(sys.argv[2]):
        os._exit(73)

rollback_snapshot.os.replace = interrupt
roots = {label: root / label for label in ("code", "config", "state")}
rollback_snapshot.restore_snapshot(root / "snapshot", roots, coverage=roots, service_stopped=True)
"""


def _write_version(root: Path, version: str) -> None:
    (root / "code").mkdir(exist_ok=True)
    (root / "code/main.py").write_text(version, encoding="utf-8")
    (root / "config").write_text(version, encoding="utf-8")
    (root / "state").mkdir(exist_ok=True)
    with closing(sqlite3.connect(root / "state/hub.db")) as db:
        db.execute("CREATE TABLE IF NOT EXISTS items(version TEXT)")
        db.execute("DELETE FROM items")
        db.execute("INSERT INTO items VALUES (?)", (version,))
        db.commit()


def _database_version(directory: Path) -> str:
    with closing(sqlite3.connect((directory / "hub.db").as_uri() + "?immutable=1", uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        return str(db.execute("SELECT version FROM items").fetchone()[0])


@pytest.mark.parametrize("cut", range(1, 7))
def test_offline_retry_after_each_root_rename(tmp_path: Path, cut: int) -> None:
    def cli(mode: str, flag: str) -> None:
        args = [sys.executable, "-B", "tools/rollback_snapshot.py", mode, flag, str(tmp_path / "snapshot"),
                "--covers", *_LABELS, "--service-stopped"]
        for label in _LABELS:
            args.extend(["--root", f"{label}={tmp_path / label}"])
        subprocess.run(args, cwd=_ROOT, check=True, timeout=15)

    _write_version(tmp_path, "original")
    cli("create", "--output")
    _write_version(tmp_path, "candidate")
    child = subprocess.run(
        [sys.executable, "-B", "-c", _CRASH, str(tmp_path), str(cut)], cwd=_ROOT, timeout=15,
    )
    assert child.returncode == 73
    cli("restore", "--snapshot")
    assert (tmp_path / "code/main.py").read_text(encoding="utf-8") == "original"
    assert (tmp_path / "config").read_text(encoding="utf-8") == "original"
    assert _database_version(tmp_path / "state") == "original"
    assert any((p / "main.py").read_text(encoding="utf-8") == "candidate"
               for p in tmp_path.glob("code.pre-rollback-*"))
    assert any(p.read_text(encoding="utf-8") == "candidate" for p in tmp_path.glob("config.pre-rollback-*"))
    assert any(_database_version(p) == "candidate" for p in tmp_path.glob("state.pre-rollback-*"))
