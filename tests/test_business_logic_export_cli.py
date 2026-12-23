import hashlib
import sqlite3
import subprocess
import sys
import tomllib
from contextlib import closing
from pathlib import Path

from local_ai_hub.preprocess_card_store import path_file_card_key
from test_business_logic_export import _index


def test_project_scripts_exposes_business_logic_exporter():
    project_file = Path(__file__).parents[1] / "pyproject.toml"
    project = tomllib.loads(project_file.read_text(encoding="utf-8"))
    assert project["project"]["scripts"]["local-ai-hub-business-export"] == (
        "local_ai_hub.business_logic_export:main"
    )


def test_business_logic_export_module_preserves_index_and_existing_report(tmp_path):
    root, db = _index(tmp_path)
    original_digest = hashlib.sha256(db.read_bytes()).digest()
    report = tmp_path / "report.md"
    command = [
        sys.executable, "-m", "local_ai_hub.business_logic_export",
        "--root", str(root), "--index-db", str(db), "--output", str(report),
    ]
    first = subprocess.run(command, capture_output=True, timeout=30)
    assert first.returncode == 0, first.stderr.decode(errors="replace")
    content = report.read_bytes()
    assert b"Order must be paid." in content
    assert b"orders.py:L" in content
    assert b"## Coverage" in content
    second = subprocess.run(command, capture_output=True, timeout=30)
    assert second.returncode != 0
    assert report.read_bytes() == content
    assert hashlib.sha256(db.read_bytes()).digest() == original_digest


def test_export_recovers_from_invalid_cached_draft_and_never_publishes_failed_output(tmp_path):
    root, db = _index(tmp_path)
    with closing(sqlite3.connect(db)) as con:
        con.execute("UPDATE project_business_logic_pages SET draft_json=?", ("{invalid",))
        con.commit()
    report = tmp_path / "report.md"
    command = [sys.executable, "-m", "local_ai_hub.business_logic_export",
               "--root", str(root), "--index-db", str(db), "--output", str(report)]
    result = subprocess.run(command, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    text = report.read_text(encoding="utf-8")
    assert "Source observation" in text
    assert "Files with current cached synthesis: 0" in text
    report.unlink()
    command[command.index("--root") + 1] = str(tmp_path)
    failed = subprocess.run(command, capture_output=True, timeout=30)
    assert failed.returncode != 0
    assert not report.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["index.sqlite", "project"]


def test_export_includes_all_indexed_files_with_current_evidence(tmp_path):
    root, db = _index(tmp_path)
    source = b"def approve(invoice):\n    if not invoice.paid:\n        raise ValueError()\n"
    (root / "invoices.py").write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    model = "deterministic"
    key = path_file_card_key(digest, model, str(root), "invoices.py")
    with closing(sqlite3.connect(db)) as con:
        con.execute(
            "INSERT INTO file_refs VALUES(?,?,?,?)",
            (str(root), "invoices.py", digest, key),
        )
        con.execute("INSERT INTO content_cards VALUES(?,?,?)", (key, "{}", model))
        con.commit()
    output = tmp_path / "report.md"
    result = subprocess.run(
        [sys.executable, "-m", "local_ai_hub.business_logic_export", "--root", str(root),
         "--index-db", str(db), "--output", str(output)], capture_output=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    report = output.read_text(encoding="utf-8")
    assert "invoices.py:L" in report and "orders.py:L" in report
    assert report.index("## invoices.py") < report.index("## orders.py")
    assert "Indexed files inspected: 2" in report
    assert "Files with current cached synthesis: 1" in report
